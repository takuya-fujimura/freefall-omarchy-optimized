"""A task that sets a control is done only when the control reads as asked
(brain/setting_value.py). The control's value comes from the client's own
accessibility read; here a fake reader stands in for it."""

import asyncio
import time
from types import SimpleNamespace

from freefall.brain import loop, setting_value
from freefall.decide.base import Answer, MalformedDecision
from freefall.server.dispatch import SessionBrain
from test_brain import _live, _screen_moves_after_each_action

AUTOHIDE = {"role": "AXCheckBox", "title": "Automatically hide and show the Dock", "value": "0"}
SEARCH = {"role": "AXSearchField", "title": "Search", "value": "dock"}
SIDEBAR = {"role": "AXRow", "title": "Desktop & Dock"}
RECENTS = {"role": "AXCheckBox", "title": "Show suggested and recent apps in Dock", "value": "1"}


class Decider:
    """step_done answers `step_done`; `setting` answers setting_task; the row
    is the option naming `row_word`; control_state is yes only for "= 1"."""

    name = "fake"

    def __init__(self, step_done=0.95, setting=0.9, row_word="Automatically", malformed=0):
        self.step_done, self.setting, self.row_word = step_done, setting, row_word
        self.malformed = malformed  # control_row answers that match no option before a good one
        self.asked = []

    async def decide(self, questions, *, text="", images=(), state=None):
        out = []
        for q in questions:
            self.asked.append(q.name)
            a = Answer(q.name, q.kind, backend=self.name)
            if q.name == "control_row":
                if self.malformed:
                    self.malformed -= 1
                    raise MalformedDecision("Unknown choice")
                listed = [line for line in text.splitlines() if line[:1].isdigit()]
                hit = next((line for line in listed if self.row_word and self.row_word in line), None)
                a.choice = hit.split(".", 1)[0] if hit else "not listed"
                assert a.choice in q.options
            elif q.name == "control_state":
                a.probability = 0.9 if "= 1" in text else 0.1
            elif q.name == "setting_task":
                a.probability = self.setting
            elif q.name == "step_done":
                a.probability = self.step_done
            elif q.name.startswith("step_done_part"):
                # the per-part done check: each part reads as step_done does
                a.probability = self.step_done
            else:
                a.probability = 0.0
            out.append(a)
        return out


def run(script, controls, *, decider=None, sets=None, task="Turn on automatically hide and show the Dock", **cfg):
    """`controls` is what the reader returns (None: no reader); a line in
    `sets` sets the switch to 1, as a click on it would."""
    decider = decider or Decider()
    brain, provider, backend, _ = _live(script, decider=decider, **cfg)
    _screen_moves_after_each_action(brain)
    state = {"value": "0"}
    events = []
    brain._log = lambda kind, **f: events.append((kind, f))

    async def read_controls():
        if controls is None:
            return None
        return [dict(c, value=state["value"]) if c is AUTOHIDE else dict(c) for c in controls]

    brain.read_controls = read_controls
    if sets:
        execute = brain.executor.execute

        async def setting(cmd, frame):
            res = await execute(cmd, frame)
            if cmd.raw in sets:
                state["value"] = "1"
            return res

        brain.executor.execute = setting
    result = asyncio.run(brain.run(task))
    return result, events, provider, decider


def kinds(events, kind):
    return [f for k, f in events if k == kind]


def test_an_early_done_on_the_sidebar_row_is_refused_and_the_switch_click_ends_it():
    # settings-003 in the re-judge: step_done passed a click on the Desktop &
    # Dock sidebar row (p 1.00); the switch still read off.
    script = ["click 266 478\n", "click 777 359\n", 'done "on"\n']
    result, events, provider, _ = run(script, [SIDEBAR, AUTOHIDE], sets={"click 777 359"})
    assert result.status == "done" and "step_done" in result.summary, result
    refused = kinds(events, "early_done_refused")
    assert len(refused) == 1 and "is not the state the task asks for" in refused[0]["reason"]
    assert [f["ok"] for f in kinds(events, "setting_check")] == [False, True]
    assert result.turns == 2


def test_an_early_done_after_only_opening_settings_is_refused_while_the_control_is_not_on_screen():
    # settings-002 and #898: done at p 0.99 right after open and a wait.
    script = ["click 10 10\n", "click 777 359\n", 'done "on"\n']
    result, events, _, _ = run(script, [SIDEBAR, RECENTS], decider=Decider(row_word=""))
    refused = kinds(events, "early_done_refused")
    assert refused and "not on screen" in refused[0]["reason"]
    assert result.status != "done", result


def test_a_planner_done_that_says_already_passes_only_on_the_value_read():
    already = ['done "The Dock already hides automatically."\n']
    result, events, provider, _ = run(already * 3, [AUTOHIDE], early_done_threshold=None, max_turns=6)
    # Read 0 every time: sent back twice, then could not confirm the change.
    assert result.status == "unverified" and result.error.startswith("could not confirm the change"), result
    assert len(kinds(events, "done_check")) == 3 and len(provider.calls) == 3
    told = provider.calls[1]["messages"][1].content
    assert "the control the task asks to set does not read as done" in told


def test_a_planner_done_with_the_value_read_right_is_done():
    script = ["click 777 359\n", 'done "Turned on."\n']
    result, events, _, _ = run(script, [AUTOHIDE], sets={"click 777 359"}, early_done_threshold=None)
    assert result.status == "done" and result.summary == "Turned on.", result
    assert kinds(events, "setting_check")[-1]["ok"] is True


def test_a_control_the_task_names_that_is_not_listed_ends_as_could_not_confirm():
    script = [f'click {x} 10\ndone "set"\n' for x in (10, 20, 30)]
    result, events, _, _ = run(script, [SIDEBAR, RECENTS], decider=Decider(row_word=""), early_done_threshold=None)
    assert result.status == "unverified" and "not on screen" in result.error, result


def test_a_task_that_sets_nothing_is_not_read_and_ends_as_before():
    script = ["click 300 300\n", 'done "opened"\n']
    result, events, _, decider = run(
        script, [AUTOHIDE], decider=Decider(setting=0.1), task="Open the Wallpaper pane", early_done_threshold=None
    )
    assert result.status == "done", result
    assert "control_row" not in decider.asked and not kinds(events, "setting_check")
    assert decider.asked.count("setting_task") == 1  # once per run


def test_a_question_about_a_setting_is_not_a_setting_task():
    # settings-006, live 27 Dec: a right answer ("Light mode") ended as could
    # not confirm, because the question was judged as a task that sets.
    script = ['answer "This Mac is in Light mode."\ndone "Light mode"\n']
    result, events, _, decider = run(script, [AUTOHIDE], task="Is this Mac in light mode or dark mode?")
    assert result.status == "done", result
    assert "setting_task" not in decider.asked and not kinds(events, "setting_check")


def test_a_reply_that_matches_no_row_is_asked_once_more():
    # real-040 and settings-002, live 27 Dec: MalformedDecision refused dones.
    script = ["click 777 359\n", 'done "Turned on."\n']
    result, events, _, decider = run(
        script, [AUTOHIDE], decider=Decider(malformed=1), sets={"click 777 359"}, early_done_threshold=None
    )
    assert result.status == "done", result
    assert decider.asked.count("control_row") == 2 and kinds(events, "setting_check")[-1]["ok"] is True


def test_two_replies_that_match_no_row_still_refuse_the_done():
    script = ["click 777 359\n", 'done "Turned on."\n', 'done "Turned on."\n', 'done "Turned on."\n']
    result, events, _, _ = run(
        script, [AUTOHIDE], decider=Decider(malformed=99), sets={"click 777 359"}, early_done_threshold=None
    )
    assert result.status == "unverified" and "could not be checked" in result.error, result


def test_a_decider_that_hangs_is_cut_off_like_any_decider_call(monkeypatch):
    # One done check must not stall on provider rate limits.
    monkeypatch.setattr(loop, "DECIDE_TIMEOUT_S", 0.05)

    class Hangs(Decider):
        async def decide(self, questions, *, text="", images=(), state=None):
            if questions[0].name == "control_state":
                await asyncio.sleep(30)
            return await super().decide(questions, text=text, images=images, state=state)

    script = ["click 777 359\n", 'done "Turned on."\n', 'done "Turned on."\n', 'done "Turned on."\n']
    t0 = time.monotonic()
    result, events, _, _ = run(script, [AUTOHIDE], decider=Hangs(), sets={"click 777 359"}, early_done_threshold=None)
    assert time.monotonic() - t0 < 10
    assert result.status == "unverified" and "could not be checked (TimeoutError)" in result.error, result


def test_rows_are_numbered_and_capped():
    els = [{"role": "AXCheckBox", "title": f"Option {i}", "value": "0"} for i in range(70)]
    rows = setting_value.rows(els)
    assert len(rows) == setting_value.MAX_ROWS == 60
    assert setting_value.numbered(rows[:2]) == '1. checkbox "Option 0" = 0\n2. checkbox "Option 1" = 0'
    assert setting_value.control_row(2).options == ["1", "2", "not listed"]


def test_a_client_that_cannot_read_controls_keeps_the_old_done():
    script = ["click 300 300\n", 'done "on"\n']
    result, events, _, decider = run(script, None, early_done_threshold=None)
    assert result.status == "done", result
    assert kinds(events, "setting_unread") and "control_row" not in decider.asked


def test_the_offline_deciders_tie_never_turns_the_check_on():
    # FakeDecider and decide/local.py answer 0.5 to a predicate they do not
    # know: that is not a setting task.
    script = ["click 300 300\n", 'done "on"\n']
    result, events, _, decider = run(script, [AUTOHIDE], decider=Decider(setting=0.5), early_done_threshold=None)
    assert result.status == "done" and "control_row" not in decider.asked


def test_rows_keep_named_controls_with_values_and_never_typed_text():
    els = [AUTOHIDE, SEARCH, SIDEBAR, {"role": "AXRadioButton", "label": "Dark", "value": 1}]
    assert setting_value.rows(els) == [
        'checkbox "Automatically hide and show the Dock" = 0',
        'radiobutton "Dark" = 1',
    ]


def test_the_session_brain_reads_controls_only_through_the_clients_ax_query():
    class S:
        def __init__(self, capabilities, reply, app="System Settings", front="System Settings"):
            self.capabilities, self.reply, self.asked = capabilities, reply, 0
            self.app, self.state = app, {"frontmost_app": front} if front else {}

        async def ax_query(self):
            self.asked += 1
            if isinstance(self.reply, Exception):
                raise self.reply
            self.ax_app = self.app
            return self.reply

    def read(s):
        return asyncio.run(SessionBrain.read_controls(SimpleNamespace(executor=SimpleNamespace(s=s))))

    without = S([], [AUTOHIDE])
    assert read(without) is None and without.asked == 0
    assert read(S(["ax.query"], [AUTOHIDE])) == [AUTOHIDE]
    assert read(S(["ax.query"], [AUTOHIDE], front=None)) == [AUTOHIDE]  # front unknown: the read app counts
    assert read(S(["ax.query"], None)) is None  # no answer in time
    assert read(S(["ax.query"], TimeoutError())) is None
    # Private mode with nothing bound answers with no app; a session bound to
    # its target reads that app while another one is in front.
    assert read(S(["ax.query"], [], app=None)) is None
    assert read(S(["ax.query"], [AUTOHIDE], app="FixtureApp")) is None

    # An open menu bar panel: the client reads Control Center, which is never
    # the app in front (Finder stays there). Its answer counts when the
    # whole-screen table was read from it too, and only then.
    def read_shown(s, shown):
        store = SimpleNamespace(latest=SimpleNamespace(app=shown))
        return asyncio.run(SessionBrain.read_controls(SimpleNamespace(executor=SimpleNamespace(s=s), elements=store)))

    dnd = {"role": "AXCheckBox", "title": "Do Not Disturb", "value": 1}
    assert read_shown(S(["ax.query"], [dnd], app="Control Center", front="Finder"), "Control Center") == [dnd]
    assert read_shown(S(["ax.query"], [dnd], app="Control Center", front="Finder"), "Finder") is None
    assert read_shown(S(["ax.query"], [AUTOHIDE], app="FixtureApp"), "Finder") is None


def test_an_app_switch_task_is_not_a_setting_task():
    # multi-002: "Switch to Notes with Command Tab" was taken for a
    # setting switch and its true done went back for want of a control.
    script = ['open "Notes"\ndone "Switched to Notes."\n']
    result, events, _, decider = run(
        script, [], decider=Decider(setting=0.9), task="Switch to Notes with Command Tab", early_done_threshold=None
    )
    assert result.status == "done", result
    assert "setting_task" not in decider.asked
    assert ("setting_check", {"ok": None, "why": "an app-switch task"}) in events


def test_switch_to_dark_mode_is_still_asked():
    script = ['open "Notes"\ndone "Switched."\n']
    _, _, _, decider = run(
        script, [AUTOHIDE], decider=Decider(setting=0.9), task="Switch to dark mode", early_done_threshold=None
    )
    assert "setting_task" in decider.asked  # dark and mode name no app
