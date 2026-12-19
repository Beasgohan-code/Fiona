"""Regression for group-zero wizard handlers swallowing all replied commands."""
import ast
import time
import types
import unittest
from pathlib import Path

from fiona_shared.replies import is_wizard_reply, same_chat_reply_id

ROOT = Path(__file__).resolve().parents[1]


def _filter_from_module(path, name, sessions_name, sessions):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    node = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
    scope = {
        "is_wizard_reply": is_wizard_reply,
        sessions_name: sessions,
        "_WIZARD_TTL": 600,
        "_PENDING_UPLOAD_TTL": 600,
    }
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), scope)
    return scope[name]


def _message(text, *, user=7, chat=-100, reply_id=42, parsed=True, header=None):
    return types.SimpleNamespace(
        text=text, caption=None, from_user=types.SimpleNamespace(id=user),
        chat=types.SimpleNamespace(id=chat), reply_to_message_id=reply_id,
        reply_to_message=types.SimpleNamespace(id=reply_id) if parsed else None,
        reply_to=header,
    )


class WizardDispatchTests(unittest.TestCase):
    def setUp(self):
        now = time.monotonic()
        self.update = {"u": {"step": "await_value", "prompt_id": 42, "user_id": 7, "chat_id": -100, "created": now}}
        self.upload = {"v": {"step": "name", "prompt_id": 43, "user_id": 7, "chat_id": -100, "created": now}}
        self.filters = [
            _filter_from_module(ROOT / "waifu/aoiwaifu/admin/upload.py", "_is_upload_wizard_reply", "_pending_uploads", self.upload),
            _filter_from_module(ROOT / "waifu/aoiwaifu/admin/update.py", "_is_update_wizard_reply", "_update_wizards", self.update),
        ]

    def test_group_zero_replied_commands_reach_command_handler(self):
        # cbgram checks handlers in order and stops after the first match in a group.
        for text in ("/ban", "/save notes", "/download", "/sets", "/play@NyxaAgent", "!ban", "nyxa play song"):
            for reply_id in (42, 43, 999):
                with self.subTest(text=text, reply_id=reply_id):
                    message = _message(text, reply_id=reply_id)
                    matched = next(("wizard" for flt in self.filters if flt(None, None, message)), "command")
                    self.assertEqual(matched, "command")

    def test_only_own_live_prompt_matches_even_with_reply_id_only(self):
        self.assertTrue(self.filters[1](None, None, _message("new name", parsed=False)))
        self.assertFalse(self.filters[0](None, None, _message("new name", parsed=False)))
        self.assertTrue(self.filters[0](None, None, _message("new anime", reply_id=43)))
        for msg in (_message("hello", reply_id=999), _message("hello", user=8), _message("hello", chat=-101)):
            self.assertFalse(any(flt(None, None, msg) for flt in self.filters))
        self.update["u"]["created"] -= 601
        self.assertFalse(self.filters[1](None, None, _message("new name")))

    def test_cross_chat_and_ephemeral_replies_are_not_mistaken_for_prompt(self):
        for header in (types.SimpleNamespace(reply_to_peer_id=123), types.SimpleNamespace(reply_to_ephemeral=True)):
            msg = _message("new name", header=header)
            self.assertIsNone(same_chat_reply_id(msg))
            self.assertFalse(any(flt(None, None, msg) for flt in self.filters))

    def test_caption_and_missing_reply_do_not_break_filter(self):
        msg = _message(None, parsed=False)
        msg.caption = "new caption"
        self.assertTrue(self.filters[1](None, None, msg))
        self.assertFalse(any(flt(None, None, _message(None, reply_id=None, parsed=False)) for flt in self.filters))
