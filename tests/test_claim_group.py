"""/allowclaim — owner-configured claim group helpers and handler wiring."""
import ast
import html
import importlib.util
import re
import sys
import types
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WAIFU = ROOT / "waifu" / "aoiwaifu"
HELP = WAIFU / "unit" / "aoi_help.py"
HCLAIM = WAIFU / "modules" / "hclaim.py"


def _load_claim_settings():
    spec = importlib.util.spec_from_file_location(
        "claim_settings", WAIFU / "unit" / "claim_settings.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cs = _load_claim_settings()


class ParseClaimGroupIdTests(unittest.TestCase):
    def test_accepts_negative_group_ids_and_plain_ids(self):
        self.assertEqual(cs.parse_claim_group_id("-1001234567890"), -1001234567890)
        self.assertEqual(cs.parse_claim_group_id("  -100999  "), -100999)
        self.assertEqual(cs.parse_claim_group_id(12345), 12345)

    def test_rejects_garbage_and_zero(self):
        for bad in ("", "   ", None, "abc", "-100x", "0", True, -0):
            self.assertIsNone(cs.parse_claim_group_id(bad), repr(bad))


class ResolveClaimGateTests(unittest.TestCase):
    def test_database_setting_wins_over_env(self):
        doc = {"key": "claim_group", "chat_id": -100222, "title": "Waifu Lounge"}
        self.assertEqual(cs.resolve_claim_gate(doc, "-100111"), (-100222, "Waifu Lounge"))

    def test_invalid_database_doc_falls_back_to_env(self):
        for doc in (None, {}, {"chat_id": "nope"}, {"chat_id": 0}, {"key": "claim_group"}):
            self.assertEqual(cs.resolve_claim_gate(doc, "-100111"), (-100111, None), repr(doc))

    def test_string_chat_id_in_doc_is_parsed(self):
        doc = {"chat_id": "-100333", "title": "  Anime Hall  "}
        self.assertEqual(cs.resolve_claim_gate(doc, None), (-100333, "Anime Hall"))

    def test_nothing_configured_means_unrestricted(self):
        self.assertEqual(cs.resolve_claim_gate(None, ""), (None, None))
        self.assertEqual(cs.resolve_claim_gate(None, None), (None, None))


class IsClaimAllowedTests(unittest.TestCase):
    def test_unconfigured_allows_everything(self):
        self.assertTrue(cs.is_claim_allowed(-1001, None))
        self.assertTrue(cs.is_claim_allowed(555, ""))

    def test_configured_group_only(self):
        self.assertTrue(cs.is_claim_allowed(-100111, -100111))
        self.assertTrue(cs.is_claim_allowed("-100111", "-100111"))
        self.assertFalse(cs.is_claim_allowed(-100222, -100111))
        self.assertFalse(cs.is_claim_allowed(12345, -100111))


class BuildClaimSettingTests(unittest.TestCase):
    def test_document_shape(self):
        now = datetime(2026, 11, 26, 12, 0, 0)
        doc = cs.build_claim_setting(-100111, "Waifu Lounge", 42, now)
        self.assertEqual(doc, {
            "key": "claim_group",
            "chat_id": -100111,
            "title": "Waifu Lounge",
            "set_by": 42,
            "set_at": now,
        })

    def test_blank_title_becomes_none(self):
        doc = cs.build_claim_setting(-100111, "   ", 42, datetime(2026, 11, 26))
        self.assertIsNone(doc["title"])


class HclaimHandlerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = HCLAIM.read_text(encoding="utf-8")
        module = ast.parse(source, filename=str(HCLAIM))
        helpers = [
            node for node in module.body
            if isinstance(node, ast.FunctionDef)
            and node.name in {"_claim_group_label", "_claim_redirect_details"}
        ]
        cls.module_globals = {"html": html}
        helper_module = ast.Module(body=helpers, type_ignores=[])
        exec(compile(helper_module, str(HCLAIM), "exec"), cls.module_globals)

    def test_claim_redirect_includes_escaped_configured_invite(self):
        details = self.module_globals["_claim_redirect_details"]
        body, invite_url = details(-100123, "Nyxa & Friends", 'https://t.me/+abc"<unsafe>')

        self.assertEqual(invite_url, 'https://t.me/+abc"<unsafe>')
        self.assertIn("<b>Nyxa &amp; Friends</b>", body)
        self.assertIn('href="https://t.me/+abc&quot;&lt;unsafe&gt;"', body)
        self.assertIn("&quot;&lt;unsafe&gt;", body)

    def test_claim_redirect_omits_invite_link_when_unconfigured(self):
        body, invite_url = self.module_globals["_claim_redirect_details"](
            -100123, None, "   "
        )

        self.assertIsNone(invite_url)
        self.assertNotIn("Invite link", body)
        self.assertNotIn("href=", body)

    def test_join_button_uses_the_configured_invite_url(self):
        source = HCLAIM.read_text(encoding="utf-8")
        self.assertIn("if invite_url:", source)
        self.assertIn("premium_button('Join now'", source)
        self.assertIn("url=invite_url", source)

    def test_allowclaim_is_owner_gated_and_registered(self):
        source = HCLAIM.read_text(encoding="utf-8")
        self.assertIn("filters.command('allowclaim')", source)
        allow_body = source[source.index("filters.command('allowclaim')"):source.index("filters.command(['hclaim'")]
        self.assertIn("OWNER_ID", allow_body)
        self.assertIn("message.from_user.id != OWNER_ID", allow_body)

    def test_hclaim_consults_the_configured_gate(self):
        source = HCLAIM.read_text(encoding="utf-8")
        claim_body = source[source.index("filters.command(['hclaim'"):]
        self.assertIn("is_claim_allowed", claim_body)
        self.assertIn("_get_claim_gate", claim_body)
        # the old env-only gate must be gone
        self.assertNotIn("SUPPORT_CHAT_ID as chat", source)

    def test_help_advertises_allowclaim_and_claim_group(self):
        help_text = HELP.read_text(encoding="utf-8")
        self.assertIn("/allowclaim", help_text)


if __name__ == "__main__":
    unittest.main()
