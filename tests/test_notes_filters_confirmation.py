"""Bulk note/filter deletion must be explicit, scoped and replay-safe."""
import ast
import re
import secrets
import unittest
from pathlib import Path
from types import SimpleNamespace

from cachetools import TTLCache

PATH = Path(__file__).resolve().parents[1] / 'music/AoiMusic/plugins/manage/notes_filters.py'


def load():
    tree = ast.parse(PATH.read_text())
    names = {'_request_clear', 'confirm_clear_callback', 'clear_all_filters_cmd', 'remove_all_notes_cmd'}
    nodes = [node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name in names]
    for node in nodes:
        node.decorator_list = []
    requests = TTLCache(maxsize=1024, ttl=120)
    deleted, prompts = [], []
    async def clear_filters(chat):
        deleted.append(('filters', chat))
        return 3
    async def clear_notes(chat):
        deleted.append(('notes', chat))
        return 2
    async def reply(message, text, **kw):
        prompt = Prompt(message.chat.id, 123)
        prompts.append((text, kw, prompt))
        return prompt
    async def permission(*args): return True
    async def resolve(message): return -10042
    class Button:
        def __init__(self, text, callback_data): self.callback_data = callback_data
    class Markup:
        def __init__(self, rows): self.inline_keyboard = rows
    namespace = {'Message': object, 'TTLCache': TTLCache, '_CLEAR_REQUESTS': requests,
                 'secrets': secrets, 're': re, 'SimpleNamespace': SimpleNamespace,
                 'InlineKeyboardButton': Button, 'InlineKeyboardMarkup': Markup,
                 'mgmt_reply': reply, 'check_admin_and_bot': permission, 'resolve_chat_id': resolve,
                 'clear_all_filters': clear_filters, 'clear_all_notes': clear_notes,
                 'LOGGER': SimpleNamespace(warning=lambda *args: None)}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(PATH), 'exec'), namespace)
    return namespace, requests, deleted, prompts


class Prompt:
    def __init__(self, chat_id, id):
        self.chat, self.id, self.edits = SimpleNamespace(id=chat_id), id, []
    async def edit_text(self, text): self.edits.append(text)
    async def reply_text(self, *args, **kwargs): pass


class Query:
    def __init__(self, message, data, user=5):
        self.message, self.data, self.from_user = message, data, SimpleNamespace(id=user)
        self.answers = []
    async def answer(self, text, **kwargs): self.answers.append(text)


class ConfirmationTests(unittest.IsolatedAsyncioTestCase):
    async def test_delete_requires_requester_and_single_confirmation(self):
        ns, requests, deleted, prompts = load()
        source = SimpleNamespace(chat=SimpleNamespace(id=-10042), from_user=SimpleNamespace(id=5), sender_chat=None)
        await ns['clear_all_filters_cmd'](None, source)
        self.assertFalse(deleted)
        text, kw, prompt = prompts[0]
        self.assertIn('-10042', text)
        data = kw['reply_markup'].inline_keyboard[0][0].callback_data
        outsider = Query(prompt, data, user=6)
        await ns['confirm_clear_callback'](None, outsider)
        self.assertFalse(deleted)
        wrong_message = Query(Prompt(-10042, 999), data)
        await ns['confirm_clear_callback'](None, wrong_message)
        self.assertFalse(deleted)
        query = Query(prompt, data)
        await ns['confirm_clear_callback'](None, query)
        self.assertEqual(deleted, [('filters', -10042)])
        await ns['confirm_clear_callback'](None, query)
        self.assertEqual(len(deleted), 1)
        self.assertIn('expired', query.answers[-1])

    async def test_cancel_and_permission_revocation_do_not_delete(self):
        ns, requests, deleted, prompts = load()
        source = SimpleNamespace(chat=SimpleNamespace(id=5), from_user=SimpleNamespace(id=5), sender_chat=None)
        await ns['remove_all_notes_cmd'](None, source)
        text, kw, prompt = prompts[-1]
        no = kw['reply_markup'].inline_keyboard[0][1].callback_data
        await ns['confirm_clear_callback'](None, Query(prompt, no))
        self.assertEqual(deleted, [])
        await ns['remove_all_notes_cmd'](None, source)
        _, kw, prompt = prompts[-1]
        yes = kw['reply_markup'].inline_keyboard[0][0].callback_data
        async def denied(*args): return False
        ns['check_admin_and_bot'] = denied
        await ns['confirm_clear_callback'](None, Query(prompt, yes))
        self.assertEqual(deleted, [])

    async def test_anonymous_admin_cannot_create_confirmation(self):
        ns, requests, deleted, prompts = load()
        source = SimpleNamespace(chat=SimpleNamespace(id=-10042), from_user=None, sender_chat=SimpleNamespace(id=-10042))
        await ns['clear_all_filters_cmd'](None, source)
        self.assertFalse(requests)
        self.assertFalse(deleted)
        self.assertIn('personal admin', prompts[-1][0])
