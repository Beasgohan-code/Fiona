"""Pure behavior tests for granular group locks and all-lock exceptions."""
from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
CLASSIFIER = ROOT / "music/AoiMusic/utils/manage_lock_types.py"


def _load_classifier():
    spec = importlib.util.spec_from_file_location("manage_lock_types_test", CLASSIFIER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _message(**overrides):
    values = {
        "text": None,
        "caption": None,
        "photo": None,
        "video": None,
        "audio": None,
        "voice": None,
        "document": None,
        "animation": None,
        "sticker": None,
        "video_note": None,
        "paid_media": None,
        "poll": None,
        "contact": None,
        "location": None,
        "venue": None,
        "game": None,
        "media_group_id": None,
        "reply_markup": None,
        "via_bot": None,
        "sender_chat": None,
        "from_user": None,
        "forward_origin": None,
        "forward_date": None,
        "forward_from": None,
        "forward_from_chat": None,
        "forward_sender_name": None,
        "entities": [],
        "caption_entities": [],
        "has_media_spoiler": False,
        "media": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class ManageLockClassifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.locking = _load_classifier()

    def test_exposes_masters_34_types_plus_fionas_legacy_media_lock(self):
        expected = {
            "all", "album", "anonchannel", "audio", "bot", "botlink", "button",
            "command", "contact", "document", "email", "emoji", "emojicustom",
            "forward", "forwardbot", "forwardchannel", "forwarduser", "game", "gif",
            "inline", "invitelink", "url", "location", "phone", "photo", "poll",
            "rich", "rtl", "spoiler", "sticker", "text", "video", "videonote", "voice",
            "media",
        }
        self.assertEqual(len(expected), 35)
        self.assertEqual(self.locking.LOCK_TYPES, expected)
        self.assertEqual(set(self.locking.LOCK_TYPE_DESCRIPTIONS), expected)

    def test_media_types_include_album_audio_voice_and_video_note(self):
        classify = self.locking.message_lock_types
        album = classify(_message(photo=object(), media_group_id="album-1"))
        self.assertTrue({"photo", "album", "media"} <= album)
        self.assertIn("audio", classify(_message(audio=object())))
        self.assertIn("voice", classify(_message(voice=object())))
        video_note = _message(video_note=object())
        self.assertIn("videonote", classify(video_note))
        self.assertTrue(self.locking.matches_lock(video_note, {"video": True}))
        self.assertTrue(self.locking.matches_lock(video_note, {"videonote": True}))

    def test_forward_subtypes_and_anonymous_channel_messages(self):
        classify = self.locking.message_lock_types
        bot_forward = _message(
            forward_date=1,
            forward_from=SimpleNamespace(is_bot=True),
        )
        self.assertTrue({"forward", "forwardbot"} <= classify(bot_forward))
        channel_forward = _message(forward_from_chat=SimpleNamespace(id=-100))
        self.assertTrue({"forward", "forwardchannel"} <= classify(channel_forward))

        anonymous = _message(sender_chat=SimpleNamespace(id=-99))
        self.assertIn("anonchannel", classify(anonymous, chat_id=-100))
        group_anonymous = _message(sender_chat=SimpleNamespace(id=-100))
        self.assertNotIn("anonchannel", classify(group_anonymous, chat_id=-100))

    def test_links_custom_entities_rtl_and_contact_fields(self):
        classify = self.locking.message_lock_types
        invite = classify(_message(text="Join https://t.me/+abc123"))
        self.assertTrue({"url", "invitelink"} <= invite)
        bot_link = classify(_message(text="https://t.me/nyxahelperbot"))
        self.assertIn("botlink", bot_link)
        self.assertNotIn("invitelink", bot_link)
        own_link = classify(
            _message(text="https://t.me/mygroup"),
            chat_username="mygroup",
        )
        self.assertNotIn("invitelink", own_link)
        self.assertIn("email", classify(_message(text="mail team@example.org")))
        self.assertIn("phone", classify(_message(text="call +1 (415) 555-0123")))
        self.assertIn("rtl", classify(_message(text="مرحبا")))

        entities = [
            SimpleNamespace(type="custom_emoji", offset=0, length=1),
            SimpleNamespace(type="spoiler", offset=0, length=1),
            SimpleNamespace(
                type="text_link", offset=0, length=5, url="https://t.me/+secret"
            ),
        ]
        classified = classify(_message(text="click", entities=entities))
        self.assertTrue({"emoji", "emojicustom", "spoiler", "invitelink", "url"} <= classified)

    def test_direct_locks_and_catch_all_exceptions(self):
        matches = self.locking.matches_lock
        text = _message(text="hello")
        photo = _message(photo=object())
        self.assertTrue(matches(text, {"text": True}))
        self.assertFalse(matches(text, {"photo": True}))
        self.assertTrue(matches(photo, {"all": True}))
        self.assertTrue(matches(photo, {"media": True}))
        self.assertFalse(matches(photo, {"all": True}, {"photo"}))
        self.assertFalse(matches(photo, {"all": True}, {"media"}))
        self.assertTrue(matches(text, {"all": True}))
        self.assertFalse(matches(text, {"all": True}, {"text"}))
        self.assertFalse(matches(_message(), {"all": True}))
        self.assertTrue(matches(_message(media=object()), {"all": True}))

    def test_command_button_and_rich_message_markers(self):
        classify = self.locking.message_lock_types
        command = classify(_message(text="/help"))
        self.assertTrue({"text", "command"} <= command)
        button = classify(_message(text="hello", reply_markup=object()))
        self.assertIn("button", button)
        rich = classify(_message(rich_message=object()))
        self.assertIn("rich", rich)


if __name__ == "__main__":
    unittest.main()
