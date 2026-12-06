import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OWNER = ROOT / "waifu/aoiwaifu/modules/owner.py"


class OwnerPanelTests(unittest.TestCase):
    def setUp(self):
        self.source = OWNER.read_text(encoding="utf-8")

    def test_panel_is_private_owner_gated_and_uses_shared_richgram_ui(self):
        self.assertIn('filters.command(["owner", "panel"]) & filters.private', self.source)
        self.assertIn("def _is_private_owner_message", self.source)
        self.assertIn("def _is_private_owner_callback", self.source)
        self.assertIn("if not _is_private_owner_message(message)", self.source)
        self.assertIn("if not await _require_private_owner_callback(callback_query)", self.source)
        self.assertIn("premium_button(", self.source)
        self.assertIn("reply_panel(", self.source)
        self.assertIn("edit_panel(", self.source)

    def test_every_callback_handler_uses_the_private_owner_guard(self):
        tree = ast.parse(self.source)
        handlers = [
            node for node in tree.body
            if isinstance(node, ast.AsyncFunctionDef)
            and any(
                isinstance(dec, ast.Call)
                and isinstance(dec.func, ast.Attribute)
                and dec.func.attr == "on_callback_query"
                for dec in node.decorator_list
            )
        ]
        self.assertGreaterEqual(len(handlers), 10)
        for handler in handlers:
            segment = ast.get_source_segment(self.source, handler) or ""
            self.assertIn(
                "_require_private_owner_callback(callback_query)",
                segment,
                f"{handler.name} must reject non-owner or non-private callbacks",
            )

    def test_panel_covers_common_owner_workflows(self):
        for page in ("characters", "economy", "spawning", "safety"):
            self.assertIn(f'"{page}": (', self.source)
            self.assertIn(f'callback_data="ownerpanel:{page}"', self.source)
        for command in ("/give", "/givemoney", "/chance", "/setclaim", "/removeall"):
            self.assertIn(command, self.source)

    def test_no_unrequested_password_gate_is_configured(self):
        env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertNotIn("OWNER_PANEL_PASSWORD", self.source)
        self.assertNotIn("OWNER_PANEL_PASSWORD", env_example)


class OwnerControlCenterTests(unittest.TestCase):
    def setUp(self):
        self.source = OWNER.read_text(encoding="utf-8")

    def test_home_is_a_live_overview_with_stats(self):
        self.assertIn("async def _live_stats(", self.source)
        for metric in ("collectors", "groups", "premium", "maintenance", "backup", "uptime"):
            self.assertIn(metric, self.source.lower())
        self.assertIn('callback_data="oact:refresh"', self.source)
        self.assertIn("rich_table(", self.source)

    def test_dashboard_loads_fast_and_caches_stats_between_refreshes(self):
        self.assertIn("_LIVE_STATS_CACHE_TTL = 15.0", self.source)
        self.assertIn("_LIVE_STATS_PROBE_TIMEOUT = 2.5", self.source)
        self.assertIn("async with _LIVE_STATS_LOCK", self.source)
        self.assertIn("_live_stats(force_refresh=True)", self.source)
        self.assertIn('("Dashboard", "<code>Loading…</code>")', self.source)
        self.assertIn("await edit_panel(", self.source)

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
        self.assertIn('callback_data=f"oriskgo:{key}:{token}"', self.source)
        self.assertIn("_RISK_CONFIRM", self.source)
        self.assertIn("_RISK_CONFIRMATIONS.consume", self.source)
        self.assertIn("This confirmation expires", self.source)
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

    def test_restart_is_real_and_does_not_shell_interpolate_the_service_name(self):
        self.assertIn("os.execvpe(sys.executable", self.source)
        self.assertIn("SERVICE_NAME", self.source)
        self.assertIn("asyncio.create_subprocess_exec(", self.source)
        self.assertIn('"restart"', self.source)
        self.assertNotIn("os.system(f\"sudo -n systemctl restart", self.source)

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

    def test_all_buttons_are_full_colour(self):
        # Every premium_button call must carry an explicit style (no unstyled buttons).
        remaining = self.source
        while "premium_button(" in remaining:
            start = remaining.index("premium_button(") + len("premium_button(")
            depth, i = 1, start
            while depth and i < len(remaining):
                if remaining[i] == "(":
                    depth += 1
                elif remaining[i] == ")":
                    depth -= 1
                i += 1
            call = remaining[start:i]
            self.assertIn("style=", call, f"unstyled premium_button call: {call[:80]}")
            remaining = remaining[i:]

    def test_economy_control_center(self):
        self.assertIn("oflow:inspect", self.source)
        self.assertIn("oflow:coins", self.source)
        self.assertIn("oflow:stars", self.source)
        self.assertIn("async def owner_flow_start", self.source)
        self.assertIn("async def owner_flow_confirm", self.source)
        self.assertIn("async def _apply_delta", self.source)
        # Removals are conditional — never a negative wallet.
        self.assertIn('{"$gte": -delta}', self.source)
        self.assertIn("modified_count", self.source)
        self.assertIn("_parse_amount", self.source)
        # Mutations are bound to one short-lived confirmation token and audit-logged.
        self.assertIn("oflow:yes", self.source)
        self.assertIn("oflow:no", self.source)
        self.assertIn("oflow:abort", self.source)
        self.assertIn("_FLOW_CONFIRMATIONS.consume", self.source)
        self.assertIn("_flow_confirm_markup(", self.source)
        self.assertIn("ExpiringOwnerFlows(ttl_seconds=10 * 60)", self.source)

    def test_diagnostic_viewers(self):
        self.assertIn("oview:premiumstats", self.source)
        self.assertIn("oview:runtime", self.source)
        self.assertIn("oview:backups", self.source)
        self.assertIn("async def owner_view_page", self.source)
        self.assertIn("_premium_stats_rows", self.source)
        self.assertIn("_runtime_rows", self.source)
        self.assertIn("_backup_rows", self.source)
        self.assertIn("_inspect_card", self.source)

    def test_revoke_goes_through_confirm(self):
        # Revoke is destructive: routing lands on the confirm stage …
        msg = self.source.split("async def owner_flow_message", 1)[1]
        gate = msg.split('if action == "revoke":', 1)[1].split("if action ==", 1)[0]
        self.assertIn('"stage": "confirm"', gate)
        self.assertIn("_flow_confirm_markup", gate)
        # … and only the confirm handler executes the actual revocation.
        confirm = self.source.split("async def owner_flow_confirm", 1)[1].split("# ===", 1)[0]
        self.assertIn("revoke_premium(", confirm)


if __name__ == "__main__":
    unittest.main()
