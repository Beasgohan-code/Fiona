"""Pin the interactive /gupdate <id> button wizard — safe-by-construction design:
ForceReply prompt, reply-only capture, nothing may raise into the dispatcher,
and a bounded fallback chain for the preview card."""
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

    def test_two_argument_form_starts_the_wizard_three_arg_preselects_one_shot_unchanged(self):
        body = _fn_src(self.src, "update")
        wizard_branch = body.index("_start_field_wizard(client, message, parts[1], lang)")
        preselect_branch = body.index("if len(parts) == 3:")
        oneshot = body.index("if len(parts) != 4:")
        self.assertLess(wizard_branch, preselect_branch)
        self.assertLess(preselect_branch, oneshot)
        self.assertIn("preselect=preselect", body)
        self.assertIn('{"img_url": "image", "vid_url": "video"}', body)

    def test_field_picker_keyboard_and_regex_are_consistent(self):
        self.assertIn('@app.on_callback_query(filters.regex(r"^gunp:(field|rarity|cancel):([a-f0-9]{10})(?::([A-Za-z0-9]+))?$"))', self.src)
        for key in ("name", "anime", "rarity", "image", "video"):
            self.assertIn(f'gunp:field:{{token}}:{key}', self.src)

    def test_rarity_picker_jumps_straight_to_preview(self):
        body = _fn_src(self.src, "update_wizard_button")
        rarity_branch = body[body.index('# action == "rarity"'):]
        self.assertIn("rarity_map[rarity_key]", rarity_branch)
        self.assertIn("_wizard_preview(client, message, wiz, token, new_value, lang, from_callback=True)", rarity_branch)

    def test_capture_only_accepts_replies_to_the_wizard_prompt(self):
        body = _fn_src(self.src, "_capture_wizard_value")
        # The filter matches only this owner's active prompt, not every reply.
        decorator = self.src[self.src.index("@app.on_message(filters.create(_is_update_wizard_reply)"):self.src.index("async def _capture_wizard_value")]
        self.assertIn("filters.create(_is_update_wizard_reply)", decorator)
        self.assertIn("same_chat_reply_id(message)", body)
        # Must match the replied-to message against the stored ForceReply prompt id.
        self.assertIn('candidate.get("step") == "await_value"', body)
        self.assertIn('candidate.get("prompt_id") == reply_id', body)
        self.assertIn('wiz.get("user_id") != user.id', body)
        # A command-looking value is never used as a value.
        self.assertIn("_looks_like_command(text)", body)

    def test_capture_never_raises_into_the_dispatcher(self):
        body = _fn_src(self.src, "_capture_wizard_value")
        self.assertIn("except Exception as exc:", body)
        self.assertIn("logger.exception", body)
        self.assertIn("_reply_safe", body)

    def test_value_prompt_is_a_native_forcereply(self):
        body = _fn_src(self.src, "_send_value_prompt")
        self.assertIn("ForceReply(", body)
        self.assertIn("selective=True", body)
        self.assertIn('wiz["prompt_id"]', body)
        self.assertIn('wiz["prompt_message"]', body)

    def test_preview_failure_rearms_instead_of_stranding(self):
        body = _fn_src(self.src, "_wizard_preview")
        failure = body.index("except Exception as exc:")
        self.assertIn('wiz["step"] = "rarity"', body[failure:])
        self.assertIn('wiz["step"] = "await_value"', body[failure:])
        self.assertIn("nothing was saved", body[failure:])

    def test_preview_has_a_bounded_delivery_fallback_chain(self):
        body = _fn_src(self.src, "_wizard_preview")
        self.assertIn("reply_photo_panel(", body)
        self.assertIn("reply_panel(", body)
        self.assertIn("reply_notice(", body)
        # Total failure drops the dangling confirm token and re-arms the wizard.
        self.assertIn("_pending_updates.pop(new_token, None)", body)
        self.assertIn("_update_wizards[token] = wiz", body)

    def test_wizard_reply_lane_goes_through_shared_helpers_only(self):
        # The repo pins "no direct message.reply_text in handlers"; the wizard
        # must stay clean of it too. ForceReply prompts are the one sanctioned
        # native escape hatch and target the hint message object.
        body = _fn_src(self.src, "_reply_safe")
        self.assertNotIn("message.reply_text(", body)
        self.assertIn("reply_notice(", body)

    def test_nothing_is_ever_deleted(self):
        wizard = self.src[self.src.index("# --- Interactive /gupdate wizard"):]
        self.assertNotIn("delete_messages", wizard)
        self.assertNotIn("delete_command", wizard)

    def test_lang_lookups_never_raise(self):
        body = _fn_src(self.src, "_safe_lang")
        self.assertIn("DEFAULT_LANG", body)
        self.assertIn("except Exception:", body)

    def test_one_active_wizard_per_admin_per_chat_and_ttl(self):
        body = _fn_src(self.src, "_start_field_wizard")
        self.assertIn("wiz.get(\"user_id\") == message.from_user.id and wiz.get(\"chat_id\") == message.chat.id", body)
        self.assertIn("_WIZARD_TTL", self.src)

    def test_confirm_pipeline_is_the_shared_one(self):
        body = _fn_src(self.src, "_wizard_preview")
        self.assertIn("_pending_updates[new_token]", body)
        self.assertIn("_confirm_keyboard(new_token, editable=True)", body)
        self.assertIn('"wizard_token": token', body)
        self.assertIn("gupd_yes_", self.src)

    def test_preview_can_reenter_the_same_wizard_to_change_a_value(self):
        confirm = _fn_src(self.src, "update_confirm")
        keyboard = _fn_src(self.src, "_confirm_keyboard", kind="def")
        self.assertIn('gupd_edit_{token}', keyboard)
        self.assertIn('if action == "edit":', confirm)
        self.assertIn('pending.get("wizard_token")', confirm)
        self.assertIn('_enter_wizard_step(client, callback_query.message, wiz, field_key, lang)', confirm)
        self.assertIn('callback_chat_id != pending["chat_id"]', confirm)

    def test_update_buttons_are_bound_to_user_and_chat(self):
        button = _fn_src(self.src, "update_wizard_button")
        self.assertIn('callback_query.from_user.id != wiz["user_id"]', button)
        self.assertIn('callback_chat_id != wiz.get("chat_id")', button)

    def test_wizard_card_shows_current_media_urls(self):
        body = _fn_src(self.src, "_wizard_card_lines", kind="def")
        self.assertIn("img_url", body)
        self.assertIn("vid_url", body)
        self.assertIn("_truncate_url", body)


if __name__ == "__main__":
    unittest.main()
