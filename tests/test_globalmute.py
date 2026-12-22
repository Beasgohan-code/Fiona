"""Global mute authorization, confirmation and deletion regressions."""
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

PATH = Path(__file__).resolve().parents[1] / "music/AoiMusic/plugins/sudo/globalmute.py"

class Filter:
    def __and__(self, other): return self
    def __invert__(self): return self

class Bot:
    id = 999
    def on_message(self, *args, **kwargs): return lambda function: function
    def on_callback_query(self, *args, **kwargs): return lambda function: function

class Button:
    def __init__(self, text, callback_data=None): self.text, self.callback_data = text, callback_data

class Markup:
    def __init__(self, rows): self.inline_keyboard = rows


def load():
    bot = Bot()
    sudo = {1, 2}
    collection = types.SimpleNamespace(find_one=AsyncMock(), update_one=AsyncMock(), delete_one=AsyncMock(), delete_many=AsyncMock())
    pyrogram = types.ModuleType("pyrogram")
    pyrogram.filters = types.SimpleNamespace(command=lambda _: Filter(), regex=lambda _: Filter(), group=Filter(), service=Filter())
    pt = types.ModuleType("pyrogram.types")
    pt.InlineKeyboardButton, pt.InlineKeyboardMarkup, pt.Message = Button, Markup, object
    config = types.ModuleType("config"); config.OWNER_ID = [1]
    main = types.ModuleType("AoiMusic"); main.app = bot
    misc = types.ModuleType("AoiMusic.misc"); misc.SUDOERS = sudo
    mongo = types.ModuleType("AoiMusic.core.mongo"); mongo.mongodb = types.SimpleNamespace(global_mutes=collection)
    helpers = types.ModuleType("AoiMusic.utils.manage_helpers"); helpers.mgmt_reply = AsyncMock()
    stubs = {"pyrogram": pyrogram, "pyrogram.types": pt, "config": config, "AoiMusic": main, "AoiMusic.misc": misc, "AoiMusic.core.mongo": mongo, "AoiMusic.utils.manage_helpers": helpers}
    with patch.dict(sys.modules, stubs):
        spec = importlib.util.spec_from_file_location("globalmute_test", PATH)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module, collection, helpers

class GlobalMuteTests(unittest.IsolatedAsyncioTestCase):
    async def test_sudo_can_mute_but_cannot_target_sudo(self):
        m, db, helpers = load()
        msg = types.SimpleNamespace(command=['gmute'], from_user=types.SimpleNamespace(id=2), reply_to_message=types.SimpleNamespace(from_user=types.SimpleNamespace(id=15)))
        await m.global_mute_command(object(), msg)
        db.update_one.assert_awaited_once()
        self.assertTrue(await m._muted(15))
        msg.reply_to_message.from_user.id = 1
        await m.global_mute_command(object(), msg)
        self.assertEqual(db.update_one.await_count, 1)

    async def test_bulk_clear_only_owner_and_bound_to_owner_chat(self):
        m, db, helpers = load()
        msg = types.SimpleNamespace(from_user=types.SimpleNamespace(id=2), chat=types.SimpleNamespace(id=42))
        await m.clear_global_mutes_prompt(None, msg)
        self.assertFalse(m._confirmations)
        msg.from_user.id = 1
        await m.clear_global_mutes_prompt(None, msg)
        token = next(iter(m._confirmations))
        query = types.SimpleNamespace(data='gmclear:'+token, from_user=types.SimpleNamespace(id=2), message=types.SimpleNamespace(chat=msg.chat, edit_text=AsyncMock()), answer=AsyncMock())
        await m.clear_global_mutes_callback(None, query)
        db.delete_many.assert_not_awaited()
        query.from_user.id = 1
        db.delete_many.return_value = types.SimpleNamespace(deleted_count=3)
        await m.clear_global_mutes_callback(None, query)
        db.delete_many.assert_awaited_once()
        await m.clear_global_mutes_callback(None, query)
        self.assertEqual(db.delete_many.await_count, 1)

    async def test_watcher_only_deletes_muted_non_admins(self):
        m, db, _ = load()
        db.find_one.return_value = {'_id': 10}
        msg = types.SimpleNamespace(from_user=types.SimpleNamespace(id=10, is_bot=False), chat=types.SimpleNamespace(id=-1), delete=AsyncMock())
        client = types.SimpleNamespace(get_chat_member=AsyncMock(return_value=types.SimpleNamespace(status=types.SimpleNamespace(value='member'))))
        await m.enforce_global_mute(client, msg)
        msg.delete.assert_awaited_once()
        client.get_chat_member.return_value.status.value = 'administrator'
        await m.enforce_global_mute(client, msg)
        self.assertEqual(msg.delete.await_count, 1)
        msg.from_user.id = 1
        await m.enforce_global_mute(client, msg)
        self.assertEqual(msg.delete.await_count, 1)
