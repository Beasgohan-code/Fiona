"""Pin the gift-celebration path: public card in the confirming chat plus a
private DM to the receiver, both best effort, nothing persisted."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GIFT_SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "gift.py"


def _fn(src: str, name: str) -> str:
    start = src.index(f"async def {name}(")
    end = src.index("\n@", start) if "\n@" in src[start:] else len(src)
    next_async = src.find("\nasync def ", start + 1)
    if next_async != -1 and next_async < end:
        end = next_async
    return src[start:end]


class GiftAnnounceTests(unittest.TestCase):
    def setUp(self):
        self.src = GIFT_SRC.read_text(encoding="utf-8")

    def test_confirm_path_announces_after_transfer(self):
        body = _fn(self.src, "on_callback_query")
        # Announcement fires only after the rollback-protected transfer.
        rollback = body.index("rolling back sender")
        announce = body.index("_announce_gift(", rollback)
        self.assertGreater(announce, rollback)
        # ...and after the confirmation card is edited in place.
        self.assertGreater(announce, body.index("'Gift sent'"))
        # Announcement failures never fail the gift flow.
        section = body[announce:announce + 220]
        self.assertIn("except Exception", section)

    def test_group_card_and_receiver_dm_both_sent(self):
        body = _fn(self.src, "_announce_gift")
        self.assertIn("'Gift delivered!'", body)
        self.assertIn('"A gift arrived!"', body)
        self.assertIn("send_media_panel(", body)
        self.assertIn("send_panel(", body)
        # Group send targets the chat the callback came from; DM targets the receiver.
        self.assertIn("chat_id = getattr(getattr(msg, 'chat', None), 'id', None)", body)
        self.assertIn("await _send(receiver_id, tr(dm_caption, lang))", body)
        # The card shows From/To with tg:// mentions.
        self.assertIn("tg://user?id={int(sender_id)}", body)
        self.assertIn("tg://user?id={receiver_id}", body)
        # Deterministic flavor line (no per-run hash()).
        self.assertIn("sum(bytearray(cid.encode('utf-8')))", body)

    def test_announcement_is_not_persisted(self):
        # Gift-history privacy policy: nothing is ever written to Mongo here.
        body = _fn(self.src, "_announce_gift")
        for token in ("user_collection", "update_one", "insert_one", "$push"):
            self.assertNotIn(token, body)

    def test_announcement_errors_are_isolated(self):
        body = _fn(self.src, "_announce_gift")
        # Two independent guarded sends — group card and receiver DM.
        self.assertEqual(body.count("try:"), 2)
        self.assertIn("logger.warning('Gift group announcement failed", body)
        self.assertIn("logger.info('Gift DM to %s failed", body)


if __name__ == "__main__":
    unittest.main()
