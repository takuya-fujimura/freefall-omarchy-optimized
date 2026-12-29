"""Clicks from one form field to the next are not sends (public #3417).

In Drive there is no element table, so in a task about sending a click on
something unnamed right after typing may be the Send button and counts as a
send. A form filled over two turns then asked "sends again" at its first click
of turn 2, with confirmations off, though nothing was sent. Such a click does
not count once the client's fresh focus report shows it moved focus from the
field typed in to another named text field, and the brain read the same
window title at the click and with that report. Every other case still
counts: no report, the same field, a field typed in before (a form that reset
after Submit), a search field, a chat or mail app, a window title that changed
(an unnamed Submit loaded the next step) or is unknown (Drive reports none;
a browser's title proves nothing, as a single-page checkout keeps one)."""

import asyncio

import brain_host
import pytest

from test_repeat_sends import _brain

FORM = "Fill in the form: full name Sam Lee, email sam@example.com, message See you Friday. Then save the draft."
FIELDS = {20: "Full name", 30: "Email", 40: "Message"}
NAME_EMAIL = 'click 20 20\ntype "Sam Lee"\nclick 20 30\ntype "sam@example.com"\n'
MESSAGE = 'click 20 40\ntype "See you Friday"\n'


@pytest.fixture(autouse=True)
def _mac_brain(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "macos")


TITLE = "Contact form"


def _last_click_y(backend):
    downs = [e for e in backend.posted if e.kind == "mouse_down"]
    return round(downs[-1].y) if downs else None


def _with_focus(brain, backend, after_click, title=lambda y: TITLE):
    """The client reports, as the Mac app does after each line, the field the
    last click put focus in: `after_click(y)` is that element or None. And
    the brain reads the window title `title(y)` (None: unknown), y being the
    last click's or None before any."""

    def client_focus():
        y = _last_click_y(backend)
        return after_click(y) if y is not None else None

    async def window_now():
        return title(_last_click_y(backend))

    brain.client_focus = client_focus
    brain.window_now = window_now


def _field(y):
    name = FIELDS.get(y)
    return {"role": "AXTextField", "title": name} if name else None


def _asks(turns, after_click=_field, task=FORM, answers=(), title=lambda y: TITLE):
    brain, backend, asked, ks = _brain(list(turns), answers=answers, max_turns=len(turns))
    _with_focus(brain, backend, after_click, title)
    asyncio.run(brain.run(task))
    return asked, ks


def test_a_form_filled_over_two_turns_never_asks_sends_again():
    """The issue's repro: the click to the third field in turn 2 asked."""
    asked, _ = _asks([NAME_EMAIL, MESSAGE])
    assert asked == []


def test_a_form_filled_in_one_turn_still_never_asks():
    asked, _ = _asks([NAME_EMAIL + MESSAGE])
    assert asked == []


def test_the_real_submit_after_the_form_is_the_first_send_and_a_second_one_asks():
    """Field clicks no longer count, so the first Submit is the first send;
    clicking Submit again in a later turn still asks."""
    submit = "click 20 60\n"
    asked, ks = _asks([NAME_EMAIL + MESSAGE + submit, 'type "Thanks"\n' + submit])
    assert [line for line, _ in asked] == ["click 20 60"]
    assert "sends again" in asked[0][1] and "turn 1" in asked[0][1]
    assert "not sent again" in (ks.reason or "")


STEP_TWO = {60: "Street address"}


def _step_two(y):
    """An unnamed Submit at y=60 loads step 2, focus in its Street address
    field, a field this task never typed in."""
    return {"role": "AXTextField", "title": STEP_TWO[y]} if y in STEP_TWO else _field(y)


def test_a_submit_that_loads_the_next_step_still_counts_when_the_title_changes():
    """Without the title check this click was dropped: focus moved to a new
    named field and the model typed. The window title changed, so it counts,
    and the next send asks "sends again"."""

    def title(y):
        return "Contact form, step 2" if y is not None and y >= 60 else TITLE

    turn1 = 'click 20 20\ntype "Sam Lee"\nclick 20 60\ntype "1 Main St"\n'
    asked, ks = _asks([turn1, "click 20 70\n"], after_click=_step_two, title=title)
    assert [line for line, _ in asked] == ["click 20 70"]
    assert "sends again" in asked[0][1] and "turn 1" in asked[0][1]
    assert "not sent again" in (ks.reason or "")


def test_the_same_submit_with_the_title_unchanged_is_taken_for_a_field_move():
    """The control for the test above: same page, same title, focus moved on."""
    turn1 = 'click 20 20\ntype "Sam Lee"\nclick 20 60\ntype "1 Main St"\n'
    asked, _ = _asks([turn1, "click 20 70\n"], after_click=_step_two)
    assert asked == []


@pytest.mark.parametrize("unknown", ["always", "at_click", "at_report", "empty"])
def test_an_unknown_window_title_still_counts(unknown):
    """No title (the focus report has none, as from Drive; or macOS gives
    "" without Screen Recording), at the click, at the report or both: the
    click counts, so turn 2's click after typing asks "sends again"."""

    def title(y):
        # The click to Email is read with focus still in Full name (y=20),
        # its report with focus in Email (y=30).
        if unknown == "empty":
            return "  "
        if unknown == "always" or y == {"at_click": 20, "at_report": 30}[unknown]:
            return None
        return TITLE

    asked, _ = _asks([NAME_EMAIL, MESSAGE], title=title)
    assert [line for line, _ in asked] == ["click 20 40"]
    assert "sends again" in asked[0][1]


def test_without_a_focus_report_a_click_after_typing_still_counts():
    asked, _ = _asks([NAME_EMAIL, MESSAGE], after_click=lambda y: None)
    assert [line for line, _ in asked] == ["click 20 40"]
    assert "sends again" in asked[0][1]


def test_a_send_that_leaves_focus_in_the_composer_still_counts():
    """A chat's Send button: focus stays in the field typed in."""
    composer = {"role": "AXTextArea", "title": "Write a note"}
    turn = 'click 20 20\ntype "hello"\nclick 20 60\ntype "and one more"\n'
    asked, _ = _asks([turn, turn.replace("hello", "hello again")], after_click=lambda y: composer)
    # Turn 2's first click comes after turn 1's typing, so it is the one that asks.
    assert [line for line, _ in asked] == ["click 20 20"] and "sends again" in asked[0][1]


def test_a_form_that_resets_to_a_field_already_filled_still_counts():
    """Submit, then the page puts focus back in its first field: a field this
    task typed in before is no proof the click only moved on."""

    def after(y):
        return _field(20) if y == 60 else _field(y)

    submit = "click 20 60\n"
    asked, _ = _asks([NAME_EMAIL + MESSAGE + submit, 'type "Sam Lee"\n' + submit], after_click=after)
    assert [line for line, _ in asked] == ["click 20 60"] and "sends again" in asked[0][1]


@pytest.mark.parametrize("after_submit", ["", 'done "Sent"\n', "wait 300\n", 'press tab\ntype "x"\n'])
def test_a_submit_not_followed_by_typing_counts_wherever_focus_lands(after_submit):
    """Name and email were filled in already; Submit resets the page and puts
    focus in Full name, a field this task never typed in. A click that ends
    the reply, or is not followed by typing, is never taken for a field move."""

    def after(y):
        return _field(20) if y == 60 else _field(y)

    turn = 'click 20 40\ntype "See you Friday"\nclick 20 60\n' + after_submit
    asked, _ = _asks([turn, 'type "See you Friday"\nclick 20 60\n'], after_click=after)
    assert [line for line, _ in asked] == ["click 20 60"] and "sends again" in asked[0][1]


def test_a_wait_between_the_click_and_the_typing_still_moves_on():
    turn1 = 'click 20 20\ntype "Sam Lee"\nclick 20 30\nwait 200\ntype "sam@example.com"\n'
    asked, _ = _asks([turn1, MESSAGE])
    assert asked == []


def test_a_click_that_ends_the_reply_counts_though_the_next_turn_types():
    """The model saw a new screen in between: only typing in the same reply
    shows the click was made to reach a field."""
    asked, _ = _asks(['click 20 20\ntype "Sam Lee"\nclick 20 30\n', 'type "sam@example.com"\nclick 20 40\n'])
    assert [line for line, _ in asked] == ["click 20 40"] and "sends again" in asked[0][1]


def test_focus_in_a_search_field_after_the_click_still_counts():
    """Gmail after Send may put focus in Search mail: no proof of a field move."""
    search = {"role": "AXSearchField", "title": "Search mail"}

    def after(y):
        return search if y == 60 else _field(y)

    turn = 'click 20 20\ntype "hi"\nclick 20 60\ntype "invoice"\n'
    asked, _ = _asks([turn, turn.replace("hi", "hey")], after_click=after)
    # Turn 2's first click comes after turn 1's typing, so it is the one that asks.
    assert [line for line, _ in asked] == ["click 20 20"] and "sends again" in asked[0][1]


def test_a_field_with_no_name_is_no_proof():
    """Turn 1's click lands in a field with no name: it still counts, so the
    click after typing in turn 2 asks."""

    def after(y):
        return {"role": "AXTextField"} if y == 30 else _field(y)

    asked, _ = _asks([NAME_EMAIL, MESSAGE], after_click=after)
    assert [line for line, _ in asked] == ["click 20 40"]


def test_in_a_chat_app_field_moves_still_count():
    """With a chat or mail app in front, any click after typing may send."""
    brain, backend, asked, _ = _brain([NAME_EMAIL, MESSAGE], max_turns=2)
    _with_focus(brain, backend, _field)
    brain.frontmost_app = lambda: "WhatsApp"
    asyncio.run(brain.run(FORM))
    assert [line for line, _ in asked] == ["click 20 40"]


def test_the_click_waits_for_the_focus_report_on_its_way():
    """Live, the Mac app reports focus a little after each line: the line
    after the click waits for it (await_focus) instead of reading none."""
    brain, backend, asked, _ = _brain([NAME_EMAIL, MESSAGE], max_turns=2)
    state = {"seen": 0, "waits": 0}

    def posted():
        return sum(e.kind in ("mouse_down", "unicode", "key_down") for e in backend.posted)

    def due():
        return state["seen"] != posted()

    async def await_focus():
        state["waits"] += 1
        state["seen"] = posted()

    def client_focus():
        downs = [e for e in backend.posted if e.kind == "mouse_down"]
        return None if due() or not downs else _field(round(downs[-1].y))

    async def window_now():
        return TITLE

    brain.focus_due, brain.await_focus, brain.client_focus = due, await_focus, client_focus
    brain.window_now = window_now
    asyncio.run(brain.run(FORM))
    assert asked == [] and state["waits"] >= 2


def test_drive_knows_no_window_title_so_every_blind_click_counts():
    """Drive clients report no window title or URL: SessionBrain's is
    unknown, so there the exemption never applies."""
    from freefall.server.dispatch import SessionBrain

    assert asyncio.run(SessionBrain.window_now(object())) is None


class _FrontApp:
    """The local brain's window reader: one window of `app` titled `title`."""

    def __init__(self, title, app="FixtureApp"):
        self.title, self.app = title, app

    def front_pid(self):
        return 42

    def front_window(self):
        return (7, 42)

    def app_name(self, pid):
        assert pid == 42
        return self.app

    def window_title(self, win, pid):
        assert (win, pid) == (7, 42)
        return self.title


@pytest.mark.parametrize(("title", "want"), [("  Contact   form ", "Contact form"), ("", None), (None, None)])
def test_the_local_brain_reads_the_front_window_title(title, want):
    brain, _, _, _ = _brain(["done\n"])
    brain.front_app = _FrontApp(title)
    assert asyncio.run(brain.window_now()) == want
    brain.front_app = None
    assert asyncio.run(brain.window_now()) is None


@pytest.mark.parametrize("app", ["Safari", "Google Chrome", "Firefox", "Microsoft Edge", "Arc", None, "  "])
def test_a_browser_or_an_unnamed_app_has_no_window_title_to_go_by(app):
    """A web page's title can stay the same across the steps of a checkout,
    and the brain reads no URL: in a browser (or an app it cannot name) the
    title is unknown."""
    brain, _, _, _ = _brain(["done\n"])
    brain.front_app = _FrontApp("Checkout", app)
    assert asyncio.run(brain.window_now()) is None


def _local_asks(app, title="Checkout"):
    """Turn 1 types in Full name, clicks an unnamed Submit (y=60) that moves
    focus to a new named field, Street address, and types there; turn 2
    clicks again after typing. The window title, read by the local brain's
    own `window_now` from the front app, stays `title` throughout."""
    turn1 = 'click 20 20\ntype "Sam Lee"\nclick 20 60\ntype "1 Main St"\n'
    brain, backend, asked, ks = _brain([turn1, "click 20 70\n"], max_turns=2)
    brain.client_focus = lambda: _step_two(y) if (y := _last_click_y(backend)) is not None else None
    brain.front_app = _FrontApp(title, app)
    asyncio.run(brain.run(FORM))
    return asked, ks


@pytest.mark.parametrize("app", ["Safari", "Google Chrome"])
def test_an_unnamed_submit_in_a_browser_counts_though_the_title_stays(app):
    """A single-page checkout: "Checkout" before and after the unnamed Place
    order, focus moved on to the next step's field, then typing. In a browser
    the click still counts as a send, so the later send asks "sends again"."""
    asked, ks = _local_asks(app)
    assert [line for line, _ in asked] == ["click 20 70"]
    assert "sends again" in asked[0][1] and "turn 1" in asked[0][1]
    assert "not sent again" in (ks.reason or "")


def test_the_same_submit_in_a_native_app_with_the_title_unchanged_is_a_field_move():
    """The control: outside a browser the same title still shows the click
    only moved on to the next field (the #3417 gain)."""
    asked, _ = _local_asks("FixtureApp", title="Contact form")
    assert asked == []
