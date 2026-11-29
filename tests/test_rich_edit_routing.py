"""Pin the rich-edit self-routing inside the monkey-patch guard.

Rich content (h4/p/br/img/tables…) fed into classic Bot API edit_* raises an
unparseable-message error that callers swallow — the "edit never happened"
bug. The guard must instead route that traffic through the Richgram lane,
with delete-and-repost as the last resort.
"""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "waifu/aoiwaifu/unit/aoi_parse_fix.py"


def _extract_nodes():
    src = GUARD.read_text(encoding="utf-8")
    tree = ast.parse(src)
    wanted_funcs = {"_looks_rich", "_extract_chat_message_ids", "strip_formatting_tags"}
    wanted_assigns = {"_RICH_CONTENT_RE", "_HTML_TAG_RE"}
    nodes = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted_funcs:
            nodes.append(node)
        elif isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if any(t in wanted_assigns for t in targets):
                nodes.append(node)
    return nodes


def _namespace():
    import html
    ns = {"re": re, "html": html}
    for node in _extract_nodes():
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(GUARD), "exec"), ns)
    return ns


NS = _namespace()


class LooksRichTests(unittest.TestCase):
    def test_rich_card_structure_is_detected(self):
        looks_rich = NS["_looks_rich"]
        for sample in (
            "<h4>🛍️ Shop Character</h4><blockquote>x</blockquote>",
            "<p>hint</p>",
            "line one<br>line two",
            '<img src="https://catbox.moe/x.mp4"/>',
            "<table><tr><td>a</td></tr></table>",
            "<aside>callout</aside>",
            "<mark>focus</mark>",
            "<button type=\"url\">open</button>",
            "<ul><li>item</li></ul>",
            "<sub>1</sub>",
            "<details><summary>s</summary>d</details>",
            "<tg-math-block>x</tg-math-block>",
        ):
            with self.subTest(sample=sample):
                self.assertTrue(looks_rich(sample))

    def test_classic_telegram_html_is_not_rich(self):
        looks_rich = NS["_looks_rich"]
        for sample in (
            "plain text",
            "<b>bold</b> and <i>italic</i>",
            "<blockquote>quote</blockquote>",
            "<code>x = 1</code>",
            "<pre>mono</pre>",
            '<a href="https://example.com">link</a>',
            '<tg-emoji emoji-id="123">🔥</tg-emoji>',
            "&amp; <code>entities</code> &lt;ok&gt;",
        ):
            with self.subTest(sample=sample):
                self.assertFalse(looks_rich(sample))
        self.assertFalse(looks_rich(None))
        self.assertFalse(looks_rich(""))


class ExtractChatMessageIdsTests(unittest.TestCase):
    def test_message_bound_edit(self):
        class Chat:
            id = -100123
        class Message:
            chat = Chat()
            id = 4242
        self.assertEqual(NS["_extract_chat_message_ids"]((Message(),), {}), (-100123, 4242))

    def test_callback_query_bound_edit(self):
        class Chat:
            id = -100999
        class Message:
            chat = Chat()
            id = 4243
        class Cb:
            message = Message()
        self.assertEqual(NS["_extract_chat_message_ids"]((Cb(),), {}), (-100999, 4243))

    def test_client_bound_edit_with_kwargs(self):
        self.assertEqual(
            NS["_extract_chat_message_ids"](("CLIENT",), {"chat_id": "123", "message_id": "77"}),
            (123, 77),
        )

    def test_client_bound_edit_positional(self):
        self.assertEqual(NS["_extract_chat_message_ids"](("CLIENT", -100555, 88), {}), (-100555, 88))

    def test_client_bound_edit_mixed(self):
        self.assertEqual(NS["_extract_chat_message_ids"](("CLIENT",), {"chat_id": -100555}), (-100555, None))
        self.assertEqual(NS["_extract_chat_message_ids"](("CLIENT", "99"), {"chat_id": -100555}), (-100555, 99))

    def test_unresolvable_returns_nones(self):
        self.assertEqual(NS["_extract_chat_message_ids"]((), {}), (None, None))


class GuardSourceTests(unittest.TestCase):
    def test_guard_self_routes_rich_edits_everywhere(self):
        source = GUARD.read_text(encoding="utf-8")
        self.assertIn("def _looks_rich(", source)
        self.assertIn("async def _rich_lane_edit(", source)
        self.assertIn("async def _repost_rich(", source)
        # the text/caption wrapper routes rich payloads through the rich lane
        send_start = source.index("def _wrap_send_or_edit(")
        media_start = source.index("def _wrap_edit_media(")
        send_block, media_block = source[send_start:media_start], source[media_start:]
        self.assertIn("_rich_lane_edit(", send_block)
        self.assertIn("_repost_rich(", send_block)
        self.assertIn("_rich_lane_edit(", media_block)
        self.assertIn("_repost_rich(", media_block)
        # rich-lane calls (rich_text kwargs) pass through untouched
        self.assertIn('"rich_text", "rich_text_parse_mode", "rich_preview", "rich_preview_parse_mode"', source)
        # media captions are normalized to Telegram-safe HTML before the classic call
        self.assertIn("_rich_html_to_tg_html", media_block)


if __name__ == "__main__":
    unittest.main()
