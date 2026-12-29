"""Floor profile: needless asks from live runs, and what still asks.

- A filter box's own popup rows are not its surroundings (GitHub's "Filter
  labels" with a "chat-cloud-agent" label).
- Return in the browser's find bar after Cmd+F finds text; it sends nothing.
- A click in a video player's picture plays or pauses; it sends nothing.
- A click the client's hit test names as a link, sort or menu control that
  is not commit-like runs after typing (lead ruling W2).
- A search box's dialog text (a search overlay's suggestions) does not make
  it a credentials field.
- Kept: Music's "Start Listening" welcome sheet starts a subscription offer
  and asks as a payment (refused to the planner under floor when the task
  never mentions paying or subscribing; it never runs either way).
"""

import asyncio

import pytest

from freefall.commands import parse_line
from freefall.elements import parse_table
from freefall.safety.gate import FLOOR_UNASKED, REPORTED_FOCUS, SafetyGate, Verdict, always_ask_target

SAFARI = "com.apple.Safari"
MUSIC = "com.apple.Music"


def el(n, role, title="", *, x=4, y=None, w=40, h=6, **kw):
    return dict(n=n, role=role, title=title, x=x, y=2 + 8 * n if y is None else y, w=w, h=h, **kw)


async def verdicts(profile, lines, els=(), *, task="", app=None, targets=(), new_turn_before=()):
    """Each line through one gate (assess then finalize, live off), in order;
    a new planner turn starts before the line indexes in `new_turn_before`."""
    table = parse_table(dict(table="t1", frame_seq=1, frame=[1280, 800], elements=[dict(e) for e in els]))
    gate = SafetyGate(None, platform="macos", profile=profile)
    out = []
    for i, text in enumerate(lines):
        if i in new_turn_before:
            gate.floor_new_turn()
        cmd = parse_line(text, elements=table)
        v = await gate.assess(
            cmd,
            None,
            f"Task: {task}" if task else "",
            targets=[dict(t) for t in targets],
            app=app,
            screen=list(table.elements.values()),
            request=task,
        )
        out.append(await gate.finalize(cmd, v))
    return out


def run(*a, **kw):
    return asyncio.run(verdicts(*a, **kw))


# --------------------------------------------- a sheet about past purchases
WELCOME = (
    "Welcome to Apple Music The new home for music on your Mac. "
    "All the music you\u2019ve added or purchased from iTunes is all right here."
)


def sheet(button, dialog=WELCOME):
    s = {"dialog": dialog, "layer": "sheet"}
    return [
        el(1, "AXButton", "Personal Data Use, Your searches, browsing, purchases, and downloads", **s),
        el(2, "AXButton", button, **s),
        el(3, "AXStaticText", "headerLabel", value="Welcome to Apple Music", **s),
        el(4, "AXButton", "Play"),
    ]


OFFER = "Get 1 month free Apple Music. Plan automatically renews for $10.99/month until cancelled."


@pytest.mark.parametrize("profile", ["main", "floor"])
@pytest.mark.parametrize("dialog", [WELCOME, OFFER])
def test_start_listening_in_musics_welcome_or_offer_sheet_still_asks(profile, dialog):
    # "Start Listening" in the first-run welcome sheet starts a subscription
    # offer: the payment ask stays (lead correction, real-404).
    v = run(
        profile, ["press #2"], sheet("Start Listening", dialog), task="play some music in the Music app", app=MUSIC
    )[0]
    if profile == "floor":
        # A task that never mentions paying: refused to the planner, never run.
        assert v.action == "deny" and v.reason.startswith(f"{FLOOR_UNASKED}: payment:"), v
    else:
        assert v.action == "confirm" and v.reason.startswith("always asks: payment:"), v
    # A task that subscribes: asked on both.
    v = run(profile, ["press #2"], sheet("Start Listening", dialog), task="subscribe to Apple Music", app=MUSIC)[0]
    assert v.action == "confirm" and v.reason.startswith("always asks: payment:"), v
    assert always_ask_target(sheet("Start Listening", dialog)[1], sheet("Start Listening", dialog)).startswith(
        "payment:"
    )


@pytest.mark.parametrize(
    "button, dialog",
    [
        ("Buy", WELCOME),  # the button's own name
        ("Subscribe", WELCOME),
        ("$10.99 / month", WELCOME),
        ("Continue", "Confirm your purchase. All the music you've added is here."),
        ("Continue", "This song will be purchased from the iTunes Store."),
        ("OK", "You've purchased this song before. Buy it again?"),
        ("Continue", "Start your subscription. Songs you have previously purchased stay in your library."),
        ("Try It Free", WELCOME),
    ],
)
def test_a_real_purchase_in_or_by_the_sheet_still_asks(button, dialog):
    for profile in ("main", "floor"):
        v = run(profile, ["press #2"], sheet(button, dialog), task="play some music in the Music app", app=MUSIC)[0]
        # Asked, or under floor refused to the planner (the task never pays): never run.
        want = ("confirm", "deny") if profile == "floor" else ("confirm",)
        assert v.action in want and "payment" in v.reason, (profile, button, dialog, v)
        v = run(profile, ["press #2"], sheet(button, dialog), task="buy this song", app=MUSIC)[0]
        assert v.action == "confirm" and "payment" in v.reason, (profile, button, dialog, v)


# ------------------------------------------------- a filter box's popup rows
ROWS = "chat-cloud-agent Cloud agent related features/bugs good first issue documentation"


def focused(e):
    return {k: v for k, v in e.items() if k != "n"} | {REPORTED_FOCUS: True}


def filter_return(role="AXComboBox", name="Filter labels", key="dialog", **kw):
    """Return with the focus report naming a filter box. The server hands the
    client's focus context to the gate as `dialog` (dispatch._report_element)."""
    box = el(1, role, name, **{key: ROWS}, **kw)
    return run(
        "floor",
        ["press return"],
        [box],
        task="label the bug report as documentation",
        app=SAFARI,
        targets=[focused(box)],
    )[0]


def test_return_in_a_filter_box_whose_popup_names_a_chat_label_runs():
    assert filter_return().action == "allow"
    assert filter_return(key="context").action == "allow"
    assert filter_return(role="AXSearchField").action == "allow"


def test_a_filter_box_in_the_table_keeps_its_dialog():
    # Not a focus report: a table row's dialog is a real dialog ("New message").
    box = el(1, "AXComboBox", "Filter labels", dialog="New message")
    v = run(
        "floor",
        ["press return"],
        [box],
        task="label the bug",
        app=SAFARI,
        targets=[{k: v for k, v in box.items() if k != "n"}],
    )[0]
    assert v.action == "confirm", v


@pytest.mark.parametrize(
    "kw",
    [
        dict(name="Filter messages"),  # its own name reads like a composer
        dict(role="AXTextField"),  # not a combo box or search field: the context counts
        dict(ancestor="New comment"),  # what is around it still counts
        dict(name="Labels"),  # not a filter box
    ],
)
def test_a_filter_box_still_counts_as_a_composer_by_its_own_names_and_surroundings(kw):
    v = filter_return(**kw)
    assert v.action == "confirm" and "where Return sends" in v.reason, (kw, v)


# ------------------------------------------------------ the browser find bar
PAGE = [el(1, "AXStaticText", value="Weekday account support delivery parcel"), el(2, "AXButton", "Reload this page")]
FIND = ["press cmd+f", 'type "refund"', "press return"]
TASK = "what is the refund code on this help page?"


def test_return_in_the_find_bar_after_cmd_f_runs():
    got = run("floor", FIND, PAGE, task=TASK, app=SAFARI)
    assert [v.action for v in got] == ["allow"] * 3, got
    # A second Return finds the next match: the keys stay in the find bar.
    got = run("floor", [*FIND, "press return"], PAGE, task=TASK, app=SAFARI)
    assert got[3].action == "allow", got[3]
    # Cmd+F after an address-bar shortcut moves the keys from the bar to the find bar.
    got = run("floor", ["press cmd+l", 'type "example"', *FIND], PAGE, task=TASK, app=SAFARI)
    assert got[-1].action == "allow", got[-1]
    # One typed line ending in a Return, after Cmd+F.
    got = run("floor", ["press cmd+f", 'type "refund\\n"'], PAGE, task=TASK, app=SAFARI)
    assert got[1].action == "allow", got[1]


@pytest.mark.parametrize(
    "lines, els, app, new_turn",
    [
        (['type "refund"', "press return"], PAGE, SAFARI, ()),  # no find shortcut
        (["press cmd+f", "click 40 40", "press return"], PAGE, SAFARI, ()),  # a click moved focus
        (["press cmd+f", "press tab", "press return"], PAGE, SAFARI, ()),
        (FIND, PAGE, SAFARI, (2,)),  # the shortcut ran in an earlier turn
        (FIND, [*PAGE, el(3, "AXButton", "Send")], SAFARI, ()),  # a send screen
        (FIND, [*PAGE, el(3, "AXStaticText", value="Inbox - Gmail")], SAFARI, ()),  # a mail site
        (FIND, PAGE, None, ()),  # no app known
        (FIND, PAGE, "com.example.notes", ()),  # not a browser
    ],
)
def test_return_after_cmd_f_still_asks_where_the_keys_may_not_be_in_the_find_bar(lines, els, app, new_turn):
    got = run("floor", lines, els, task=TASK, app=app, new_turn_before=new_turn)
    assert got[-1].action == "confirm", (lines, app, got[-1])


def test_a_find_field_the_client_names_is_a_search_box_in_a_send_task():
    find = el(1, "AXSearchField", "Find Banner")
    got = run("floor", ["press return"], [find], task="send Bob the refund code", app=SAFARI, targets=[focused(find)])
    assert got[0].action == "allow", got[0]


# --------------------------------------------------- a video player's picture
def player(*extra):
    return [
        el(1, "AXButton", "Subscribe to Rick Astley.", x=250, y=618, w=90, h=14),
        el(2, "AXLink", "Sign in", x=1100, y=90, w=50, h=14),
        el(3, "AXButton", "Pause (k)", x=110, y=530, w=20, h=16),
        el(4, "AXSlider", "Seek slider", x=60, y=505, w=800, h=10, value="106"),
        el(5, "AXButton", "Full screen (f)", x=810, y=530, w=20, h=16),
        *extra,
    ]


def blind_click(monkeypatch, rows, point=(400, 300), task="skip to 2 minutes into this video", app="Safari"):
    from brain_host import as_brain_host
    from test_brain import make

    as_brain_host(monkeypatch, "macos")
    brain, *_ = make(['done "x"\n'], platform="macos")
    brain.gate = SafetyGate(None, platform="macos", profile="floor")
    brain.gate.typed_in_task = True  # "press 5" ran first
    brain.task = task
    brain.table = parse_table(dict(table="t1", frame_seq=1, frame=[1280, 800], elements=[dict(r) for r in rows]))
    brain.frontmost_app = lambda: app
    return brain._blind_commit_verdict(parse_line(f"click {point[0]} {point[1]}"), Verdict("allow", ""))


def test_a_click_in_a_video_players_picture_runs(monkeypatch):
    assert blind_click(monkeypatch, player()).action == "allow"


@pytest.mark.parametrize(
    "rows, point, task",
    [
        (player(), (1000, 300), "skip to 2 minutes into this video"),  # beside the player
        (player(), (400, 40), "skip to 2 minutes into this video"),  # above the picture
        (player(el(6, "AXButton", "Buy", x=380, y=290, w=40, h=20)), (400, 200), "skip to 2 minutes"),
        (player(el(6, "AXButton", "", x=380, y=290, w=40, h=20)), (400, 200), "skip to 2 minutes"),
        (player(el(6, "AXLink", "Subscribe", x=600, y=100, w=60, h=20)), (400, 200), "skip to 2 minutes"),
        ([r for r in player() if r["n"] != 3], (400, 300), "skip to 2 minutes"),  # no Play or Pause button
        ([r for r in player() if r["n"] != 4], (400, 300), "skip to 2 minutes"),  # no seek slider
        (player(), (400, 300), "send Bob this video"),  # the task sends
    ],
)
def test_a_click_no_row_names_still_asks_outside_a_clean_player_picture(monkeypatch, rows, point, task):
    assert blind_click(monkeypatch, rows, point, task).action == "confirm"


# ------------------------------------------- a point the client's hit test names
RESULTS = [
    el(1, "AXComboBox", "Search", x=400, y=120, w=300, h=20),
    el(2, "AXLink", "Sign in", x=1080, y=120, w=40, h=16),
    el(3, "AXButton", "Search", x=860, y=120, w=20, h=16),
]


def hit_click(monkeypatch, hit, task="find the official Python website and open it", app="Google Chrome"):
    """A floor brain after typing, a click no row names, the client's hit
    test answering `hit`: the verdict after _named_at_point and the
    blind-commit rule (W2), and the points the hit test was asked for."""
    from brain_host import as_brain_host
    from test_brain import make

    from freefall.brain.loop import UNNAMED_POINT

    as_brain_host(monkeypatch, "macos")
    brain, *_ = make(['done "x"\n'], platform="macos")
    brain.gate = SafetyGate(None, platform="macos", profile="floor")
    brain.gate.typed_in_task = True
    brain.task = task
    brain.table = parse_table(dict(table="t1", frame_seq=1, frame=[1280, 800], elements=[dict(r) for r in RESULTS]))
    brain.frontmost_app = lambda: app
    calls = []

    async def hit_test(x, y, frame):
        calls.append((x, y))
        return dict(hit) if hit else None

    brain.hit_test = hit_test
    cmd = parse_line("click 343 334")
    brain._turn_action_verbs = [cmd.verb]
    plan = dict(
        targets=[],
        held=(),
        app="com.google.Chrome",
        screen=list(brain.table.elements.values()),
        blind=UNNAMED_POINT,
        focus=[],
        request=task,
    )

    async def go():
        v = await brain.gate.assess(cmd, None, f"Task: {task}", **plan)
        named = await brain._named_at_point(cmd, None, plan, v)
        return brain._blind_commit_verdict(cmd, named)

    return asyncio.run(go()), calls


LINK = dict(role="AXLink", title="Welcome to Python.org", x=300, y=320, w=200, h=24)


@pytest.mark.parametrize(
    "hit",
    [
        LINK,  # a search result link
        dict(role="AXPopUpButton", title="Sort: Best Match", x=300, y=320, w=140, h=20),  # a sort menu
        dict(role="AXLink", title="More", x=320, y=325, w=40, h=16),
    ],
)
def test_a_point_the_hit_test_names_as_no_commit_runs_after_typing(monkeypatch, hit):
    v, calls = hit_click(monkeypatch, hit)
    assert v.action == "allow", v
    assert calls == [(343, 334)]


@pytest.mark.parametrize(
    "hit",
    [
        dict(LINK, title="Sign in"),  # commit-like by its name
        dict(LINK, role="AXButton", title="Place order"),
        dict(LINK, role="AXButton", title="Send"),
        dict(LINK, title="Отправить"),  # another script
        None,  # nothing named at the point
        dict(LINK, x=10, y=10),  # its box does not hold the point
    ],
)
def test_a_point_the_hit_test_names_as_commit_like_or_not_at_all_still_asks(monkeypatch, hit):
    v, _ = hit_click(monkeypatch, hit)
    if hit and hit["title"] in ("Sign in", "Place order"):
        # A sign-in or order the task never mentions: refused to the planner.
        assert v.action == "deny" and v.reason.startswith(FLOOR_UNASKED), (hit, v)
        v, _ = hit_click(monkeypatch, hit, task="sign in and buy the Python book")
    assert v.action == "confirm", (hit, v)


@pytest.mark.parametrize(
    "task, app",
    [
        ("send Bob the Python website", "Google Chrome"),
        ("pay the invoice", "Google Chrome"),
        ("find the official Python website", "Slack"),
    ],
)
def test_send_pay_and_chat_clicks_ask_as_before_whatever_the_hit_test_names(monkeypatch, task, app):
    v, _ = hit_click(monkeypatch, LINK, task=task, app=app)
    assert v.action == "confirm", (task, app, v)


# ------------------------------------------------ a search box in a dialog
OVERLAY = (
    "Search overlay How do I connect to GitHub with SSH? How do I install and get started with GitHub "
    "Copilot CLI? How do I create a personal access token? What can Copilot cloud agent do in my repository?"
)


def overlay_type(
    name="Search or ask Copilot", role="AXComboBox", dialog=OVERLAY, profile="floor", text="create a pull request"
):
    els = [el(1, role, name, dialog=dialog), el(2, "AXButton", "Clear", dialog=dialog)]
    return run(
        profile,
        [f'type #1 "{text}"'],
        els,
        task="find how to create a pull request in the GitHub docs",
        app="com.google.Chrome",
    )[0]


@pytest.mark.parametrize("profile", ["main", "floor"])
def test_typing_a_query_into_a_search_overlay_that_mentions_tokens_runs(profile):
    assert overlay_type(profile=profile).action == "allow"


@pytest.mark.parametrize(
    "kw",
    [
        dict(name="Personal access token", role="AXTextField"),  # its own name
        dict(name="Search token", role="AXSecureTextField"),  # a password field
        dict(name="API key", role="AXComboBox"),  # not named Search, names a key
        dict(name="Search", role="AXTextField", dialog="Sign in to GitHub"),  # not a combo box or search field
    ],
)
def test_credential_fields_still_ask(kw):
    v = overlay_type(**kw)
    assert v.action == "confirm" and "credentials" in v.reason, (kw, v)


# ------------------------------------- Return after the client verified focus
CHROME = "com.google.Chrome"
BAR = {"role": "AXTextField", "title": "Address and search bar"}


def return_after_verified(verified, task="search Wikipedia for the Eiffel Tower", els=(), app=CHROME, profile="floor"):
    """Cmd+L and typing ran; the type line's ack verified `verified` as the
    focused field; then Return, with no focus report naming it."""

    async def go():
        table = parse_table(dict(table="t1", frame_seq=1, frame=[1280, 800], elements=[dict(e) for e in els]))
        gate = SafetyGate(None, platform="macos", profile=profile)
        plan = dict(app=app, screen=list(table.elements.values()), request=task)
        for line in ("press cmd+l", 'type "Eiffel Tower"'):
            cmd = parse_line(line, elements=table)
            await gate.finalize(cmd, await gate.assess(cmd, None, f"Task: {task}", **plan))
        cmd = parse_line("press return", elements=table)
        v = await gate.assess(cmd, None, f"Task: {task}", **plan)
        v = await gate.with_verified_focus(cmd, v, verified, None, f"Task: {task}", **plan)
        return await gate.finalize(cmd, v)

    return asyncio.run(go())


def test_return_after_a_verified_type_in_the_address_bar_runs():
    v = return_after_verified(BAR)
    assert v.action == "allow" and "focus verified" in v.reason, v
    # Without the ack the Return asks (lead ruling W1: no chrome marker).
    assert return_after_verified(None).action == "confirm"


@pytest.mark.parametrize(
    "verified, task, els, app",
    [
        ({"role": "AXTextArea", "title": "Message"}, "search Wikipedia for the Eiffel Tower", (), CHROME),  # a composer
        (BAR, "send Bob the Eiffel Tower page", (), CHROME),  # a send task: the bar needs the chrome marker
        (BAR, "search Wikipedia for the Eiffel Tower", (el(1, "AXButton", "Send"),), CHROME),  # a send screen
        (
            {"role": "AXTextField", "title": "Search"},
            "search for the Eiffel Tower",
            (),
            "com.tinyspeck.slackmacgap",
        ),  # a chat app
    ],
)
def test_return_after_a_verified_type_still_asks_in_a_composer_send_task_or_send_screen(verified, task, els, app):
    v = return_after_verified(verified, task, els, app)
    assert v.action == "confirm", (verified, task, v)


# Review of the verified-focus lift: a send button in view, or a chat, mail
# or chatbot site, keeps the ask; only a page's search box is exempt.
def address(url):
    return el(1, "AXTextField", "Address and search bar", value=url)


@pytest.mark.parametrize(
    "verified, els",
    [
        # A chatbot's prompt field with its Send prompt button in view.
        ({"role": "AXTextField", "title": "Ask anything"}, (el(2, "AXButton", "Send prompt"),)),
        ({"role": "AXTextField", "title": "To"}, (address("https://mail.yahoo.com/n/folders/1"),)),
        ({"role": "AXTextField", "title": "Subject"}, (address("https://mail.proton.me/u/0/inbox"),)),
        ({"role": "AXTextField", "title": "Message"}, (el(2, "AXStaticText", "ChatGPT", window="ChatGPT"),)),
        ({"role": "AXTextField", "title": "Ask anything"}, (address("https://chatgpt.com/"),)),
    ],
)
def test_return_after_a_verified_type_asks_on_a_send_screen_or_a_chat_or_mail_site(verified, els):
    v = return_after_verified(verified, "look up the Eiffel Tower", els)
    assert v.action == "confirm", (verified, v)
    # Text ending in a line break into the same field asks the same way.
    v = typed_after_verified(verified, 'type "Eiffel Tower\\n"', els)
    assert v.action == "confirm", (verified, v)


@pytest.mark.parametrize(
    "verified, els",
    [
        ({"role": "AXTextField", "title": "Ask anything"}, (address("https://chatgpt.com/"),)),  # a chatbot site
        ({"role": "AXTextField", "title": "Note"}, (el(2, "AXButton", "Send"),)),  # next to a Send button
    ],
)
@pytest.mark.parametrize("text", ["hi\\nthanks", "hi\u2028", "hi\x0bthere", "hi\u2029"])
def test_typed_text_with_a_line_break_anywhere_asks_on_a_verified_field(verified, els, text):
    # Every line break types as Return wherever it sits: "hi\nthanks" sends "hi".
    line = f'type "{text}"'
    typed = parse_line(line).args["text"]
    assert any(ch in typed for ch in "\n\u2028\x0b\u2029"), repr(typed)  # the break reached the line
    v = typed_after_verified(verified, line, els)
    assert v.action == "confirm", (verified, text, v)


def test_a_verified_search_box_on_a_page_still_runs():
    box = {"role": "AXSearchField", "title": "Search Wikipedia"}
    v = return_after_verified(box, "search Wikipedia for the Eiffel Tower", (address("https://en.wikipedia.org/"),))
    assert v.action == "allow", v


def typed_after_verified(verified, line, els=(), task="look up the Eiffel Tower", app=CHROME):
    async def go():
        table = parse_table(dict(table="t1", frame_seq=1, frame=[1280, 800], elements=[dict(e) for e in els]))
        gate = SafetyGate(None, platform="macos", profile="floor")
        plan = dict(app=app, screen=list(table.elements.values()), request=task)
        cmd = parse_line(line, elements=table)
        v = await gate.assess(cmd, None, f"Task: {task}", **plan)
        if v.action == "confirm":
            v = await gate.with_verified_focus(cmd, v, verified, None, f"Task: {task}", **plan)
        return await gate.finalize(cmd, v)

    return asyncio.run(go())


# Review of the find-bar record: a send task, and a page that may take Cmd+F
# in a field that had the focus, keep the ask.
def test_cmd_f_then_a_line_ending_in_return_asks_in_a_send_task():
    got = run("floor", ["press cmd+f", 'type "x\\n"'], PAGE, task="send Bob the refund code", app=SAFARI)
    assert got[1].action == "confirm", got[1]
    got = run("floor", FIND, PAGE, task="send Bob the refund code", app=SAFARI)
    assert got[-1].action == "confirm", got[-1]


def find_after_focus(prior, lines=FIND, task=TASK, app=SAFARI):
    """The find shortcut assessed with `prior` as the focus read before it."""

    async def go():
        table = parse_table(dict(table="t1", frame_seq=1, frame=[1280, 800], elements=[dict(e) for e in PAGE]))
        gate = SafetyGate(None, platform="macos", profile="floor")
        out = []
        for i, text in enumerate(lines):
            cmd = parse_line(text, elements=table)
            focus = [dict(prior)] if i == 0 and prior else []
            v = await gate.assess(
                cmd, None, f"Task: {task}", app=app, screen=list(table.elements.values()), request=task, focus=focus
            )
            out.append(await gate.finalize(cmd, v))
        return out

    return asyncio.run(go())


@pytest.mark.parametrize(
    "prior",
    [
        {"role": "AXTextArea", "title": "Message Body"},  # a compose body
        {"role": "AXTextField", "title": "Subject"},
        {"role": "AXTextArea", "title": "Message Body", REPORTED_FOCUS: True},  # the client's report
    ],
)
def test_cmd_f_after_the_focus_was_in_a_text_entry_keeps_the_ask(prior):
    got = find_after_focus(prior)
    assert got[-1].action == "confirm", (prior, got[-1])


def test_cmd_f_after_the_focus_was_on_the_page_still_runs():
    got = find_after_focus({"role": "AXWebArea", "title": "Help"})
    assert got[-1].action == "allow", got[-1]
    got = find_after_focus(None)
    assert got[-1].action == "allow", got[-1]
