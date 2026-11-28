"""Every command advertised in the built-in help must be registered.

Same contract as the sudo guide test, applied to the interactive help text
users actually see. Music command aliases are resolved like the merged
command-menu test resolves them.
"""
import re
import unittest

from tests.test_merged_commands import MUSIC, WAIFU, commands_in_tree, waifu_help_data


def documented_commands():
    found = set()
    for section in waifu_help_data().values():
        text = section.get("HELP", "")
        found.update(re.findall(r"`/([a-z0-9_]+)`", text))
    return found


class HelpCommandTests(unittest.TestCase):
    def test_every_help_command_is_registered(self):
        documented = documented_commands()
        registered = set(commands_in_tree(MUSIC, is_music=True)) | set(
            commands_in_tree(WAIFU, is_music=False)
        )
        missing = sorted(documented - registered)
        self.assertEqual(missing, [], f"HELP_DATA advertises unregistered commands: {missing}")


if __name__ == "__main__":
    unittest.main()
