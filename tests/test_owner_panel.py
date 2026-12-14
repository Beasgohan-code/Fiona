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
        self.assertIn("ownerpanel:(home|characters|economy|premium|spawning|safety|music|staff|system|danger|audit)", self.source)
        # Music sudo coverage is documented with the real strings-command names.
        for command in ("/maintenance", "/logger", "/gban", "/blacklistchat", "/set_video_limit", "/addsudo"):
            self.assertIn(command, self.source)

    def test_owner_buttons_use_small_caps_and_music_has_a_shortcut(self):
        import ast
        tree = ast.parse(self.source)
        assignment = next(node for node in tree.body if isinstance(node, ast.Assign)
                          and any(isinstance(target, ast.Name) and target.id == "_SMALL_CAPS" for target in node.targets))
        func = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "_owner_button")
        namespace = {"_native_button": lambda text, **kwargs: (text, kwargs)}
        exec(compile(ast.Module(body=[assignment, func], type_ignores=[]), "owner_buttons", "exec"), namespace)
        text, opts = namespace["_owner_button"]("Music & voice", callback_data="ownerpanel:music")
        self.assertEqual(text, "ᴍᴜꜱɪᴄ & ᴠᴏɪᴄᴇ")
        self.assertEqual(opts["callback_data"], "ownerpanel:music")
        self.assertIn('callback_data="ownermusic:open"', self.source)
        self.assertIn("callback_query.from_user.id != OWNER_ID", self.source)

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

    def test_maintenance_state_and_toggle_use_explicit_active_semantics(self):
        # The owner page uses the explicit ON/OFF state; it must never expose
        # the legacy inverse-valued is_maintenance compatibility helper.
        self.assertIn("maintenance_active = await get_maintenance_state()", self.source)
        self.assertIn("if await is_maintenance_active():", self.source)
        self.assertNotIn("not await is_maintenance()", self.source)

    def test_restart_is_real_and_multi_platform_without_shell_interpolation(self):
        self.assertIn("os.execvpe(sys.executable", self.source)
        self.assertIn("SERVICE_NAME", self.source)
        self.assertIn("create_subprocess_exec", self.source)
        self.assertIn('"restart",\n            name,', self.source)
        self.assertNotIn("os.system(", self.source)
        self.assertNotIn("create_subprocess_shell(", self.source)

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

    def test_staff_page_has_live_count_roster_and_command_help(self):
        self.assertIn('"staff": (', self.source)
        self.assertIn('("🛡️ Stored sudo roles", f"<code>{sudo_count}</code>")', self.source)
        self.assertIn('callback_data="ownerpanel:staff"', self.source)
        self.assertIn('callback_data="ownerstaff:roster"', self.source)
        self.assertIn("async def owner_staff_roster", self.source)
        self.assertIn("/waifusudolist [page]", self.source)
        self.assertIn("record_admin_action", self.source)

    def test_all_buttons_are_full_colour(self):
        # Every premium_button call must carry an explicit style (no unstyled buttons).
        import io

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
        # Mutations are confirm-gated and audit-logged.
        self.assertIn("oflow:yes", self.source)
        self.assertIn("oflow:no", self.source)
        self.assertIn("_flow_confirm_markup(", self.source)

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
