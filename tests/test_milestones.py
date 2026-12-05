"""Pin /milestones: fixed reward ladder, atomic one-time claims, progress
bars, and claim buttons only for reached milestones."""
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from tests.waifu_test_helpers import callback_for, load_symbols

ROOT = Path(__file__).resolve().parents[1]
MILESTONES = ROOT / "waifu" / "aoiwaifu" / "modules" / "milestones.py"


def _fn_src(src: str, name: str, kind: str = "async def") -> str:
    start = src.index(f"{kind} {name}(")
    end = len(src)
    for marker in ("\nasync def ", "\ndef ", "\n@"):
        nxt = src.find(marker, start + 1)
        if nxt != -1 and nxt < end:
            end = nxt
    return src[start:end]


class MilestonesTests(unittest.TestCase):
    def setUp(self):
        self.src = MILESTONES.read_text(encoding="utf-8")

    def test_reward_ladder(self):
        self.assertIn("MILESTONES = ((10, 100), (50, 500), (100, 1_500), (500, 5_000))", self.src)

    def test_claim_is_atomic_and_one_time(self):
        body = _fn_src(self.src, "milestone_claim_callback")
        self.assertIn('"milestones_claimed": {"$ne": goal}', body)
        self.assertIn('"$addToSet": {"milestones_claimed": goal}', body)
        self.assertIn('"$inc": {"balance": reward}', body)
        self.assertNotIn("upsert=True", body)

    def test_unique_count_dedupes_by_id(self):
        body = _fn_src(self.src, "_unique_count", kind="def")
        self.assertIn("seen.add(str(char.get(\"id\")))", body)

    def test_buttons_only_for_reached_unclaimed(self):
        body = _fn_src(self.src, "_milestone_keyboard", kind="def")
        self.assertIn("if unique >= goal and goal not in claimed:", body)
        self.assertIn('callback_data=f"ms_claim:{uid}:{goal}"', body)

    def test_no_direct_reply_text(self):
        for name in ("milestones_command", "milestone_claim_callback"):
            self.assertNotIn("message.reply_text", _fn_src(self.src, name))


class MilestoneCallbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_the_owner_can_claim_and_a_race_loser_gets_no_reward(self):
        user = {"_id": "collector", "characters": [{"id": i} for i in range(10)] + [{"id": "3"}]}
        find, edit = AsyncMock(return_value=user), AsyncMock()
        write = AsyncMock(side_effect=[SimpleNamespace(matched_count=1), SimpleNamespace(matched_count=0)])
        path = "modules/milestones.py"
        ns = load_symbols(path, {
            "Client": object, "get_effective_lang": AsyncMock(return_value="en"),
            "is_user_blocklisted": AsyncMock(return_value=False),
            "user_collection": SimpleNamespace(find_one=find, update_one=write),
            "tr": lambda text, _lang: text, "tr_panel": lambda text, _lang: text,
            "premium_text": str, "_milestone_card": lambda unique, claimed: f"{unique}: {claimed}",
            "InlineKeyboardMarkup": list,
            "premium_button": lambda _label, **kwargs: kwargs["callback_data"],
            "edit_panel": edit,
        }, "MILESTONES", "_unique_count", "_milestone_keyboard", "milestone_claim_callback")
        owner = callback_for(path, "milestone_claim_callback", "ms_claim:7:10", 7)
        other = callback_for(path, "milestone_claim_callback", "ms_claim:7:10", 8)
        await ns["milestone_claim_callback"](None, other)
        find.assert_not_awaited()
        await ns["milestone_claim_callback"](None, owner)
        await ns["milestone_claim_callback"](None, owner)
        self.assertEqual(write.await_args.args[0], {"_id": "collector", "milestones_claimed": {"$ne": 10}})
        self.assertFalse(write.await_args.kwargs.get("upsert"))
        edit.assert_awaited_once_with(owner.message, "10: {10}", reply_markup=None)
        self.assertIn("Already claimed", owner.answer.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
