"""Pin the upload-flow text UI and the caption-preserving channel edits.

/add, /gupload and /addchar all post character cards into the CHARA channel;
the review flow (rarity tap / cancel) edits that post in place. These tests
pin two things:

* Native media messages keep their image and swap only the caption — the
  rich/text lane blanks captions on media, so the caption lane goes first.
* Rich-embedded (<img>) posts re-attach the image when the panel lane is used.

Plus the shared usage/success/failure cards themselves.
"""
import ast
import html
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPLOAD = ROOT / "waifu" / "aoiwaifu" / "admin" / "upload.py"
ADDCHAR = ROOT / "waifu" / "aoiwaifu" / "modules" / "addchar.py"


def _fn_src(src: str, name: str, kind: str = "def") -> str:
    needle = f"async def {name}(" if f"async def {name}(" in src else f"def {name}("
    start = src.index(needle)
    end = len(src)
    for marker in ("\nasync def ", "\ndef ", "\n@"):
        nxt = src.find(marker, start + 1)
        if nxt != -1 and nxt < end:
            end = nxt
    return src[start:end]


def _exec_fn(path: Path, name: str, namespace: dict):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    node = next(
        n for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name
    )
    ns = dict(namespace)
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), ns)
    return ns[name]


def _rich_table(headers, rows):
    header = " | ".join(headers)
    body = "".join("<tr>" + " | ".join(row) + "</tr>" for row in rows)
    return f"<table><thead>{header}</thead><tbody>{body}</tbody></table>"


RARITY_STUB = {1: "⚪ Common", 2: "🔵 Rare"}


class EditChannelCardTests(unittest.TestCase):
    def test_native_media_goes_through_the_caption_lane_first(self):
        src = UPLOAD.read_text(encoding="utf-8")
        body = _fn_src(src, "edit_channel_card")
        caption_lane = body.index("edit_media_caption(")
        panel_lane = body.index("edit_panel(", caption_lane)
        self.assertLess(caption_lane, panel_lane)
        for attr in ("video", "photo", "animation", "document"):
            self.assertIn(attr, body)

    def test_rich_embedded_posts_reattach_the_image(self):
        src = UPLOAD.read_text(encoding="utf-8")
        body = _fn_src(src, "edit_channel_card")
        self.assertIn("edit_rich(", body)
        self.assertIn('<img src="', body)
        self.assertIn("media_url", body)

    def test_approve_uses_channel_card_editor_with_media_url(self):
        src = ADDCHAR.read_text(encoding="utf-8")
        body = _fn_src(src, "approve_upload")
        self.assertIn("edit_channel_card(", body)
        self.assertIn('media_url=str(upload_data.get("img_url") or "")', body)
        self.assertNotIn("await edit_panel(\n        callback_query.message,\n        _uploaded_character_panel(", body)

    def test_cancel_fetches_image_before_deleting_and_uses_channel_card_editor(self):
        src = ADDCHAR.read_text(encoding="utf-8")
        body = _fn_src(src, "cancel_upload")
        self.assertIn("find_one", body)
        self.assertLess(body.index("find_one"), body.index("delete_one"))
        self.assertIn("edit_channel_card(", body)
        self.assertIn("media_url=", body)


class UploadCardContentTests(unittest.TestCase):
    def setUp(self):
        self.ns = {
            "html": html,
            "rarity_map": RARITY_STUB,
            "rarity_premium_html": html.escape,
            "rich_card": lambda title, body, emoji="✨": f"<h4>{emoji} {title}</h4>\n{body}",
            "rich_table": _rich_table,
        }

    def test_gupload_format_card_shows_usage_example_and_rarity_index(self):
        fn = _exec_fn(UPLOAD, "gupload_format_card", self.ns)
        # _rarity_index_text is a sibling helper; exec it into the namespace first.
        self.ns["_rarity_index_text"] = _exec_fn(UPLOAD, "_rarity_index_text", dict(self.ns))
        card = _exec_fn(UPLOAD, "gupload_format_card", self.ns)()
        self.assertIn("/gupload &lt;name&gt; &lt;anime&gt; &lt;rarity number&gt;", card)
        self.assertIn("/gupload muzan-kibutsuji demon-slayer 14", card)
        self.assertIn("still requires replying to the source media", card)
        self.assertIn("<table>", card)
        self.assertIn("# | Rarity", card)
        self.assertIn("⚪ Common", card)
        self.assertIn("🔵 Rare", card)

    def test_character_added_card_renders_core_fields(self):
        card = _exec_fn(UPLOAD, "character_added_card", self.ns)(
            "16", "Ganyu", "Genshin Impact", "💮 Special Edition", "Catbox", channel="-1001"
        )
        for token in ("Character added", "#16", "Ganyu", "Genshin Impact", "💮 Special Edition", "Catbox", "-1001"):
            self.assertIn(token, card)

    def test_character_added_card_omits_optional_lines(self):
        card = _exec_fn(UPLOAD, "character_added_card", self.ns)("03", "Bulma", "Dragon Ball", "⚪ Common")
        self.assertNotIn("Host", card)
        self.assertNotIn("Posted in", card)

    def test_upload_failed_card_escapes_details(self):
        card = _exec_fn(UPLOAD, "upload_failed_card", self.ns)("bad <img> & stuff")
        self.assertIn("bad &lt;img&gt; &amp; stuff", card)
        self.assertNotIn("<img>", card)

    def test_addchar_format_card_explains_review_flow(self):
        card = _exec_fn(ADDCHAR, "addchar_format_card", self.ns)()
        self.assertIn("/addchar &lt;name&gt; &lt;anime&gt;", card)
        self.assertIn("muzan-kibutsuji", card)
        self.assertIn("nothing is added yet", card)

    def test_upload_wizard_steps_show_escaped_metadata_in_a_table(self):
        namespace = dict(self.ns)
        namespace["_media_type_label"] = lambda _source: "VIDEO"
        card = _exec_fn(UPLOAD, "_upload_step_card", namespace)(
            {
                "name": "<Muzan>",
                "anime": "Demon Slayer",
                "rarity": "⭐ Legendary",
                "source_message": None,
            },
            "review",
        )

        self.assertIn("<table>", card)
        self.assertIn("&lt;Muzan&gt;", card)
        self.assertIn("Demon Slayer", card)
        self.assertIn("VIDEO", card)
        self.assertIn("choose a host", card)

    def test_usage_replies_use_the_cards(self):
        src = (ROOT / "waifu" / "aoiwaifu" / "admin" / "upload.py").read_text(encoding="utf-8")
        self.assertGreaterEqual(src.count("reply_panel(message, gupload_format_card())"), 3)
        addchar_src = ADDCHAR.read_text(encoding="utf-8")
        self.assertIn("addchar_format_card()", addchar_src)


if __name__ == "__main__":
    unittest.main()
