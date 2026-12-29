"""More requests heard by the offline addressed_to_agent decision, no laxer
on speech in the room (public #3387 re-run).

The issue author re-ran their 90 labelled pairs after the first form-based
rules: 39 of 90 requests reached the planner, 1 of 90 background lines did
("Who took notes at the retreat?"), and 10 requests that worked before were
lost ("Can you restore the file I just deleted?", "Show the changes since my
last commit."). Each rule below has its own test, with lines it must hear
and lines it must still ignore. tests/fixtures/voice/addressed_oatnayuy.json
holds the author's set; scripts/score_addressed.py prints the counts, with
the 20 pairs held out by seed apart from the 70 the rules were written on.
"""

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

from freefall.decide.addressed import QUESTION, addressed
from freefall.decide.base import addressed_to_agent
from freefall.decide.local import LocalDecider

ROOT = Path(__file__).resolve().parents[1]
AUTHOR = json.loads((ROOT / "tests" / "fixtures" / "voice" / "addressed_oatnayuy.json").read_text())
FINAL = 0.5  # VoicePipeline._final: a final transcript at or above it starts a task


def p(text: str) -> float:
    (a,) = asyncio.run(LocalDecider().decide([addressed_to_agent()], text=text))
    return a.probability


def heard(*lines: str) -> list[str]:
    """The lines that would not reach the planner (expected: none)."""
    return [t for t in lines if p(t) < FINAL]


def ignored(*lines: str) -> list[str]:
    """The lines that would reach the planner (expected: none)."""
    return [t for t in lines if p(t) >= FINAL]


def test_the_authors_lines_come_out_as_they_labelled_them():
    assert not heard(*AUTHOR["request"])
    assert not ignored(*AUTHOR["background"])


def test_the_authors_source_is_credited():
    assert "oatnayuy" in AUTHOR["source"]


def test_verbs_only_a_computer_does_win_back_the_lost_requests():
    assert not heard(
        "Revert the last change.",
        "Reopen the tab I just closed.",
        "Transcribe this.",
    )


def test_export_import_restore_and_preview_need_a_thing_on_the_computer():
    # People restore chairs and export wine too.
    assert not heard("Can you restore the file I just deleted?", "Export this as a PDF.", "Preview this page.")
    assert not ignored(
        "Restore the old chair this weekend",
        "Export the wine to Canada next year",
        "Preview the movie trailer with the kids tonight",
        "Restore order in the room.",
        "Recover from the flu first.",
        "Reorder the dog food.",
    )


def test_more_things_on_the_computer_make_a_shared_verb_a_request():
    assert not heard(
        "Show the changes since my last commit.",
        "Connect to my airpods.",
        "Track my latest order.",
        "Check my flight for tomorrow.",
    )
    # "in order" names no order; a branch, a hotel or a password is not on this list.
    assert not ignored(
        "Put the chairs in order.",
        "Keep the receipts in order.",
        "Cut the branch by the fence.",
        "The weather is lovely today.",
        "We booked a flight to Rome.",
        "Did you check the weather?",
    )


def test_sign_and_log_in_or_out_only_of_the_computer():
    assert not heard("Sign me out.", "Sign me out of this account.", "Log in.", "Log in, please.", "Sign in to Slack.")
    assert not ignored(
        "Sign in at the front desk please",
        "Sign up for the marathon.",
        "Log the hours on paper.",
        "Log in at the gate when you arrive.",
    )


def test_roll_back_needs_something_on_the_computer():
    assert not heard("Roll back the last commit", "Roll back the update.", "Roll back my last edit.")
    assert not ignored("Roll back the rug before they come", "Roll the dough out thin.", "Roll down the window.")


def test_double_is_a_request_only_as_a_click():
    assert not heard("Double click the icon.")
    assert not ignored("Double the recipe.")


def test_tap_view_use_and_leave_need_something_on_the_computer():
    assert not heard("Tap the blue button.", "View this attachment.", "Use dark mode.", "Leave this group chat.")
    # A pronoun alone is enough for "pause it", not for these.
    assert not ignored(
        "See this? It's broken again.",
        "Use it wisely.",
        "Leave it there.",
        "Leave the dog alone.",
        "See you tomorrow.",
        "Tap the glass gently.",
    )


def test_read_this_out_loud_is_a_request():
    # "Read this page out loud." worked, "Read this out loud." did not.
    assert not heard("Read this out loud.", "Read it aloud.", "Read this page out loud.")
    assert not ignored("Read the room.")


def test_a_wish_is_a_request_only_about_the_speakers_own_things_on_the_computer():
    assert not heard("I want to change my desktop wallpaper.", "I'd like to mute my notifications.")
    assert not ignored(
        "I want to see the photos from the trip.",
        "I want to call my mom later.",
        "I'd like to go home.",
    )


def test_a_question_names_a_thing_on_the_computer_not_an_activity():
    assert not heard(
        "What song is this?",
        "Which tab has the form?",
        "Who sent this email?",
        "What's on my calendar tomorrow?",
        "Where's my order from Best Buy?",
    )
    # "Who" asks about a person unless it points at what is on screen.
    assert not ignored(
        "Who took notes at the retreat?",
        "Who wrote the paragraph about the retreat?",
        "Who's taking notes today?",
        "Who has the code for the gate?",
        "What did you think of the flight?",
    )


def test_get_give_keep_end_and_tidy_need_a_thing_on_the_computer():
    assert not heard(
        "Get rid of all that junk mail.",
        "Give me a new terminal down here.",
        "Keep my display awake for the next hour.",
        "End my current call.",
        "Give me the code from the email.",
        "Can you tidy up the spacing in this document?",
    )
    assert not ignored(
        "Get the order ready for table five",
        "Give me the code for the door",
        "Use the calculator in the drawer",
        "Leave the display in the window",
        "End the call when grandma is tired",
        "Keep the receipt for the flight",
        "Get the headphones off the floor",
        "Tidy the basket on the porch",
        "See the build crew at noon",
        "Get ready, we're leaving.",
        "Get that for me, would you?",
        "Can you get me a glass of water?",
        "Give it here.",
        "Give her the keys.",
        "Could you give me a minute?",
        "Keep the change.",
        "Keep it down, the baby's asleep.",
        "End of story.",
        "Tidy up your room.",
        "Tidy up the garage before dinner.",
    )


def test_take_bring_pull_and_look_also_ask_about_a_thing_pointed_at_or_brought_back():
    assert not heard(
        "Take the team lunch off my calendar.",
        "Bring back this draft.",
        "Can you bring back the draft I was working on?",
    )
    assert not ignored(
        "Take the cake out of the oven.",
        "Bring the mail in.",
        "Bring my coat, it's cold.",
        "Bring back the chairs.",
        "Bring the speaker to the garden",
    )


# Everyday words (EVERYDAY_WORDS) alone, or after "the", do not make a
# request: "the code for the door" and "the order for table five" are room
# speech. These requests are missed on purpose; say "my", "this" or name the
# app ("Check my flight", "Search for flights to Lisbon").
EVERYDAY_ALONE = [
    "Get me directions to the airport.",
    "Go to the weather forecast for Lisbon.",
    "Find me the cheapest flight to Lisbon next weekend.",
    "Use the calculator",
    "End the call on my side.",
    "Keep the display awake for the next hour.",
]


def test_everyday_words_count_only_when_pointed_at():
    assert not ignored(*EVERYDAY_ALONE)
    assert not heard("Check my flight for tomorrow.", "Open this recipe.", "Put two of these in my basket.")
    assert not ignored(
        "What's the address of the party",
        "Look at the directions on the box",
        "Where did my last call with the doctor go so wrong",
        "Which recipe did you like",
    )


def test_the_review_probes_room_lines_never_reach_the_planner():
    # Written by the code reviewer; every line is speech to people.
    room = json.loads((ROOT / "tests" / "fixtures" / "voice" / "addressed_room_review.json").read_text())
    assert not ignored(*room["background"])
    assert [t for t in room["background"] if addressed(t) >= QUESTION] == []


def test_the_blind_room_set_triggers_no_more_than_main():
    # A writer who saw neither the rules nor the fixtures; never tuned on.
    # Main 5c811bf0 lets 5 of its 100 lines through, each worded exactly like
    # a request to the computer ("Turn the music down, I can't hear myself
    # think."); this must never be more.
    room = json.loads((ROOT / "tests" / "fixtures" / "voice" / "addressed_room_blind.json").read_text())
    assert len(room["background"]) == 100
    assert len(ignored(*room["background"])) <= 5


def test_two_words_or_a_hyphen_can_name_a_thing_on_the_computer():
    assert not heard(
        "Make another copy on the external drive.",
        "Start the local server on port eight thousand.",
        "Get the latest budget sheet on screen.",
        "Connect me to the office Wi-Fi.",
        "Send it by e-mail.",
    )
    assert not ignored("He wants a well-built house.", "The server brought the bill.")


def test_a_wish_for_a_thing_on_the_computer_is_a_request():
    assert not heard(
        "I'd like a PDF of this version.",
        "I want a screenshot of just this part.",
        "I'd like the invoice attached to my reply.",
    )
    assert not ignored(
        "I'd like a coffee.",
        "I want a dog.",
        "I'd like the steak, medium rare.",
        "I want the window seat.",
    )


def test_a_question_about_the_speakers_own_thing_may_be_in_the_past():
    assert not heard("Where did my last download end up?")
    # The thing must follow "my" (one modifier allowed): not a person's call.
    assert not ignored(
        "Where did my keys go?",
        "When did my mom call?",
        "Where did you put my phone?",
        "What did you do with my coat?",
    )


def test_mark_as_sets_a_status_only_an_app_keeps():
    assert not heard("Mark everything from the school as important.", "Flag it as spam.")
    assert not ignored("Mark my words.", "Mark him as present.")


def test_putting_things_away_or_leaving_a_job_to_someone_is_for_a_person():
    assert not ignored("Put the laptop away, it's dinner time.", "Leave the call to me.")
    assert not heard("Put the file in the shared folder.", "Leave this group chat.")


def test_the_authors_full_set():
    # Main before this change: 39 of 90 requests, 1 of 90 background lines.
    # The 20 pairs held out with seed 3387 were not used to write the rules.
    mod = _scorer()
    req = [p["request"] for p in AUTHOR["pairs"]]
    bg = [p["background"] for p in AUTHOR["pairs"]]
    s = mod.score("all", req, bg)
    assert len(req) == 90 and s.reached >= 66 and s.triggered == 0, (s.misses, s.triggers)
    assert "Who took notes at the retreat?" in bg and p("Who took notes at the retreat?") < FINAL


def _scorer():
    spec = importlib.util.spec_from_file_location("score_addressed", ROOT / "scripts" / "score_addressed.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # its dataclass looks the module up by name
    spec.loader.exec_module(mod)
    return mod


def test_the_scorer_counts_recall_false_triggers_and_misses():
    s = _scorer().score("t", ["Open the shop page.", "Put on something relaxing."], ["The shop is open today."])
    assert (s.reached, s.requests, s.triggered, s.background) == (1, 2, 0, 1)
    assert s.misses == ["Put on something relaxing."] and s.triggers == []


def test_full_pairs_are_reported_as_tuning_and_held_out_apart(tmp_path):
    mod = _scorer()
    voice = ROOT / "tests" / "fixtures" / "voice"
    names = ("addressed_set.json", "addressed_heldout.json", "addressed_room_review.json", "addressed_room_blind.json")
    for name in names:
        (tmp_path / name).write_text((voice / name).read_text())
    pairs = [{"scenario": "s", "request": f"Open tab {i}.", "background": f"We met at {i}."} for i in range(90)]
    (tmp_path / "addressed_oatnayuy.json").write_text(json.dumps({**AUTHOR, "pairs": pairs}))
    mod.VOICE = tmp_path
    got = {name: (len(req), len(bg)) for name, req, bg in mod.sets()}
    assert got["oatnayuy, 70 tuning pairs"] == (70, 70)
    assert got["oatnayuy, 20 held-out pairs"] == (20, 20)
    assert got["oatnayuy, all 90 pairs"] == (90, 90)


def test_the_held_out_pairs_are_fixed_by_the_seed():
    mod = _scorer()
    pairs = list(range(90))
    picked = mod.holdout(pairs, AUTHOR["holdout"]["seed"], AUTHOR["holdout"]["size"])
    assert picked == mod.holdout(pairs, AUTHOR["holdout"]["seed"], AUTHOR["holdout"]["size"])
    assert len(picked) == 20 and picked == sorted(set(picked))
