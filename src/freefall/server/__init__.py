"""WebSocket sessions and an owner-only local control channel.

POSIX uses a unix socket in ~/.freefall (0700). Windows has no asyncio unix
server, so there the control channel is a loopback TCP port; its port and a
random per-run token go to ~/.freefall/control-<port>.json, in a folder only
the user, SYSTEM and Administrators can open (see freefall.private_dir), and
every request must carry that token.
"""

import asyncio
import functools
import hashlib
import hmac
import ipaddress
import itertools
import json
import logging
import os
import secrets
import struct
import sys
import tempfile
from pathlib import Path

from websockets.asyncio.server import serve as listen
from websockets.exceptions import ConnectionClosed, InvalidMessage, InvalidUpgrade

from ..config import ConfigError, _is_loopback, host_kind
from ..private_dir import ensure_private_dir
from ..redact import redact, redact_value
from . import session as session_mod
from .session import Session


def socket_path(port):
    directory = Path.home() / ".freefall"
    ensure_private_dir(directory, "~/.freefall")
    if sys.platform == "win32":
        return directory / f"control-{port}.json"
    return directory / f"control-{port}.sock"


# The app that starts this brain puts a fresh random token here (public
# #958). Read once and removed from the environment, so programs the brain
# starts never inherit it; never logged, never written anywhere.
OWNER_TOKEN_ENV = "FREEFALL_OWNER_TOKEN"

# The token itself never crosses the socket. The app sends a fresh nonce and
# HMAC(token, APP_ROLE + nonce); the brain answers HMAC(token, BRAIN_ROLE +
# nonce) in session.created. Each side proves it holds the token, and the
# two labels keep one side's proof from being replayed as the other's.
OWNER_APP_ROLE = b"freefall owner app\n"
OWNER_BRAIN_ROLE = b"freefall owner brain\n"


def take_owner_token() -> str | None:
    token = os.environ.pop(OWNER_TOKEN_ENV, None)
    return token if token and len(token) >= 32 else None


def owner_proof(token: str, role: bytes, nonce: str) -> str:
    return hmac.new(token.encode(), role + nonce.encode(), hashlib.sha256).hexdigest()


def _valid_nonce(nonce) -> bool:
    return isinstance(nonce, str) and 32 <= len(nonce) <= 128 and nonce.isascii() and nonce.isalnum()


# Task ids stay numeric and fit a JSON safe integer, but each brain process
# starts in its own block: a random 35-bit prefix times the block size. A
# reconnect keeps counting from the same Hub, while an id from before a brain
# restart never names a newer task (public #1159). Hubs in one process get
# successive blocks so their ids cannot collide either.
_TASK_ID_BLOCK = 100_000
_TASK_ID_PREFIX_BITS = 35  # max id ~3.4e15, below 2**53
_PROCESS_TASK_BASE = secrets.randbelow(1 << _TASK_ID_PREFIX_BITS) * _TASK_ID_BLOCK
_HUB_TASK_BLOCKS = itertools.count()


def _task_id_start() -> int:
    # +1: never 0, even when the random prefix is 0 (code reads a task id 0 as no task).
    return _PROCESS_TASK_BASE + next(_HUB_TASK_BLOCKS) * _TASK_ID_BLOCK + 1


class Hub:
    def __init__(self, cfg, owner_token=None):
        self.cfg = cfg
        self.sessions = set()
        # A session that proves this token in session.create is the app that
        # started the brain: it may set the user's settings (Drive,
        # confirmations, the Live provider). A brain started with a token
        # serves that app only; a brain started by hand (no token) serves any
        # local client, and those can only make settings stricter.
        self._owner_token = owner_token
        # Task ids for every session of this brain: a reconnect starts a new
        # session but never reuses an id, so an MCP client polling an id from
        # before it gets "unknown task", not a newer task (public #1039). The
        # starting block is per process, so a task id from before a brain
        # restart cannot name a task of the new process either (public #1159).
        self.task_ids = functools.partial(next, itertools.count(_task_id_start()))
        self._nonces = set()  # owner nonces already used: a proof is good once
        self._control_tasks: set[asyncio.Task] = set()  # control requests in flight

    @property
    def owner_only(self) -> bool:
        return self._owner_token is not None

    def owner_proof(self, data) -> str | None:
        """The brain's answer when `data` proves the owner token, else None.
        Pops the owner fields so nothing after this sees them."""
        nonce = data.pop("owner_nonce", None)
        presented = data.pop("owner_proof", None)
        data.pop("owner_token", None)  # the old form: the raw token is no longer accepted
        token = self._owner_token
        if token is None or not _valid_nonce(nonce) or not isinstance(presented, str) or nonce in self._nonces:
            return None
        if not hmac.compare_digest(presented.encode(), owner_proof(token, OWNER_APP_ROLE, nonce).encode()):
            return None
        self._nonces.add(nonce)
        return owner_proof(token, OWNER_BRAIN_ROLE, nonce)

    def is_owner(self, data) -> bool:
        return self.owner_proof(data) is not None

    async def websocket(self, ws):
        if ws.request.path != "/v1/session":
            await ws.close(1008, "expected /v1/session")
            return
        # The task path loads once session.created is out (Session.create).
        s = Session(self.cfg, ws, task_ids=self.task_ids, defer_task_path=True)
        try:
            try:
                async with asyncio.timeout(10):
                    raw = await ws.recv()
                if not isinstance(raw, str):
                    raise ValueError
                first = json.loads(raw)
                if not isinstance(first["data"], dict):
                    raise ValueError
                if first["type"] != "session.create":
                    raise ValueError
                proof = self.owner_proof(first["data"])  # pops the owner fields before anything sees the data
                if proof is None and self.owner_only:
                    # The app's brain: another local process or user gets no
                    # session, so no planning on the user's keys and no notes.
                    await ws.close(1008, "this brain serves only the app that started it")
                    return
                s.owner = proof is not None
                s.owner_proof = proof
                await s.create(first["data"])
            except (ValueError, TypeError, KeyError, IndexError, RecursionError, TimeoutError):
                await ws.close(1008, "invalid session.create or missing consent")
                return
            self.sessions.add(s)
            async for msg in ws:
                try:
                    await s.receive(msg)
                except session_mod.DryRunOnly as exc:
                    await s.emit("error", code="dry_run_only", message=str(exc))
                except session_mod.MissingKey as exc:
                    await s.emit("error", code="missing_key", message=str(exc))
                except ConfigError as exc:
                    # A model spec no request can use (public #2487): say what to
                    # fix, instead of the bad_event below and a client timeout.
                    await s.emit("error", code="bad_config", message=redact(str(exc)))
                except TimeoutError as exc:
                    # TimeoutError is an OSError: without this it read as bad_event
                    # (public #3292). The session stays open, as session.py's timeouts do.
                    await s.emit("error", code="timeout", message=redact(str(exc)) or "Request timed out")
                except (
                    ValueError,
                    TypeError,
                    KeyError,
                    IndexError,
                    AttributeError,
                    RecursionError,
                    OverflowError,
                    SyntaxError,
                    struct.error,
                    OSError,
                ):
                    await s.emit(
                        "error",
                        code="bad_event",
                        message="Invalid event or busy session",
                    )
        except ConnectionClosed:
            pass
        finally:
            self.sessions.discard(s)
            await s.close()

    async def control(self, reader, writer, *, token=None):
        # Tracked so a brain shutdown can cancel it (cancel_control).
        task = asyncio.current_task()
        self._control_tasks.add(task)
        try:
            try:
                async with asyncio.timeout(5):
                    line = await reader.readline()
                req = json.loads(line)
                if token is not None:  # Windows loopback port: anyone local can connect
                    presented = req.pop("token", None) if isinstance(req, dict) else None
                    if not isinstance(presented, str) or not hmac.compare_digest(presented, token):
                        raise ValueError("unauthorized")
                if not self.sessions:
                    result = {"offline": True}
                elif len(self.sessions) > 1:
                    raise ValueError("connect only one app for MCP control")
                else:
                    result = {"value": await next(iter(self.sessions)).call(**req)}
            except ValueError as exc:
                result = {"error": str(exc)}
            except Exception:
                result = {"error": "control request failed"}
            writer.write(json.dumps(redact_value(result)).encode() + b"\n")
            await writer.drain()
        finally:
            # Also on cancellation, which propagates: nothing is answered then.
            self._control_tasks.discard(task)
            writer.close()

    async def stop_sessions(self, cap: float = 2.0) -> None:
        """Brain shutdown (SIGTERM, Ctrl+C): stop every session's run while
        its app is still connected, so a held mouse button or key is let go
        (public #1931). Closing the sockets first sent those releases nowhere.
        At most `cap` seconds: a session stuck in stop never holds the exit."""
        sessions = [s for s in list(self.sessions) if hasattr(s, "stop")]
        for s in sessions:
            s.shutting_down = True  # SessionBrain lets go of held keys too
        stops = [asyncio.ensure_future(s.stop(False)) for s in sessions]
        if stops:
            await asyncio.wait(stops, timeout=cap)
            for t in stops:
                if not t.done():
                    t.cancel()
                elif not t.cancelled():
                    t.exception()  # retrieved: Session.close runs stop again and reports

    async def cancel_control(self) -> None:
        """Brain shutdown: cancel the control requests still running and wait
        for them to end. Without this, closing the control server waits for
        each one (Python 3.12 waits for open connections), so a request that
        waits on the app (observe before the first frame) held the shutdown
        for seconds before the app sessions closed (public #974)."""
        tasks = [t for t in self._control_tasks if t is not asyncio.current_task() and not t.done()]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


class _WindowsControl:
    """Loopback control server plus its endpoint file, removed on exit."""

    def __init__(self, server, path):
        self.server = server
        self.path = path

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.path.unlink(missing_ok=True)
        self.server.close()
        await self.server.wait_closed()
        return False


async def _start_windows_control(hub, path):
    token = secrets.token_hex(32)
    server = await asyncio.start_server(lambda r, w: hub.control(r, w, token=token), "127.0.0.1", 0, limit=256 << 10)
    path = Path(path)
    tmp = None
    try:
        fd, name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
        tmp = Path(name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps({"port": server.sockets[0].getsockname()[1], "token": token}))
        os.replace(tmp, path)
    except BaseException:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
        server.close()
        await server.wait_closed()
        raise
    return _WindowsControl(server, path)


class _ProbeFilter(logging.Filter):
    """Drop websockets' "opening handshake failed" traceback when the peer was
    only checking the port: the macOS app connects and closes to see whether a
    brain is listening, and plain HTTP clients send `Connection: close`. Any
    other handshake failure keeps its traceback."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.getMessage() != "opening handshake failed" or not record.exc_info:
            return True
        exc = record.exc_info[1]
        probe = isinstance(exc, InvalidUpgrade) or (
            isinstance(exc, InvalidMessage) and isinstance(exc.__cause__, EOFError)
        )
        return not probe


def ws_logger() -> logging.Logger:
    log = logging.getLogger("freefall.server.ws")
    if not any(isinstance(f, _ProbeFilter) for f in log.filters):
        log.addFilter(_ProbeFilter())
    return log


REMOTE_WS_ENV = "FREEFALL_ALLOW_REMOTE_WS"
ALLOW_REMOTE_FLAG = "--allow-remote"


def bind_address(host: str | None, port: int | None) -> str:
    """host:port as a person types it: [::1]:8765 for IPv6."""
    host = host or "0.0.0.0"
    shown = f"[{host}]" if ":" in host and not host.startswith("[") else host
    return f"{shown}:{port}" if port is not None else shown


def check_serve_host(host: str | None, port: int | None = None, allow_remote: bool = False) -> str | None:
    """Refuse to bind the unauthenticated WebSocket server outside loopback.

    Loopback is `config._is_loopback`, the rule the provider and brain URLs
    use. Anything else (0.0.0.0, ::, a LAN or public address, a host name)
    raises ValueError unless `serve --allow-remote` was passed (public #1037).
    (The MCP HTTP server has no such opt-in: it refuses anything but
    127.0.0.1 and needs a token.) FREEFALL_ALLOW_REMOTE_WS=1 in this
    process's own environment is an alias for the flag; it is not a Config
    field, so no config file can set it. With either, returns a warning that
    names the address; None on loopback.
    """
    if _is_loopback(host):
        return None
    if allow_remote:
        opt_in = ALLOW_REMOTE_FLAG
    elif os.environ.get(REMOTE_WS_ENV) == "1":
        opt_in = f"{REMOTE_WS_ENV}=1"
    else:
        raise ValueError(
            f"refusing to listen on {bind_address(host, port)}: the brain's WebSocket has no authentication, "
            "so only a loopback address (127.0.0.1, ::1, localhost) is allowed. Use an SSH tunnel to reach it "
            f"from another machine, or pass {ALLOW_REMOTE_FLAG} (or set {REMOTE_WS_ENV}=1 in the environment) "
            "on a network you trust"
        )
    if _all_interfaces(host):
        where = "every network interface of this machine"
    elif host_kind(host) == "lan":
        where = "an address on your local network"
    else:
        where = "an address other machines can reach"
    return (
        f"{opt_in}: the brain is listening on {bind_address(host, port)}, {where}. "
        "It has no authentication: anyone who can reach that address can start sessions with your model keys"
    )


def _all_interfaces(host: str | None) -> bool:
    """An empty host, 0.0.0.0 or ::: the server listens on every interface."""
    name = (host or "").strip("[]")
    if not name:
        return True
    try:
        return ipaddress.ip_address(name).is_unspecified
    except ValueError:
        return False


CLOSE_HANDSHAKE_S = 1.0  # see serve(): fits the shutdown in cli.SHUTDOWN_GRACE_S


async def serve(host, port, cfg, on_listening=None, allow_remote=False):
    check_serve_host(host, port, allow_remote)
    hub = Hub(cfg, owner_token=take_owner_token())
    path = socket_path(port)
    # close_timeout: an app that stops reading never answers the close frame;
    # waiting 10 s (the default) for it ran the shutdown into its hard stop.
    # On loopback, disable WebSocket keepalive pings: macOS App Nap can pause a
    # menu-bar app's timers and pongs while idle, causing false disconnects, and
    # loopback TCP resets immediately if the app actually exits. Keep pings on
    # --allow-remote hosts to detect dead network peers.
    ws_keepalive = {"ping_interval": None, "ping_timeout": None} if _is_loopback(host) else {}
    async with listen(
        hub.websocket,
        host,
        port,
        max_size=8 << 20,
        origins=[None],
        logger=ws_logger(),
        close_timeout=CLOSE_HANDSHAKE_S,
        **ws_keepalive,
    ):
        if sys.platform == "win32":
            control = await _start_windows_control(hub, path)
        else:
            control = await asyncio.start_unix_server(hub.control, path)
        async with control:
            try:
                # Only now is the port really ours: saying so earlier printed
                # "listening" before a port already in use failed the bind (#1048).
                if on_listening is not None:
                    on_listening()
                await asyncio.Future()
            finally:
                # While the apps are still connected: held input is let go.
                await hub.stop_sessions()
                # Before the control server closes: it would wait for them.
                await hub.cancel_control()
