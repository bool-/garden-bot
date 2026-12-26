import asyncio
import time

from automation.brain import milestones
from automation.brain.common import BAG_SLOTS_RESERVED
from tests.test_journal_completion import JournalCompletionTest as Base

COINS = {"kind": "coins", "amount": 200_000_000}


def quest(n, reward, done=True, claimed=False):
    return {"instanceId": f"2026-12-26:{n}", "difficulty": ["easy", "medium", "hard"][n], "reward": reward,
            "completedAt": 5 if done else None, "claimedAt": 6 if claimed else None, "replaced": []}


class QuestsTest(Base):
    def day(self, *quests, bonus=None, bonus_claimed=None, items=(), free=None):
        items = list(items)
        if free is not None:
            items += [{"itemType": "Pet", "id": str(i)} for i in range(99 - free - len(items))]  # and the Camera
        s = self.snap({}, items=items)
        s["data"]["dailyQuests"] = {
            "dayUTC": "2026-12-26", "tier": 4, "quests": list(quests), "bonusClaimedAt": bonus_claimed,
            "bonusReward": bonus or {"kind": "tools", "toolId": "AmberCapsule", "quantity": 10}}
        return s

    def step(self, s):
        before = len(self.brain.client.sent)
        asyncio.run(self.brain.quest_step(s))
        return [c.get("instanceId", c["type"]) for c in self.brain.client.sent[before:]]

    def test_no_quests_yet(self):
        s = self.snap({})
        self.assertEqual(self.step(s), [])
        s["data"]["dailyQuests"] = None
        self.assertEqual(self.step(s), [])

    def test_only_finished_and_unclaimed_quests_are_claimed(self):
        s = self.day(quest(0, COINS, claimed=True), quest(1, {"kind": "dust", "amount": 1500}),
                     quest(2, COINS, done=False))
        self.assertEqual(self.step(s), ["2026-12-26:1"])
        self.assertEqual(self.brain.client.sent[-1], {"type": "ClaimDailyQuestReward", "instanceId": "2026-12-26:1"})
        s["data"]["dailyQuests"]["quests"][1]["claimedAt"] = 7
        self.assertEqual(self.step(s), [])

    def test_the_bonus_comes_last_and_needs_all_three_finished(self):
        s = self.day(quest(0, COINS, claimed=True), quest(1, COINS), quest(2, COINS, claimed=True))
        self.assertEqual(self.step(s), ["2026-12-26:1"])
        s["data"]["dailyQuests"]["quests"][1]["claimedAt"] = 7
        self.assertEqual(self.step(s), ["ClaimDailyQuestBonus"])
        s["data"]["dailyQuests"]["bonusClaimedAt"] = 8
        self.assertEqual(self.step(s), [])

    def test_the_next_claim_waits_for_the_last_to_show_up(self):
        s = self.day(quest(0, COINS), quest(1, COINS), quest(2, COINS, done=False))
        self.assertEqual(self.step(s), ["2026-12-26:0"])
        self.assertEqual(self.step(s), [])

    def test_a_rejected_quest_waits_and_the_others_go_on(self):
        s = self.day(quest(0, COINS), quest(1, COINS), quest(2, COINS, done=False))
        self.step(s)
        self.brain.client.rejection_log.append({"t": time.time() + 1, "code": "x", "command": {
            "type": "ClaimDailyQuestReward", "instanceId": "2026-12-26:0"}})
        self.assertEqual(self.step(s), ["2026-12-26:1"])
        s["data"]["dailyQuests"]["quests"][1]["claimedAt"] = 7
        self.assertEqual(self.step(s), [])
        self.brain._quest_retry_at["2026-12-26:0"] = 0
        self.assertEqual(self.step(s), ["2026-12-26:0"])

    def test_an_unconfirmed_claim_waits_too(self):
        s = self.day(quest(0, COINS), quest(1, COINS, done=False), quest(2, COINS, done=False))
        self.step(s)
        self.brain._quest_pending = self.brain._quest_pending[:2] + (time.time() - 60,)
        self.assertEqual(self.step(s), [])

    def test_a_new_day_drops_the_old_claim(self):
        s = self.day(quest(0, COINS))
        self.step(s)
        new = dict(quest(0, COINS), instanceId="2026-12-27:0")
        s["data"]["dailyQuests"]["quests"] = [new]
        self.assertEqual(self.step(s), ["2026-12-27:0"])

    def test_items_need_room_but_coins_never_do(self):
        potion = {"kind": "tools", "toolId": "XPPotion", "quantity": 1}
        quests = [quest(0, potion), quest(1, COINS), quest(2, COINS, done=False)]
        self.assertEqual(self.brain._claimable_quests(self.day(*quests, free=BAG_SLOTS_RESERVED))[0][0], "2026-12-26:1")
        self.assertEqual(len(self.brain._claimable_quests(self.day(*quests, free=BAG_SLOTS_RESERVED))), 1)
        self.assertEqual(len(self.brain._claimable_quests(self.day(*quests, free=BAG_SLOTS_RESERVED + 1))), 2)
        held = [{"itemType": "Tool", "toolId": "XPPotion", "quantity": 2}]
        self.assertEqual(len(self.brain._claimable_quests(self.day(*quests, items=held, free=0))), 2)

    def test_seeds_join_a_held_stack_and_decor_needs_spare_room(self):
        seeds = {"kind": "seeds", "speciesId": "Holly", "quantity": 2}
        arch = {"kind": "decor", "decorId": "MarbleArch", "quantity": 1}
        quests = [quest(0, seeds), quest(1, arch), quest(2, COINS, done=False)]
        held = [{"itemType": "Seed", "species": "Holly", "quantity": 1}]
        ids = lambda **k: [c[0][-1] for c in self.brain._claimable_quests(self.day(*quests, **k))]
        self.assertEqual(ids(items=held, free=0), ["0"])
        self.assertEqual(ids(free=milestones.CLAIM_FREE_SLOTS), ["0"])
        self.assertEqual(ids(free=milestones.CLAIM_FREE_SLOTS + 1), ["0", "1"])

    def test_a_plain_crop_does_not_count_as_a_seed_stack(self):
        seeds = {"kind": "seeds", "speciesId": "Holly", "quantity": 2}
        crop = [{"itemType": "Produce", "species": "Holly", "id": "x"}]
        self.assertEqual(self.brain._claimable_quests(self.day(quest(0, seeds), items=crop, free=0)), [])


# Only the new tests run from this class.
for name in [n for n in dir(Base) if n.startswith("test_")]:
    setattr(QuestsTest, name, None)
del Base
