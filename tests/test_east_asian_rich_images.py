"""Partial locale and experimental rich-photo compatibility regression tests."""
import ast
import json
import logging
import os
import re
import sys
import types
import unittest
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from test_top_rich_ui import load_functions

ROOT = Path(__file__).resolve().parents[1]
RICH = ROOT / 'music/AoiMusic/utils/rich_msg.py'
UI = ROOT / 'waifu/aoiwaifu/unit/rich_ui.py'
LANG = ROOT / 'waifu/aoiwaifu/unit/aoi_lang.py'


def pyro_modules():
    py = types.ModuleType('pyrogram')
    enums = types.ModuleType('pyrogram.enums')
    enums.ParseMode = SimpleNamespace(HTML='html', DISABLED='disabled')
    errors = types.ModuleType('pyrogram.errors')
    for name in ('ChannelPrivate', 'ChatWriteForbidden', 'MessageIdInvalid', 'MessageNotModified'):
        setattr(errors, name, type(name, (Exception,), {}))
    typesmod = types.ModuleType('pyrogram.types')
    typesmod.ReplyParameters = lambda **kw: SimpleNamespace(**kw)
    return {'pyrogram': py, 'pyrogram.enums': enums, 'pyrogram.errors': errors, 'pyrogram.types': typesmod}


class EastAsianLocaleTests(unittest.TestCase):
    def test_locales_are_selectable_and_have_translated_prompts(self):
        source = LANG.read_text()
        english = json.loads((ROOT / 'waifu/aoiwaifu/langs/en.json').read_text())
        for code in ('ja', 'ko', 'zh'):
            self.assertIn(f'"code": "{code}"', source)
            locale = json.loads((ROOT / f'waifu/aoiwaifu/langs/{code}.json').read_text())
            self.assertNotEqual(locale['lang_select_dm_title'], english['lang_select_dm_title'])
            self.assertIn('{lang_label}', locale['lang_updated_dm'])
            self.assertIn('{group_title}', locale['start_group_caption'])
            self.assertIn('{rarity}', locale['spawn_caption'])
            self.assertTrue((ROOT / f'music/strings/langs/{code}.yml').exists())
            self.assertEqual(locale['meta']['code'], code)
            self.assertEqual(set(locale['webapp']), set(english['webapp']))
            self.assertNotEqual(locale['webapp']['loading'], english['webapp']['loading'])
            for field in ('{bot_name}', '{bot_username}', '{ping}', '{uptime}'):
                self.assertIn(field, locale['start_private_caption'])


class RichImageTests(unittest.IsolatedAsyncioTestCase):
    def make_scope(self):
        client = SimpleNamespace(send_photo=AsyncMock(return_value=SimpleNamespace(id=33)),
                                 send_message=AsyncMock(return_value=SimpleNamespace(id=34)))
        rich_send = AsyncMock(return_value=SimpleNamespace(id=44))
        rich_edit = AsyncMock(return_value=True)
        scope = {'os': os, 're': re, 'OrderedDict': OrderedDict, '_RICH_IMAGE_TAGS': OrderedDict(),
                 '_RICH_IMAGE_CACHE_LIMIT': 3, '_MSG_IS_PHOTO': {}, '_IMG_TAG_RE': re.compile(r'<img\s+src="([^"]*)"[^>]*>'),
                 '_extract_inline_keyboard': lambda text, markup: (text, markup), '_drop_bad_imgs': lambda text: text,
                 '_rich_html_to_tg_html': lambda text: ('caption', 'https://example.org/image.jpg' if '<img' in text else None),
                 '_client': lambda: client, '_send_rich_message': rich_send, '_edit_rich_message': rich_edit,
                 'set_anchor': lambda *a: None, 'log': logging.getLogger('test'), '_ANY_TAG_RE': re.compile('<[^>]*>'),
                 '_html_mod': __import__('html'), '_no_preview_kwargs': lambda: {}}
        load_functions(RICH, {'send_rich', 'edit_rich', '_remember_rich_image', '_rich_images_enabled'}, scope)
        return scope, client, rich_send, rich_edit

    async def test_enabled_rich_send_and_edit_preserve_image(self):
        s, client, send, edit = self.make_scope()
        with patch.dict(sys.modules, pyro_modules()), patch.dict(os.environ, {'RICH_IMAGE_MESSAGES': 'true'}):
            mid = await s['send_rich'](10, '<img src="https://example.org/image.jpg"/><b>hello</b>', reply_markup='buttons', reply_to=4)
            self.assertEqual(mid, 44)
            client.send_photo.assert_not_awaited()
            self.assertEqual(send.await_args.kwargs['reply_markup'], 'buttons')
            self.assertTrue(await s['edit_rich'](10, mid, '<b>updated</b>', reply_markup='next'))
            self.assertIn('<img src="https://example.org/image.jpg"/>', edit.await_args.args[2])
            self.assertIn('<b>updated</b>', edit.await_args.args[2])
            edit.return_value = False
            self.assertFalse(await s['edit_rich'](10, mid, '<b>again</b>'))

    async def test_rejection_and_default_use_native_photo(self):
        s, client, send, _ = self.make_scope()
        with patch.dict(sys.modules, pyro_modules()), patch.dict(os.environ, {'RICH_IMAGE_MESSAGES': 'true'}):
            send.return_value = None
            self.assertEqual(await s['send_rich'](1, '<img src="https://example.org/a.jpg"/>hi'), 33)
            client.send_photo.assert_awaited_once()
        s, client, send, _ = self.make_scope()
        with patch.dict(sys.modules, pyro_modules()), patch.dict(os.environ, {'RICH_IMAGE_MESSAGES': 'false'}):
            self.assertEqual(await s['send_rich'](1, '<img src="https://example.org/a.jpg"/>hi'), 33)
            send.assert_not_awaited()

    async def test_file_ids_and_spoilers_keep_native_photo_semantics(self):
        scope = {'media_kind': lambda _: 'photo', '_send_rich_reply': AsyncMock(),
                 '_extract_inline_keyboard': lambda text, markup: (text, markup), 'premium_text': lambda x: x,
                 '_native_caption': lambda x: x, 'ParseMode': SimpleNamespace(HTML='html')}
        load_functions(UI, {'reply_media_panel'}, scope)
        msg = SimpleNamespace(reply_photo=AsyncMock(return_value='ok'))
        await scope['reply_media_panel'](msg, 'telegram-file-id', 'caption')
        await scope['reply_media_panel'](msg, 'https://example.org/a.jpg', 'caption', has_spoiler=True)
        scope['_send_rich_reply'].assert_not_awaited()
        self.assertTrue(msg.reply_photo.await_args.kwargs['has_spoiler'])

    async def test_send_media_native_fallback_keeps_video_options(self):
        scope = {'media_kind': lambda _: 'video', '_extract_inline_keyboard': lambda text, markup: (text, markup),
                 'premium_text': lambda x: x, '_native_caption': lambda x: x,
                 '_plain_text': lambda x: x, 'ParseMode': SimpleNamespace(HTML='html')}
        load_functions(UI, {'send_media_panel'}, scope)
        client = SimpleNamespace(send_video=AsyncMock(return_value='sent'), send_message=AsyncMock())
        result = await scope['send_media_panel'](client, chat_id=2, video='clip.mp4', caption='caption', has_spoiler=True)
        self.assertEqual(result, 'sent')
        self.assertTrue(client.send_video.await_args.kwargs['has_spoiler'])

    async def test_converted_photo_url_decodes_html_entities(self):
        scope = {'re': re, 'os': os, '_html_mod': __import__('html'), '_BAD_IMG': {},
                 '_IMG_TAG_RE': re.compile(r'<img\s+src="((?!tg://)[^"]*)"[^>]*>'),
                 '_ANY_TAG_RE': re.compile(r'<(/?)([a-zA-Z0-9_-]+)([^>]*)>'),
                 '_TABLE_RE': re.compile(r'<table\b[^>]*>(.*?)</table>', re.I | re.S),
                 '_table_to_lines': lambda m: '', '_beautify': lambda text: text,
                 '_ALLOWED_TG_TAGS': {'b'}}
        load_functions(RICH, {'_rich_html_to_tg_html'}, scope)
        text, image = scope['_rich_html_to_tg_html']('<img src="https://example.org/a.jpg?x=1&amp;y=2"/><b>Hi</b>')
        self.assertEqual(image, 'https://example.org/a.jpg?x=1&y=2')
        self.assertEqual(text, '<b>Hi</b>')
