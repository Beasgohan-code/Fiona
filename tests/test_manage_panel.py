"""Pin the /manage unified control panel (phase 1) and the clean card kit."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANAGE_UI = ROOT / "music/AoiMusic/utils/manage_ui.py"
MANAGE = ROOT / "music/AoiMusic/plugins/manage/manage.py"
HELPERS = ROOT / "music/AoiMusic/utils/manage_helpers.py"


def _load_manage_ui():
    import importlib.util

    spec = importlib.util.spec_from_file_location("manage_ui", MANAGE_UI)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CleanCardKitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ui = _load_manage_ui()

    def test_pill_kv_card_notice(self):
        ui = self.ui
        self.assertEqual(ui.pill(True), "ᴏɴ")
        self.assertEqual(ui.pill(False), "ᴏғғ")
        self.assertIn("<b>Welcome</b> · <code>ᴏɴ</code>", ui.kv("Welcome", "ᴏɴ"))
        card = ui.card("Title", "🛡", ["one", "two"])
        self.assertTrue(card.startswith("<b>🛡 Title</b>"))
        self.assertIn("<blockquote>one\ntwo</blockquote>", card)
        self.assertEqual(ui.card("OnlyTitle", "", []), "<b> OnlyTitle</b>".replace("  ", " "))
        self.assertIn("✔", ui.notice("done", "ok"))
        self.assertIn("✗", ui.notice_block("bad", "err"))

    def test_esc_escapes_html(self):
        ui = self.ui
        self.assertEqual(ui.esc("<b>&"), "&lt;b&gt;&amp;")


class ManagePanelTests(unittest.TestCase):
    def setUp(self):
        self.src = MANAGE.read_text(encoding="utf-8")

    def test_panel_is_admin_gated_and_group_scoped(self):
        self.assertIn('filters.command(["manage", "groupmanage"]) & filters.group & ~BANNED_USERS', self.src)
        self.assertIn("check_admin_and_bot(", self.src)
        # Every callback re-checks caller rights — no free-lunch toggles.
        for fn in ("manage_nav_cb", "manage_toggle_cb", "manage_lockdown_cb",
                   "manage_flood_cb", "manage_flood_timer_cb", "manage_flood_mode_cb"):
            body = self.src.split(f"async def {fn}", 1)[1]
            nxt = body.find("\n@app.on_callback_query")
            if nxt != -1:
                body = body[:nxt]
            self.assertTrue(
                re.search(r"is_user_admin\(|has_admin_perm\(|is_user_owner\(", body),
                f"{fn} does not re-check caller permissions",
            )

    def test_lockdown_requires_owner(self):
        body = self.src.split("async def manage_lockdown_cb", 1)[1]
        self.assertIn("is_user_owner(", body)

    def test_toggles_are_whitelisted_to_existing_keys(self):
        toggles_block = self.src.split("_TOGGLES = {", 1)[1].split("}\n", 1)[0]
        keys = re.findall(r'"(\w+)":', toggles_block)
        allowed = {
            "welcome_on", "goodbye_on", "clean_welcome", "clean_goodbye",
            "clean_service", "welcome_mute",
            "antiedit", "abuse", "nsfw", "biolink", "autodemote", "cleanblue",
        }
        self.assertEqual(set(keys), allowed)
        # Welcome store writes only to the welcome doc, settings to chat settings.
        self.assertIn('update_welcome(chat_id, {key: new_state})', self.src)
        self.assertIn("set_chat_setting(chat_id, key, new_state)", self.src)

    def test_no_new_collections_or_schema(self):
        for token in ("_col", "create_collection", "ensure_index", "insert_one"):
            self.assertNotIn(token, self.src)

    def test_panel_pages_exist(self):
        for page in ("home", "welcome", "moderation", "security"):
            self.assertIn(f'"{page}"', self.src)
        for cb in ("mgmt:home", "mgmt:welcome", "mgmt:moderation", "mgmt:security",
                   "mgmt:refresh", "mgmt:tgl:", "mgmt:lockdown", "mgmt:flood", "mgmt:floodtimer",
                   "mgmt:floodmode"):
            self.assertIn(cb, self.src)

    def test_gate_notices_keep_their_keys(self):
        helpers = HELPERS.read_text(encoding="utf-8")
        self.assertIn("ᴀᴄᴄᴇss ᴅᴇɴɪᴇᴅ", helpers)
        self.assertIn("ʙᴏᴛ ɪs ɴᴏᴛ ᴀᴅᴍɪɴ", helpers)
        self.assertIn("ᴍɪssɪɴɢ ʙᴏᴛ ᴘᴇʀᴍɪssɪᴏɴ", helpers)
        self.assertIn("notice_block", helpers)


if __name__ == "__main__":
    unittest.main()
