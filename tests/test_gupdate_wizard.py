"""Pin the interactive /gupdate <id> button wizard: field picker, rarity grid,
value capture, and the single shared Confirm pipeline. Plus the media-safe
edits on the preview message."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UPDATE = ROOT / "waifu" / "aoiwaifu" / "admin" / "update.py"


def _fn_src(src: str, name: str, kind: str = "async def") -> str:
    start = src.index(f"{kind} {name}(")
    end = len(src)
    for marker in ("\nasync def ", "\ndef ", "\n@"):
        nxt = src.find(marker, start + 1)
        if nxt != -1 and nxt < end:
            end = nxt
    return src[start:end]


class GupdateWizardTests(unittest.TestCase):
    def setUp(self):
        self.src = UPDATE.read_text(encoding="utf-8")

    def test_two_argument_form_starts_the_wizard_one_shot_form_unchanged(self):
        body = _fn_src(self.src, "update")
        wizard_branch = body.index("_start_field_wizard(client, message, parts[1], lang)")
        oneshot = body.index('field_to_update = _FIELD_ALIASES.get(parts[2]')
        self.assertLess(wizard_branch, oneshot)
        self.assertIn('if len(parts) == 2:', body)

    def test_field_picker_keyboard_and_regex_are_consistent(self):
        self.assertIn('@app.on_callback_query(filters.regex(r"^gunp:(field|rarity|cancel):([a-f0-9]{10})(?::([A-Za-z0-9]+))?$"))', self.src)
        for key in ("name", "anime", "rarity", "image", "video"):
            self.assertIn(f'gunp:field:{{token}}:{key}', self.src)
        self.assertIn('_WIZARD_FIELDS', self.src)

    def test_rarity_picker_jumps_straight_to_preview(self):
        body = _fn_src(self.src, "update_wizard_button")
        # The rarity branch is the fall-through at the end of the handler.
        rarity_branch = body[body.index('# action == "rarity"'):]
        self.assertIn("rarity_map[rarity_key]", rarity_branch)
        self.assertIn("_wizard_preview(client, message, wiz, token, new_value, lang, from_callback=True)", rarity_branch)
        # 18 rarities rendered in the keyboard.
        body = _fn_src(self.src, "_rarity_keyboard", kind="def")
        self.assertIn("rarity_map.items()", body)

    def test_capture_handler_only_consumes_its_own_wizard(self):
        body = _fn_src(self.src, "_capture_wizard_value")
        self.assertIn('candidate.get("step") == "await_value"', body)
        self.assertIn("candidate.get(\"user_id\") == user.id", body)
        self.assertIn("candidate.get(\"chat_id\")", body)
        # Validation errors keep the wizard armed instead of dropping it.
        self.assertIn("_coerce_field_value", body)
        self.assertIn("tap Cancel on the prompt above.", body)

    def test_preview_reuses_the_shared_pending_update_and_confirm_keyboard(self):
        body = _fn_src(self.src, "_wizard_preview")
        self.assertIn("gupd_yes_", self.src)  # confirm buttons via _confirm_keyboard
        self.assertIn("_pending_updates[new_token]", body)
        self.assertIn("_confirm_keyboard(new_token)", body)
        self.assertIn("reply_photo_panel", body)

    def test_callback_preview_edits_prompt_message_preview_deletes_it(self):
        body = _fn_src(self.src, "_wizard_preview")
        self.assertIn("from_callback: bool = False", body)
        callback_branch = body[body.index("if from_callback:"):body.index("else:", body.index("if from_callback:"))]
        self.assertIn("edit_panel(", callback_branch)
        message_branch = body[body.index("else:", body.index("if from_callback:")):body.index("image_url =")]
        self.assertIn("delete_messages", message_branch)

    def test_preview_message_edits_go_through_the_caption_lane(self):
        src = self.src
        # The apply/progress/result edits of the possibly-photo preview message
        # must use the media-caption-safe editor, never plain edit_panel/edit_notice.
        for name in ("_apply_character_update", "update_confirm"):
            body = _fn_src(src, name)
            self.assertIn("edit_channel_card(", body)
            self.assertNotIn("await edit_panel(", body)
            self.assertNotIn("await edit_notice(", body)

    def test_one_active_wizard_per_admin_per_chat_and_ttl(self):
        body = _fn_src(self.src, "_start_field_wizard")
        self.assertIn("wiz.get(\"user_id\") == message.from_user.id and wiz.get(\"chat_id\") == message.chat.id", body)
        self.assertIn("_WIZARD_TTL", self.src)
        self.assertIn("_prune_update_wizards()", body)

    def test_update_command_supports_preselect_field_form(self):
        body = _fn_src(self.src, "update")
        preselect = body.index("if len(parts) == 3:")
        oneshot = body.index("if len(parts) != 4:")
        self.assertLess(preselect, oneshot)
        self.assertIn('preselect=preselect', body)
        self.assertIn('{"img_url": "image", "vid_url": "video"}', body)

    def test_wizard_card_shows_current_media_urls(self):
        body = _fn_src(self.src, "_wizard_card_lines", kind="def")
        self.assertIn("img_url", body)
        self.assertIn("vid_url", body)
        self.assertIn("_truncate_url", body)
        start = _fn_src(self.src, "_start_field_wizard")
        self.assertIn('"card": _wizard_card_lines(character)', start)
        self.assertIn("preselect in _WIZARD_FIELDS", start)

    def test_preview_failure_keeps_wizard_armed(self):
        body = _fn_src(self.src, "_wizard_preview")
        failure = body.index("except Exception as exc:")
        self.assertIn('wiz["step"] = "await_value"', body[failure:])
        self.assertIn("nothing was saved", body[failure:])

    def test_wizard_preview_registers_pending_update_before_user_confirms(self):
        body = _fn_src(self.src, "_wizard_preview")
        register = body.index("_pending_updates[new_token]")
        keyboard = body.index("_confirm_keyboard(new_token)")
        self.assertLess(register, keyboard)
        # popped from the wizard registry so it cannot be reused or captured twice
        self.assertIn("_update_wizards.pop(token, None)", body)


if __name__ == "__main__":
    unittest.main()
