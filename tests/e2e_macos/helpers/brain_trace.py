"""The app's brain with a gate and focus trace, for the e2e local backend only.

    python brain_trace.py serve --runs-dir DIR     (scripts/e2e_suite.py --backend local --trace-gate)

Runs `freefall.cli` unchanged, after wrapping three methods so the
session's own run log (the telemetry JSONL, same `t` session clock, same
typed-text scrubbing) also gets:

- `trace_client_state`: each client.state as it arrives: frontmost_app,
  frontmost_bundle, ax_focus role/title/after_cmd/read times, the session's command
  serial and cmd_id at that moment, and the last focus move (serial, time).
- `trace_results`: each computer.command.results arrival, with its cmd ids,
  errors and the client's `observed` fields (open_via, opened_app, open_ms ...).
- `trace_app_menu`: each app.menu report (bundle, item counts, size in bytes
  of the whole message and of its data).
- `trace_verdict`: each gate verdict, from assess (rules and risk score) and
  from finalize (the verdict the line gets): action, reason, risk, backend,
  fast path, the serial and cmd_id, and the focus the gate was given; for a
  type line, its length and a short SHA-256 of its text (never the text).
- `trace_gate_ask`: each gate question sent to the app: line, reason, focused
  role, whether it was approved (`ok`) and whether the case's `harness_yes`
  lists it.
- frames for the held-out decision set, when ~/E2E/frames exists (below).
- `trace_drive_ask`: with `--drive-allow`, each Drive ask card: request and
  task ids, when the card was seen and when Allow was pressed (session clock),
  whether the harness answered it and whether the task got Drive (`ok`).

Nothing changes what the brain decides, with two exceptions, both answers a
user would give: a question the current case lists in `harness_yes` is
answered yes, and with `--drive-allow` the first Drive card of a task is
answered Allow (below). A trace error is logged, never raised.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

from freefall import cli
from freefall import telemetry as telemetry_mod
from freefall.capture import ring as ring_mod
from freefall.safety import gate as gate_mod
from freefall.server import dispatch as dispatch_mod
from freefall.server import session as session_mod
from freefall.typed_text import scrub_obj


def _no_copied_text(observed: dict) -> dict:
    """The client's observed fields with the copied clipboard text left out
    (its length stays): a run log never holds what the agent copied."""
    if "copied_text" not in observed:
        return observed
    out = {k: v for k, v in observed.items() if k != "copied_text"}
    out.setdefault("copied_chars", str(len(str(observed["copied_text"]))))
    return out


def _event(sess, type_: str, **fields) -> None:
    tel = getattr(sess, "telemetry", None)
    if tel is None:
        return
    try:
        tel.event(type_, mono=round(time.monotonic(), 4), **fields)
    except Exception as exc:  # noqa: BLE001 - a trace must never break the run
        print(f"brain_trace: {type_} not logged: {exc}", file=sys.stderr)


def _focus(f):
    """The focus report's element and timing: role, title, the dialog around
    it (context: its title and texts, as the gate reads it), after_cmd, and
    the client's read times when it sends them (read_after_ms: from the
    command's end to the read's start; read_ms: how long the read took), so a
    run shows whether a read settled before the brain's focus wait ended."""
    if not isinstance(f, dict):
        return None
    out = {k: f.get(k) for k in ("role", "title", "after_cmd", "read_after_ms", "read_ms")}
    if f.get("context"):
        out["context"] = f["context"]  # only when the client sent one
    return out


_receive = session_mod.Session.receive


async def receive(self, msg):
    _frames["session"] = self  # one session at a time on the test VM
    kind, data = None, None
    if not isinstance(msg, bytes):
        try:
            ev = json.loads(msg)
            kind, data = ev.get("type"), ev.get("data")
        except (ValueError, AttributeError):
            pass
    out = await _receive(self, msg)
    if kind == "client.state":
        st = getattr(self, "state", {}) or {}
        _event(
            self,
            "trace_client_state",
            serial=getattr(self, "serial", None),
            cmd_id=getattr(self, "cmd_id", None),
            frontmost_app=st.get("frontmost_app"),
            frontmost_bundle=st.get("frontmost_bundle"),
            ax_focus=_focus(st.get("ax_focus")),
            focus_moved_serial=getattr(self, "focus_moved_serial", None),
            focus_moved_t=getattr(self, "focus_moved_t", None),
            state_t=getattr(self, "state_t", None),
        )
    elif kind == "app.menu" and isinstance(data, dict):
        items = data.get("items") if isinstance(data.get("items"), list) else []
        _event(
            self,
            "trace_app_menu",
            bundle=data.get("bundle"),
            version=data.get("version"),
            items=len(items),
            with_keys=sum(1 for i in items if isinstance(i, dict) and i.get("keys")),
            message_bytes=len(msg.encode("utf-8")) if isinstance(msg, str) else len(msg),
            data_bytes=len(json.dumps(data, separators=(",", ":")).encode("utf-8")),
        )
    elif kind == "computer.command.results" and isinstance(data, dict):
        rows = [r for r in data.get("results", []) if isinstance(r, dict)]
        _event(
            self,
            "trace_results",
            serial=getattr(self, "serial", None),
            cmd_ids=[r.get("cmd_id") for r in rows],
            errors=[r.get("error") for r in rows if r.get("error")],
            observed=[_no_copied_text(r.get("observed")) for r in rows if isinstance(r.get("observed"), dict)],
        )
    return out


def _typed(cmd) -> dict:
    """A type line's length and a short SHA-256 of its text, never the text: the
    log masks typed text, and these tell whether the planner wrote the text a
    case asked for (a copy error) apart from whether it landed."""
    args = getattr(cmd, "args", None)
    text = args.get("text") if isinstance(args, dict) else None
    if getattr(cmd, "verb", None) != "type" or not isinstance(text, str):
        return {}
    return {"typed_chars": len(text), "typed_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]}


def _verdict(stage, gate, cmd, v, extra=None):
    s = getattr(gate, "s", None)
    if s is None:
        return
    st = getattr(s, "state", {}) or {}
    extra = {**_typed(cmd), **(extra or {})}
    _event(
        s,
        "trace_verdict",
        stage=stage,
        command=getattr(cmd, "as_written", str(cmd)),
        verb=getattr(cmd, "verb", None),
        action=getattr(v, "action", None),
        reason=getattr(v, "reason", None),
        risk=getattr(v, "risk", None),
        backend=getattr(v, "backend", None),
        fast=getattr(v, "fast", None),
        serial=getattr(s, "serial", None),
        cmd_id=getattr(s, "cmd_id", None),
        frontmost_app=st.get("frontmost_app"),
        ax_focus=_focus(st.get("ax_focus")),
        **(extra or {}),
    )


_assess = gate_mod.SafetyGate.assess


async def assess(self, cmd, *args, **kwargs):
    v = await _assess(self, cmd, *args, **kwargs)
    targets = kwargs.get("targets") or ()
    _verdict(
        "assess",
        self,
        cmd,
        v,
        {"app": kwargs.get("app"), "targets": [t.get("role") for t in targets if isinstance(t, dict)][:4]},
    )
    return v


_finalize = dispatch_mod.WireGate.finalize


async def finalize(self, cmd, v):
    out = await _finalize(self, cmd, v)
    _verdict("finalize", self, cmd, out)
    return out


# ------------------------------------------------ harness_yes asks answered yes
# A real-set case can list gate questions the harness answers yes
# (`harness_yes`, matched by scripts/e2e/outcome.py `harness_yes`): over-asks
# on an action the request names (a URL typed into the address bar ends in
# Return), answered so the rest of the task is measured and counted on their
# own. Every other question stays unanswered and is denied as before. The answer goes in through Session.resolve, the path the app's
# confirm.reply takes, after the question was sent to the app. The runner
# writes the current case to CASE_FILE before each case.
ROOT = Path(__file__).resolve().parents[3]
CASE_FILE = Path.home() / "E2E" / "current-case.json"
ANSWER_AFTER_S = 0.5  # the question is on screen first, as a user would see it


def _matcher():
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        from e2e.outcome import harness_yes  # noqa: PLC0415 - only in trees that have it
    except Exception:  # noqa: BLE001 - no matcher: no ask is answered
        return None
    return harness_yes


_harness_yes = _matcher()


def _case() -> dict:
    try:
        return json.loads(CASE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


_ask = dispatch_mod.WireGate.ask


async def ask(self, cmd, verdict):
    s = self.s
    st = getattr(s, "state", {}) or {}
    role = (st.get("ax_focus") or {}).get("role") if isinstance(st.get("ax_focus"), dict) else None
    reason = getattr(verdict, "reason", "") or ""
    case = _case()
    expected = False
    if _harness_yes is not None and case.get("harness_yes"):
        try:
            expected = bool(_harness_yes(case, reason, getattr(cmd, "raw", "") or "", role))
        except Exception as exc:  # noqa: BLE001
            print(f"brain_trace: harness_yes failed: {exc}", file=sys.stderr)
    s._trace_answer_yes = expected
    try:
        ok = await _ask(self, cmd, verdict)
    finally:
        s._trace_answer_yes = False
    _event(
        s,
        "trace_gate_ask",
        line=getattr(cmd, "as_written", str(cmd)),
        reason=reason,
        role=role,
        ok=ok is True,
        harness_yes=expected,
        case=case.get("id"),
    )
    return ok


# ------------------------------------------------ --drive-allow: the Drive card answered Allow
# MODE=default (Background with escalation): the harness is the user who
# allows Drive once per task. After the brain sends drive.request, it finds
# the card's Allow button by AX identifier in Freefall's windows (never by
# position or title), moves the pointer onto it, waits DRIVE_GRACE_S and
# moves it 1 px again, lets it rest DRIVE_REST_S (the card counts a press only
# after 0.8 s of pointer rest, and never in its first 1 s), then presses it
# (AXPress, through System Events, like the agent service's keys). The second
# move is there because the app ignores pointer moves while it is posting
# input and for 0.3 s after (InjectedInput.grace): a card that comes right
# after a client refusal sees the first move inside that window, starts no
# rest, and ignores the press. A second card in the same task is seen and
# logged, not answered; Not now is never pressed. The runner writes
# `drive_allow` into the current case.
DRIVE_ALLOW_ID = "freefall.drive.allow"
DRIVE_REST_S = 1.0
DRIVE_GRACE_S = 0.4  # InjectedInput.grace (0.3 s) plus a margin
DRIVE_FIND_S = 10.0  # the card is on screen well before this, or it never came
DRIVE_POLL_S = 0.25
_AX = """on run argv
set ident to item 1 of argv
set act to item 2 of argv
tell application "System Events"
if not (exists process "Freefall") then return "none"
tell process "Freefall"
repeat with w in windows
repeat with e in (entire contents of w)
try
if (value of attribute "AXIdentifier" of e) is ident then
if act is "press" then
perform action "AXPress" of e
return "pressed"
end if
set p to position of e
set z to size of e
return "found " & (item 1 of p) & " " & (item 2 of p) & " " & (item 1 of z) & " " & (item 2 of z)
end if
end try
end repeat
end repeat
end tell
end tell
return "none"
end run"""
_MOVE = (
    'ObjC.import("CoreGraphics"); function run(a) { var x = parseFloat(a[0]), y = parseFloat(a[1]);'
    " [[x - 2, y - 2], [x, y]].forEach(function (p) { $.CGEventPost($.kCGHIDEventTap,"
    " $.CGEventCreateMouseEvent(null, $.kCGEventMouseMoved, {x: p[0], y: p[1]}, $.kCGMouseButtonLeft)); delay(0.05); });"
    ' return "moved"; }'
)


def _osascript(args: list[str], timeout: float = 20.0) -> str:
    try:
        r = subprocess.run(["/usr/bin/osascript", *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"error: {exc}"
    return (r.stdout.strip() or r.stderr.strip())[:200]


def _ax(action: str) -> str:
    lines = [a for line in _AX.splitlines() for a in ("-e", line)]
    return _osascript([*lines, DRIVE_ALLOW_ID, action])


def answer_card(press: bool, clock, ax=_ax, move=None, sleep=time.sleep, now=time.monotonic) -> dict:
    """Blocking, in a worker thread: wait for the card, then press Allow once."""
    move = move or (lambda x, y: _osascript(["-l", "JavaScript", "-e", _MOVE, str(x), str(y)]))
    out: dict = {"shown_t": None, "pressed_t": None, "result": "card not seen"}
    end, frame = now() + DRIVE_FIND_S, None
    while now() < end:
        found = ax("find")
        if found.startswith("found "):
            out["shown_t"] = clock()
            frame = [float(v) for v in found.split()[1:5]]
            break
        sleep(DRIVE_POLL_S)
    if frame is None:
        return out
    if not press:
        out["result"] = "not answered: a second card in the task"
        return out
    x, y = frame[0] + frame[2] / 2, frame[1] + frame[3] / 2
    out["moved"] = move(x, y)
    sleep(DRIVE_GRACE_S)
    out["moved_again"] = move(x + 1, y)
    sleep(DRIVE_REST_S)
    out["result"] = ax("press")
    out["pressed_t"] = clock()
    return out


async def _drive_request(self, key, kind, timeout, case: dict, data: dict):
    tasks = getattr(self, "_trace_drive_tasks", None)
    if tasks is None:
        tasks = self._trace_drive_tasks = set()
    task_id = data.get("task_id")
    press = task_id not in tasks
    tasks.add(task_id)
    tel = getattr(self, "telemetry", None)
    clock = (lambda: round(tel.clock.now(), 4)) if tel is not None else (lambda: None)
    card = asyncio.get_running_loop().run_in_executor(None, answer_card, press, clock)
    answer = await _request(self, key, kind, timeout, **data)
    try:
        seen = await asyncio.wait_for(card, DRIVE_FIND_S + DRIVE_REST_S + 40)
    except Exception as exc:  # noqa: BLE001 - a trace must never break the run
        seen = {"shown_t": None, "pressed_t": None, "result": f"error: {exc}"}
    _event(
        self,
        "trace_drive_ask",
        case=case.get("id"),
        request_id=data.get("request_id"),
        task_id=task_id,
        reason=data.get("reason"),
        shown_t=seen.get("shown_t"),
        pressed_t=seen.get("pressed_t"),
        answered=press,
        result=seen.get("result"),
        moved=seen.get("moved"),
        approved=answer is True,
        ok=press and answer is True,
    )
    return answer


_request = session_mod.Session.request


async def request(self, key, kind, timeout, **data):
    if kind == "confirm.request" and getattr(self, "_trace_answer_yes", False):
        asyncio.get_running_loop().call_later(ANSWER_AFTER_S, self.resolve, key, True)
    if kind == "drive.request":
        case = _case()
        if case.get("drive_allow"):
            return await _drive_request(self, key, kind, timeout, case, data)
    return await _request(self, key, kind, timeout, **data)


# ------------------------------------------------ frames for the held-out set
# scripts/e2e/frameset.py builds a labelled frame set for decision models from
# test-VM runs. The run logs name frames (turn frame_seq) but keep no pixels, so
# when FRAMES_DIR exists (it is never created here: the run sets it up) the
# frames behind some events are saved, once per frame, with a sidecar:
# FRAMES_DIR/<session_id>/<seq>.jpg and <seq>.json (case id, event, command,
# client state, the element table when it fits the frame). Every frame the
# ring takes also gets one line in index.jsonl (seq, t, changed, diff: no
# pixels), for act-or-wait work (the frame set holds those labels). Saved events:
# task_start and run_done (the screen at the start and at the end), turn (the
# frame the model saw), assess (the screen before a command), act_or_wait
# (after a settle), up to BURST_FRAMES changed frames within BURST_S of a
# command (the screen while it still takes effect), and every decider call
# (q-<n>.json: the question names, text, answers, ms and the frames it was
# asked on; _wrap_deciders). Test VM only (main() checks the marker); the
# frames stay on the box and are never exported (scripts/e2e/frameset.py).
FRAMES_DIR = Path.home() / "E2E" / "frames"
BURST_S, BURST_FRAMES = 2.0, 3
_frames = {"session": None, "saved": set(), "burst_until": 0.0, "burst_left": 0, "last_cmd": None}


def _frames_on(sess) -> Path | None:
    tel = getattr(sess, "telemetry", None)
    sid = getattr(tel, "session_id", None)
    if not sid or not FRAMES_DIR.is_dir():
        return None
    return FRAMES_DIR / str(sid)


def _save_frame(sess, frame, event: str, extra: dict | None = None) -> None:
    try:
        d = _frames_on(sess)
        if d is None or frame is None:
            return
        if (str(d), frame.seq) in _frames["saved"]:
            # Saved before under another event: add this one to its sidecar
            # (run_done often lands on a frame a command or question saved).
            side_file = d / f"{frame.seq}.json"
            try:
                side = json.loads(side_file.read_text(encoding="utf-8"))
                side["events"] = [*side.get("events", [side.get("event")]), event]
                side_file.write_text(json.dumps(side, default=str), encoding="utf-8")
            except (OSError, ValueError):
                pass
            return
        _frames["saved"].add((str(d), frame.seq))
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        (d / f"{frame.seq}.jpg").write_bytes(frame.jpeg)
        st = getattr(sess, "state", {}) or {}
        store = getattr(sess, "elements", None)
        table = store.for_frame(frame.width, frame.height) if store is not None else None
        case = _case()
        side = {
            "seq": frame.seq,
            "t": frame.t,
            "width": frame.width,
            "height": frame.height,
            "changed": frame.changed,
            "diff": frame.diff,
            "captured": (frame.meta or {}).get("captured"),
            "event": event,
            "events": [event],
            "case": case.get("id"),
            "run": case.get("_run", 0),
            "mode": getattr(sess, "mode", None),
            "frontmost_app": st.get("frontmost_app"),
            "ax_focus": _focus(st.get("ax_focus")),
            "last_cmd": _frames["last_cmd"],
            "elements": (
                {"frame_seq": table.frame_seq, "rows": {str(n): el for n, el in table.elements.items()}}
                if table is not None
                else None
            ),
            **(extra or {}),
        }
        (d / f"{frame.seq}.json").write_text(json.dumps(scrub_obj(side), default=str), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 - a trace must never break the run
        print(f"brain_trace: frame not saved: {exc}", file=sys.stderr)


_tel_event = telemetry_mod.Telemetry.event


def tel_event(self, type_: str, **fields) -> None:
    _tel_event(self, type_, **fields)
    sess = _frames["session"]
    if sess is None or getattr(sess, "telemetry", None) is not self:
        return
    ring = getattr(sess, "ring", None)
    if ring is None:
        return
    if type_ == "turn":
        seq = fields.get("frame_seq")
        frame = next((f for f in ring.latest(64) if f.seq == seq), None)
        _save_frame(sess, frame, "turn", {"turn": fields.get("turn")})
    elif type_ == "trace_verdict" and fields.get("stage") == "assess":
        _frames["last_cmd"] = {"command": fields.get("command"), "verb": fields.get("verb"), "t": self.clock.now()}
        _frames["burst_until"], _frames["burst_left"] = time.monotonic() + BURST_S, BURST_FRAMES
        _save_frame(sess, ring.newest(), "assess", {"command": fields.get("command"), "verb": fields.get("verb")})
    elif type_ in ("act_or_wait", "run_done", "task_start"):
        _save_frame(sess, ring.newest(), type_, {"status": fields.get("status"), "reason": fields.get("reason")})


_push = ring_mod.FrameRing.push


def push(self, frame, *, seq=None):
    out = _push(self, frame, seq=seq)
    sess = _frames["session"]
    if sess is None or getattr(sess, "ring", None) is not self:
        return out
    try:
        d = _frames_on(sess)
        if d is None:
            return out
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        row = {"seq": out.seq, "t": out.t, "changed": out.changed, "diff": round(out.diff, 3)}
        with open(d / "index.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
        if out.changed and _frames["burst_left"] > 0 and time.monotonic() < _frames["burst_until"]:
            _frames["burst_left"] -= 1
            _save_frame(sess, out, "burst")
    except Exception as exc:  # noqa: BLE001 - a trace must never break the run
        print(f"brain_trace: frame index not written: {exc}", file=sys.stderr)
    return out


def _save_question(sess, questions, text, images, answers, ms, error) -> None:
    """One decider call (brain step_done, early done and verify done, the
    gate's risk question, the settle wait questions): its frames, keyed to the
    question names and the case, in q-<n>.json beside the frames."""
    try:
        d = _frames_on(sess)
        if d is None:
            return
        n = _frames["questions"] = _frames.get("questions", 0) + 1
        names = []
        for i, img in enumerate(images or ()):
            jpeg = getattr(img, "jpeg", None)
            if not isinstance(jpeg, (bytes, bytearray)):
                continue
            seq = getattr(img, "seq", 0) or 0
            in_ring = seq and any(f is img for f in sess.ring.latest(64))
            name = f"{seq}.jpg" if in_ring else f"q-{n}-{i}.jpg"
            if in_ring:
                _save_frame(sess, img, "question", {"questions": [q.name for q in questions]})
            else:
                (d / name).write_bytes(bytes(jpeg))
            names.append(
                {"file": name, "seq": seq, "width": getattr(img, "width", None), "height": getattr(img, "height", None)}
            )
        case = _case()
        rec = {
            "n": n,
            "t": sess.telemetry.clock.now(),
            "case": case.get("id"),
            "run": case.get("_run", 0),
            "mode": getattr(sess, "mode", None),
            "questions": [{"name": q.name, "kind": q.kind, "options": q.options} for q in questions],
            "text": text,
            "frames": names,
            "answers": [{k: v for k, v in a.__dict__.items() if v is not None} for a in answers or ()],
            "ms": round(ms, 1),
            "error": error,
            "last_cmd": _frames["last_cmd"],
        }
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        (d / f"q-{n}.json").write_text(json.dumps(scrub_obj(rec), default=str), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 - a trace must never break the run
        print(f"brain_trace: question frames not saved: {exc}", file=sys.stderr)


def _wrap_decide(orig):
    async def decide(self, questions, *, text="", images=(), state=None):
        t0, answers, error = time.perf_counter(), None, None
        try:
            answers = await orig(self, questions, text=text, images=images, state=state)
            return answers
        except Exception as exc:
            error = f"{type(exc).__name__}: {str(exc)[:200]}"
            raise
        finally:
            sess = _frames["session"]
            if sess is not None:
                _save_question(sess, questions, text, images, answers, (time.perf_counter() - t0) * 1000, error)

    decide._brain_trace = True
    return decide


def _wrap_deciders() -> None:
    """Every decider class in freefall.decide, wherever it is called from."""
    import importlib  # noqa: PLC0415
    import inspect  # noqa: PLC0415

    from freefall import decide as decide_pkg  # noqa: PLC0415

    for mod_name in sorted(set(decide_pkg.DECIDERS.values())):
        try:
            mod = importlib.import_module(f"freefall.decide.{mod_name}")
        except Exception:  # noqa: BLE001 - an optional backend this build lacks
            continue
        for _, cls in inspect.getmembers(mod, inspect.isclass):
            fn = cls.__dict__.get("decide")
            if (
                cls.__module__ == mod.__name__
                and inspect.iscoroutinefunction(fn)
                and not getattr(fn, "_brain_trace", False)
            ):
                cls.decide = _wrap_decide(fn)


def install() -> None:
    session_mod.Session.receive = receive
    session_mod.Session.request = request
    gate_mod.SafetyGate.assess = assess
    dispatch_mod.WireGate.finalize = finalize
    dispatch_mod.WireGate.ask = ask
    telemetry_mod.Telemetry.event = tel_event
    ring_mod.FrameRing.push = push
    _wrap_deciders()


MARKER = Path("/etc/freefall-e2e-vm")  # fixed on purpose, as in scripts/e2e/local.py and agent_service.sh
MARKER_TEXT = "freefall-e2e-vm"


def is_test_vm(marker: Path = MARKER) -> bool:
    try:
        return marker.read_text(encoding="utf-8").strip() == MARKER_TEXT
    except OSError:
        return False


def main(argv: list[str], marker: Path = MARKER) -> int:
    """This brain answers some questions yes and can press the Drive card's
    Allow, so it runs only on the e2e test VM: without the marker it refuses
    (exit 3, as local_reset.sh) before anything is wrapped or started."""
    if not is_test_vm(marker):
        print(
            f"brain_trace.py: refusing to run: {marker} is missing, so this is not the Freefall e2e test VM "
            "(tests/e2e_macos/README.md, The agent in the VM)",
            file=sys.stderr,
        )
        return 3
    install()
    return cli.main(argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
