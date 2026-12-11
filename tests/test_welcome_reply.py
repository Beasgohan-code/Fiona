"""Pin the /setwelcome reply-fetch behavior.

/setwelcome must fetch the replied message as the welcome: its text/caption
(with template vars) plus any photo/video/animation/document, sent with the
formatted caption on join. Falls back to the default text when a stored
media file_id goes stale.
"""

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WELCOME = ROOT / "music/AoiMusic/plugins/manage/welcome.py"
MANAGE_DB = ROOT / "music/AoiMusic/utils/manage_db.py"


class SetWelcomeReplyTests(unittest.TestCase):
    def setUp(self):
        self.source = WELCOME.read_text(encoding="utf-8")

    def test_extract_media_covers_supported_kinds(self):
        self.assertIn("def _extract_media(", self.source)
        for attr in ("photo", "video", "animation", "document"):
            self.assertIn(f'("{attr}", "{attr}")', self.source)
        self.assertIn('"type": media_type, "file_id": file_id', self.source)

    def test_setwelcome_fetches_replied_message(self):
        gate = self.source.split("async def set_welcome_cmd", 1)[1].split("@app.on_message", 1)[0]
        # Reads both caption and text from the REPLIED message, not just args.
        self.assertIn("reply = await fetch_replied_message(client, message)", gate)
        self.assertIn('getattr(reply, "caption", None)', gate)
        self.assertIn('getattr(reply, "text", None)', gate)
        self.assertIn("_extract_media(reply)", gate)
        # Media or text alone are enough to save a welcome.
        self.assertIn("if not text and not media:", gate)
        self.assertIn('"welcome_media": media', gate)

    def test_join_send_prefers_media_with_caption(self):
        gate = self.source.split("member_join_leave_handler", 1)[1]
        helper = self.source.split("async def _send_template_message", 1)[1].split(
            "async def _send_template_preview", 1
        )[0]
        for sender in ("send_photo", "send_video", "send_animation", "send_document"):
            self.assertIn(sender, helper)
        self.assertIn("_send_template_message(", gate)
        self.assertIn("media=media", gate)
        self.assertIn("caption=rendered if has_custom_text else None", helper)
        # Media-only greetings omit captions; stale media falls back to text.
        self.assertIn("if sender and file_id:", helper)
        self.assertIn("return await client.send_message(", helper)
        self.assertIn("DEFAULT_WELCOME", gate)

    def test_resetwelcome_clears_media(self):
        gate = self.source.split("async def reset_welcome_cmd", 1)[1].split("@app.on_message", 1)[0]
        self.assertIn('"welcome_media": None', gate)

    def test_manage_db_default_has_welcome_media(self):
        self.assertIn('"welcome_media": None', MANAGE_DB.read_text(encoding="utf-8"))

    def test_extract_media_logic(self):
        """Behavioral check: evaluate the real _extract_media against fakes."""
        tree = ast.parse(self.source)
        func = next(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_extract_media"
        )
        module = ast.Module(body=[func], type_ignores=[])
        code = compile(module, WELCOME.as_posix(), "exec")
        namespace: dict = {}
        exec(code, namespace)
        extract = namespace["_extract_media"]

        class Media:
            def __init__(self, fid):
                self.file_id = fid

        class Msg:
            def __init__(self, **kwargs):
                self.photo = kwargs.get("photo")
                self.video = kwargs.get("video")
                self.animation = kwargs.get("animation")
                self.document = kwargs.get("document")

        self.assertEqual(extract(Msg()), None)
        self.assertEqual(extract(Msg(photo=Media("p1"))), {"type": "photo", "file_id": "p1"})
        self.assertEqual(extract(Msg(video=Media("v1"))), {"type": "video", "file_id": "v1"})
        self.assertEqual(extract(Msg(animation=Media("g1"))), {"type": "animation", "file_id": "g1"})
        self.assertEqual(extract(Msg(document=Media("d1"))), {"type": "document", "file_id": "d1"})
        # Photo wins over document when both exist (deterministic order).
        self.assertEqual(extract(Msg(photo=Media("p"), document=Media("d")))["type"], "photo")


if __name__ == "__main__":
    unittest.main()
