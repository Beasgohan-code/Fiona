"""Bot DM command coverage: the private menu must never advertise a dead command.

Incident context: the DM menu listed /play, /queue and /lyrics and /lang
while their only handlers were group-gated (or nonexistent), so tapping them
in a DM produced silence. These tests pin:
- the private menu carries no voice-chat-only entries,
- /lyrics and /lang have real private handlers (DM twins),
- the DM language panel never renders the group-branded body.
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNIFIED = (ROOT / "unified_commands.py").read_text(encoding="utf-8")
LYRICS = (ROOT / "music/AoiMusic/plugins/bot/lyrics.py").read_text(encoding="utf-8")
LANGUAGES = (ROOT / "music/AoiMusic/plugins/tools/languages.py").read_text(encoding="utf-8")


def _private_names():
    import ast

    tree = ast.parse(UNIFIED)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "PRIVATE_COMMANDS":
                    return [ast.literal_eval(el)[0] for el in node.value.elts]
    raise AssertionError("PRIVATE_COMMANDS not found")


def _group_names():
    import ast

    tree = ast.parse(UNIFIED)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "GROUP_COMMANDS":
                    return [ast.literal_eval(el)[0] for el in node.value.elts]
    raise AssertionError("GROUP_COMMANDS not found")


class PrivateMenuTest(unittest.TestCase):
    def test_voice_chat_only_commands_are_not_in_the_private_menu(self):
        private = _private_names()
        self.assertNotIn("play", private)
        self.assertNotIn("queue", private)
        # ...but they stay in the group menu, where they work.
        group = _group_names()
        self.assertIn("play", group)
        self.assertIn("queue", group)

    def test_private_menu_commands_have_private_handlers(self):
        self.assertIn("lyrics_lookup_private", LYRICS)
        self.assertIn("filters.private", LYRICS)
        self.assertIn("langs_command_private", LANGUAGES)
        self.assertIn("languages_panel_private", LANGUAGES)

    def test_private_lang_panel_is_not_group_branded(self):
        # The DM panel must not reuse the "Group: {0} / Group ID: {1}" body.
        marker = "def languages_panel_private"
        start = LANGUAGES.index(marker)
        body = LANGUAGES[start:start + 400]
        self.assertNotIn("Group:", body)
        self.assertNotIn("Group ID:", body)
        # And the language callback re-renders the DM panel in private chats.
        self.assertIn("languages_panel_private(_)", LANGUAGES)


if __name__ == "__main__":
    unittest.main()
