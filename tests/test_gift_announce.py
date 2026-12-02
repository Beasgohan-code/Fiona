"""Pin the gift-celebration path: the confirm edit turns the confirmation
message into the public 'Gift delivered!' card (no new message is posted),
and the receiver still gets a private DM, best effort, nothing persisted."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GIFT_SRC = ROOT / "waifu" / "aoiwaifu" / "modules" / "gift.py"


def _fn(src: str, name: str) -> str:
    start = src.index(f"def {name}(") if f"def {name}(" in src else src.index(f"async def {name}(")
    end = src.index("\n@", start) if "\n@" in src[start:] else len(src)
    for marker in ("\nasync def ", "\ndef "):
        nxt = src.find(marker, start + 1)
        if nxt != -1 and nxt < end:
            end = nxt
    return src[start:end]


class GiftDeliveryCardTests(unittest.TestCase):
    def setUp(self):
        self.src = GIFT_SRC.read_text(encoding="utf-8")

    def test_confirm_path_edits_confirmation_instead_of_new_card(self):
        body = _fn(self.src, "on_callback_query")
        # No separate public 'Gift delivered!' message may be posted to the chat.
        announce = _fn(self.src, "_announce_gift")
        # No group post: the DM path has no reference to the originating chat.
        self.assertNotIn("getattr(msg, 'chat'", announce)
        self.assertNotIn("if chat_id:", announce)
        # The confirm edit carries the full public delivery card.
        self.assertIn("_gift_delivery_cards(", body)
        self.assertGreater(body.index("_gift_delivery_cards("), body.index("Gift sent successfully!"))
        # Media cards go through edit_media_caption with the public keyboard.
        media_branch = body[body.index("if msg is not None"):body.index("else:", body.index("if msg is not None"))]
        self.assertIn("edit_media_caption(msg, tr(group_caption, lang), reply_markup=group_keyboard)", media_branch)
        self.assertIn("edit_panel(callback_query.message, tr(group_caption, lang), reply_markup=group_keyboard)", media_branch)
        # The transfer (and rollback) still happens before any of this.
        self.assertGreater(body.index("_gift_delivery_cards("), body.index("rolling back sender"))

    def test_group_card_and_dm_card_built_by_shared_helper(self):
        body = _fn(self.src, "_gift_delivery_cards")
        parts = _fn(self.src, "_gift_delivery_parts")
        self.assertIn("'Gift delivered!'", body)
        self.assertIn('"A gift arrived!"', body)
        self.assertIn("tg://user?id={int(sender_id)}", parts)
        self.assertIn("tg://user?id={int(receiver_id)}", parts)
        self.assertIn("sum(bytearray(cid.encode('utf-8')))", parts)
        # Public card: From/To lines + See-collection button; DM card keeps 'Say thanks'.
        self.assertIn("extra_lines=[from_line, to_line]", body)
        self.assertIn("switch_inline_query_current_chat=f'collection.{int(receiver_id)}'", body)
        self.assertIn("giftthanks:{int(sender_id)}:{cid}", body)

    def test_announcement_is_not_persisted(self):
        # Gift-history privacy policy: nothing is ever written to Mongo here.
        for fn_name in ("_gift_delivery_cards", "_gift_delivery_parts", "_announce_gift"):
            body = _fn(self.src, fn_name)
            for token in ("user_collection", "update_one", "insert_one", "$push"):
                self.assertNotIn(token, body)

    def test_receiver_dm_is_best_effort(self):
        body = _fn(self.src, "_announce_gift")
        self.assertEqual(body.count("try:"), 1)
        self.assertIn("logger.info('Gift DM to %s failed", body)
        # Only the receiver is targeted — no group post remains.
        self.assertIn("chat_id=receiver_id", body)
        self.assertIn("send_panel(client, receiver_id, tr(dm_caption, lang), reply_markup=dm_keyboard)", body)


class GiftThanksTests(unittest.TestCase):
    def setUp(self):
        self.src = GIFT_SRC.read_text(encoding="utf-8")

    def test_thanks_button_still_wired_in_dm_keyboard(self):
        body = _fn(self.src, "_gift_delivery_cards")
        self.assertIn("giftthanks:{int(sender_id)}:{cid}", body)
        self.assertIn("dm_keyboard", body)

    def test_thanks_handler_is_guarded_and_read_only(self):
        body = _fn(self.src, "on_gift_thanks")
        # Registered on the giftthanks:* prefix.
        self.assertIn("filters.regex(r\"^giftthanks:\\d+:\")", self.src)
        # Can't thank yourself, can't double-tap for 10 minutes.
        self.assertIn("tapper.id == sender_id", body)
        self.assertIn("_thanks_guard", body)
        self.assertIn("_THANKS_COOLDOWN", body)
        # Thanks card is delivered to the GIVER.
        self.assertIn("await send_panel(client, sender_id, tr(thanks_card, lang))", body)
        # Read-only against Mongo (lookup only) — nothing is ever written.
        for token in ("update_one", "insert_one", "$push", "$inc"):
            self.assertNotIn(token, body)
        # The guard is bounded.
        self.assertIn("len(_thanks_guard) > 4096", body)


if __name__ == "__main__":
    unittest.main()
