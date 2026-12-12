"""Exercise the actual promote handler and shared reply target resolver."""
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Optional, Tuple
from unittest.mock import AsyncMock

from fiona_shared.replies import fetch_replied_message

ROOT = Path(__file__).resolve().parents[1]


def load_function(path, name, scope):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == name)
    node.decorator_list = []
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), scope)
    return scope[name]


class PromoteReplyTests(unittest.IsolatedAsyncioTestCase):
    async def test_promote_uses_fetched_reply_user_and_checks_permissions(self):
        resolver = load_function(ROOT / "music/AoiMusic/utils/manage_helpers.py", "extract_user_and_reason", {
            "Client": object, "Message": object, "User": object, "Optional": Optional, "Tuple": Tuple,
            "fetch_replied_message": fetch_replied_message,
        })
        allowed = AsyncMock(return_value=True)
        response = AsyncMock()
        scope = {
            "Message": object, "check_admin_and_bot": allowed, "extract_user_and_reason": resolver,
            "ChatPrivileges": lambda **kw: SimpleNamespace(**kw), "mgmt_reply": response,
            "log_mgmt_action": AsyncMock(), "pe": lambda _: "", "esc": str,
            "user_mention": lambda user: str(user.id),
        }
        handler = load_function(ROOT / "music/AoiMusic/plugins/manage/admins.py", "promote_user", scope)
        target = SimpleNamespace(id=99)
        client = SimpleNamespace(get_messages=AsyncMock(return_value=SimpleNamespace(from_user=target)),
                                 promote_chat_member=AsyncMock(), set_administrator_title=AsyncMock())
        message = SimpleNamespace(chat=SimpleNamespace(id=-123), command=["promote"],
                                  from_user=SimpleNamespace(id=7), reply_to_message=None,
                                  _fiona_reply_header=SimpleNamespace(reply_to_msg_id=44, reply_to_peer_id=None))
        await handler(client, message)
        allowed.assert_awaited_once_with(client, message, -123, "can_promote_members")
        client.get_messages.assert_awaited_once_with(-123, 44, replies=0)
        self.assertEqual(client.promote_chat_member.await_args.args, (-123, 99))
        response.assert_awaited_once()

        allowed.return_value = False
        client.promote_chat_member.reset_mock()
        await handler(client, message)
        client.promote_chat_member.assert_not_awaited()
