"""The brain answers its first connection before it loads the task path.

The app starts its screen capture only once session.created arrives, so the
brain answers first and loads the safety gate's rules, the planner loop, the
speech and model HTTP clients and image decoding right after, while the app
starts capturing. A fresh process is the only honest check of what an import
loads, so the import checks run in one.
"""

import json
import subprocess
import sys
from pathlib import Path

from freefall import audio, brain, capture, safety
from freefall.audio import languages, local_speech, stt
from freefall.server import dispatch
from freefall.server import session as session_mod

TESTS = Path(__file__).resolve().parent

# What `serve` must not import before session.created: each costs from a few
# to about 25 ms at start (the gate compiles its rules on import).
TASK_PATH_MODULES = [
    "httpx",
    "PIL.Image",
    "freefall.safety.gate",
    "freefall.brain.loop",
    "freefall.server.dispatch",
    "freefall.audio.stt",
    "freefall.act.executor",
]


def fresh(code: str) -> dict:
    """Run `code` in a fresh interpreter (tests/ on the path); it prints one JSON line."""
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, cwd=TESTS, timeout=60, check=False
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_the_serve_start_path_loads_no_task_path_module():
    # What cmd_serve runs before it listens: its imports and its start notes.
    got = fresh(
        "import json, sys\n"
        "from freefall import cli\n"
        "from freefall.server import serve\n"
        "from freefall.typed_text import scrub_console\n"
        "from freefall.safety.egress import keep_unnamed_local\n"
        "from freefall.audio import local_speech\n"
        "from freefall.config import Config\n"
        "cli.serve_notes(Config(provider='fake:scripted', decider='fake', stt='fake:', stt_language='es'))\n"
        "local_speech.is_local('fake:')\n"
        f"print(json.dumps([m for m in {TASK_PATH_MODULES!r} if m in sys.modules]))\n"
    )
    assert got == []


def test_session_created_goes_out_before_the_task_path_and_the_first_request_after_it():
    got = fresh(
        "import asyncio, json, sys\n"
        "from ws_test_server import socket_dir, ws_connection\n"
        "from freefall.config import Config\n"
        "from freefall.server import Hub\n"
        "from freefall.server.session import HEADER\n"
        "from io import BytesIO\n"
        "from PIL import Image\n"
        "buf = BytesIO()\n"
        "Image.new('RGB', (128, 96), 'white').save(buf, 'JPEG')\n"
        "JPEG = buf.getvalue()\n"
        "async def send(ws, kind, **data):\n"
        "    await ws.send(json.dumps(dict(type=kind, data=data)))\n"
        "async def until(ws, kind):\n"
        "    async with asyncio.timeout(5):\n"
        "        while json.loads(await ws.recv())['type'] != kind:\n"
        "            pass\n"
        "async def run():\n"
        "    hub = Hub(Config(provider='fake', decider='fake', stt='fake:search'))\n"
        "    seen = {}\n"
        "    with socket_dir() as tmp:\n"
        "        async with ws_connection(hub.websocket, tmp + '/ws') as ws:\n"
        "            seen['before'] = 'freefall.safety.gate' in sys.modules\n"
        "            await send(ws, 'session.create', mode='dry-run', modes=['dry-run'])\n"
        "            await until(ws, 'session.created')\n"
        "            await ws.send(HEADER.pack(1, 0.5, 17) + JPEG)\n"
        "            await send(ws, 'media.frame.meta', seq=17, display=1)\n"
        "            await send(ws, 'input.text.append', text='hello')\n"
        "            await until(ws, 'task.updated')\n"
        f"            seen['after'] = [m for m in {TASK_PATH_MODULES[2:5]!r} if m not in sys.modules]\n"
        "            seen['loaded'] = sys.modules['freefall.server.session']._task_path_loaded\n"
        "    return seen\n"
        "print(json.dumps(asyncio.run(run())))\n"
    )
    assert got == {"before": False, "after": [], "loaded": True}


def test_a_stand_in_set_before_the_load_stays():
    # The speed bench sets `session.make_stt` before any session exists.
    got = fresh(
        "import json\n"
        "from freefall.server import session\n"
        "stand_in = lambda spec, cfg: None\n"
        "session.make_stt = stand_in\n"
        "session.load_task_modules()\n"
        "from freefall.audio import stt\n"
        "print(json.dumps([session.make_stt is stand_in, session.setting_detail is stt.setting_detail]))\n"
    )
    assert got == [True, True]


def test_task_path_names_resolve_from_outside_the_session_module():
    assert session_mod.WireGate is dispatch.WireGate
    assert session_mod.MissingKey is dispatch.MissingKey
    from freefall.safety.gate import TypedLine as gate_typed_line
    from freefall.server.session import TypedLine

    assert TypedLine is gate_typed_line
    try:
        session_mod.no_such_name  # noqa: B018
    except AttributeError as exc:
        assert "no_such_name" in str(exc)
    else:
        raise AssertionError("an unknown name must raise AttributeError")


def test_every_session_but_the_hubs_loads_the_task_path_at_once():
    from freefall.config import Config

    s = session_mod.Session(Config(provider="fake", decider="fake", stt="fake:search"))
    assert session_mod._task_path_loaded
    assert s.typed_line is s.typed_line  # one per session, made on first use


def test_package_names_still_import_and_list():
    from freefall.audio import FakeSTT, make_stt
    from freefall.brain import Brain, BrainConfig, system_prompt
    from freefall.capture import ChangeGate, FrameRing
    from freefall.safety import KillSwitch, SafetyGate, Verdict, terminal_confirm

    for pkg, names in (
        (safety, (SafetyGate, Verdict, KillSwitch, terminal_confirm)),
        (brain, (Brain, BrainConfig, system_prompt)),
        (audio, (FakeSTT, make_stt)),
        (capture, (ChangeGate, FrameRing)),
    ):
        assert set(pkg.__all__) <= set(dir(pkg)), pkg.__name__
        assert all(getattr(pkg, n.__name__) is n for n in names), pkg.__name__
    try:
        safety.NoSuchThing  # noqa: B018
    except AttributeError:
        pass
    else:
        raise AssertionError("an unknown name must raise AttributeError")


def test_speech_helpers_moved_out_of_stt_are_the_same_objects_there():
    assert stt.voice_stays_local is local_speech.voice_stays_local
    assert stt.LOCAL_VENDOR == local_speech.LOCAL_VENDOR == "whisper-local"
    assert stt.normalize_language is languages.normalize_language
    assert stt.language_name is languages.language_name
    assert stt.LANGUAGES is languages.LANGUAGES
