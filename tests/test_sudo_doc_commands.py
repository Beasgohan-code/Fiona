"""Every command named in docs/SUDO.md must actually be registered.

The sudo guide is the operator-facing source of truth for staff access; if a
documented command stops being registered (or is renamed), the doc lies. This
test tokenizes `/command`s out of the markdown and checks them against the
registered command trees of both packages (music aliases included).
"""
import re
import unittest
from pathlib import Path

from tests.test_merged_commands import MUSIC, WAIFU, commands_in_tree

ROOT = Path(__file__).resolve().parents[1]
SUDO_DOC = ROOT / "docs" / "SUDO.md"

# Documented commands that are deliberately absent from the merged bot:
# /dev lives in music/plugins/sudo/dev.py (excluded from the command tree scan)
# because the merged launcher disables it outright (DISABLED_MUSIC_MODULES).
DOCUMENTED_NON_COMMANDS: set[str] = {"dev"}


class SudoDocCommandTests(unittest.TestCase):
    def test_every_documented_command_is_registered(self):
        doc = SUDO_DOC.read_text(encoding="utf-8")
        documented = set(re.findall(r"`/([a-z0-9_]+)`", doc))
        documented -= DOCUMENTED_NON_COMMANDS
        registered = set(commands_in_tree(MUSIC, is_music=True)) | set(
            commands_in_tree(WAIFU, is_music=False)
        )
        missing = sorted(documented - registered)
        self.assertEqual(missing, [], f"docs/SUDO.md documents unregistered commands: {missing}")


if __name__ == "__main__":
    unittest.main()
