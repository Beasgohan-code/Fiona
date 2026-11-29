"""Source-level guards for the Bot API 10.3 rich-message integration.

These don't need cbgram installed; they pin the wiring between rich_msg.py
and the boot sequence so a future refactor can't silently re-break real
rich messages. Rich enablement is plain cbgram (send_rich_message /
edit_message_text rich_text) — no Kurigram, no third-party package.
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RICH_MSG = ROOT / "music" / "AoiMusic" / "utils" / "rich_msg.py"
INIT = ROOT / "music" / "AoiMusic" / "__init__.py"
ASSISTANT = ROOT / "music" / "AoiMusic" / "plugins" / "sudo" / "assistant.py"


class RichMessageIntegrationTests(unittest.TestCase):
    def test_rich_msg_attempts_real_rich_messages_first(self):
        src = RICH_MSG.read_text(encoding="utf-8")
        self.assertIn("_send_rich_message", src)
        self.assertIn("_edit_rich_message", src)
        self.assertIn("_RICH_TAGS_RE", src)
        self.assertIn("tg-button", src)  # buttons stay inside the rich message
        # direct cbgram calls
        self.assertIn("send_rich_message(", src)
        self.assertIn("rich_text=", src)
        self.assertIn("rich_text_parse_mode", src)

    def test_rich_msg_keeps_button_preserving_fallbacks(self):
        src = RICH_MSG.read_text(encoding="utf-8")
        # on rich rejection the code must fall back to the plain-bubble lanes
        # with an extracted inline keyboard — never dead <b> label text
        self.assertIn("rich card send fell back to a plain bubble", src)
        self.assertIn("rich card edit fell back to a plain edit", src)
        self.assertIn("_extract_inline_keyboard", src)
        self.assertIn("send_photo", src)  # image lane untouched
        self.assertIn("def _truncate_tg_html", src)  # caption 1024 guard

    def test_send_rich_uses_compact_lane_before_rich_message(self):
        # 7808710 send order restored after the live bot rendered the
        # rich-first card as a bare image (no caption/buttons).
        src = RICH_MSG.read_text(encoding="utf-8")
        start = src.index("async def send_rich")
        end = src.index("async def send_rich_draft", start)
        block = src[start:end]
        self.assertLess(block.index("send_photo("), block.rindex("_send_rich_message("))
        self.assertIn("if not img_url and raw_html and _RICH_TAGS_RE.search(raw_html):", block)

    def test_plain_fallback_queue_keeps_keyboard(self):
        src = RICH_MSG.read_text(encoding="utf-8")
        # the photo/plain lanes must still receive the extracted markup
        self.assertIn("common_kw[\"reply_markup\"] = reply_markup", src)

    def test_no_kurigram_or_richgram_dependency(self):
        # Nyxa's rule: full cbgram stack. richgram pulls Kurigram at install
        # time which clobbers cbgram's pyrogram package, so the rich lanes go
        # through cbgram directly.
        merged = (ROOT / "requirements" / "merged.txt").read_text(encoding="utf-8")
        docker = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        for line in merged.splitlines():
            self.assertFalse(line.strip().startswith("richgram=="))
            self.assertFalse(line.strip().startswith("kurigram=="))
        self.assertNotIn("richgram", docker)
        self.assertNotIn("kurigram", docker)
        self.assertFalse((ROOT / "music" / "AoiMusic" / "richgram_compat.py").exists())

    def test_init_imports_errors_compat_first(self):
        src = INIT.read_text(encoding="utf-8")
        self.assertLess(src.index("from . import errors_compat"), src.index("from AoiMusic.core.bot import"))

    def test_assistant_management_plugin_is_sudo_only(self):
        src = ASSISTANT.read_text(encoding="utf-8")
        self.assertIn('filters.command(["assistant", "assistants"])', src)
        self.assertIn("SUDOERS", src)
        self.assertIn("/assistant join", src)
        self.assertIn("STRING_SESSIONS", src)


if __name__ == "__main__":
    unittest.main()
