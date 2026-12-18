"""Regression tests for note/filter commands that save replied-to content."""
import ast
import html
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
NOTES_FILTERS = ROOT / "music/AoiMusic/plugins/manage/notes_filters.py"
PURGE = ROOT / "music/AoiMusic/plugins/manage/purge.py"
MANAGE_HELPERS = ROOT / "music/AoiMusic/utils/manage_helpers.py"
REPLY_HELPERS = ROOT / "fiona_shared/replies.py"
MANAGE_DB = ROOT / "music/AoiMusic/utils/manage_db.py"
_HANDLER_NAMES = {"save_note_cmd", "save_filter_cmd"}
_HELPER_NAMES = {
    "_extract_media",
    "_message_content",
    "_command_payload",
    "_command_arguments",
    "_saved_reply_format",
    "_saved_keyboard",
    "set_rules_cmd",
    "get_rules_cmd",
    "notes_and_filters_watcher",
    "_send_saved_item",
    *_HANDLER_NAMES,
}


def _load_fetch_replied_message():
    tree = ast.parse(REPLY_HELPERS.read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "fetch_replied_message"
    )
    namespace = {
        "Any": object,
        "logger": SimpleNamespace(warning=lambda *_args: None),
    }
    exec(
        compile(ast.Module(body=[function], type_ignores=[]), str(REPLY_HELPERS), "exec"),
        namespace,
    )
    return namespace["fetch_replied_message"]


def _load_note_filter_helpers():
    tree = ast.parse(NOTES_FILTERS.read_text(encoding="utf-8"))
    functions = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in _HELPER_NAMES:
            node.decorator_list = []
            functions.append(node)

    saved_notes = []
    saved_filters = []
    replies = []
    log_warnings = []

    async def resolve_chat_id(_message):
        return -100123

    async def check_admin_and_bot(*_args):
        return True

    async def save_note(*args, **kwargs):
        saved_notes.append((args, kwargs))

    async def save_filter(*args, **kwargs):
        saved_filters.append((args, kwargs))

    async def mgmt_reply(_message, text, **_kwargs):
        replies.append(text)

    namespace = {
        "Message": object,
        "ParseMode": SimpleNamespace(DISABLED="disabled", HTML="html"),
        "SimpleNamespace": SimpleNamespace,
        "urlsplit": __import__("urllib.parse", fromlist=["urlsplit"]).urlsplit,
        "InlineKeyboardButton": lambda text, url: SimpleNamespace(text=text, url=url),
        "InlineKeyboardMarkup": lambda rows: SimpleNamespace(inline_keyboard=rows),
        "NO_PREVIEW": object(),
        "LOGGER": SimpleNamespace(warning=lambda *args: log_warnings.append(args)),
        "resolve_chat_id": resolve_chat_id,
        "fetch_replied_message": _load_fetch_replied_message(),
        "check_admin_and_bot": check_admin_and_bot,
        "save_note": save_note,
        "save_filter": save_filter,
        "mgmt_reply": mgmt_reply,
        "pe": lambda *_args: "",
        "esc": lambda value: html.escape(str(value)),
        "_is_command_text": lambda text: text.startswith(("/", "!", "nyxa ")) or text.startswith("filter "),
    }
    exec(
        compile(ast.Module(body=functions, type_ignores=[]), str(NOTES_FILTERS), "exec"),
        namespace,
    )
    return namespace, saved_notes, saved_filters, replies, log_warnings


def _load_del_handler():
    tree = ast.parse(PURGE.read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "del_message_cmd"
    )
    function.decorator_list = []
    replies = []

    async def check_admin_and_bot(*_args):
        return True

    async def mgmt_reply(_message, text, **_kwargs):
        replies.append(text)

    namespace = {
        "Message": object,
        "fetch_replied_message": _load_fetch_replied_message(),
        "check_admin_and_bot": check_admin_and_bot,
        "mgmt_reply": mgmt_reply,
        "pe": lambda *_args: "",
        "esc": str,
    }
    exec(
        compile(ast.Module(body=[function], type_ignores=[]), str(PURGE), "exec"),
        namespace,
    )
    return namespace["del_message_cmd"], replies


def _load_management_reply():
    tree = ast.parse(MANAGE_HELPERS.read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "mgmt_reply"
    )
    namespace = {
        "Message": object,
        "Optional": Optional,
        "InlineKeyboardMarkup": object,
        "ParseMode": SimpleNamespace(HTML="html", DISABLED="disabled"),
        "NO_PREVIEW": object(),
        "LOGGER": SimpleNamespace(warning=lambda *_args: None),
        "html": html,
        "re": re,
    }
    exec(
        compile(ast.Module(body=[function], type_ignores=[]), str(MANAGE_HELPERS), "exec"),
        namespace,
    )
    return namespace["mgmt_reply"]


def _reply_message(*, text=None, caption=None, photo=None):
    return SimpleNamespace(
        text=text,
        caption=caption,
        photo=photo,
        video=None,
        document=None,
        sticker=None,
        animation=None,
        audio=None,
        voice=None,
    )


class ReplyCommandTests(unittest.IsolatedAsyncioTestCase):
    async def test_reply_resolver_fetches_missing_reply_object_by_message_id(self):
        fetch_replied_message = _load_fetch_replied_message()
        target = _reply_message(text="Original message")
        calls = []

        async def get_messages(chat_id, message_id, *, replies):
            calls.append((chat_id, message_id, replies))
            return target

        client = SimpleNamespace(get_messages=get_messages)
        message = SimpleNamespace(
            chat=SimpleNamespace(id=-100123),
            reply_to_message=None,
            reply_to_message_id=456,
        )

        result = await fetch_replied_message(client, message)

        self.assertIs(result, target)
        self.assertEqual(calls, [(-100123, 456, 0)])

    async def test_reply_resolver_uses_parsed_reply_without_extra_fetch(self):
        fetch_replied_message = _load_fetch_replied_message()
        target = _reply_message(text="Already parsed")

        async def get_messages(*_args, **_kwargs):
            self.fail("the parsed reply should be reused")

        result = await fetch_replied_message(
            SimpleNamespace(get_messages=get_messages),
            SimpleNamespace(reply_to_message=target),
        )

        self.assertIs(result, target)

    async def test_rules_keep_first_word_and_escape_html(self):
        namespace, _notes, _filters, replies, _logs = _load_note_filter_helpers()
        saved = []
        async def set_rules(chat_id, text): saved.append((chat_id, text))
        async def get_rules(chat_id): return saved[-1][1]
        namespace['set_rules'], namespace['get_rules'] = set_rules, get_rules
        message = SimpleNamespace(command=['setrules', 'Be', 'kind'], text='Nyxa setrules Be <kind> & helpful', caption=None)
        await namespace['set_rules_cmd'](None, message)
        self.assertEqual(saved, [(-100123, 'Be <kind> & helpful')])
        await namespace['get_rules_cmd'](None, message)
        self.assertIn('Be &lt;kind&gt; &amp; helpful', replies[-1])
        message.command, message.text = ['setrules', 'Kindness'], '/setrules Kindness'
        await namespace['set_rules_cmd'](None, message)
        self.assertEqual(saved[-1][1], 'Kindness')

    async def test_filter_watcher_ignores_prefix_and_bare_commands(self):
        namespace, *_ = _load_note_filter_helpers()
        calls = []
        async def get_all_filters(chat_id): calls.append(chat_id); return []
        namespace['get_all_filters'] = get_all_filters
        for text in ['/filter hi', '!filter hi', 'nyxa filter hi', 'filter hi']:
            await namespace['notes_and_filters_watcher'](None, SimpleNamespace(text=text, chat=SimpleNamespace(id=1)))
        self.assertFalse(calls)
        await namespace['notes_and_filters_watcher'](None, SimpleNamespace(text='hello', chat=SimpleNamespace(id=1)))
        self.assertEqual(calls, [1])

    async def test_filter_saves_text_from_replied_message(self):
        namespace, _notes, saved_filters, replies, _logs = _load_note_filter_helpers()
        content = "Reply text with <angle brackets> & ampersand"
        message = SimpleNamespace(
            command=["filter", "hello"],
            text="/filter hello",
            caption=None,
            reply_to_message=_reply_message(text=content),
        )

        await namespace["save_filter_cmd"](object(), message)

        self.assertEqual(
            saved_filters,
            [(( -100123, "hello"), {"text": content, "file_id": None, "media_type": None})],
        )
        self.assertEqual(len(replies), 1)

    async def test_filter_fetches_reply_when_library_omits_reply_object(self):
        namespace, _notes, saved_filters, _replies, _logs = _load_note_filter_helpers()
        content = "Fetched reply text"
        calls = []

        async def get_messages(chat_id, message_id, *, replies):
            calls.append((chat_id, message_id, replies))
            return _reply_message(text=content)

        message = SimpleNamespace(
            command=["filter", "hello"],
            text="/filter hello",
            caption=None,
            chat=SimpleNamespace(id=-100123),
            reply_to_message=None,
            reply_to_message_id=789,
        )

        await namespace["save_filter_cmd"](SimpleNamespace(get_messages=get_messages), message)

        self.assertEqual(calls, [(-100123, 789, 0)])
        self.assertEqual(saved_filters[0][1]["text"], content)

    async def test_filter_supports_caption_commands_and_reply_captions(self):
        namespace, _notes, saved_filters, _replies, _logs = _load_note_filter_helpers()
        message = SimpleNamespace(
            command=["filter", "hello"],
            text=None,
            caption="/filter hello",
            reply_to_message=_reply_message(caption="Photo caption response"),
        )

        await namespace["save_filter_cmd"](object(), message)

        self.assertEqual(saved_filters[0][0], (-100123, "hello"))
        self.assertEqual(saved_filters[0][1]["text"], "Photo caption response")

    async def test_filter_without_keyword_explains_reply_syntax(self):
        namespace, _notes, saved_filters, replies, _logs = _load_note_filter_helpers()
        message = SimpleNamespace(
            command=["filter"],
            text="/filter",
            caption=None,
            reply_to_message=_reply_message(text="Response to save"),
        )

        await namespace["save_filter_cmd"](object(), message)

        self.assertEqual(saved_filters, [])
        self.assertIn("keyword", replies[0].lower())
        self.assertIn("/filter &lt;keyword&gt;", replies[0])
        self.assertIn("/filter hello", replies[0])

    async def test_filter_without_reply_or_inline_response_explains_both_options(self):
        namespace, _notes, saved_filters, replies, _logs = _load_note_filter_helpers()
        message = SimpleNamespace(
            command=["filter", "hello"],
            text="/filter hello",
            caption=None,
            reply_to_message=None,
        )

        await namespace["save_filter_cmd"](object(), message)

        self.assertEqual(saved_filters, [])
        self.assertIn("/filter &lt;keyword&gt;", replies[0])
        self.assertIn("/filter &lt;keyword&gt; &lt;response&gt;", replies[0])

    async def test_word_prefix_preserves_inline_note_and_filter_payload(self):
        namespace, notes, saved_filters, _replies, _logs = _load_note_filter_helpers()
        for cmd, handler in (("save", "save_note_cmd"), ("filter", "save_filter_cmd")):
            message = SimpleNamespace(command=[cmd, "hello", "inline", "response"],
                                      text=f"Nyxa {cmd} hello inline response", caption=None,
                                      reply_to_message=None)
            await namespace[handler](object(), message)
        self.assertEqual(notes[0][1]["text"], "inline response")
        self.assertEqual(saved_filters[0][1]["text"], "inline response")

    async def test_overwriting_plain_notes_and_filters_clears_old_rich_fields(self):
        tree = ast.parse(MANAGE_DB.read_text(encoding='utf-8'))
        nodes = [node for node in tree.body if isinstance(node, ast.AsyncFunctionDef) and node.name in {'save_note', 'save_filter'}]
        calls = []
        async def update(*args, **kwargs): calls.append((args, kwargs))
        collection = SimpleNamespace(update_one=update)
        namespace = {'Optional': Optional, 'notes_col': collection, 'filters_col': collection}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(MANAGE_DB), 'exec'), namespace)
        await namespace['save_note'](-1, 'hi', text='plain')
        await namespace['save_filter'](-1, 'hi', text='plain')
        for args, _kwargs in calls:
            self.assertIsNone(args[1]['$set']['text_html'])
            self.assertIsNone(args[1]['$set']['buttons'])

    async def test_replied_filter_preserves_format_and_safe_url_buttons(self):
        namespace, _notes, saved_filters, _replies, _logs = _load_note_filter_helpers()
        class RichText(str):
            @property
            def html(self): return '<b>Hi</b> &amp; welcome'
        reply = _reply_message(text=RichText('Hi & welcome'))
        reply.entities = [object()]
        reply.reply_markup = SimpleNamespace(inline_keyboard=[[
            SimpleNamespace(text='Open', url='https://example.org/page'),
            SimpleNamespace(text='Unsafe', url='javascript:alert(1)'),
            SimpleNamespace(text='Callback', callback_data='delete'),
            SimpleNamespace(text='Credentials', url='https://user:pass@example.org'),
        ]])
        message = SimpleNamespace(command=['filter', 'hi'], text='/filter hi', caption=None, reply_to_message=reply)
        await namespace['save_filter_cmd'](object(), message)
        data = saved_filters[0][1]
        self.assertEqual(data['text_html'], '<b>Hi</b> &amp; welcome')
        self.assertEqual(data['buttons'], [[{'text': 'Open', 'url': 'https://example.org/page'}]])
        calls = []
        async def send(text, **kwargs): calls.append((text, kwargs))
        await namespace['_send_saved_item'](SimpleNamespace(reply_text=send), data)
        self.assertEqual(calls[0][0], '<b>Hi</b> &amp; welcome')
        self.assertEqual(calls[0][1]['parse_mode'], 'html')
        self.assertEqual(calls[0][1]['reply_markup'].inline_keyboard[0][0].url, 'https://example.org/page')

    async def test_inline_override_does_not_copy_reply_format_or_buttons(self):
        namespace, _notes, saved_filters, _replies, _logs = _load_note_filter_helpers()
        class RichText(str):
            @property
            def html(self): return '<b>replied</b>'
        reply = _reply_message(text=RichText('replied'))
        reply.entities = [object()]
        reply.reply_markup = SimpleNamespace(inline_keyboard=[[SimpleNamespace(text='link', url='https://example.org')]])
        message = SimpleNamespace(command=['filter', 'hi', 'override'], text='/filter hi override', caption=None, reply_to_message=reply)
        await namespace['save_filter_cmd'](object(), message)
        self.assertNotIn('text_html', saved_filters[0][1])
        self.assertNotIn('buttons', saved_filters[0][1])

    async def test_formatted_media_caption_and_plain_fallback(self):
        namespace, _notes, _filters, _replies, _logs = _load_note_filter_helpers()
        calls = []
        async def photo(fid, **kwargs):
            calls.append((fid, kwargs))
            raise ValueError('unsupported markup')
        async def text(value, **kwargs): calls.append((value, kwargs))
        message = SimpleNamespace(reply_photo=photo, reply_text=text)
        await namespace['_send_saved_item'](message, {'file_id': 'abc', 'media_type': 'photo', 'text':'Hello', 'text_html':'<b>Hello</b>'})
        self.assertEqual(calls[0][1]['caption'], '<b>Hello</b>')
        self.assertEqual(calls[0][1]['parse_mode'], 'html')
        self.assertEqual(calls[1][0], 'Hello')
        self.assertEqual(calls[1][1]['parse_mode'], 'disabled')

    async def test_stored_buttons_are_revalidated(self):
        namespace, *_ = _load_note_filter_helpers()
        markup = namespace['_saved_keyboard']({'buttons': [[{'text':'x','url':'https://example.org'},
                                                            {'text':'bad','url':'file:///etc/passwd'},
                                                            {'text':'bad','url':'https://u:p@example.org'}]]})
        self.assertEqual(len(markup.inline_keyboard[0]), 1)

    async def test_filter_prefers_explicit_payload_over_replied_content(self):
        namespace, _notes, saved_filters, _replies, _logs = _load_note_filter_helpers()
        message = SimpleNamespace(
            command=["filter", "hello", "inline", "response"],
            text="/filter hello inline response",
            caption=None,
            reply_to_message=_reply_message(text="replied content"),
        )

        await namespace["save_filter_cmd"](object(), message)

        self.assertEqual(saved_filters[0][1]["text"], "inline response")

    async def test_delete_without_actual_reply_explains_how_to_use_it(self):
        delete_handler, replies = _load_del_handler()
        message = SimpleNamespace(
            chat=SimpleNamespace(id=-100123),
            reply_to_message=None,
        )

        await delete_handler(object(), message)

        self.assertIn("Reply directly", replies[0])
        self.assertIn("/del", replies[0])
        self.assertIn("not as a new chat message", replies[0])

    async def test_delete_fetches_reply_when_library_omits_reply_object(self):
        delete_handler, _replies = _load_del_handler()
        deleted = []

        async def delete_target():
            deleted.append("target")

        async def delete_command():
            deleted.append("command")

        target = SimpleNamespace(id=321, empty=False, delete=delete_target)
        calls = []

        async def get_messages(chat_id, message_id, *, replies):
            calls.append((chat_id, message_id, replies))
            return target

        message = SimpleNamespace(
            chat=SimpleNamespace(id=-100123),
            reply_to_message=None,
            reply_to_message_id=321,
            delete=delete_command,
        )

        await delete_handler(SimpleNamespace(get_messages=get_messages), message)

        self.assertEqual(calls, [(-100123, 321, 0)])
        self.assertEqual(deleted, ["target", "command"])

    async def test_save_note_accepts_reply_text_and_media(self):
        namespace, saved_notes, _filters, _replies, _logs = _load_note_filter_helpers()
        content = "Saved text from another user"
        message = SimpleNamespace(
            command=["save", "welcome"],
            text="/save welcome",
            caption=None,
            reply_to_message=_reply_message(text=content),
        )

        await namespace["save_note_cmd"](object(), message)

        self.assertEqual(
            saved_notes[0],
            ((-100123, "welcome"), {"text": content, "file_id": None, "media_type": None}),
        )

        media = SimpleNamespace(file_id="file-photo-1")
        message.reply_to_message = _reply_message(photo=media)
        await namespace["save_note_cmd"](object(), message)
        self.assertEqual(saved_notes[1][1]["file_id"], "file-photo-1")
        self.assertEqual(saved_notes[1][1]["media_type"], "photo")

    async def test_save_note_fetches_reply_text_by_id(self):
        namespace, saved_notes, _filters, _replies, _logs = _load_note_filter_helpers()
        content = "Fetched note text"

        async def get_messages(chat_id, message_id, *, replies):
            self.assertEqual((chat_id, message_id, replies), (-100123, 654, 0))
            return _reply_message(text=content)

        message = SimpleNamespace(
            command=["save", "welcome"],
            text="/save welcome",
            caption=None,
            chat=SimpleNamespace(id=-100123),
            reply_to_message=None,
            reply_to_message_id=654,
        )

        await namespace["save_note_cmd"](SimpleNamespace(get_messages=get_messages), message)

        self.assertEqual(saved_notes[0][1]["text"], content)

    async def test_saved_text_with_html_characters_is_sent_as_plain_text(self):
        namespace, _notes, _filters, _replies, _logs = _load_note_filter_helpers()
        sent = []

        async def reply_text(text, **kwargs):
            sent.append((text, kwargs))

        message = SimpleNamespace(reply_text=reply_text)
        content = "Literal <not html> & quotation 'ok'"

        await namespace["_send_saved_item"](message, {"text": content})

        self.assertEqual(sent[0][0], content)
        self.assertEqual(sent[0][1]["parse_mode"], "disabled")

    async def test_saved_media_failure_falls_back_to_its_text(self):
        namespace, _notes, _filters, _replies, log_warnings = _load_note_filter_helpers()
        sent = []

        async def reply_photo(*_args, **_kwargs):
            raise RuntimeError("expired media reference")

        async def reply_text(text, **kwargs):
            sent.append((text, kwargs))

        message = SimpleNamespace(reply_photo=reply_photo, reply_text=reply_text)
        await namespace["_send_saved_item"](
            message,
            {"file_id": "expired", "media_type": "photo", "text": "Text fallback"},
        )

        self.assertEqual(sent[0][0], "Text fallback")
        self.assertTrue(log_warnings)

    async def test_management_response_falls_back_to_plain_non_reply(self):
        mgmt_reply = _load_management_reply()
        calls = []

        async def reply_text(text, **kwargs):
            calls.append((text, kwargs))
            if len(calls) == 1:
                raise ValueError("rich reply rejected")
            return "fallback sent"

        message = SimpleNamespace(chat=SimpleNamespace(id=-100123), reply_text=reply_text)
        result = await mgmt_reply(message, "<blockquote>Hello &amp; &lt;user&gt;</blockquote>")

        self.assertEqual(result, "fallback sent")
        self.assertEqual(calls[0][1]["parse_mode"], "html")
        self.assertEqual(calls[1][0], "Hello & <user>")
        self.assertEqual(calls[1][1]["parse_mode"], "disabled")
        self.assertFalse(calls[1][1]["quote"])


if __name__ == "__main__":
    unittest.main()
