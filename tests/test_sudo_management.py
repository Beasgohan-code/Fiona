"""Regression coverage for confirmed and owner-bound sudo management flows."""
import ast
import re
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SUDO = ROOT / "waifu/aoiwaifu/admin/sudo.py"


def _function_source(source: str, name: str) -> str:
    start = source.index(f"async def {name}(") if f"async def {name}(" in source else source.index(f"def {name}(")
    end = len(source)
    for marker in ("\nasync def ", "\ndef ", "\n@"):
        next_at = source.find(marker, start + 1)
        if next_at != -1 and next_at < end:
            end = next_at
    return source[start:end]


def _exec_function(name: str, namespace: dict):
    source = SUDO.read_text(encoding="utf-8")
    tree = ast.parse(source)
    node = next(
        item for item in tree.body
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == name
    )
    scope = dict(namespace)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(SUDO), "exec"), scope)
    return scope[name]


class SudoManagementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SUDO.read_text(encoding="utf-8")

    def test_grant_revoke_and_power_edit_commands_keep_vip_gate(self):
        for command, handler in (
            ("saddsudo", "add_sudo"),
            ("sremovesudo", "remove_sudo"),
            ("seditsudo", "edit_sudo"),
        ):
            with self.subTest(command=command):
                start = self.source.index(f'filters.command("{command}")')
                end = self.source.index(f"async def {handler}", start)
                registration = self.source[start:end]
                self.assertIn("@require_power(\"VIP\")", registration)

    def test_target_parser_supports_reply_and_positive_numeric_id_only(self):
        resolve = _exec_function("_target_from_message", {})
        from_reply = SimpleNamespace(
            text="/saddsudo",
            reply_to_message=SimpleNamespace(from_user=SimpleNamespace(id=99, first_name="Staff")),
        )
        self.assertEqual(resolve(from_reply), (99, "Staff"))
        self.assertEqual(resolve(SimpleNamespace(text="/seditsudo 123456")), (123456, "User 123456"))
        for text in ("/saddsudo", "/saddsudo @user", "/saddsudo 0", "/saddsudo -5"):
            with self.subTest(text=text):
                self.assertEqual(resolve(SimpleNamespace(text=text)), (None, None))

    def test_owner_and_extra_admin_are_protected_from_staff_revocation(self):
        protected = _exec_function("_is_protected_admin", {"OWNER_ID": 1, "EXTRA_ADMIN_ID": 2})
        self.assertTrue(protected(1))
        self.assertTrue(protected(2))
        self.assertFalse(protected(3))

    def test_permission_sessions_are_bound_to_actor_chat_and_ttl(self):
        owns = _exec_function("_session_is_owned", {"time": time, "_SUDO_SESSION_TTL": 600})
        session = {"created": 100.0, "actor_id": 7, "chat_id": -10042}
        self.assertTrue(owns(session, 7, -10042, now=200.0))
        self.assertFalse(owns(session, 8, -10042, now=200.0))
        self.assertFalse(owns(session, 7, -10099, now=200.0))
        self.assertFalse(owns(session, 7, -10042, now=701.0))

    def test_privilege_grant_and_revoke_are_confirmation_gated(self):
        self.assertIn('callback_data=f"sudo:confirm:{token}"', self.source)
        self.assertIn('callback_data=f"sudo:cancel:{token}"', self.source)
        self.assertIn("async def _ask_sudo_change", self.source)
        add = _function_source(self.source, "add_sudo")
        remove = _function_source(self.source, "remove_sudo")
        self.assertIn('_ask_sudo_change(message, "grant"', add)
        self.assertIn('_ask_sudo_change(message, "revoke"', remove)
        callback = _function_source(self.source, "sudo_control_callback")
        self.assertIn('if action in {"confirm", "cancel"}:', callback)
        self.assertIn("await mirror_to_music(user_id)", callback)
        self.assertIn("await unmirror_from_music(user_id)", callback)

    def test_power_editor_whitelists_powers_and_rechecks_session(self):
        callback = _function_source(self.source, "sudo_control_callback")
        self.assertIn("_session_is_owned(session, callback_query.from_user.id, chat_id)", callback)
        self.assertIn("argument not in ALL_POWERS", callback)
        self.assertIn("sudo:toggle:{token}:{power}", self.source)
        self.assertIn("@require_power(\"VIP\")", self.source)

    def test_owner_roster_is_paginated_and_inline_edits_reuse_the_bound_editor(self):
        roster = _function_source(self.source, "sudo_list")
        self.assertIn("message.from_user.id", roster)
        self.assertIn("_render_sudo_list(session, page)", roster)
        self.assertIn("_SUDO_LIST_PAGE_SIZE = 8", self.source)
        self.assertIn('callback_data=f"sudo:list:{token}:', self.source)
        self.assertIn('callback_data=f"sudo:edit:{token}:{user_id}"', self.source)
        callback = _function_source(self.source, "sudo_control_callback")
        self.assertIn('if action == "edit":', callback)
        self.assertIn('if action == "back":', callback)

    def test_all_staff_mutations_are_written_to_shared_owner_audit(self):
        callback = _function_source(self.source, "sudo_control_callback")
        self.assertIn("record_admin_action(", callback)
        self.assertIn("sudo grant by", callback)
        self.assertIn("sudo revoke by", callback)
        self.assertIn("sudo power", callback)

    def test_callback_regex_matches_expected_actions_and_power_names(self):
        tree = ast.parse(self.source)
        patterns = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "regex" and node.args:
                if isinstance(node.args[0], ast.Constant) and "sudo:" in str(node.args[0].value):
                    patterns.append(node.args[0].value)
        self.assertTrue(patterns)
        pattern = re.compile(patterns[-1])
        for action in ("confirm", "cancel", "toggle", "list", "edit", "back", "close", "noop"):
            suffix = ":VIP" if action == "toggle" else (":123456" if action == "edit" else "")
            self.assertIsNotNone(pattern.fullmatch(f"sudo:{action}:0123456789{suffix}"))
        self.assertIsNone(pattern.fullmatch("sudo:toggle:0123456789:delete.all"))


if __name__ == "__main__":
    unittest.main()
