import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OWNER = ROOT / "waifu/aoiwaifu/modules/owner.py"


class OwnerPanelTests(unittest.TestCase):
    def setUp(self):
        self.source = OWNER.read_text(encoding="utf-8")

    def test_panel_is_private_owner_gated_and_uses_shared_richgram_ui(self):
        self.assertIn('filters.command(["owner", "panel"]) & filters.private', self.source)
        self.assertIn("message.from_user.id != OWNER_ID", self.source)
        self.assertIn("callback_query.from_user.id != OWNER_ID", self.source)
        self.assertIn("premium_button(", self.source)
        self.assertIn("reply_panel(", self.source)
        self.assertIn("edit_panel(", self.source)

    def test_panel_covers_common_owner_workflows(self):
        for page in ("characters", "economy", "spawning", "safety"):
            self.assertIn(f'"{page}": (', self.source)
            self.assertIn(f'callback_data="ownerpanel:{page}"', self.source)
        for command in ("/give", "/givemoney", "/chance", "/setclaim", "/removeall"):
            self.assertIn(command, self.source)


class OwnerControlCenterTests(unittest.TestCase):
    def setUp(self):
        self.source = OWNER.read_text(encoding="utf-8")

    def test_home_is_a_live_overview_with_stats(self):
        self.assertIn("async def _live_stats(", self.source)
        for metric in ("collectors", "groups", "premium", "maintenance", "backup", "uptime"):
            self.assertIn(metric, self.source.lower())
        self.assertIn('callback_data="oact:refresh"', self.source)
        self.assertIn("rich_table(", self.source)

    def test_unified_sections_exist(self):
        for page in ("premium", "music", "system", "danger"):
            self.assertIn(f'"{page}": (', self.source)
        for page in ("premium", "music", "system", "danger", "audit"):
            self.assertIn(f'ownerpanel:{page}', self.source)
        self.assertIn("ownerpanel:(home|characters|economy|premium|spawning|safety|music|system|danger|audit)", self.source)
        # Music sudo coverage is documented with the real strings-command names.
        for command in ("/maintenance", "/logger", "/gban", "/blacklistchat", "/set_video_limit", "/addsudo"):
            self.assertIn(command, self.source)

    def test_risky_actions_require_confirmation(self):
        # Every dangerous action is confirm-gated and audit-logged.
        for key in ("maint_toggle", "logger_toggle", "backup_now", "restart_process"):
            self.assertIn(f'"{key}"', self.source)
        self.assertIn('callback_data=f"oriskgo:{key}"', self.source)
        self.assertIn("_RISK_CONFIRM", self.source)
        self.assertIn("_audit(", self.source)
        self.assertIn("Confirm", self.source)
        # No direct execution path from the prompt callback.
        prompt = self.source.split("async def owner_risk_prompt", 1)[1].split("@app.on_callback_query", 1)[0]
        self.assertNotIn("_toggle_maintenance()", prompt)
        self.assertNotIn("create_backup()", prompt)
        self.assertNotIn("_restart_now()", prompt)
        self.assertIn("_confirm_card(key)", prompt)

    def test_maintenance_toggle_semantics_are_not_inverted(self):
        # Music DB: doc present == maintenance ON (sudo-only). Guard the pin.
        self.assertIn("under_maintenance = not await is_maintenance()", self.source)

    def test_restart_is_real_and_multi_platform(self):
        self.assertIn("os.execvpe(sys.executable", self.source)
        self.assertIn("SERVICE_NAME", self.source)
        self.assertIn("systemctl restart", self.source)

    def test_premium_quick_flow_is_button_driven(self):
        for step in ("oprem:grant", "oprem:revoke", "oprem:check", "oprem:cancel", "oprem:dur:", "oprem:tier:"):
            self.assertIn(step, self.source)
        self.assertIn("_QUICK_STATE", self.source)
        self.assertIn("grant_premium(", self.source)
        self.assertIn("revoke_premium(", self.source)
        # Next DM message resolves the target.
        self.assertIn("async def owner_flow_message", self.source)
        self.assertIn("_resolve_target(", self.source)

    def test_audit_log_page(self):
        self.assertIn("async def owner_panel_page", self.source)
        self.assertIn("_audit_block()", self.source)


if __name__ == "__main__":
    unittest.main()
