"""Offline AT-SPI role filtering. No desktop queries."""

import unittest
from unittest.mock import Mock

from accessibility import A, matches


class Fields(unittest.TestCase):
    def test_scope(self):
        obj = Mock()
        obj.get_state_set.return_value.contains.return_value = True
        obj.get_name.return_value = "Search library"
        self.assertFalse(matches(obj, A.Role.ENTRY, "library search", True))
        self.assertTrue(matches(obj, A.Role.ENTRY, "search library", True))
        self.assertTrue(matches(obj, A.Role.PUSH_BUTTON, "Search library", False))
        self.assertFalse(matches(obj, A.Role.ENTRY, "Search", True))
        self.assertFalse(matches(obj, A.Role.PASSWORD_TEXT, "Search library", True))
        self.assertFalse(matches(obj, A.Role.PUSH_BUTTON, "Search library", True))
        self.assertFalse(matches(obj, A.Role.ENTRY, "Search library", False))
        obj.get_name.return_value = "検索"
        self.assertTrue(matches(obj, A.Role.TEXT, "検索", True))
        for missing in (A.StateType.VISIBLE, A.StateType.ENABLED, A.StateType.SHOWING, A.StateType.EDITABLE):
            obj.get_state_set.return_value.contains.side_effect = lambda state, missing=missing: state != missing
            self.assertFalse(matches(obj, A.Role.ENTRY, "検索", True))
