import asyncio
import time
from unittest import mock

from automation import economy as eco
from automation.brain import trail
from tests.test_journal_completion import JournalCompletionTest as Base

NOW = trail.SEASON_ENDS_MS - 20 * 86400 * 1000


WINTER = {k: {"rarity": "Divine", "seedPrice": 1, "harvestType": "Single", "baseSellPrice": 1}
          for k in ("Potato", "ScrubFir", "DouglasFir", "BlackTruffle", "Enoki", "Holly")}


class TrailTest(Base):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(eco, "CROPS", {**eco.CROPS, **WINTER})  # the built-in table has no winter crops
        p.start()
        self.addCleanup(p.stop)

    def at(self, stars, claimed=(), loop=None, now=NOW, index=trail.SEASON_INDEX, free=40, items=()):
        items = list(items)
        items += [{"itemType": "Pet", "id": str(i)} for i in range(99 - free - len(items))]  # and the Camera
        s = self.snap({}, items=items)
        s["now"] = now
        s["data"]["season"] = {"seasonIndex": index, "stars": stars, "claims": [{"step": x} for x in claimed]}
        if loop:
            s["data"]["season"]["loop"] = loop
        return s

    def steps(self, *a, **k):
        return [int(cid.split(":")[1]) for cid, _ in self.brain._claimable_quests(self.at(*a, **k))]

    def step(self, s):
        before = len(self.brain.client.sent)
        asyncio.run(self.brain.quest_step(s))
        return self.brain.client.sent[before:]

    def test_the_table_matches_the_client(self):
        need = {r.get("speciesId") or r.get("cosmeticId"): stars for stars, r in trail.TRAIL}
        self.assertEqual((len(trail.TRAIL), trail.TRAIL[-1][0]), (30, 240))
        self.assertEqual((need["Potato"], need["Enoki"], need["Holly"]), (3, 168, 228))
        self.assertEqual({r["speciesId"] for _, r in trail.TRAIL if r["kind"] == "seeds"}, set(WINTER))

    def test_reached_steps_are_claimed_once_and_decor_waits(self):
        self.assertEqual(self.steps(2), [])
        self.assertEqual(self.steps(11), [0, 2])  # step 1 is string lights
        self.assertEqual(self.steps(11, claimed=[0]), [2])
        self.assertEqual(self.steps(11, claimed=[0, 2], now=trail.DECOR_FROM_MS), [1])

    def test_nothing_outside_the_season(self):
        self.assertEqual(self.steps(240, now=trail.SEASON_ENDS_MS), [])
        self.assertEqual(self.steps(240, index=1001), [])
        s = self.at(240)
        s["data"]["season"] = None
        self.assertEqual(self.brain._claimable_quests(s), [])

    def test_the_command_and_the_confirmation(self):
        s = self.at(3)
        self.assertEqual(self.step(s), [{"type": "ClaimSeasonReward", "seasonIndex": 1000, "stepIndex": 0}])
        self.assertEqual(self.step(s), [])  # waits for the server
        s["data"]["season"]["claims"] = [{"step": 0}]
        self.assertEqual(self.step(s), [])
        self.assertIn("winter trail reward: 3 Potato", self.brain.events[-1][1])

    def test_a_rejected_step_waits_and_the_next_goes_on(self):
        s = self.at(11)
        sent = self.step(s)
        self.brain.client.rejection_log.append({"t": time.time() + 1, "command": sent[0], "code": "x"})
        self.assertEqual([c["stepIndex"] for c in self.step(s)], [2])

    def test_holly_may_take_the_last_slot_but_other_items_may_not(self):
        rest = [i for i in range(30) if i not in (5, 28)]
        self.assertEqual(self.steps(240, claimed=rest, free=1), [28])
        self.assertEqual(self.steps(240, claimed=rest, free=0), [])
        self.assertEqual(self.steps(240, claimed=rest, free=20), [5, 28])

    def test_cosmetics_and_donuts_take_no_room(self):
        self.assertEqual(self.steps(40, claimed=[0, 3, 5, 8], free=0), [2, 6, 9])

    def test_quest_rewards_go_first(self):
        s = self.at(3)
        s["data"]["dailyQuests"] = {"dayUTC": "d", "quests": [{
            "instanceId": "d:0", "completedAt": 1, "claimedAt": None, "reward": {"kind": "coins", "amount": 1}}],
            "bonusClaimedAt": 1}
        self.assertEqual([c for c, _ in self.brain._claimable_quests(s)], ["d:0", "trail:0"])

    def test_laps_after_the_last_step(self):
        done, loop = range(30), {"laps": 1, "nextPrize": {"kind": "tools", "toolId": "GoldPotion", "quantity": 1}}
        self.assertEqual(self.steps(259, claimed=done, loop=loop), [])
        s = self.at(260, claimed=done, loop=loop)
        self.assertEqual(self.step(s)[0]["stepIndex"], 31)
        s["data"]["season"]["loop"]["laps"] = 2
        self.assertEqual(self.brain._quest_claim_state(s, "trail:31"), "claimed")


# Only the new tests run from this class.
for name in [n for n in dir(Base) if n.startswith("test_")]:
    setattr(TrailTest, name, None)
del Base
