"""Planner prompt lines: a mail body is reached by tab from the Subject field, not a
pixel click; a video is moved to a time by keys with the player focused, never by a
click on its progress bar; text is copied by selection and cmd+c, never as a picture
of a region; a Finder file is moved by cmd+c, then cmd+option+v in the target folder."""

from freefall.brain.prompt import system_prompt
from freefall.commands import parse_line


def test_a_mail_body_is_reached_by_tab_from_the_subject():
    p = system_prompt(platform="macos", app_client=True)
    assert "the message body is often not in the element list" in p and "focus the Subject field and press tab" in p
    assert "in the same reply as the To and Subject lines" in p
    assert "Never click a point in the window to reach it, even where it looks empty" in p
    # mail-002: rows of the message list behind the compose window sat at the
    # clicked point, the click went to the gate and was held as a possible Send.
    assert "rows of the window behind can sit at that point" in p


def test_a_listed_mail_body_is_typed_by_its_number_only_with_an_element_list():
    with_list = system_prompt(platform="macos", app_client=True, elements=True)
    listed = 'when the list shows the body (textarea "message body"), type the message with type #N "text" on it'
    assert listed in with_list
    assert "When it does not, focus #N on the Subject field, press tab, then type" in with_list
    assert "Never a click on the body." in with_list
    assert 'textarea "message body"' not in system_prompt(platform="macos", app_client=True)


def test_a_video_is_moved_by_keys():
    p = system_prompt(platform="macos", app_client=True)
    assert "To move a video to a time, use keys, not clicks, with the player focused, not a text field" in p
    assert "press l (10 seconds forward)" in p
    assert "Never compute a point on the progress bar." in p


def test_text_is_copied_by_selection_never_as_a_region():
    p = system_prompt(platform="macos", app_client=True)
    assert "To copy text, select it and press cmd+c, never copy a region: copy X Y W H puts a picture" in p
    assert "a paste gives an image, never the text" in p
    assert "never inspect a window behind it" in p
    assert "as a picture, never as text; to copy text, select it and press cmd+c" in p


def test_the_copy_text_line_is_only_where_the_copy_command_is():
    assert "To copy text, select it" not in system_prompt(platform="macos")


def test_a_finder_file_is_moved_by_copy_then_move_paste():
    p = system_prompt(platform="macos", app_client=True)
    assert "In Finder, cmd+x does nothing to a file." in p
    assert "press cmd+c, go to the target folder, then press cmd+option+v" in p
    assert "In Finder, cmd+x" not in system_prompt(platform="macos")
    assert "a click on the name of a selected file starts a rename (click an empty part of the window to leave it)" in p
    finder = next(ln for ln in p.splitlines() if ln.startswith("- In Finder, cmd+x"))
    assert "escape" not in finder.lower()  # Escape throws away a new Calendar event


def test_a_finder_move_selects_by_number_and_checks_the_folder_before_the_paste():
    # finder-004: a click on the name started a rename, a remembered sidebar
    # point opened the wrong folder and the paste went into Downloads, and
    # `drag #14 #59` was rejected.
    p = system_prompt(platform="macos", app_client=True, elements=True)
    assert "Select the file with press #N on its own entry in the element list, not a click on its name" in p
    assert "press #N on its sidebar entry, the number from this turn's list" in p
    assert "paste only once the list shows that folder's files, and then press cmd+option+v at once" in p
    # One run reached Documents, went back, saw the file still in Downloads
    # and copied it again until the turns ran out.
    assert "the file stays in its old folder until that paste moves it" in p
    assert "drag takes screen points (drag X1 Y1 X2 Y2), never #N." in p
    assert parse_line("drag 478 191 264 338").verb == "drag"


def test_a_finder_move_without_an_element_list_names_no_element_number():
    from freefall.brain.prompt import _MAC_OPEN_LINES, FINDER_WITHOUT_ELEMENTS

    assert all(numbered in _MAC_OPEN_LINES for numbered, _ in FINDER_WITHOUT_ELEMENTS)
    p = system_prompt(platform="macos", app_client=True)
    finder = next(ln for ln in p.splitlines() if ln.startswith("- In Finder, cmd+x"))
    assert "#N" not in finder and "element list" not in finder
    assert "Select the file by a click on its icon, not on its name" in finder
    assert 'Go to the target folder with open "Documents" or a click on its sidebar entry' in finder
    assert "and then press cmd+option+v at once: the file stays in its old folder" in finder
    assert "drag takes screen points (drag X1 Y1 X2 Y2)." in finder


def test_another_window_of_the_app_is_reached_by_cmd_grave():
    p = system_prompt(platform="macos", app_client=True)
    assert "To reach another window of the same app, press cmd+grave (cmd and the ` key)" in p
    assert "search the menus with cmd+shift+/ for the window's name" in p
    assert "press cmd+grave" not in system_prompt(platform="macos")


def test_the_taught_window_key_parses_to_cmd_and_backtick():
    # A trailing backtick is stripped from a line, so the prompt teaches the key's name.
    c = parse_line("press cmd+grave")
    assert c.verb == "press" and c.args["keys"] == ["cmd", "`"]


def test_notes_text_is_added_at_the_end_not_over_a_select_all():
    p = system_prompt(platform="macos", app_client=True)
    assert "In Notes, cmd+a selects the whole note: to add text, press cmd+down" in p
    assert "Never press cmd+a before typing into a note unless the task asks to replace all of it." in p


def test_a_video_result_is_long_enough_for_the_time_asked():
    p = system_prompt(platform="macos", app_client=True)
    assert "pick a result whose length, shown on its thumbnail, is longer than that time" in p
    assert "In Notes, cmd+a" not in system_prompt(platform="macos")


def test_the_volume_is_the_output_volume_slider():
    # real-046: the model dragged the Alert volume slider.
    p = system_prompt(platform="macos", app_client=True)
    assert "set the volume with the Output volume slider in System Settings > Sound" in p
    assert "never the Alert volume slider" in p


def test_do_not_disturb_goes_through_the_control_center_focus_list():
    # real-401: the Focus page in System Settings has no on switch, and a second click on the
    # Focus tile, planned on a picture taken before its list drew, closed Control Center.
    p = system_prompt(platform="macos", app_client=True)
    assert 'click the Focus tile, then click "Do Not Disturb" in the Focus list' in p
    assert "System Settings > Focus only sets a Focus up." in p
    assert "write wait 500, never click the tile again" in p
