"""Exercise routine replay against synthetic Session frames and command results."""

import asyncio

import pytest

from freefall.capture.ring import META_GRACE_S, FrameRing
from freefall.server.session import HEADER
from freefall.types import Frame
from test_protocol_spec import jpeg
from test_routine_steps import BUTTON, search
from test_routines import app


async def frame(client, number, *, captured=None, client_ts=0.75):
    seq = client.session.ring.seq + 1
    client.session.clock.t0_mono -= 0.05
    client.session.media(HEADER.pack(1, client_ts, seq) + jpeg())
    await client.receive(
        "ax.elements", table=f"t{seq}", frame_seq=seq, frame=[128, 96], elements=[dict(BUTTON, n=number)]
    )
    if captured is not None:
        await client.receive("media.frame.meta", seq=seq, display=7, captured=captured)
    return seq


async def begin(client, *, plan=None, timeout=0.3):
    client.session.cfg.app_response_timeout_s = timeout
    await client.register(plan)
    client.reply = None
    await client.receive("input.text.append", text="run weekly report")
    await asyncio.wait_for(client.blocked.wait(), 2)
    assert client.lines == ['type #1 "Jev"']


async def acknowledge(client):
    client.reply = {"ok": True}
    await client.receive(
        "computer.command.results", results=[dict(cmd_id=client.commands[0]["cmd_id"], at=0.5, ok=True)]
    )
    # Wait for the brain to record receipt time before sending a queued JPEG.
    async with asyncio.timeout(2):
        while client.session.planning._last_dispatch_t is None:
            await asyncio.sleep(0)


async def finish(client, state, target=None):
    await asyncio.wait_for(client.session.job, 2)
    assert client.lines == ['type #1 "Jev"'] + ([f"press #{target}"] if target else [])
    assert client.data("task.updated")[-1]["state"] == state


@pytest.mark.parametrize("metadata_delay", [None, 0.02, META_GRACE_S + 0.02], ids=["together", "split", "beyond-grace"])
def test_late_preinput_frame_cannot_select_the_next_control(tmp_path, monkeypatch, metadata_delay):
    async def run():
        async with app(tmp_path, monkeypatch, mode="background") as client:
            await client.receive("media.frame.meta", seq=1, display=7, captured=0.05)
            await begin(client, timeout=1)
            await acknowledge(client)
            # The JPEG's envelope was stamped after the input. Only the
            # capture timestamp says this Search control is from before it.
            seq = await frame(client, 7, captured=0.4 if metadata_delay is None else None)
            await asyncio.sleep(0.02 if metadata_delay is None else metadata_delay)
            assert client.lines == ['type #1 "Jev"']
            if metadata_delay is not None:
                await client.receive("media.frame.meta", seq=seq, display=7, captured=0.4)
            await frame(client, 8, captured=0.6)
            await finish(client, "done", 8)

    asyncio.run(run())


@pytest.mark.parametrize("before_ack", [True, False])
def test_fresh_unchanged_frame_can_select_the_next_control(tmp_path, monkeypatch, before_ack):
    async def run():
        async with app(tmp_path, monkeypatch, mode="background") as client:
            await begin(client)
            if before_ack:
                await frame(client, 8, captured=0.6)
            await acknowledge(client)
            if not before_ack:
                await frame(client, 8, captured=0.6)
            assert not client.session.ring.newest().changed
            await finish(client, "done", 8)

    asyncio.run(run())


@pytest.mark.parametrize(
    "observation",
    ["no-frame", "preinput", "capture-tie", "missing-metadata", "legacy-pre-ack", "legacy-early-header", "legacy-tie"],
)
def test_routine_timeout_and_legacy_fallback(tmp_path, monkeypatch, observation):
    async def run():
        async with app(tmp_path, monkeypatch, mode="background") as client:
            if observation == "missing-metadata":
                await client.receive("media.frame.meta", seq=1, display=7, captured=0.05)
            await begin(client)
            if observation == "legacy-pre-ack":
                await frame(client, 7)
            await acknowledge(client)
            if observation == "preinput":
                await frame(client, 7, captured=0.4)
            elif observation == "capture-tie":
                await frame(client, 7, captured=0.5, client_ts=0.5)
            elif observation == "missing-metadata":
                await frame(client, 7)
            elif observation == "legacy-early-header":
                await frame(client, 7, client_ts=0.45)
            elif observation == "legacy-tie":
                await frame(client, 8, client_ts=0.5)
                await finish(client, "done", 8)
                return
            await finish(client, "stopped")

    asyncio.run(run())


@pytest.mark.parametrize("replacement_capture", [0.4, 0.7])
def test_replay_revalidates_a_replacement_frame_after_the_table_wait(tmp_path, monkeypatch, replacement_capture):
    async def run():
        async with app(tmp_path, monkeypatch, mode="background") as client:
            store = client.session.elements
            original = store.wait_for

            async def wait_for(seq, *args):
                if seq == 2:
                    await frame(client, 8, captured=replacement_capture)
                return await original(seq, *args)

            monkeypatch.setattr(store, "wait_for", wait_for)
            await begin(client)
            await acknowledge(client)
            await frame(client, 7, captured=0.6)
            if replacement_capture < 0.5:
                await finish(client, "stopped")
            else:
                await finish(client, "done", 8)

    asyncio.run(run())


@pytest.mark.parametrize("metadata_on_candidate", [True, False])
def test_late_metadata_can_invalidate_a_legacy_fallback_during_the_table_wait(
    tmp_path, monkeypatch, metadata_on_candidate
):
    async def run():
        async with app(tmp_path, monkeypatch, mode="background") as client:
            store = client.session.elements
            original = store.wait_for

            async def wait_for(seq, *args):
                if seq == 2:
                    # Either the candidate is known stale or the stream is now
                    # known to send split metadata and the candidate has none.
                    await client.receive(
                        "media.frame.meta",
                        seq=seq if metadata_on_candidate else 1,
                        display=7,
                        captured=0.4 if metadata_on_candidate else 0.05,
                    )
                return await original(seq, *args)

            monkeypatch.setattr(store, "wait_for", wait_for)
            await begin(client)
            await acknowledge(client)
            await frame(client, 7)
            await finish(client, "stopped")

    asyncio.run(run())


@pytest.mark.parametrize("mode", ["split", "legacy", "late-stale", "newer-table"])
def test_replacement_gets_time_to_supply_its_own_metadata(tmp_path, monkeypatch, mode):
    async def run():
        async with app(tmp_path, monkeypatch, mode="background") as client:
            store = client.session.elements
            original = store.wait_for
            replaced = asyncio.Event()

            async def wait_for(seq, *args):
                if seq == 2:
                    await frame(client, 8)
                    replaced.set()
                return await original(seq, *args)

            monkeypatch.setattr(store, "wait_for", wait_for)
            await begin(client, timeout=1 if mode != "late-stale" else 0.3)
            await acknowledge(client)
            await frame(client, 7, captured=None if mode in ("legacy", "late-stale") else 0.6)
            await asyncio.wait_for(replaced.wait(), 2)
            if mode == "newer-table":
                await frame(client, 9, captured=0.7)
                await finish(client, "done", 9)
            elif mode == "late-stale":
                await client.receive("media.frame.meta", seq=3, display=7, captured=0.4)
                await finish(client, "stopped")
            else:
                if mode == "split":
                    await client.receive("media.frame.meta", seq=3, display=7, captured=0.7)
                await finish(client, "done", 8)

    asyncio.run(run())


@pytest.mark.parametrize("invalid", [None, True, "0.6", float("nan"), float("inf")])
def test_invalid_capture_does_not_skip_split_metadata(invalid):
    async def run():
        ring = FrameRing()
        ring.push(Frame(b"", 1, 1, 0.1, meta={"meta_received": True}))
        candidate = ring.push(Frame(b"", 1, 1, 0.7, meta={"captured": invalid}))
        assert await ring.wait_next_after(1, 0.5, 0, 0.5) is None
        candidate.meta["captured"] = 0.6
        assert await ring.wait_next_after(1, 0.5, 0, 0.5) is candidate

    asyncio.run(run())


def test_stale_frame_cannot_start_a_planner_step(tmp_path, monkeypatch):
    async def run():
        # app fails if replay constructs a planner.
        async with app(tmp_path, monkeypatch, mode="background") as client:
            plan = search().candidate("done").payload()
            plan["steps"][1] = {"action": "plan"}
            await begin(client, plan=plan)
            await acknowledge(client)
            await frame(client, 7, captured=0.4)
            await finish(client, "stopped")

    asyncio.run(run())


def test_without_a_client_input_clock_only_receipt_order_is_available():
    async def run():
        ring = FrameRing()
        ring.push(Frame(b"", 1, 1, 0.4))
        assert await ring.wait_next_after(0, 0.5, 0, None) is None
        received = ring.push(Frame(b"", 1, 1, 0.6))
        assert await ring.wait_next_after(0, 0.5, 0, None) is received

    asyncio.run(run())


def test_a_fast_jpeg_stream_cannot_restart_grace_forever(monkeypatch):
    async def run():
        ring = FrameRing()
        ring.push(Frame(b"", 1, 1, 0.6))
        replacement = Frame(b"", 1, 1, 0.7)
        notify = ring.notify
        wakes = 0

        def replace_on_wake():
            nonlocal wakes
            wakes += 1
            if wakes == 1:
                # A newer JPEG arrived before the grace wakeup was processed.
                ring.push(replacement)
            notify()

        monkeypatch.setattr(ring, "notify", replace_on_wake)
        assert await ring.wait_next_after(0, 0.5, 1, 0.5) is replacement
        assert wakes == 1

    asyncio.run(run())
