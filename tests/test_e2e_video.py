"""Case videos of the e2e suite (scripts/e2e/video.py): one screen recording
per case on the macOS test VMs. No screen: the recorder is a fake process."""

from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from e2e import tart, video  # noqa: E402

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the recorder runs on the macOS test VMs only")


def _marker(tmp_path, text="freefall-e2e-vm\n"):
    m = tmp_path / "marker"
    m.write_text(text)
    return m


def _box(kind: bytes, payload: bytes) -> bytes:
    return (8 + len(payload)).to_bytes(4, "big") + kind + payload


def _full(kind: bytes, payload: bytes, flags: int = 0) -> bytes:
    return _box(kind, bytes([0]) + flags.to_bytes(3, "big") + payload)


def _u32(*xs: int) -> bytes:
    return b"".join(x.to_bytes(4, "big") for x in xs)


def _trak(frames: int, delta: int, scale: int, track: int = 1) -> bytes:
    stbl = _box(
        b"stbl", _full(b"stts", _u32(1, frames, delta) if frames else _u32(0)) + _full(b"stsz", _u32(0, frames))
    )
    mdia = _box(
        b"mdia",
        _full(b"mdhd", _u32(0, 0, scale, frames * delta))
        + _full(b"hdlr", _u32(0) + b"vide" + _u32(0, 0, 0))
        # A QuickTime minf also has a data handler (screencapture's MOV): it must
        # not hide the media handler (every real fallback video read 0 frames).
        + _box(b"minf", _full(b"hdlr", b"dhlr" + b"alis" + _u32(0, 0, 0)) + stbl),
    )
    return _box(b"trak", _full(b"tkhd", _u32(0, 0, track, 0)) + mdia)


def mov_bytes(frames: int, delta: int = 120, scale: int = 600) -> bytes:
    """A MOV-style file (one sample table, as screencapture writes): frames of delta/scale s."""
    return _box(b"ftyp", b"qt  " + _u32(0)) + _box(b"moov", _trak(frames, delta, scale))


def fragmented_bytes(per_fragment: list[int], delta: int = 2560, scale: int = 12800) -> bytes:
    """An ffmpeg-style fragmented MP4: an empty sample table, then one moof per fragment."""
    moov = _box(b"moov", _trak(0, delta, scale) + _box(b"mvex", _full(b"trex", _u32(1, 1, delta, 0, 0))))
    frags = b"".join(
        _box(b"moof", _box(b"traf", _full(b"tfhd", _u32(1, delta), flags=0x8) + _full(b"trun", _u32(n))))
        + _box(b"mdat", b"\0" * n)
        for n in per_fragment
    )
    return _box(b"ftyp", b"isom" + _u32(0)) + moov + frags


def fake_recorder(tmp_path, body: bytes | None = None) -> str:
    """A stand-in for ffmpeg: writes its output file (the last argument) at
    once, then waits for SIGINT and exits 0, as ffmpeg finishes its file. The
    file is a real one-frame MP4 of 0.5 s unless `body` says otherwise."""
    t = tmp_path / "fake-ffmpeg.body"
    t.write_bytes(mov_bytes(1, 300, 600) if body is None else body)
    p = tmp_path / "fake-ffmpeg"
    p.write_text(
        f"#!{sys.executable}\n"
        "import signal, sys, time\n"
        f"open(sys.argv[-1], 'wb').write(open({str(t)!r}, 'rb').read())\n"
        "signal.signal(signal.SIGINT, lambda *a: sys.exit(0))\n"
        "while True:\n    time.sleep(0.02)\n"
    )
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return str(p)


# ------------------------------------------------------------------ what a file holds
def test_frames_and_length_are_read_from_the_sample_table_and_from_fragments(tmp_path):
    f = tmp_path / "a.mov"
    f.write_bytes(mov_bytes(50, 120, 600))
    assert video.media_info(f) == {"frames": 50, "video_s": 10.0, "readable": True}
    f.write_bytes(fragmented_bytes([10, 10, 5]))  # ffmpeg at 5 fps: 0.2 s per frame
    assert video.media_info(f) == {"frames": 25, "video_s": 5.0, "readable": True}
    f.write_bytes(fragmented_bytes([10, 10, 5])[:-40])  # cut short by a killed run: never a crash
    assert video.media_info(f)["frames"] >= 20
    f.write_bytes(b"")
    assert video.media_info(f)["frames"] == 0
    assert video.media_info(tmp_path / "missing.mp4")["readable"] is False


def test_a_video_missing_most_of_its_case_is_void():
    # The screencapture fallback on a test Mac (26 Dec): about 14 s lost from every case.
    assert video.void_reason({"frames": 1, "video_s": 0.012}, 5.38).startswith("VOID: the video holds 0.0 s of a 5.4 s")
    assert video.void_reason({"frames": 500, "video_s": 15.10}, 29.27).startswith("VOID")
    assert video.void_reason({"frames": 0, "video_s": 0.0}, 3.0) == "VOID: the video holds no frame"
    # ffmpeg on a test Mac: a little longer than the case, never shorter.
    assert video.void_reason({"frames": 23, "video_s": 4.60}, 4.23) is None
    assert video.void_reason({"frames": 117, "video_s": 23.40}, 23.08) is None
    assert video.void_reason({"frames": 110, "video_s": 22.2}, 23.08) is None  # under a second short: kept


# ------------------------------------------------------------------ recorder
def test_ffmpeg_records_screen_0_small_5_fps_1280_wide_h264_fragmented():
    argv = video.ffmpeg_argv("/opt/homebrew/bin/ffmpeg", Path("/x/case.mp4"))
    s = " ".join(argv)
    assert argv[:3] == ["/usr/bin/nice", "-n", "10"]  # never ahead of the app under test
    assert "-f avfoundation" in s and "Capture screen 0:none" in s  # screen only, no audio
    assert "-framerate 5" in s and "-r 5" in s and "scale=1280:-2" in s
    assert "-c:v libx264" in s and "-threads 1" in s
    assert "frag_keyframe+empty_moov" in s  # a killed run still leaves a playable file
    assert argv[-1] == str(Path("/x/case.mp4"))


def test_the_tool_is_ffmpeg_when_installed_else_screencapture(monkeypatch):
    monkeypatch.delenv("FREEFALL_E2E_VIDEO_TOOL", raising=False)
    assert video.find_tool(lambda n: "/opt/homebrew/bin/ffmpeg", lambda p: True) == (
        "ffmpeg",
        "/opt/homebrew/bin/ffmpeg",
    )
    none = lambda n: None  # noqa: E731
    assert video.find_tool(none, lambda p: p == video.SCREENCAPTURE) == ("screencapture", video.SCREENCAPTURE)
    assert video.find_tool(none, lambda p: False) == (None, None)
    monkeypatch.setenv("FREEFALL_E2E_VIDEO_TOOL", "screencapture")
    assert video.find_tool(lambda n: "/opt/homebrew/bin/ffmpeg", lambda p: True)[0] == "screencapture"


@posix_only
def test_a_case_video_starts_stops_and_leaves_a_sidecar(tmp_path):
    rec = video.Recorder(tmp_path / "v", tool="ffmpeg", path=fake_recorder(tmp_path))
    rec.start({"id": "notes-003-x"})
    rec.mark_agent()
    rec.mark_agent()  # only the first send counts
    side = rec.stop()
    n = len(mov_bytes(1, 300, 600))
    assert (tmp_path / "v" / "notes-003-x.mp4").stat().st_size == n
    assert side["error"] is None and side["bytes"] == n and side["tool"] == "ffmpeg" and side["fps"] == 5
    assert (side["frames"], side["video_s"], side["void"], side["stop"]) == (1, 0.5, False, "sigint")
    assert side["start_wall"] <= side["agent_wall"] <= side["end_wall"]
    assert json.loads((tmp_path / "v" / "notes-003-x.json").read_text()) == side
    assert rec.stop() is None  # nothing open


@posix_only
def test_run_n_of_a_repeated_case_gets_its_own_file(tmp_path):
    rec = video.Recorder(tmp_path, tool="ffmpeg", path=fake_recorder(tmp_path))
    rec.start({"id": "c", "_run": 1})
    rec.stop()
    assert (tmp_path / "c.2.mp4").exists() and (tmp_path / "c.2.json").exists()


def test_no_recorder_still_runs_the_case_and_says_why(tmp_path):
    rec = video.Recorder(tmp_path, tool=None, path=None)
    rec.tool = None
    rec.start({"id": "c"})
    side = rec.stop()
    assert side["bytes"] == 0 and "no recorder" in side["error"]


def test_a_recorder_that_cannot_start_never_blocks_the_case(tmp_path):
    def popen(*a, **k):
        raise OSError("not permitted")

    rec = video.Recorder(tmp_path, tool="ffmpeg", path="/nope", popen=popen)
    rec.start({"id": "c"})
    assert "did not start" in rec.stop()["error"]


class Backend:
    def __init__(self):
        self.calls = []

    def reset(self):
        self.calls.append("reset")

    def setup(self, case):
        self.calls.append(("setup", case["id"]))

    def run_agent(self, case, provider, live):
        self.calls.append("run_agent")
        return []

    def stop(self):
        self.calls.append("stop")

    def close(self):
        self.calls.append("close")


class FakeRec:
    def __init__(self, log):
        self.log = log

    def start(self, case):
        self.log.append(("rec_start", case["id"]))

    def mark_agent(self):
        self.log.append("rec_agent")

    def stop(self):
        self.log.append("rec_stop")


def test_attach_records_from_the_first_start_step_to_the_case_end():
    b = Backend()
    video.attach(b, FakeRec(b.calls))
    b.reset()
    b.setup({"id": "c"})
    b.run_agent({"id": "c"}, "p", True)
    b.stop()
    b.close()
    assert b.calls == [
        "reset",  # the reset is not in the video
        ("rec_start", "c"),
        ("setup", "c"),  # the case's first command
        "rec_agent",
        "run_agent",
        "stop",
        "rec_stop",  # after the checks, at the case end
        "rec_stop",
        "close",
    ]


def test_the_video_stops_even_when_the_case_end_fails():
    b = Backend()
    log = b.calls

    def bad():
        raise RuntimeError("stop failed")

    b.stop = bad
    video.attach(b, FakeRec(log))
    with pytest.raises(RuntimeError):
        b.stop()
    assert log[-1] == "rec_stop"


def test_recording_is_off_without_the_variable_and_refused_off_the_test_vm(tmp_path):
    assert video.from_env(Backend(), lambda: True, environ={}) is None
    with pytest.raises(RuntimeError, match="not the e2e test VM"):
        video.from_env(Backend(), lambda: False, environ={video.ENV: str(tmp_path)})
    b = Backend()
    rec = video.from_env(b, lambda: True, environ={video.ENV: str(tmp_path), "FREEFALL_E2E_VIDEO_FPS": "3"})
    assert rec.fps == 3 and b.video is rec


def test_the_local_backend_records_only_when_asked(tmp_path, monkeypatch):
    from e2e import local

    run = lambda argv, timeout: tart.Completed(0, "", "")  # noqa: E731
    monkeypatch.delenv(video.ENV, raising=False)
    assert local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=run).video is None
    monkeypatch.setenv(video.ENV, str(tmp_path / "videos"))
    vm = local.LocalMac(marker=_marker(tmp_path), home=tmp_path, run=run)
    assert isinstance(vm.video, video.Recorder) and vm.video.root == tmp_path / "videos"


def test_smoke_refuses_off_the_test_vm(tmp_path):
    assert video.smoke(tmp_path, 0.1, marker=tmp_path / "missing") == 3
    assert not list(tmp_path.iterdir())


def fake_screencapture(tmp_path, body: bytes, on: str = "sigint") -> str:
    """A stand-in for screencapture -v: records until SIGINT (or, with on="key",
    until a line on stdin), then writes its .mov: the real one writes its file
    only at the end."""
    t = tmp_path / "fake-sc.body"
    t.write_bytes(body)
    write = f"open(sys.argv[-1], 'wb').write(open({str(t)!r}, 'rb').read())"
    p = tmp_path / "fake-screencapture"
    if on == "key":
        code = f"import sys\nsys.stdin.readline()\n{write}\n"
    else:
        code = (
            "import signal, sys, time\n"
            f"def done(*a):\n    {write}\n    sys.exit(0)\n"
            "signal.signal(signal.SIGINT, done)\n"
            "while True:\n    time.sleep(0.02)\n"
        )
    p.write_text(f"#!{sys.executable}\n" + code)
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
    return str(p)


@posix_only
def test_screencapture_is_stopped_by_sigint_and_its_mov_kept_as_mp4(tmp_path):
    body = mov_bytes(1, 300, 600)
    rec = video.Recorder(tmp_path / "v", tool="screencapture", path=fake_screencapture(tmp_path, body))
    rec.start({"id": "c"})
    side = rec.stop()
    assert side["error"] is None and side["fps"] is None and side["void"] is False
    assert (tmp_path / "v" / "c.mp4").read_bytes() == body  # written when SIGINT stopped it
    assert not (tmp_path / "v" / "c.mov").exists()


@posix_only
def test_a_video_that_lost_its_tail_is_marked_void_not_passed_off(tmp_path):
    # a test Mac, 26 Dec: calendar-001-open ran 5.38 s and its screencapture video kept 1 frame.
    body = mov_bytes(1, 7, 600)
    rec = video.Recorder(tmp_path / "v", tool="screencapture", path=fake_screencapture(tmp_path, body))
    rec.start({"id": "calendar-001-open"})
    rec._side["start_wall"] -= 5.38  # the case ran 5.38 s
    side = rec.stop()
    assert side["void"] is True and side["frames"] == 1 and side["video_s"] == 0.01
    assert side["error"].startswith("VOID: the video holds 0.0 s of a 5.4 s case")
    assert json.loads((tmp_path / "v" / "calendar-001-open.json").read_text())["void"] is True


@posix_only
def test_the_key_stop_types_a_key_and_waits_for_the_file(tmp_path):
    body = mov_bytes(2, 300, 600)
    path = fake_screencapture(tmp_path, body, on="key")
    rec = video.Recorder(tmp_path / "v", tool="screencapture", path=path, stop_method="key")
    rec.start({"id": "c"})
    side = rec.stop()
    assert side["stop"] == "key" and side["error"] is None and (side["frames"], side["video_s"]) == (2, 1.0)


def test_an_unknown_stop_method_is_refused(tmp_path):
    with pytest.raises(ValueError, match="stop method"):
        video.Recorder(tmp_path, tool="ffmpeg", path="/x", stop_method="kill")
