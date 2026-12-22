"""Global unbans only touch tracked successful bans, never legacy/unknown ones."""
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

PATH = Path(__file__).resolve().parents[1] / 'music/AoiMusic/plugins/sudo/globalban.py'

class Filter:
    def __and__(self, other): return self

class Bot:
    id = 999
    def on_message(self, *a, **kw): return lambda fn: fn

class Ledger:
    def __init__(self): self.docs = {}
    async def find_one(self, query): return self.docs.get(query['_id'])
    async def insert_one(self, doc):
        if doc['_id'] in self.docs: raise ValueError('duplicate')
        self.docs[doc['_id']] = dict(doc)
    async def update_one(self, query, update): self.docs[query['_id']].update(update['$set'])
    async def delete_one(self, query): self.docs.pop(query['_id'], None)
    def find(self, query):
        async def generate():
            for doc in list(self.docs.values()):
                if doc['user_id'] == query['user_id']: yield dict(doc)
        return generate()

def load():
    ledger, bot, blocked = Ledger(), Bot(), set()
    db = types.ModuleType('AoiMusic.utils.database')
    async def add(uid): blocked.add(uid)
    async def remove(uid): blocked.discard(uid)
    async def exists(uid): return uid in blocked
    async def chats(): return [{'chat_id': -1}, {'chat_id': -2}]
    db.add_banned_user, db.remove_banned_user, db.is_banned_user = add, remove, exists
    db.get_served_chats, db.get_banned_count, db.get_banned_users = chats, AsyncMock(return_value=0), AsyncMock(return_value=[])
    pt = types.ModuleType('pyrogram.types'); pt.Message = object
    cfg = types.ModuleType('config'); cfg.BANNED_USERS = set()
    strings = types.ModuleType('strings'); strings.command = lambda x: Filter()
    main = types.ModuleType('AoiMusic'); main.app = bot
    mongo = types.ModuleType('AoiMusic.core.mongo'); mongo.mongodb = types.SimpleNamespace(global_ban_actions=ledger)
    misc = types.ModuleType('AoiMusic.misc'); misc.SUDOERS = {1, 2}
    dec = types.ModuleType('AoiMusic.utils.decorators.language'); dec.language = lambda x: x
    rich = types.ModuleType('AoiMusic.utils.rich_msg'); rich.reply_note = AsyncMock(); rich.rich_user_link = lambda u: str(u.id)
    replies = types.ModuleType('fiona_shared.replies'); replies.fetch_replied_message = AsyncMock(return_value=None)
    stubs = {'pyrogram.types': pt, 'config': cfg, 'strings': strings, 'AoiMusic': main,
             'AoiMusic.core.mongo': mongo, 'AoiMusic.misc': misc, 'AoiMusic.utils.database': db,
             'AoiMusic.utils.decorators.language': dec, 'AoiMusic.utils.rich_msg': rich, 'fiona_shared.replies': replies}
    with patch.dict(sys.modules, stubs):
        spec = importlib.util.spec_from_file_location('globalban_test', PATH)
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m, ledger, blocked, rich

class GlobalBanTests(unittest.IsolatedAsyncioTestCase):
    async def test_existing_ban_skipped_confirmed_ban_tracked_and_undone(self):
        m, ledger, blocked, rich = load()
        user = types.SimpleNamespace(id=10)
        async def member(chat, uid): return types.SimpleNamespace(status='banned' if chat == -1 else 'member')
        client = types.SimpleNamespace(get_users=AsyncMock(return_value=user), get_chat_member=member,
                                       ban_chat_member=AsyncMock(), unban_chat_member=AsyncMock())
        msg = types.SimpleNamespace(command=['gban','10'], from_user=types.SimpleNamespace(id=2))
        lang = {'gban_4':'{} already banned', 'gban_7':'{} not banned'}
        await m.gbanuser(client, msg, lang)
        client.ban_chat_member.assert_awaited_once_with(-2, 10)
        self.assertEqual(ledger.docs['10:-2']['state'], 'confirmed')
        await m.gungabn(client, msg, lang)
        client.unban_chat_member.assert_awaited_once_with(-2, 10)
        self.assertFalse(blocked)
        self.assertFalse(ledger.docs)

    async def test_legacy_and_uncertain_never_unban(self):
        m, ledger, blocked, rich = load()
        blocked.add(10)
        ledger.docs['10:-3'] = {'_id':'10:-3','user_id':10,'chat_id':-3,'state':'pending'}
        client = types.SimpleNamespace(get_users=AsyncMock(return_value=types.SimpleNamespace(id=10)), unban_chat_member=AsyncMock())
        msg = types.SimpleNamespace(command=['ungban','10'], from_user=types.SimpleNamespace(id=2))
        await m.gungabn(client, msg, {'gban_7':'{} not banned'})
        client.unban_chat_member.assert_not_awaited()
        self.assertIn('10:-3', ledger.docs)
        self.assertIn('manual', rich.reply_note.await_args.args[1])
        ledger.docs.clear(); blocked.add(10)
        await m.gungabn(client, msg, {'gban_7':'{} not banned'})
        client.unban_chat_member.assert_not_awaited()
        self.assertIn('legacy', rich.reply_note.await_args.args[1])

    async def test_failure_remains_retryable_and_unknown_outcome_is_pending(self):
        m, ledger, blocked, rich = load()
        client = types.SimpleNamespace(get_chat_member=AsyncMock(return_value=types.SimpleNamespace(status='member')),
                                       ban_chat_member=AsyncMock(side_effect=TimeoutError()), unban_chat_member=AsyncMock())
        self.assertEqual(await m._ban_one(client, -1, 10), 'uncertain')
        self.assertEqual(ledger.docs['10:-1']['state'], 'pending')
        ledger.docs['10:-2'] = {'_id':'10:-2','user_id':10,'chat_id':-2,'state':'confirmed'}
        client.get_users = AsyncMock(return_value=types.SimpleNamespace(id=10))
        client.unban_chat_member.side_effect = RuntimeError()
        blocked.add(10)
        msg = types.SimpleNamespace(command=['ungban','10'], from_user=types.SimpleNamespace(id=2))
        await m.gungabn(client, msg, {'gban_7':'{} not banned'})
        self.assertIn('10:-2', ledger.docs)
        client.unban_chat_member.side_effect = None
        await m.gungabn(client, msg, {'gban_7':'{} not banned'})
        self.assertNotIn('10:-2', ledger.docs)
        self.assertIn('10:-1', ledger.docs)
