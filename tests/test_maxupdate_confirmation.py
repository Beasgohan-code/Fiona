"""Regression coverage for the actor-bound /maxupdate confirmation flow."""
import ast
import html
import re
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPDATE = ROOT / "waifu/aoiwaifu/admin/update.py"


def _function_source(source: str, name: str, *, kind: str = "async def") -> str:
    start = source.index(f"{kind} {name}(")
    end = len(source)
    for marker in ("\nasync def ", "\ndef ", "\n@"):
        next_at = source.find(marker, start + 1)
        if next_at != -1 and next_at < end:
            end = next_at
    return source[start:end]


def _exec_function(name: str, namespace: dict):
    source = UPDATE.read_text(encoding="utf-8")
    tree = ast.parse(source)
    node = next(
        item for item in tree.body
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == name
    )
    scope = dict(namespace)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(UPDATE), "exec"), scope)
    return scope[name]


class MaxUpdateConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = UPDATE.read_text(encoding="utf-8")

    def test_command_stages_a_preview_without_writing(self):
        command = _function_source(self.source, "update_multiple")
        self.assertIn("_PENDING_MAX_UPDATES[token] = pending", command)
        self.assertIn("_maxupdate_preview(pending)", command)
        self.assertIn("_maxupdate_keyboard(token)", command)
        self.assertIn("_find_character_by_id(character_id)", command)
        self.assertNotIn("collection.update_one", command)
        self.assertNotIn("user_collection.update_one", command)
        self.assertNotIn("Updating: 0%", command)

    def test_preview_explains_scope_skips_harem_impact_and_no_write_yet(self):
        clip = _exec_function("_maxupdate_clip", {})
        render = _exec_function(
            "_maxupdate_preview",
            {
                "FIELD_LABELS": {"name": "name"},
                "html_escape": html.escape,
                "_maxupdate_clip": clip,
                "rich_card": lambda title, body, emoji: body,
            },
        )
        preview = render({
            "targets": [
                {"stored_id": "12", "name": "Gohan", "old_value": "Young Gohan"},
                {"stored_id": "13", "name": "Piccolo", "old_value": "Piccolo"},
            ],
            "missing_ids": ["999"],
            "requested_count": 3,
            "field_to_update": "name",
            "new_value": "Beast Gohan",
            "total_collectors": 42,
        })
        for expected in (
            "Unique characters staged:",
            "IDs requested:",
            "2",
            "3",
            "New value:",
            "Collectors with a matching harem entry:",
            "42",
            "Not found:",
            "#999",
            "No changes have been made",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, preview)

    def test_confirmation_callback_binds_actor_chat_ttl_and_is_one_shot(self):
        owns = _exec_function(
            "_maxupdate_session_is_owned",
            {"time": time, "_MAXUPDATE_TTL": 600},
        )
        pending = {"created": 100.0, "user_id": 7, "chat_id": -10042}
        self.assertTrue(owns(pending, 7, -10042, now=200.0))
        self.assertFalse(owns(pending, 8, -10042, now=200.0))
        self.assertFalse(owns(pending, 7, -10099, now=200.0))
        self.assertFalse(owns(pending, 7, -10042, now=701.0))

        callback = _function_source(self.source, "maxupdate_confirm")
        self.assertIn("_maxupdate_session_is_owned", callback)
        self.assertIn('if action == "cancel":', callback)
        self.assertIn("_PENDING_MAX_UPDATES.pop(token, None)", callback)
        self.assertIn("await _apply_maxupdate(client, callback_query.message, pending, lang)", callback)
        self.assertLess(callback.index("_PENDING_MAX_UPDATES.pop(token, None)"), callback.index("await _apply_maxupdate("))

    def test_callback_pattern_accepts_only_confirm_and_cancel_tokens(self):
        tree = ast.parse(self.source)
        patterns = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "regex" and node.args:
                if isinstance(node.args[0], ast.Constant) and "maxupd:" in str(node.args[0].value):
                    patterns.append(node.args[0].value)
        self.assertTrue(patterns)
        pattern = re.compile(patterns[-1])
        for action in ("confirm", "cancel"):
            self.assertIsNotNone(pattern.fullmatch(f"maxupd:{action}:0123456789"))
        self.assertIsNone(pattern.fullmatch("maxupd:edit:0123456789"))
        self.assertIsNone(pattern.fullmatch("maxupd:confirm:invalid"))

    def test_only_confirmed_apply_path_mutates_catalog_and_harems(self):
        apply = _function_source(self.source, "_apply_maxupdate")
        self.assertIn("collection.update_one(", apply)
        self.assertIn("user_collection.update_one(", apply)
        callback = _function_source(self.source, "maxupdate_confirm")
        self.assertIn('if action == "cancel":', callback)
        cancel = callback.split('if action == "cancel":', 1)[1].split('await callback_query.answer("Applying bulk update…")', 1)[0]
        self.assertNotIn("_apply_maxupdate(", cancel)


if __name__ == "__main__":
    unittest.main()
