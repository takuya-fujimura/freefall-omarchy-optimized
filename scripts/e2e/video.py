"""One screen recording per e2e case, on the test Macs only.

`FREEFALL_E2E_VIDEO=<dir>` in the suite's environment (`--backend local`, set
by the box's run script) records each case to `<dir>/<case>.mp4`: started
right after the case's reset, before its first start step, and stopped at the
case end, after its checks. Run N>1 of a repeated case is `<case>.N.mp4`, as
the runner's slots. Each video has a sidecar `<case>.json`: when it started
and ended (wall clock), when the agent's first request was sent (so a step
log's session times map onto the video), the tool, fps and size.

Small files: about 5 fps, 1280 px wide, H.264, fragmented MP4 (a recording cut
short by a killed run still plays). The recorder is ffmpeg's avfoundation
input when ffmpeg is installed (Homebrew), else `screencapture -v` (part of
macOS; full frame rate, so larger files). It runs at low priority, on one
thread, and never blocks a case: when it cannot start, the case runs without
a video and the sidecar says why.

It refuses on any machine without the test VM marker (local.py is_test_vm),
so a developer's own Mac is never recorded. Stdlib only.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

ENV = "FREEFALL_E2E_VIDEO"
FPS = 5
WIDTH = 1280
CRF = 32  # x264 quality: screens are mostly flat, 32 keeps text readable at 1280
START_WAIT_S = 3.0  # at most this long for the first bytes before the case goes on
STOP_WAIT_S = 10.0  # for the recorder to finish the file after SIGINT
KEY_WAIT_S = 30.0  # for screencapture to finish after a typed key, before SIGINT
SETTLE_S = 1.0  # the file must keep its size this long before it counts as closed
SETTLE_MAX_S = 30.0
# How each tool is stopped (FREEFALL_E2E_VIDEO_STOP overrides): sigint, key (a
# typed key on stdin, then SIGINT after KEY_WAIT_S) or term (SIGTERM).
STOP_METHODS = ("sigint", "key", "term")
DEFAULT_STOP = {"ffmpeg": "sigint", "screencapture": "sigint"}
FFMPEG_PATHS = ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg")
SCREENCAPTURE = "/usr/sbin/screencapture"


def slot(case: dict) -> str:
    """The runner's file slot of one run of a case (runner._slot)."""
    k = case.get("_run", 0)
    return case["id"] if not k else f"{case['id']}.{k + 1}"


# ------------------------------------------------------------ what a file holds
# A video that holds less than this share of its case, or misses more than
# VOID_MISSING_S of it, is VOID: screencapture -v stopped by a signal can drop
# its last seconds, and a short case can end with no frame at all.
VOID_SHARE = 0.8
VOID_MISSING_S = 3.0
_CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"moof", b"traf", b"mvex", b"edts"}


def _boxes(data: bytes, start: int, end: int):
    """(type, payload start, payload end) of each ISO BMFF box in data[start:end]."""
    i = start
    while i + 8 <= end:
        size = int.from_bytes(data[i : i + 4], "big")
        kind = data[i + 4 : i + 8]
        head = 8
        if size == 1 and i + 16 <= end:
            size, head = int.from_bytes(data[i + 8 : i + 16], "big"), 16
        elif size == 0:
            size = end - i
        if size < head or i + size > end:
            return  # a file cut short: stop at the broken box
        yield kind, i + head, i + size
        i += size


def media_info(path: Path) -> dict:
    """The video track's frame count and duration (s) in an MP4 or MOV, from its
    sample tables and movie fragments; stdlib only (boxes without ffprobe).
    {"frames": 0, "video_s": 0.0} for an empty or unreadable file."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return {"frames": 0, "video_s": 0.0, "readable": False}
    tracks: dict[int, dict] = {}
    trex: dict[int, int] = {}
    frags: list[tuple[int, int, int]] = []  # (track id, samples, duration in track units)

    def u32(o):
        return int.from_bytes(data[o : o + 4], "big")

    def walk(start, end, ctx):
        for kind, a, b in _boxes(data, start, end):
            if kind in _CONTAINERS:
                sub = dict(ctx, parent=kind)
                if kind == b"trak":
                    sub["trak"] = {}
                if kind == b"traf":
                    sub["traf"] = {"default": None, "id": None}
                walk(a, b, sub)
                if kind == b"trak" and sub["trak"].get("id") is not None:
                    tracks[sub["trak"]["id"]] = sub["trak"]
                continue
            t, f = ctx.get("trak"), ctx.get("traf")
            if kind == b"tkhd" and t is not None:
                t["id"] = u32(a + (20 if data[a] == 1 else 12))
            elif kind == b"hdlr" and t is not None and ctx.get("parent") == b"mdia":
                # The media handler (vide, soun); a MOV's minf has a data handler too.
                t["handler"] = data[a + 8 : a + 12]
            elif kind == b"mdhd" and t is not None:
                t["timescale"] = u32(a + (20 if data[a] == 1 else 12))
            elif kind == b"stsz" and t is not None:
                t["frames"] = u32(a + 8)
            elif kind == b"stts" and t is not None:
                n = u32(a + 4)
                t["units"] = sum(u32(a + 8 + 8 * k) * u32(a + 12 + 8 * k) for k in range(n) if a + 16 + 8 * k <= b)
            elif kind == b"trex":
                trex[u32(a + 4)] = u32(a + 12)  # default sample duration per track
            elif kind == b"tfhd" and f is not None:
                flags = int.from_bytes(data[a + 1 : a + 4], "big")
                f["id"] = u32(a + 4)
                o = a + 8 + (8 if flags & 0x1 else 0) + (4 if flags & 0x2 else 0)
                f["default"] = u32(o) if flags & 0x8 else None
            elif kind == b"trun" and f is not None:
                flags = int.from_bytes(data[a + 1 : a + 4], "big")
                n = u32(a + 4)
                o = a + 8 + (4 if flags & 0x1 else 0) + (4 if flags & 0x4 else 0)
                per = sum(4 for bit in (0x100, 0x200, 0x400, 0x800) if flags & bit)
                if flags & 0x100:
                    units = sum(u32(o + k * per) for k in range(n) if o + k * per + 4 <= b)
                else:
                    units = n * (f["default"] if f["default"] is not None else trex.get(f["id"], 0))
                frags.append((f["id"], n, units))

    walk(0, len(data), {})
    vid = next((k for k, t in tracks.items() if t.get("handler") == b"vide"), None)
    if vid is None:
        return {"frames": 0, "video_s": 0.0, "readable": bool(data)}
    t = tracks[vid]
    frames = t.get("frames", 0) + sum(n for i, n, _ in frags if i == vid)
    units = t.get("units", 0) + sum(u for i, _, u in frags if i == vid)
    scale = t.get("timescale") or 0
    return {"frames": frames, "video_s": round(units / scale, 2) if scale else 0.0, "readable": True}


def void_reason(info: dict, case_s: float | None) -> str | None:
    """Why a case video is VOID (no frame, or most of the case missing), or None."""
    if not info.get("frames"):
        return "VOID: the video holds no frame"
    if case_s and case_s > 0:
        got = info.get("video_s") or 0.0
        if got < case_s * VOID_SHARE or case_s - got > VOID_MISSING_S:
            return f"VOID: the video holds {got:.1f} s of a {case_s:.1f} s case"
    return None


def find_tool(which: Callable[[str], str | None] = shutil.which, exists: Callable[[str], bool] = os.path.exists):
    """("ffmpeg", path) when ffmpeg is installed, else ("screencapture", path),
    else (None, None). FREEFALL_E2E_VIDEO_TOOL=screencapture forces the second."""
    forced = os.environ.get("FREEFALL_E2E_VIDEO_TOOL", "")
    if forced != "screencapture":
        for p in (which("ffmpeg"), *FFMPEG_PATHS):
            if p and exists(p):
                return "ffmpeg", p
    if exists(SCREENCAPTURE):
        return "screencapture", SCREENCAPTURE
    return None, None


def ffmpeg_argv(ffmpeg: str, out: Path, fps: int = FPS, width: int = WIDTH) -> list[str]:
    """Screen 0 at `fps`, scaled to `width`, H.264 in a fragmented MP4."""
    return [
        "/usr/bin/nice",
        "-n",
        "10",
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-f",
        "avfoundation",
        "-capture_cursor",
        "1",
        "-capture_mouse_clicks",
        "1",
        "-framerate",
        str(fps),
        "-i",
        "Capture screen 0:none",
        "-vf",
        f"scale={width}:-2:flags=fast_bilinear,format=yuv420p",
        "-r",
        str(fps),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-tune",
        "stillimage",
        "-crf",
        str(CRF),
        "-g",
        str(fps * 2),
        "-threads",
        "1",
        "-movflags",
        "+frag_keyframe+empty_moov+default_base_moof",
        str(out),
    ]


def screencapture_argv(tool: str, out: Path) -> list[str]:
    """macOS's own recorder (no fps or size options): -v until SIGINT, -C the
    pointer, -k the clicks, -x no sound. Its .mov is renamed .mp4 (H.264)."""
    return ["/usr/bin/nice", "-n", "10", tool, "-v", "-C", "-k", "-x", str(out)]


@dataclass
class Recorder:
    """Records one case at a time into `root` (the run's video folder)."""

    root: Path
    fps: int = FPS
    width: int = WIDTH
    tool: str | None = None
    path: str | None = None
    popen: Callable[..., object] = subprocess.Popen
    clock: Callable[[], float] = time.time
    sleep: Callable[[float], None] = time.sleep
    stop_method: str | None = None
    _proc: object = None
    _side: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        if self.tool is None:
            self.tool, self.path = find_tool()
        if self.stop_method is None:
            self.stop_method = os.environ.get("FREEFALL_E2E_VIDEO_STOP") or DEFAULT_STOP.get(self.tool or "", "sigint")
        if self.stop_method not in STOP_METHODS:
            raise ValueError(f"stop method must be one of {STOP_METHODS}, not {self.stop_method!r}")

    # ------------------------------------------------------------ one case
    def start(self, case: dict) -> None:
        if self._proc is not None:
            self.stop()
        name = slot(case)
        self.root.mkdir(parents=True, exist_ok=True)
        out = self.root / f"{name}.mp4"
        side = {
            "case": case["id"],
            "run": case.get("_run", 0),
            "video": out.name,
            "tool": self.tool,
            "fps": self.fps if self.tool == "ffmpeg" else None,
            "width": self.width if self.tool == "ffmpeg" else None,
            "start_wall": None,
            "agent_wall": None,
            "end_wall": None,
            "stop": self.stop_method,
            "bytes": 0,
            "frames": 0,
            "video_s": 0.0,
            "void": False,
            "error": None,
        }
        self._side = side
        if self.tool is None:
            side["error"] = "no recorder: neither ffmpeg nor screencapture is on this Mac"
            return
        target = out if self.tool == "ffmpeg" else self.root / f"{name}.mov"
        argv = (
            ffmpeg_argv(self.path, target, self.fps, self.width)
            if self.tool == "ffmpeg"
            else screencapture_argv(self.path, target)
        )
        log = open(self.root / f"{name}.rec.log", "ab")
        try:
            # A stdin only for the key stop; ffmpeg reads nothing (-nostdin).
            stdin = subprocess.PIPE if self.stop_method == "key" else subprocess.DEVNULL
            self._proc = self.popen(argv, stdin=stdin, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as exc:
            side["error"] = f"recorder did not start: {exc}"
            self._proc = None
            return
        finally:
            log.close()
        self._target = target
        # The first bytes: the recorder has the screen (its header is written once
        # the input opened). Never longer than START_WAIT_S: the case goes on.
        # screencapture writes its file only at the end: a fixed short wait instead.
        t0 = self.clock()
        wait = START_WAIT_S if self.tool == "ffmpeg" else 1.0
        while self.clock() - t0 < wait:
            if self._exited():
                break
            try:
                if self.tool == "ffmpeg" and target.stat().st_size > 0:
                    break
            except OSError:
                pass
            self.sleep(0.05)
        side["start_wall"] = self.clock()
        if self._exited():
            side["error"] = f"recorder exited at start (rc {self._proc.returncode}); see {name}.rec.log"
            self._proc = None

    def mark_agent(self) -> None:
        """The agent's first request is being sent now (session clock 0)."""
        if self._side and self._side.get("agent_wall") is None:
            self._side["agent_wall"] = self.clock()

    def stop(self) -> dict | None:
        """End the case's video; its sidecar, or None when no case is open."""
        side, proc = self._side, self._proc
        if not side:
            return None
        self._side, self._proc = {}, None
        if proc is not None:
            side["end_wall"] = self.clock()
            t0 = time.monotonic()
            self._end(proc, side)
            target = getattr(self, "_target", None)
            if target is not None:
                self._settle(Path(target))  # the file closed: its size holds for SETTLE_S
            side["stop_s"] = round(time.monotonic() - t0, 2)
            final = self.root / side["video"]
            if target is not None and target != final and Path(target).exists():
                Path(target).replace(final)
        final = self.root / side["video"]
        side["bytes"] = final.stat().st_size if final.exists() else 0
        if side["start_wall"] and side["end_wall"]:
            side["seconds"] = round(side["end_wall"] - side["start_wall"], 2)
        if proc is not None:
            info = media_info(final)
            side["frames"], side["video_s"] = info["frames"], info["video_s"]
            why = void_reason(info, side.get("seconds"))
            if why:
                # Never an empty video passed off as the case: VOID, and the summary counts it.
                side["void"] = True
                side["error"] = why + (f"; {side['error']}" if side["error"] else "")
        (self.root / f"{Path(side['video']).stem}.json").write_text(json.dumps(side), encoding="utf-8")
        return side

    def _end(self, proc, side: dict) -> None:
        """Stop the recorder its own way, then wait for it to exit (SIGKILL last)."""
        pipe = getattr(proc, "stdin", None)
        if self.stop_method == "key" and pipe is not None:
            try:
                pipe.write(b"\n")
                pipe.close()
                proc.wait(timeout=KEY_WAIT_S)
                return
            except (OSError, ValueError, subprocess.TimeoutExpired):
                side["error"] = f"recorder did not stop on a key in {KEY_WAIT_S:g} s; sent SIGINT"
        sig = signal.SIGTERM if self.stop_method == "term" else signal.SIGINT
        try:
            os.killpg(proc.pid, sig)
        except OSError:
            pass
        try:
            proc.wait(timeout=STOP_WAIT_S)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            side["error"] = f"recorder did not stop on {sig.name}; killed"

    @staticmethod
    def _settle(target: Path) -> None:
        """Wait until the file stops growing: a recorder can hand its last frames
        to the file after its process has exited."""
        t0, last, since = time.monotonic(), -1, time.monotonic()
        while time.monotonic() - t0 < SETTLE_MAX_S:
            try:
                size = target.stat().st_size
            except OSError:
                size = -1
            if size != last:
                last, since = size, time.monotonic()
            elif time.monotonic() - since >= SETTLE_S:
                return
            time.sleep(0.1)

    def _exited(self) -> bool:
        poll = getattr(self._proc, "poll", None)
        return self._proc is None or (poll is not None and poll() is not None)


def attach(backend, recorder: Recorder) -> None:
    """Record every case `backend` runs: start before setup (the case's first
    command), note the agent's first send, stop at the case end (stop) and at
    close. The backend's own methods are wrapped on the instance."""
    setup, run_agent, stop, close = backend.setup, backend.run_agent, backend.stop, getattr(backend, "close", None)

    def rec_setup(case):
        recorder.start(case)
        return setup(case)

    def rec_run_agent(*a, **k):
        recorder.mark_agent()
        return run_agent(*a, **k)

    def rec_stop():
        try:
            return stop()
        finally:
            recorder.stop()

    def rec_close():
        recorder.stop()
        if close is not None:
            return close()

    backend.setup, backend.run_agent, backend.stop, backend.close = rec_setup, rec_run_agent, rec_stop, rec_close
    backend.video = recorder


def probe(path: Path) -> dict:
    """ffprobe's codec, size, frame rate and duration of a video ({} without ffprobe)."""
    exe = next((p for p in (shutil.which("ffprobe"), "/opt/homebrew/bin/ffprobe") if p and os.path.exists(p)), None)
    if exe is None:
        return {}
    r = subprocess.run(
        [
            exe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name,width,height,avg_frame_rate,nb_frames:format=duration,size",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    try:
        data = json.loads(r.stdout or "{}")
    except ValueError:
        return {}
    s = (data.get("streams") or [{}])[0]
    f = data.get("format") or {}
    return {**s, "duration": f.get("duration"), "size": f.get("size")}


def smoke(root: Path, seconds: float, marker: Path = Path("/etc/freefall-e2e-vm")) -> int:
    """`python3 scripts/e2e/video.py smoke DIR [SECONDS]`: record SECONDS of this
    test Mac's screen as one case, then print the sidecar and ffprobe's view."""
    try:
        ok = marker.read_text(encoding="utf-8").strip() == "freefall-e2e-vm"
    except OSError:
        ok = False
    if not ok:
        print(f"refusing: {marker} is missing, so this is not the e2e test VM")
        return 3
    rec = Recorder(root)
    t0 = time.monotonic()
    rec.start({"id": "smoke"})
    start_s = time.monotonic() - t0
    time.sleep(seconds)
    t1 = time.monotonic()
    side = rec.stop() or {}
    print(json.dumps({**side, "start_call_s": round(start_s, 3), "stop_call_s": round(time.monotonic() - t1, 3)}))
    print(json.dumps(probe(root / "smoke.mp4")))
    return 0 if side.get("bytes") and not side.get("error") else 1


def _is_vm(marker: Path) -> bool:
    try:
        return marker.read_text(encoding="utf-8").strip() == "freefall-e2e-vm"
    except OSError:
        return False


def stoptest(root: Path, seconds: float = 20.0, marker: Path = Path("/etc/freefall-e2e-vm")) -> int:
    """`python3 scripts/e2e/video.py stoptest DIR [SECONDS]`: one SECONDS recording
    per tool and stop method (and screencapture's own -V SECONDS), each line its
    frames and video length against the wall time; DIR is deleted after."""
    if not _is_vm(marker):
        print(f"refusing: {marker} is missing, so this is not the e2e test VM")
        return 3
    tools = [("screencapture", SCREENCAPTURE)] if os.path.exists(SCREENCAPTURE) else []
    ff = find_tool()
    if ff[0] == "ffmpeg":
        tools.insert(0, ff)
    try:
        for tool, path in tools:
            for method in STOP_METHODS:
                rec = Recorder(Path(root) / f"{tool}-{method}", tool=tool, path=path, stop_method=method)
                rec.start({"id": "stoptest"})
                time.sleep(seconds)
                side = rec.stop() or {}
                keep = ("tool", "stop", "seconds", "frames", "video_s", "bytes", "stop_s", "void", "error")
                print(json.dumps({k: side.get(k) for k in keep}))
            if tool == "screencapture":
                # Its own timer: does a recording that ends by itself keep its tail?
                out = Path(root) / "screencapture-V" / "stoptest.mov"
                out.parent.mkdir(parents=True, exist_ok=True)
                t0 = time.monotonic()
                r = subprocess.run(
                    [path, "-v", "-C", "-k", "-x", "-V", str(int(seconds)), str(out)],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=seconds + 60,
                )
                Recorder._settle(out)
                info = media_info(out)
                print(
                    json.dumps(
                        {
                            "tool": tool,
                            "stop": "-V",
                            "seconds": round(time.monotonic() - t0, 2),
                            **info,
                            "bytes": out.stat().st_size if out.exists() else 0,
                            "rc": r.returncode,
                        }
                    )
                )
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return 0


def from_env(backend, is_test_vm: Callable[[], bool], environ=os.environ) -> Recorder | None:
    """FREEFALL_E2E_VIDEO=<dir> on a test VM: a recorder attached to `backend`."""
    root = environ.get(ENV, "").strip()
    if not root:
        return None
    if not is_test_vm():
        raise RuntimeError(f"{ENV} is set but this is not the e2e test VM: refusing to record this screen")
    fps = int(environ.get("FREEFALL_E2E_VIDEO_FPS") or FPS)
    rec = Recorder(Path(root), fps=fps)
    attach(backend, rec)
    return rec


if __name__ == "__main__":
    import sys

    if len(sys.argv) >= 3 and sys.argv[1] == "smoke":
        sys.exit(smoke(Path(sys.argv[2]), float(sys.argv[3]) if len(sys.argv) > 3 else 10.0))
    if len(sys.argv) >= 3 and sys.argv[1] == "stoptest":
        sys.exit(stoptest(Path(sys.argv[2]), float(sys.argv[3]) if len(sys.argv) > 3 else 20.0))
    print("usage: video.py smoke DIR [SECONDS] | video.py stoptest DIR [SECONDS]")
    sys.exit(2)
