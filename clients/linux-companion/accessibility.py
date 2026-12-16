"""Optional local exact-name lookup. Return only role and geometry for matches."""

import json
import sys

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi as A  # noqa: E402


def matches(obj, role, label, field):
    states = obj.get_state_set()
    if not all(states.contains(state) for state in (A.StateType.SHOWING, A.StateType.ENABLED)):
        return False
    if field:
        if (
            not states.contains(A.StateType.VISIBLE)
            or role not in (A.Role.ENTRY, A.Role.TEXT)
            or not states.contains(A.StateType.EDITABLE)
        ):
            return False
    elif role not in (
        A.Role.PUSH_BUTTON,
        A.Role.CHECK_BOX,
        A.Role.RADIO_BUTTON,
        A.Role.PAGE_TAB,
        A.Role.MENU_ITEM,
        A.Role.LINK,
    ):
        return False
    name = (obj.get_name() or "").strip().casefold()
    return bool(name) and name == label.casefold()


def targets(pid, label, field=False):
    desktop = A.get_desktop(0)
    stack = []
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if app.get_process_id() != pid:
            continue
        for j in range(app.get_child_count()):
            window = app.get_child_at_index(j)
            if window.get_state_set().contains(A.StateType.ACTIVE):
                stack.append(window)
    if len(stack) != 1:
        return []
    result = []
    for _ in range(512):
        if not stack:
            return result
        obj = stack.pop()
        role = obj.get_role()
        if role == A.Role.PASSWORD_TEXT or obj.get_process_id() != pid:
            continue
        if matches(obj, role, label, field):
            rect = obj.get_extents(A.CoordType.SCREEN)
            if rect.width > 0 and rect.height > 0:
                result.append([int(role), rect.x, rect.y, rect.width, rect.height])
        count = obj.get_child_count()
        if count + len(stack) > 512:
            return []
        stack.extend(obj.get_child_at_index(i) for i in range(count))
    return []


if __name__ == "__main__":
    print(json.dumps(targets(int(sys.argv[1]), sys.stdin.read(), sys.argv[2:] == ["field"])))
