"""done_recheck: two done claims the run's own record contradicts go back once.

1. An early done right after a turn that appended the same text an earlier
   turn appended (plain typing after Cmd+End): the first try did not land.
   Recorded: a Notes task typed "butter" four times, only the line breaks
   reached the note, and step_done said done at p 0.99 on the next frame.
2. A planner done whose summary says only search results show, for a task
   that asks to find, show or open one thing. Recorded: "find the Eiffel
   Tower on Google Maps", done on the results list.

Retyping that replaces the field (after Cmd+A, `focus #N` or `type #N`) is
not caught: a search often lands on its second try, and those runs end done
for real (offline replay of 1166 recorded runs: 0 of 457 true dones sent back).
"""

import asyncio
from types import SimpleNamespace as Ran

from freefall.brain import done_recheck
from freefall.decide.base import Answer
from test_brain import _live, _screen_moves_after_each_action


def ran(turn, verb, text="", keys=()):
    return Ran(turn=turn, verb=verb, ok=True, text=text, keys=tuple(keys))


NOTES = [
    ran(2, "click"),
    ran(2, "press", keys=("cmd", "end")),
    ran(2, "type", "\nbutter"),
    ran(3, "click"),
    ran(3, "press", keys=("cmd", "end")),
    ran(3, "type", "\nbutter"),
]


def test_appending_the_same_text_again_refuses_the_early_done():
    assert "did not land" in done_recheck.retyped(NOTES)


def test_one_append_or_a_different_text_is_no_reason():
    assert done_recheck.retyped(NOTES[:3]) is None
    assert done_recheck.retyped([*NOTES[:3], ran(3, "press", keys=("cmd", "end")), ran(3, "type", "milk")]) is None


def test_an_append_in_an_earlier_turn_only_is_no_reason():
    # The last acting turn did not type again: it pressed something else.
    assert done_recheck.retyped([*NOTES, ran(4, "press", keys=("return",))]) is None


def test_retyping_that_replaces_the_field_is_no_reason():
    search = [ran(1, "el_type", "Geo News"), ran(2, "el_type", "Geo News"), ran(3, "el_type", "Geo News")]
    assert done_recheck.retyped(search) is None
    rename = [ran(t, v, "report.txt", k) for t in (1, 2) for v, k in (("press", ("cmd", "a")), ("type", ()))]
    assert done_recheck.retyped([r for r in rename if r.verb != "type" or r.text]) is None
    focused = [ran(t, v, "youtube.com") for t in (1, 2) for v in ("el_focus", "type")]
    assert done_recheck.retyped(focused) is None
    # Plain typing with no key to the end of the text: a field typed again.
    plain = [ran(1, "type", "eiffel tower"), ran(2, "type", "eiffel tower")]
    assert done_recheck.retyped(plain) is None
    # Cmd+End then Cmd+A: the select-all wins, the text is replaced.
    replaced = [*NOTES[:2], ran(2, "press", keys=("cmd", "a")), ran(2, "type", "\nbutter")]
    assert done_recheck.retyped([*replaced, *NOTES[3:]]) is None


def test_a_failed_line_does_not_count():
    failed = [*NOTES[:5], Ran(turn=3, verb="type", ok=False, text="\nbutter", keys=())]
    assert done_recheck.retyped(failed) is None


def test_a_results_list_is_not_done_for_a_task_that_asks_for_one_thing():
    why = done_recheck.results_only(
        "find the Eiffel Tower on Google Maps",
        "Searched Google Maps for Eiffel Tower; results are showing in the sidebar.",
    )
    assert why and "search results" in why
    assert done_recheck.results_only("show me the Louvre on the map", "The search results are listed.")
    assert done_recheck.results_only("open the vscode repo on GitHub", "Showing the search results for vscode.")


def test_a_search_task_or_a_done_on_the_thing_itself_is_kept():
    keep = [
        ("search YouTube for Geo News", "Searched; the results are showing."),
        ("find all flights to Paris", "The results are listed."),
        ("find the Eiffel Tower on Google Maps", "Opened the Eiffel Tower place page."),
        ("find the Eiffel Tower on Google Maps", "The Eiffel Tower is shown on the map with its details."),
        ("turn on dark mode", "Dark mode is on; results are visible."),
    ]
    for task, summary in keep:
        assert done_recheck.results_only(task, summary) is None, (task, summary)


# ------------------------------------------------------------------ the loop
class Decider:
    name = "fake"

    def __init__(self, step_done):
        # One probability, or a list: one per step_done question, the last repeated.
        self.step_done = list(step_done) if isinstance(step_done, (list, tuple)) else [step_done]

    async def decide(self, questions, *, text="", images=(), state=None):
        out = []
        for q in questions:
            a = Answer(q.name, q.kind, backend=self.name)
            if q.name == "step_done":
                a.probability = self.step_done.pop(0) if len(self.step_done) > 1 else self.step_done[0]
            else:
                a.probability = 0.0
            out.append(a)
        return out


def run(script, task, step_done=0.95, **cfg):
    brain, provider, _backend, _ = _live(script, decider=Decider(step_done), **cfg)
    _screen_moves_after_each_action(brain)
    events = []
    brain._log = lambda kind, **f: events.append((kind, f))
    return asyncio.run(brain.run(task)), events, provider


def test_a_done_on_the_results_list_goes_back_once_then_the_next_done_is_judged():
    script = [
        'done "Searched Google Maps for Eiffel Tower; results are showing in the sidebar."\n',
        "click 40 40\n",
        'done "Opened the Eiffel Tower place."\n',
    ]
    result, events, provider = run(script, "find the Eiffel Tower on Google Maps", early_done_threshold=None)
    assert result.status == "done" and result.summary == "Opened the Eiffel Tower place.", result
    checks = [f for k, f in events if k == "done_check"]
    assert len(checks) == 1 and "search results" in checks[0]["reason"]
    assert "open the matching result" in provider.calls[1]["messages"][1].content


def test_a_second_results_done_is_judged_as_before():
    done = 'done "Searched Google Maps for Eiffel Tower; results are showing."\n'
    result, events, _ = run([done, done], "find the Eiffel Tower on Google Maps", early_done_threshold=None)
    assert result.status == "done" and len([1 for k, _ in events if k == "done_check"]) == 1, result


def test_a_search_task_done_on_the_results_is_done_at_once():
    result, events, provider = run(
        ['done "Searched; the results are showing."\n'], "search YouTube for Geo News", early_done_threshold=None
    )
    assert result.status == "done" and len(provider.calls) == 1
    assert not [1 for k, _ in events if k == "done_check"]


def test_an_early_done_after_appending_the_same_text_again_is_refused():
    script = [
        'click 40 40\npress cmd+end\ntype "\\nbutter"\n',
        'click 40 40\npress cmd+end\ntype "\\nbutter"\n',
        'done "Added butter."\n',
    ]
    # step_done: not done after the first try, "done" after the second (the recorded run's p 0.99).
    result, events, provider = run(script, "add butter to my Groceries note", step_done=[0.1, 0.99])
    refused = [f for k, f in events if k == "early_done_refused"]
    assert refused and "did not land" in refused[0]["reason"]
    assert len(provider.calls) == 3 and result.status == "done" and result.summary == "Added butter.", result


def test_an_early_done_after_one_append_is_taken_as_before():
    script = ['click 40 40\npress cmd+end\ntype "\\nbutter"\n', 'done "x"\n']
    result, events, provider = run(script, "add butter to my Groceries note", step_done=0.99)
    assert not [1 for k, _ in events if k == "early_done_refused"]
    assert result.status == "done" and "without another planner turn" in result.summary, result
