"""Guard the locale files: every locale must stay key-identical to en.json,
valid JSON, and free of the corruption pattern a bad templated edit can
introduce (truncated templates missing their placeholders)."""
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LANGS = ROOT / "waifu" / "aoiwaifu" / "langs"


class LangKeyParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in sorted(LANGS.glob("*.json"))}
        assert "en.json" in cls.data

    def test_all_locales_parse_and_share_en_keys(self):
        en_keys = set(self.data["en.json"])
        for name, doc in self.data.items():
            keys = set(doc)
            missing = en_keys - keys
            extra = keys - en_keys
            self.assertFalse(missing, f"{name} is missing keys: {sorted(missing)}")
            self.assertFalse(extra, f"{name} has extra keys: {sorted(extra)}")

    def test_refer_caption_keeps_its_dynamic_fields(self):
        for name, doc in self.data.items():
            caption = doc["refer_caption"]
            for field in ("{ref_dollars}", "{ref_coins", "{referrals_count}", "{history_block}", "{ref_link}"):
                self.assertIn(field, caption, f"{name}: refer_caption lost {field}")
            # The dead dress-up milestone promise must not come back.
            self.assertNotIn("Gojo", caption, f"{name}: dead unlock promise reappeared")

    def test_dressup_caption_keeps_its_dynamic_fields(self):
        for name, doc in self.data.items():
            caption = doc["dressup_caption"]
            for field in ("{cur_energy}", "{max_energy}", "{user_tokens", "{user_coins", "{character_name}"):
                self.assertIn(field, caption, f"{name}: dressup_caption lost {field}")


if __name__ == "__main__":
    unittest.main()
