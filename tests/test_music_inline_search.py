"""Inline music result payloads must be valid and resilient to sparse search data."""
import ast
import asyncio
import hashlib
import html
import re
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INLINE = ROOT / "music/AoiMusic/plugins/bot/inline.py"
DEFAULT_RESULTS = ROOT / "music/AoiMusic/utils/inlinequery.py"


def _load_function(name, namespace):
    tree = ast.parse(INLINE.read_text(encoding="utf-8"), filename=str(INLINE))
    node = next(
        item for item in tree.body
        if isinstance(item, ast.FunctionDef) and item.name == name
    )
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(INLINE), "exec"), namespace)
    return namespace[name]


def _load_search_handler(search_results=None, search_error=None):
    searches = []

    class FakeSearch:
        def __init__(self, query, limit):
            self.query = query
            self.limit = limit
            searches.append(self)

        async def next(self):
            if search_error:
                raise search_error
            return {"result": list(search_results or [])[: self.limit]}

    class FakePhoto:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    class FakeMarkup:
        def __init__(self, inline_keyboard):
            self.inline_keyboard = inline_keyboard

    namespace = {
        "asyncio": asyncio,
        "hashlib": hashlib,
        "html": html,
        "re": re,
        "_PAGE_SIZE": 15,
        "_MAX_RESULTS": 75,
        "_SEARCH_TIMEOUT": 1,
        "VideosSearch": FakeSearch,
        "InlineQueryResultPhoto": FakePhoto,
        "InlineKeyboardMarkup": FakeMarkup,
        "enums": types.SimpleNamespace(ParseMode=types.SimpleNamespace(HTML="HTML")),
        "app": types.SimpleNamespace(name="Nyxa", id=42),
        "LOGGER": lambda _name: types.SimpleNamespace(warning=lambda *args: None),
        "answer": [],
        "link_btn": lambda text, url, emoji=None: (text, url, emoji),
    }
    for name in (
        "_inline_result_id",
        "_result_thumbnail",
        "_parse_offset",
        "_display_text",
        "_result_presentation",
    ):
        _load_function(name, namespace)

    tree = ast.parse(INLINE.read_text(encoding="utf-8"), filename=str(INLINE))
    handler = next(
        item for item in tree.body
        if isinstance(item, ast.AsyncFunctionDef) and item.name == "inline_query_handler"
    )
    handler.decorator_list = []
    exec(
        compile(ast.Module(body=[handler], type_ignores=[]), str(INLINE), "exec"),
        namespace,
    )
    return namespace["inline_query_handler"], searches


class MusicInlineSearchTests(unittest.TestCase):
    def setUp(self):
        namespace = {
            "hashlib": hashlib,
            "html": html,
            "re": re,
            "_PAGE_SIZE": 15,
            "_MAX_RESULTS": 75,
        }
        self.result_id = _load_function("_inline_result_id", namespace)
        self.thumbnail = _load_function("_result_thumbnail", namespace)
        self.offset = _load_function("_parse_offset", namespace)
        self.display_text = _load_function("_display_text", namespace)
        self.presentation = _load_function("_result_presentation", namespace)

    def test_photo_results_get_bounded_unique_ids(self):
        item = {"id": "abcdefghijk", "title": "A song"}
        first = self.result_id(item, "song", 0)
        second = self.result_id(item, "song", 1)
        self.assertNotEqual(first, second)
        self.assertLessEqual(len(first), 64)
        self.assertLessEqual(len(second), 64)

    def test_thumbnail_uses_best_valid_url_or_youtube_fallback(self):
        item = {
            "id": "abcdefghijk",
            "thumbnails": [
                {"url": "bad-url"},
                {"url": "https://img.example/thumb.jpg?size=large"},
            ],
        }
        self.assertEqual(self.thumbnail(item), "https://img.example/thumb.jpg?size=large")
        self.assertEqual(self.thumbnail({"id": "abcdefghijk"}), "https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg")
        self.assertEqual(self.thumbnail({"id": "not/a/video"}), "")
        self.assertEqual(self.thumbnail({}), "")

    def test_caption_is_escaped_and_kept_within_telegram_limits(self):
        item = {
            "title": "<&>" * 100,
            "channel": {"name": "<&>" * 50, "link": "https://youtube.com/channel/test"},
            "viewCount": {"short": "<&>" * 30},
            "duration": "<&>" * 30,
            "publishedTime": "<&>" * 30,
        }

        title, description, caption, channel_link = self.presentation(item)

        self.assertEqual(len(title), 64)
        self.assertLess(len(caption), 1024)
        self.assertIn("&lt;", caption)
        self.assertNotIn("<script>", caption)
        self.assertLessEqual(len(description), 240)
        self.assertEqual(channel_link, item["channel"]["link"])

    def test_offsets_are_safe_and_bounded(self):
        self.assertEqual(self.offset("15"), 15)
        self.assertEqual(self.offset("broken"), 0)
        self.assertEqual(self.offset("999"), 60)
        self.assertEqual(self.offset(-4), 0)

    def test_dynamic_and_default_inline_results_supply_telegram_ids(self):
        dynamic = ast.parse(INLINE.read_text(encoding="utf-8"))
        photo_calls = [
            node for node in ast.walk(dynamic)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "InlineQueryResultPhoto"
        ]
        self.assertEqual(len(photo_calls), 1)
        self.assertIn("id", {kw.arg for kw in photo_calls[0].keywords})

        defaults = ast.parse(DEFAULT_RESULTS.read_text(encoding="utf-8"))
        articles = [
            node for node in ast.walk(defaults)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "InlineQueryResultArticle"
        ]
        self.assertTrue(articles)
        self.assertTrue(all("id" in {kw.arg for kw in item.keywords} for item in articles))
        static_ids = [
            next(kw.value.value for kw in item.keywords if kw.arg == "id")
            for item in articles
        ]
        self.assertEqual(len(static_ids), len(set(static_ids)))

    def test_search_handler_builds_a_page_and_advances_the_offset(self):
        videos = [
            {
                "id": f"video{index:06d}",
                "title": f"Song {index}",
                "link": f"https://www.youtube.com/watch?v=video{index:06d}",
                "thumbnails": [{"url": f"https://i.ytimg.com/vi/video{index:06d}/hqdefault.jpg"}],
                "channel": {"name": "Test artist"},
            }
            for index in range(31)
        ]
        handler, searches = _load_search_handler(videos)

        class Client:
            def __init__(self):
                self.answers = []

            async def answer_inline_query(self, query_id, **kwargs):
                self.answers.append((query_id, kwargs))

        client = Client()
        asyncio.run(handler(client, types.SimpleNamespace(id="q1", query="artist", offset="15")))

        self.assertEqual(searches[0].limit, 31)
        self.assertEqual(len(client.answers), 1)
        query_id, answer = client.answers[0]
        self.assertEqual(query_id, "q1")
        self.assertEqual(answer["next_offset"], "30")
        self.assertEqual(len(answer["results"]), 15)
        self.assertEqual(answer["results"][0].id, "yt_15_" + hashlib.sha256("video000015".encode()).hexdigest()[:24])
        self.assertEqual(len({result.id for result in answer["results"]}), 15)

    def test_search_errors_are_answered_and_collection_queries_are_delegated(self):
        class Client:
            def __init__(self):
                self.answers = []

            async def answer_inline_query(self, query_id, **kwargs):
                self.answers.append((query_id, kwargs))

        handler, _searches = _load_search_handler(search_error=RuntimeError("search failed"))
        failed_client = Client()
        asyncio.run(handler(failed_client, types.SimpleNamespace(id="q-error", query="artist", offset="")))
        self.assertEqual(failed_client.answers[0][1]["results"], [])
        self.assertEqual(failed_client.answers[0][1]["cache_time"], 3)

        delegated_handler, searches = _load_search_handler()
        delegated_client = Client()
        asyncio.run(
            delegated_handler(
                delegated_client,
                types.SimpleNamespace(id="q-collection", query="collection.123.AMV", offset=""),
            )
        )
        self.assertEqual(delegated_client.answers, [])
        self.assertEqual(searches, [])

    def test_search_handler_answers_failures_and_paginates(self):
        source = INLINE.read_text(encoding="utf-8")
        self.assertIn("except Exception as exc:", source)
        self.assertIn("next_offset=next_offset", source)
        self.assertIn("cache_time=5", source)
        self.assertIn("VideosSearch(raw_text, limit=requested_limit)", source)


if __name__ == "__main__":
    unittest.main()
