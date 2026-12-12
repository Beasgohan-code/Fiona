"""Tests for the guided character-upload flow and its safety boundaries."""
import ast
import re
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPLOAD = ROOT / "waifu/aoiwaifu/admin/upload.py"


def _function_source(source: str, name: str) -> str:
    start = source.index(f"async def {name}(") if f"async def {name}(" in source else source.index(f"def {name}(")
    end = len(source)
    for marker in ("\nasync def ", "\ndef ", "\n@"):
        next_at = source.find(marker, start + 1)
        if next_at != -1 and next_at < end:
            end = next_at
    return source[start:end]


def _exec_function(name: str, namespace: dict):
    tree = ast.parse(UPLOAD.read_text(encoding="utf-8"))
    node = next(
        item for item in tree.body
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == name
    )
    scope = dict(namespace)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(UPLOAD), "exec"), scope)
    return scope[name]


class UploadWizardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = UPLOAD.read_text(encoding="utf-8")

    def test_guided_and_quick_entry_are_both_supported(self):
        body = _function_source(self.source, "ul_main")
        self.assertIn("len(args) not in {1, 4}", body)
        self.assertIn('"mode": "quick" if quick_entry else "wizard"', body)
        self.assertIn('first_step = "host" if quick_entry else "name"', body)
        self.assertIn("_upload_step_card(pending, first_step)", body)

    def test_guided_flow_has_name_anime_rarity_review_and_host_stages(self):
        steps = _function_source(self.source, "_upload_step_card")
        for step in ("name", "anime", "rarity", "review", "host"):
            self.assertIn(f'step == "{step}"', steps)
        capture = _function_source(self.source, "_capture_upload_wizard_value")
        self.assertIn('if pending.pop("editing_review", False):', capture)
        self.assertIn('next_step = "anime" if field == "name" else "rarity"', capture)
        callback = _function_source(self.source, "choose_upload_provider")
        self.assertIn('pending.get("step") != "review"', callback)
        self.assertIn('_show_upload_step(client, pending, token, "host")', callback)
        self.assertIn('pending.get("step") != "host"', callback)

    def test_metadata_prompts_are_rich_force_reply_and_capture_is_reply_scoped(self):
        prompt = _function_source(self.source, "_send_upload_value_prompt")
        self.assertIn("ForceReply(selective=True", prompt)
        self.assertIn("<b>✏️ Upload wizard", prompt)
        self.assertIn('parse_mode="html"', prompt)
        capture = _function_source(self.source, "_capture_upload_wizard_value")
        decorator = self.source[self.source.index("@ZYRO.on_message(filters.create(_is_upload_wizard_reply)", self.source.index("async def ul_main")):self.source.index("async def _capture_upload_wizard_value")]
        self.assertIn("filters.create(_is_upload_wizard_reply)", decorator)
        self.assertIn("same_chat_reply_id(message)", capture)
        self.assertIn('candidate.get("prompt_id") == reply_id', capture)
        self.assertIn("_upload_session_is_owned", capture)

    def test_session_ownership_binds_user_chat_and_expiry(self):
        helper = _exec_function(
            "_upload_session_is_owned",
            {"time": time, "_PENDING_UPLOAD_TTL": 600},
        )
        pending = {"created": 100.0, "user_id": 7, "chat_id": -10042}
        self.assertTrue(helper(pending, 7, -10042, now=200.0))
        self.assertFalse(helper(pending, 8, -10042, now=200.0))
        self.assertFalse(helper(pending, 7, -10099, now=200.0))
        self.assertFalse(helper(pending, 7, -10042, now=701.0))

    def test_metadata_values_are_bounded_and_command_inputs_rejected(self):
        helper = _exec_function("_upload_text_value", {})
        self.assertEqual(helper("  demon-slayer  ", "anime"), "Demon Slayer")
        self.assertEqual(helper("Beast Gohan", "name"), "Beast Gohan")
        for bad in ("", "   ", "/deletechar 3", "x" * 81):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    helper(bad, "name")

    def test_callback_pattern_covers_wizard_actions_and_rarity_ids(self):
        tree = ast.parse(self.source)
        patterns = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "regex" and node.args:
                if isinstance(node.args[0], ast.Constant) and "gupload:" in str(node.args[0].value):
                    patterns.append(node.args[0].value)
        self.assertTrue(patterns)
        pattern = re.compile(patterns[-1])
        for data in (
            "gupload:0123456789:cancel",
            "gupload:0123456789:edit_name",
            "gupload:0123456789:rarity:14",
            "gupload:0123456789:host",
            "gupload:0123456789:catbox",
        ):
            with self.subTest(data=data):
                self.assertIsNotNone(pattern.fullmatch(data))

    def test_upload_still_cleans_downloaded_media_in_finally(self):
        finish = _function_source(self.source, "_finish_upload")
        self.assertIn("finally:", finish)
        self.assertIn("os.remove(path)", finish)


if __name__ == "__main__":
    unittest.main()
