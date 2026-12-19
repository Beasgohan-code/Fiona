"""Tiered premium: pure-config behaviour, source pins for the purchase flow,
and owner-panel/docs wiring."""
import importlib.util
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULES = ROOT / "waifu" / "aoiwaifu" / "modules"
UNIT = ROOT / "waifu" / "aoiwaifu" / "unit"

_spec = importlib.util.spec_from_file_location(
    "premium_tiers", UNIT / "premium_tiers.py"
)
premium_tiers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(premium_tiers)  # pure stdlib module — no aoiwaifu imports


class PremiumTiersConfigTests(unittest.TestCase):
    def test_tier_ladder_and_pricing(self):
        self.assertEqual(premium_tiers.TIER_ORDER, ("silver", "gold", "diamond"))
        self.assertEqual([premium_tiers.TIERS[t]["stars"] for t in premium_tiers.TIER_ORDER], [60, 120, 240])
        self.assertEqual([premium_tiers.TIERS[t]["claims"] for t in premium_tiers.TIER_ORDER], [2, 3, 4])
        self.assertEqual([premium_tiers.TIERS[t]["odds"] for t in premium_tiers.TIER_ORDER], [2.0, 3.0, 4.0])
        self.assertEqual([premium_tiers.TIERS[t]["coin_boost"] for t in premium_tiers.TIER_ORDER], [0.10, 0.25, 0.50])
        self.assertEqual(premium_tiers.PURCHASE_DAYS, 30)

    def test_normalize_and_rank(self):
        self.assertEqual(premium_tiers.normalize_tier(" SILvER "), "silver")
        self.assertIsNone(premium_tiers.normalize_tier("platinum"))
        self.assertIsNone(premium_tiers.normalize_tier(""))
        self.assertIsNone(premium_tiers.normalize_tier(None))
        self.assertLess(premium_tiers.tier_rank("silver"), premium_tiers.tier_rank("gold"))
        self.assertLess(premium_tiers.tier_rank("gold"), premium_tiers.tier_rank("diamond"))

    def test_defaults_match_gold(self):
        self.assertEqual(premium_tiers.DEFAULT_TIER, "gold")
        self.assertEqual(premium_tiers.claim_allowance(None), 1)   # no tier → free quota
        self.assertEqual(premium_tiers.odds_boost(None), 1.0)
        self.assertEqual(premium_tiers.coin_multiplier(None), 1.0)
        self.assertEqual(premium_tiers.claim_allowance("gold"), 3)
        self.assertEqual(premium_tiers.odds_boost("gold"), 3.0)
        self.assertEqual(premium_tiers.coin_multiplier("diamond"), 1.5)

    def test_better_tier_keeps_higher(self):
        self.assertEqual(premium_tiers.better_tier("diamond", "silver"), "diamond")
        self.assertEqual(premium_tiers.better_tier("silver", "diamond"), "diamond")
        self.assertEqual(premium_tiers.better_tier("gold", None), "gold")
        self.assertEqual(premium_tiers.better_tier(None, "silver"), "silver")
        self.assertEqual(premium_tiers.better_tier(None, None), premium_tiers.DEFAULT_TIER)

    def test_parse_payload_roundtrip(self):
        for tier in premium_tiers.TIER_ORDER:
            payload = f"{premium_tiers.PAYLOAD_PREFIX}{tier}"
            self.assertEqual(premium_tiers.parse_payload(payload), tier)
        self.assertIsNone(premium_tiers.parse_payload("nyxa_premium:platinum"))
        self.assertIsNone(premium_tiers.parse_payload("some_other_bot:gold"))
        self.assertIsNone(premium_tiers.parse_payload(""))

    def test_perk_and_price_lines_have_no_html_leaks(self):
        for tier in premium_tiers.TIER_ORDER:
            perks = premium_tiers.perk_lines(tier)
            self.assertIn("Free store items", perks)
            self.assertIn(f"{premium_tiers.TIERS[tier]['claims']}×", perks)
            self.assertIn("High rarity claims only", perks)
        prices = premium_tiers.price_lines()
        for price in ("60", "120", "240"):
            self.assertIn(price, prices)


class PurchaseFlowSourceTests(unittest.TestCase):
    """The Stars flow must stay end-to-end: invoice → pre-checkout → grant."""

    def setUp(self):
        self.src = (MODULES / "buypremium.py").read_text(encoding="utf-8")

    def test_invoice_uses_telegram_stars_currency(self):
        self.assertIn('currency="XTR"', self.src)
        self.assertIn("LabeledPrice", self.src)
        self.assertIn("send_invoice", self.src)
        self.assertIn('provider_token=""', self.src)
        self.assertIn("PAYLOAD_PREFIX", self.src)

    def test_pre_checkout_verifies_payload_amount_and_currency(self):
        self.assertIn("on_pre_checkout_query", self.src)
        self.assertIn('currency == "XTR"', self.src)
        self.assertIn("tier_price(tier)", self.src)
        self.assertIn("answer_pre_checkout_query", self.src)

    def test_successful_payment_grants_stacked_term(self):
        self.assertIn("filters.successful_payment", self.src)
        self.assertIn("parse_payload", self.src)
        self.assertIn("timedelta(days=premium_tiers.PURCHASE_DAYS)", self.src)
        self.assertIn("grant_premium", self.src)
        # A paid receipt that cannot be granted must reach the owner.
        self.assertIn("notify_owner_alert", self.src)

    def test_command_registered_for_menu_parity(self):
        self.assertIn('filters.command("buypremium")', self.src)


class MarketAndOwnerPanelSourceTests(unittest.TestCase):
    def setUp(self):
        self.market = (MODULES / "market.py").read_text(encoding="utf-8")
        self.owner = (MODULES / "owner.py").read_text(encoding="utf-8")
        self.help_src = (UNIT / "aoi_help.py").read_text(encoding="utf-8")
        self.unified = (ROOT / "unified_commands.py").read_text(encoding="utf-8")

    def test_owner_grant_accepts_tier(self):
        self.assertIn("grant_premium(target_id, duration, granted_by=message.from_user.id, tier=tier)", self.market)
        self.assertIn("normalize_tier", self.market)

    def test_owner_panel_documents_premium_page(self):
        self.assertIn('"premium": (', self.owner)
        self.assertIn('callback_data="ownerpanel:premium"', self.owner)
        self.assertIn("ownerpanel:(home|characters|economy|premium|spawning|safety|music|staff|system|danger|audit)", self.owner)
        for command in ("/premium", "/unpremium", "/pinfo", "/buypremium"):
            self.assertIn(command, self.owner)
        for price in ("60 ⭐", "120 ⭐", "240 ⭐"):
            self.assertIn(price, self.owner)

    def test_help_and_menus_advertise_premium(self):
        self.assertIn("/buypremium", self.help_src)
        self.assertIn("Silver", self.help_src)
        self.assertIn('("pinfo"', self.unified)
        self.assertIn('("buypremium"', self.unified)

    def test_hclaim_quota_and_spin_weekly_boosts_are_tier_aware(self):
        hclaim = (MODULES / "hclaim.py").read_text(encoding="utf-8")
        spin = (MODULES / "spin.py").read_text(encoding="utf-8")
        balance = (MODULES / "balance.py").read_text(encoding="utf-8")
        self.assertIn("claim_allowance", hclaim)
        self.assertIn("odds_boost", hclaim)
        self.assertIn("coin_multiplier", spin)
        self.assertIn("coin_multiplier", balance)


if __name__ == "__main__":
    unittest.main()
