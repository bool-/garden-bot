import asyncio
import datetime
from unittest import mock

from automation.brain import quests
from tests.test_journal_completion import JournalCompletionTest as Base

DAY = "2026-12-28"
MIDNIGHT = datetime.datetime(2026, 12, 28, tzinfo=datetime.timezone.utc).timestamp() * 1000


def tool(name, n=5):
    return {"itemType": "Tool", "toolId": name, "quantity": n}


def egg(name, n=50):
    return {"itemType": "Egg", "eggId": name, "quantity": n}


class QuestTasksTest(Base):
    def day(self, goal, items=(), garden=None, walk=None, progress=0, done=False, hour=1):
        s = self.snap({}, items=list(items))
        s["garden"].update(garden or {})
        s["now"] = MIDNIGHT + hour * 3600_000
        s["data"].setdefault("garden", {})["boardwalkTileObjects"] = walk or {}
        s["data"]["dailyQuests"] = {"dayUTC": DAY, "quests": [
            {"instanceId": f"{DAY}:0", "objective": goal, "progress": progress, "completedAt": 5 if done else None,
             "claimedAt": None, "reward": {"kind": "coins", "amount": 200_000_000}}]}
        return s

    def place(self, s):
        before = len(self.brain.client.sent)
        with mock.patch.object(quests, "go_home", mock.AsyncMock()):
            asyncio.run(self.brain.crystal_step(s))
        return [c for c in self.brain.client.sent[before:] if c["type"] in ("PlaceCrystal", "MoveItem")]

    CRYSTAL = {"kind": "placeCrystals", "target": 1}

    def test_a_crystal_goes_on_a_free_boardwalk_tile(self):
        s = self.day(self.CRYSTAL, [tool("ThunderWardShard"), tool("XPShard")], walk={"0": {"decorId": "PetHutch"}})
        self.assertEqual(self.place(s), [{
            "type": "PlaceCrystal", "tileType": "Boardwalk", "localTileIndex": 1,
            "item": {"itemType": "Tool", "toolId": "XPShard"}, "intent": {"type": "place"}}])
        self.assertEqual(self.place(s), [])  # waits for the quest to count it

    def test_only_while_a_quest_asks_and_never_a_ward(self):
        self.assertEqual(self.place(self.day({"kind": "waterPlants", "target": 1}, [tool("XPShard")])), [])
        self.assertEqual(self.place(self.day(self.CRYSTAL, [tool("XPShard")], done=True)), [])
        self.assertEqual(self.place(self.day(self.CRYSTAL, [tool("RainWardShard")])), [])

    def test_a_second_crystal_of_a_kind_adds_time_to_the_first(self):
        walk = {"4": {"objectType": "crystal", "crystalType": "XP", "remainingActiveSeconds": 14000.5}}
        s = self.day({"kind": "placeCrystals", "target": 2}, [tool("XPShard")], walk=walk, progress=1)
        sent = self.place(s)
        self.assertEqual((sent[0]["localTileIndex"], sent[0]["intent"]),
                         (4, {"type": "merge", "mergeGainSeconds": 14400}))
        walk["4"]["remainingActiveSeconds"] = 43200
        self.assertIsNone(self.brain._quest_crystal(s))

    def test_the_shack_leaves_the_shard_in_the_bag(self):
        self.assertIn("XPShard", self.brain._tools_in_use(self.day(self.CRYSTAL, [tool("XPShard")])))

    def choose(self, s):
        return self.brain._quest_egg(s, self.brain._usable_eggs(s))

    HATCH = {"kind": "hatchEggs", "target": 3, "eggId": "UncommonEgg"}

    def test_the_named_egg_is_planted_until_enough_grow(self):
        growing = {str(t): {"objectType": "egg", "eggId": "UncommonEgg", "plantedAt": MIDNIGHT} for t in range(3)}
        items = [egg("UncommonEgg"), egg("SnowEgg")]
        s = self.day(self.HATCH, items)
        self.assertEqual(self.choose(s), "UncommonEgg")
        self.assertEqual(self.brain._choose_egg(s), "UncommonEgg")
        self.assertIsNone(self.choose(self.day(self.HATCH, items, garden=growing)))
        self.assertIsNone(self.choose(self.day(self.HATCH, items, done=True)))

    def test_no_quest_egg_too_late_or_not_held(self):
        self.assertIsNone(self.choose(self.day(self.HATCH, [egg("UncommonEgg")], hour=23.5)))
        self.assertIsNone(self.choose(self.day(self.HATCH, [egg("UncommonEgg", 2)])))
        self.assertIsNone(self.choose(self.day({"kind": "hatchEggs", "target": 3}, [egg("UncommonEgg")])))
