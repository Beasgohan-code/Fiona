import ast
import json
import re
import runpy
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fiona_shared.emoji_pack_store import (extract_pack, glyph_mapping, load_packs, pack_name,
                                           save_pack, valid_glyph)
from test_social_plugins import CHATBOT_PATH, _FakeMessage, _plugin_environment


def pack(*pairs, kind='custom_emoji'):
    return types.SimpleNamespace(sticker_type=types.SimpleNamespace(value=kind),
        stickers=[types.SimpleNamespace(emoji=emoji, custom_emoji_id=emoji_id) for emoji, emoji_id in pairs])


class EmojiPackStoreTests(unittest.TestCase):
    def test_link_validation(self):
        self.assertEqual(pack_name('https://t.me/addemoji/Fun_123'), 'Fun_123')
        self.assertEqual(pack_name('Fun_123'), 'Fun_123')
        for value in ('https://t.me/addstickers/Fun', 'https://t.me.evil/addemoji/Fun',
                      'https://t.me/addemoji/Fun?x=1', '../Fun', 'http://t.me/addemoji/Fun'):
            self.assertIsNone(pack_name(value))

    def test_extract_ids_with_and_without_fallback(self):
        entries = extract_pack(pack(('✅️', '123'), ('not an emoji', '456'), ('🌹', '789')))
        self.assertEqual(entries, [{'emoji': '✅', 'id': '123'}, {'emoji': None, 'id': '456'}, {'emoji': '🌹', 'id': '789'}])
        self.assertEqual(glyph_mapping({'packs': {'x': entries}}), {'✅': '123', '🌹': '789'})
        self.assertFalse(valid_glyph('a✅'))
        with self.assertRaises(ValueError):
            extract_pack(pack(('✅', '123'), kind='regular'))
        with self.assertRaises(ValueError):
            extract_pack(pack(('✅', 'invalid')))

    def test_runtime_registry_load_and_live_refresh_preserve_existing_ids(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'packs.json'
            save_pack('Pack', extract_pack(pack(('🛴', '456'), ('✅', '999'))), path)
            with patch.dict('os.environ', {'PREMIUM_EMOJI_PACKS_FILE': str(path)}):
                registry = runpy.run_path(str(root / 'music/AoiMusic/utils/custom_emoji_pack.py'))
            self.assertEqual(registry['RUNTIME_EMOJI_IDS']['🛴'], '456')
            source = root / 'music/AoiMusic/utils/rich_msg.py'
            tree = ast.parse(source.read_text())
            nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name in {'pick_id', 'refresh_runtime_emoji_patterns'}]
            namespace = {'re': re, 'normalize_emoji': lambda x: x.replace('️', ''),
                         '_CHOSEN': {}, 'CUSTOM_EMOJI_IDS': {'✅': '123'},
                         'RUNTIME_EMOJI_IDS': registry['RUNTIME_EMOJI_IDS'],
                         '_EMOJI_DB': {}, '_RICH_EMOJI_FALLBACK': {},
                         '_EMOJI_KEYS': {'✅', '🛴'}, '_EMOJI_SORTED': []}
            exec(compile(ast.Module(body=nodes, type_ignores=[]), str(source), 'exec'), namespace)
            self.assertEqual(namespace['pick_id']('✅'), '123')
            self.assertEqual(namespace['pick_id']('🛴'), '456')
            namespace['RUNTIME_EMOJI_IDS']['🛴'] = '789'
            namespace['refresh_runtime_emoji_patterns']()
            self.assertEqual(namespace['pick_id']('🛴'), '789')
            self.assertIsNotNone(namespace['_EMOJI_SINGLE_RE'].search('🛴'))

    def test_local_atomic_save_reload_and_refuse_corrupt(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'packs.json'
            saved = save_pack('PackOne', extract_pack(pack(('✅', '123'), ('✅', '456'))), path)
            self.assertEqual(load_packs(path), saved)
            self.assertEqual(len(load_packs(path)['packs']['PackOne']), 2)
            self.assertEqual(glyph_mapping(saved)['✅'], '123')
            path.write_text('bad json')
            with self.assertRaises(ValueError):
                save_pack('Other', [], path)
            self.assertEqual(path.read_text(), 'bad json')


class EmojiPackHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_owner_auto_imports_links_and_refreshes(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _), tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'packs.json')
            client = types.SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(('🌱', '123'), ('✅', '456'))))
            msg = _FakeMessage(command=['https://t.me/addemoji/MyPack'], user_id=1, chat_id=1, chat_type='private')
            m._install_runtime_emoji = lambda data: None
            m._answer = AsyncMock()
            with patch.dict('os.environ', {'PREMIUM_EMOJI_PACKS_FILE': path}):
                await m.chatbot_private_message(client, msg)
            client.get_sticker_set.assert_awaited_once_with('MyPack')
            self.assertEqual(len(load_packs(path)['packs']['MyPack']), 2)
            self.assertIn('Saved and loaded', msg.replies[-1][0])
            m._answer.assert_not_awaited()

    async def test_non_owner_and_regular_stickers_do_not_save(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _), tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'packs.json')
            client = types.SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(('🌱', '123'), kind='regular')))
            msg = _FakeMessage(command=['/emojipack', 'Pack'], user_id=2, chat_id=2, chat_type='private')
            with patch.dict('os.environ', {'PREMIUM_EMOJI_PACKS_FILE': path}):
                await m.emoji_pack_command(client, msg)
                client.get_sticker_set.assert_not_awaited()
                msg.from_user.id = 1
                await m.emoji_pack_command(client, msg)
                self.assertFalse(Path(path).exists())
                self.assertIn("Couldn't read", msg.replies[-1][0])

    async def test_fetch_ids_without_saving(self):
        with _plugin_environment(CHATBOT_PATH, chatbot=True) as (m, _), tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'packs.json')
            client = types.SimpleNamespace(get_sticker_set=AsyncMock(return_value=pack(('✅', '987654321'))))
            msg = _FakeMessage(command=['/emojiids', 'Pack'], user_id=1, chat_id=1, chat_type='private')
            with patch.dict('os.environ', {'PREMIUM_EMOJI_PACKS_FILE': path}):
                await m.emoji_pack_command(client, msg)
            self.assertFalse(Path(path).exists())
            self.assertIn('987654321', msg.replies[-1][0])
