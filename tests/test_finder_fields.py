"""Drive keys Finder cannot use as the planner means are refused, with feedback.

Live Finder runs (move a file, rename a file) failed on three shapes:
- A second click on the name of a selected file started Finder's rename, so
  cmd+c copied the name's text, not the file, and the paste put nothing.
- The rename field selects only the name before the extension: typing the
  full name with ".txt" and pressing Return made a name with the extension
  twice.
- Go to Folder was given a path relative to the window ("Documents/Reports"),
  which Finder does not resolve: Return did nothing, again and again.
The Mac client names the field focus went to in a line's observed.focus_name
(ShrinkToFit Text Field: the rename field; PathTextField: Go to Folder). The
brain keeps the last one while Finder is in front, clears it on any line that
may move focus without naming a field, and refuses only: copy, cut or paste
while renaming, Return after a name typed with its extension straight into
the rename field, and a path that is not a full one in Go to Folder.
Also, in a task that names or renames something, cmd+a while a fresh report
says Finder's file view has focus (no name field open): it would select every
file, and Return then opens no name field while more than one is selected.

No TCP, model or OS input: real WebSocket frames against a fake planner.
"""

import asyncio
import json

import pytest

from brain_host import as_brain_host
from test_background_recovery import planner
from test_server import client, frame, send

RENAME = "ShrinkToFit Text Field"
PATH = "PathTextField"
LIST = dict(role="AXOutline", title="list view")
FIELD = dict(role="AXTextField", title="")


async def next_line(ws, asks=None):
    """The next line sent. A gate ask on the way is answered yes (the user
    said yes), so the line reaches the Finder check, which runs after the gate."""
    while True:
        event = json.loads(await ws.recv())
        if event["type"] == "computer.commands":
            return event["data"]["cmds"][0]
        if event["type"] == "confirm.request":
            if asks is not None:
                asks.append(event["data"].get("summary"))
            await send(ws, "confirm.reply", confirm_id=event["data"]["confirm_id"], approved=True)


def drive(monkeypatch, turns, replies, bundle="com.apple.finder", app="Finder", task="tidy the files in Finder"):
    """Run a Drive task whose planner writes `turns`. `replies` gives, for the
    sent lines in order, (observed, ax_focus): after each line the client
    reports `app` in front with that focus read after it, then acks with that
    observed. Lines past the list get ({}, LIST). Returns the lines sent (up to
    the first done) and the planner's prompts."""
    as_brain_host(monkeypatch, "macos")
    seen = []
    planner(monkeypatch, turns, seen)

    async def run():
        lines = []
        async with client("drive", platform="macos", drive_consent=True) as (ws, s):
            s.cfg.provider = "openrouter:test/planner"
            s.cfg.max_turns = 5
            await send(ws, "client.state", held=[], frontmost_app=app, frontmost_bundle=bundle)
            await send(ws, "input.text.append", text=task)
            seq = 17
            deadline = asyncio.get_running_loop().time() + 20
            while asyncio.get_running_loop().time() < deadline:
                try:
                    c = await asyncio.wait_for(next_line(ws), 2.0)
                except asyncio.TimeoutError:
                    seq += 1  # the next turn plans on a newer frame
                    await ws.send(frame(seq=seq, color="gray"))
                    await send(ws, "media.frame.meta", seq=seq, display=7)
                    continue
                lines.append(c["line"])
                observed, focus = replies[len(lines) - 1] if len(lines) <= len(replies) else ({}, LIST)
                if focus is not None:
                    await send(
                        ws,
                        "client.state",
                        held=[],
                        frontmost_app=app,
                        frontmost_bundle=bundle,
                        ax_focus=dict(focus, after_cmd=c["cmd_id"]),
                    )
                result = dict(cmd_id=c["cmd_id"], at=1, ok=True)
                if observed:
                    result["observed"] = observed
                await send(ws, "computer.command.results", results=[result])
                if c["line"].startswith("done"):
                    return lines
            return lines + ["(no done in 20 s)"]

    return asyncio.run(run()), seen


def refused(seen, text):
    return any(text in turn[1] for turn in seen[1:])


@pytest.mark.usefixtures("unnamed_points_run")
def test_copy_after_a_click_that_started_a_rename_is_refused(monkeypatch):
    # The click on the selected file's name opened the rename field (the
    # client names it): cmd+c would copy the name's text, not the file.
    lines, seen = drive(
        monkeypatch,
        [["click 10 10", "press cmd+c"], ['done "stopped"']],
        [(dict(focus_name=RENAME, focus_role="AXTextField", focus_editable="true"), FIELD)],
    )
    assert lines == ["click 10 10", 'done "stopped"'], lines
    assert refused(seen, "press cmd+c did not run: Finder is renaming a file"), seen


@pytest.mark.usefixtures("unnamed_points_run")
def test_copy_while_the_fresh_report_is_a_text_field_in_finder_is_refused(monkeypatch):
    # Finder starts the rename a moment after the click, so the click names no
    # field; the fresh report after it shows a text field in Finder.
    lines, seen = drive(monkeypatch, [["click 10 10", "press cmd+option+v"], ['done "stopped"']], [({}, FIELD)])
    assert lines == ["click 10 10", 'done "stopped"'], lines
    assert refused(seen, "press cmd+option+v did not run: Finder is renaming a file"), seen


@pytest.mark.usefixtures("unnamed_points_run")
def test_copy_with_the_file_list_focused_runs(monkeypatch):
    lines, _ = drive(monkeypatch, [["click 10 10", "press cmd+c", 'done "copied"']], [({}, LIST)])
    assert lines == ["click 10 10", "press cmd+c", 'done "copied"'], lines


@pytest.mark.usefixtures("unnamed_points_run")
@pytest.mark.parametrize("name", ["q4-final.txt", "final-report.txt"])
def test_return_after_a_name_typed_with_its_extension_into_the_rename_field_is_refused(monkeypatch, name):
    # The click opened the rename field, which selects the name before ".txt":
    # the typed name now ends in ".txt.txt", and Return would commit it.
    lines, seen = drive(
        monkeypatch,
        [["click 30 30", f'type "{name}"', "press return"], ['done "stopped"']],
        [(dict(focus_name=RENAME, focus_changed="true"), FIELD), (dict(focus_name=RENAME), FIELD)],
    )
    assert lines == ["click 30 30", f'type "{name}"', 'done "stopped"'], lines
    assert refused(
        seen, "press return did not run: Finder's rename field selected only the name before the extension"
    ), seen


@pytest.mark.usefixtures("unnamed_points_run")
def test_after_select_all_the_full_name_is_committed(monkeypatch):
    lines, _ = drive(
        monkeypatch,
        [["click 30 30", "press cmd+a", 'type "q4-final.txt"', "press return", 'done "renamed"']],
        [(dict(focus_name=RENAME, focus_changed="true"), FIELD), ({}, FIELD), (dict(focus_name=RENAME), FIELD)],
    )
    assert lines == ["click 30 30", "press cmd+a", 'type "q4-final.txt"', "press return", 'done "renamed"'], lines


@pytest.mark.usefixtures("unnamed_points_run")
def test_a_name_without_an_extension_is_committed(monkeypatch):
    lines, _ = drive(
        monkeypatch,
        [["click 30 30", 'type "q4-final"', "press return", 'done "renamed"']],
        [(dict(focus_name=RENAME, focus_changed="true"), FIELD), (dict(focus_name=RENAME), FIELD)],
    )
    assert lines == ["click 30 30", 'type "q4-final"', "press return", 'done "renamed"'], lines


@pytest.mark.usefixtures("unnamed_points_run")
def test_a_relative_path_in_go_to_folder_is_refused_a_full_one_runs(monkeypatch):
    lines, seen = drive(
        monkeypatch,
        [["press cmd+shift+g", 'type "Documents/Reports"'], ['type "~/Documents/Reports"', 'done "typed"']],
        [(dict(focus_name=PATH, focus_changed="true"), FIELD), (dict(focus_name=PATH), FIELD)],
    )
    assert lines == ["press cmd+shift+g", 'type "~/Documents/Reports"', 'done "typed"'], lines
    assert refused(seen, 'type "Documents/Reports" did not run: Go to Folder needs a full path'), seen


@pytest.mark.usefixtures("unnamed_points_run")
def test_paste_into_go_to_folder_is_not_taken_for_a_rename(monkeypatch):
    lines, _ = drive(
        monkeypatch,
        [["press cmd+shift+g", "press cmd+v", 'done "pasted"']],
        [(dict(focus_name=PATH, focus_changed="true"), FIELD), ({}, FIELD)],
    )
    assert lines == ["press cmd+shift+g", "press cmd+v", 'done "pasted"'], lines


@pytest.mark.usefixtures("unnamed_points_run")
def test_escape_clears_the_rename_field(monkeypatch):
    # The doubled name was typed, then Escape ended the rename (no field
    # named): a later Return is not checked against a rename that is over.
    lines, _ = drive(
        monkeypatch,
        [["click 30 30", 'type "q4-final.txt"', "press escape", "press return", 'done "ok"']],
        [(dict(focus_name=RENAME, focus_changed="true"), FIELD), (dict(focus_name=RENAME), FIELD), ({}, FIELD)],
    )
    assert lines == ["click 30 30", 'type "q4-final.txt"', "press escape", "press return", 'done "ok"'], lines


@pytest.mark.usefixtures("unnamed_points_run")
def test_a_refused_return_keeps_the_doubled_name_so_return_again_is_refused(monkeypatch):
    lines, seen = drive(
        monkeypatch,
        [["click 30 30", 'type "q4-final.txt"', "press return"], ["press return"], ['done "stopped"']],
        [(dict(focus_name=RENAME, focus_changed="true"), FIELD), (dict(focus_name=RENAME), FIELD)],
    )
    assert lines == ["click 30 30", 'type "q4-final.txt"', 'done "stopped"'], lines
    assert sum("selected only the name before the extension" in turn[1] for turn in seen[1:]) >= 2, seen


@pytest.mark.usefixtures("unnamed_points_run")
def test_other_apps_are_not_checked(monkeypatch):
    lines, _ = drive(
        monkeypatch,
        [["click 30 30", 'type "q4-final.txt"', "press cmd+c", 'done "typed"']],
        [(dict(focus_name=RENAME), FIELD), (dict(focus_name=RENAME), FIELD)],
        bundle="com.apple.TextEdit",
        app="TextEdit",
    )
    assert lines == ["click 30 30", 'type "q4-final.txt"', "press cmd+c", 'done "typed"'], lines


RENAME_TASK = "Rename q4-draft.txt in Documents/Reports to q4-final.txt"
ICONS = dict(role="AXList", title="icon view")


@pytest.mark.usefixtures("unnamed_points_run")
@pytest.mark.parametrize("view", [ICONS, LIST, dict(role="AXBrowser", title="column view")])
def test_select_all_in_the_file_view_of_a_rename_task_is_refused(monkeypatch, view):
    # The click selected the file; no name field opened (the fresh report is
    # the file view): cmd+a would select every file in the folder.
    lines, seen = drive(
        monkeypatch,
        [["click 30 30", "press cmd+a", 'type "q4-final.txt"', "press return"], ['done "stopped"']],
        [({}, view)],
        task=RENAME_TASK,
    )
    assert lines == ["click 30 30", 'done "stopped"'], lines
    assert refused(seen, "press cmd+a did not run: focus is Finder's file list, not a name field"), seen


@pytest.mark.usefixtures("unnamed_points_run")
def test_select_all_after_return_opened_the_name_field_runs(monkeypatch):
    lines, _ = drive(
        monkeypatch,
        [["click 30 30", "press return", "press cmd+a", 'type "q4-final.txt"', "press return", 'done "renamed"']],
        [
            ({}, ICONS),
            (dict(focus_name=RENAME, focus_changed="true"), FIELD),
            ({}, FIELD),
            (dict(focus_name=RENAME), FIELD),
        ],
        task=RENAME_TASK,
    )
    assert lines[:5] == ["click 30 30", "press return", "press cmd+a", 'type "q4-final.txt"', "press return"], lines


@pytest.mark.usefixtures("unnamed_points_run")
def test_select_all_files_in_a_task_that_names_nothing_runs(monkeypatch):
    lines, _ = drive(
        monkeypatch,
        [["click 30 30", "press cmd+a", "press cmd+c", 'done "copied"']],
        [({}, ICONS), ({}, ICONS)],
        task="Copy every file in Documents/Reports",
    )
    assert lines == ["click 30 30", "press cmd+a", "press cmd+c", 'done "copied"'], lines


@pytest.mark.usefixtures("unnamed_points_run")
def test_no_change_after_return_or_a_click_in_a_finder_rename_task_says_how_to_open_the_name_field(monkeypatch):
    _, seen = drive(
        monkeypatch,
        [["press return"], ["click 30 30"], ['done "stopped"']],
        [({}, ICONS), ({}, ICONS)],
        task=RENAME_TASK,
    )
    assert refused(seen, "Return opens a file's name field only when that one file alone is selected"), [
        ln for turn in seen[1:] for ln in turn[1].splitlines() if ln.startswith(("Feedback", "Confirmed"))
    ]
    assert refused(seen, "a press or click on a file only selects it: to rename it, press return next"), seen


@pytest.mark.usefixtures("unnamed_points_run")
def test_no_change_hints_stay_as_before_in_a_task_that_names_nothing(monkeypatch):
    _, seen = drive(monkeypatch, [["press return"], ["click 30 30"], ['done "stopped"']], [({}, ICONS), ({}, ICONS)])
    assert not refused(seen, "In Finder, Return opens"), seen
    assert not refused(seen, "only selects it"), seen


@pytest.mark.usefixtures("unnamed_points_run")
@pytest.mark.parametrize(
    "task",
    [
        "put all the files on the Desktop into a new folder called Old",
        "Rename both files in Reports",
        "select every file in Reports and move them into a new folder named Q4",
    ],
)
def test_select_all_in_a_task_about_more_than_one_file_runs(monkeypatch, task):
    lines, _ = drive(
        monkeypatch, [["click 30 30", "press cmd+a", 'done "selected"']], [({}, ICONS), ({}, ICONS)], task=task
    )
    assert lines == ["click 30 30", "press cmd+a", 'done "selected"'], lines
