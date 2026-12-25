"""Journal entries that stayed out of reach: the wolf's frozen cooldown, crops
whose old mutation blocks a held potion, and capsules nobody opened."""
import asyncio

from automation.brain.storage import SHACK
from tests.test_journal_completion import ALL, BEE, UNCHARGED, WOLF, WORM, JournalCompletionTest as Base, plant
from tests.test_storage import tool

TIRED = {**WOLF, "abilityCooldowns": {"Thundercharger": 298500}}


class JournalStuckTest(Base):
    def setUp(self):
        super().setUp()
        self.brain = self.make(use_tool_shack=True)

    def go(self, step, s):
        if self.brain._thunder_last_at:
            self.brain._thunder_last_at -= 20  # the state has caught up by the next look
        return asyncio.run(step(s))

    def store(self, s, *tools):
        s["data"]["inventory"]["storages"].append({"decorId": SHACK, "items": list(tools), "capacitySlots": 25})

    # ---------------------------------------------------------------- wolf
    def struck(self, **kw):
        return self.snap({"Corn": UNCHARGED}, garden={"21": plant("Corn", "Thunderstruck")}, **kw)

    def test_tired_wolf_cools_down_on_the_team_then_charges(self):
        self.assertTrue(self.go(self.brain.thundercharge_step, self.struck(hutch=[TIRED])))
        self.assertEqual(self.kinds(), ["SwapPetFromStorage"])
        out = self.struck(pets=[WORM, TIRED], hutch=[BEE])
        self.assertFalse(self.go(self.brain.thundercharge_step, out))  # other work goes on meanwhile
        self.assertEqual(len(self.kinds()), 1)
        self.assertTrue(self.go(self.brain.thundercharge_step, self.struck(pets=[WORM, WOLF], hutch=[BEE])))
        self.assertEqual(self.kinds()[1:], ["RidePet", "Thundercharge", "DismountPet", "SwapPetFromStorage"])
        self.assertEqual(self.brain.client.sent[-1]["storagePetId"], "bee")
        self.assertIsNone(self.brain._load_errand())

    def test_slow_wolf_never_charges_before_the_game_says_so(self):
        self.go(self.brain.thundercharge_step, self.struck(hutch=[TIRED]))
        out = self.struck(pets=[WORM, TIRED], hutch=[BEE])
        self.brain._thunder_since -= 30 * 60  # a weak pet recharges slower than 300 s
        self.assertFalse(self.go(self.brain.thundercharge_step, out))
        self.assertEqual(len(self.kinds()), 1)
        self.brain._thunder_since -= 30 * 60  # stuck for good: give the slot back
        self.assertTrue(self.go(self.brain.thundercharge_step, out))
        self.assertEqual(self.brain.client.sent[-1]["petSlotId"], "wolf")
        self.assertFalse(self.go(self.brain.thundercharge_step, self.struck(hutch=[TIRED])))

    def test_wolf_stays_out_while_more_crops_wait(self):
        s = self.snap({"Corn": UNCHARGED, "Beet": UNCHARGED}, hutch=[WOLF],
                      garden={"21": plant("Corn", "Thunderstruck"), "88": plant("Beet", "Thunderstruck")})
        self.assertTrue(self.go(self.brain.thundercharge_step, s))
        self.assertEqual(self.kinds()[-1], "DismountPet")
        self.assertIsNotNone(self.brain._load_errand())

    def test_nothing_happens_until_the_state_catches_up(self):
        self.go(self.brain.thundercharge_step, self.struck(hutch=[TIRED]))
        sent = len(self.kinds())
        self.assertFalse(asyncio.run(self.brain.thundercharge_step(self.struck(hutch=[TIRED]))))
        self.assertEqual(len(self.kinds()), sent)

    def test_rejected_swap_backs_off_and_does_not_loop(self):
        self.go(self.brain.thundercharge_step, self.struck(hutch=[TIRED]))
        self.brain.client.rejection_log.append(
            {"t": self.brain._thunder_last_at + 1, "command": {"type": "SwapPetFromStorage"}, "code": "nope"})
        sent = len(self.kinds())
        for _ in range(3):
            self.assertFalse(self.go(self.brain.thundercharge_step, self.struck(hutch=[TIRED])))
        self.assertEqual(len(self.kinds()), sent)
        self.assertIsNone(self.brain._load_errand())

    def test_wolf_goes_home_when_nothing_is_left_to_charge(self):
        self.go(self.brain.thundercharge_step, self.struck(hutch=[TIRED]))
        s = self.snap({"Corn": ALL}, pets=[WORM, TIRED], hutch=[BEE])
        self.assertTrue(self.go(self.brain.thundercharge_step, s))
        self.assertEqual(self.brain.client.sent[-1]["petSlotId"], "wolf")

    def test_tired_wolf_stays_in_the_hutch_without_work(self):
        self.assertFalse(self.go(self.brain.thundercharge_step, self.snap({"Corn": ALL}, hutch=[TIRED])))
        self.assertEqual(self.kinds(), [])

    def test_displaced_pet_is_neither_sold_nor_replaced_meanwhile(self):
        self.go(self.brain.thundercharge_step, self.struck(items=[{**TIRED, "itemType": "Pet"}]))
        bee = {**BEE, "itemType": "Pet"}
        s = self.struck(pets=[WORM, TIRED], items=[bee])
        s["data"]["journal"]["pets"] = {"Bee": {"variantsLogged": [{"variant": "Normal"}]}}
        self.assertNotIn("bee", [p["id"] for p in self.brain._pets_to_sell(s)])
        self.assertNotIn("bee", self.brain._hutch_reserved(s, skip_ids=frozenset(self.brain._bench_keep_ids(s))))
        self.assertFalse(self.go(self.brain.improve_team_step, s))

    def test_species_with_a_charged_crop_waiting_is_not_charged_again(self):
        s = self.snap({"Corn": UNCHARGED}, hutch=[WOLF],
                      garden={"21": plant("Corn", "Thunderstruck"), "90": plant("Corn", "Thundercharged")})
        self.assertFalse(self.go(self.brain.thundercharge_step, s))

    # ------------------------------------------------------------ cleansers
    def blocked(self, logged=("Normal", "Frozen", "Ambershine"), muts=("Frozen", "Ambershine"), n=1, bag=(), **kw):
        return self.snap({"Beet": list(logged)}, garden={"21": plant("Beet", *muts)},
                         items=[tool("WetPotion", n), *bag], **kw)

    def test_cleanser_leaves_the_shack_and_frees_a_blocked_crop(self):
        s = self.blocked()
        self.assertFalse(self.go(self.brain.cleanse_step, s))  # none anywhere
        self.store(s, tool("HydroCleanser", 39))
        self.assertTrue(self.go(self.brain.cleanse_step, s))
        self.assertEqual({k: v for k, v in self.brain.client.sent[-1].items()},
                         {"type": "MoveItem", "from": SHACK, "to": "inventory", "itemId": "HydroCleanser"})
        s = self.blocked(bag=[tool("HydroCleanser", 39)])
        self.store(s)
        self.assertFalse(self.go(self.brain.shack_step, s))  # in use: not stored again
        self.assertTrue(self.go(self.brain.cleanse_step, s))
        self.assertEqual(self.brain.client.sent[-1], {"type": "CropCleanser", "toolId": "HydroCleanser",
                                                      "tileObjectIdx": 21, "growSlotIdx": 0})
        self.assertFalse(self.go(self.brain.cleanse_step, s))  # once, while the state catches up
        freed = self.blocked(muts=("Ambershine",))
        self.assertEqual([t[:3] for t in self.brain._potion_targets(freed)], [("WetPotion", "Wet", 21)])

    def test_cleanser_never_removes_something_unlogged(self):
        s = self.blocked(logged=("Normal", "Ambershine"), bag=[tool("HydroCleanser")])
        self.assertEqual(self.brain._cleanse_targets(s), [])

    def test_cleanser_is_not_used_when_a_free_crop_can_take_the_potion(self):
        s = self.blocked(bag=[tool("HydroCleanser")])
        s["garden"]["30"] = plant("Beet")
        self.assertEqual(self.brain._cleanse_targets(s), [])

    def test_cleanser_leaves_thunderstruck_for_the_wolf(self):
        s = self.blocked(logged=UNCHARGED[:3] + ["Thunderstruck"], muts=("Thunderstruck",), bag=[tool("HydroCleanser")])
        self.assertEqual(len(self.brain._cleanse_targets(s)), 1)
        s["data"]["inventory"]["storages"][0]["items"] = [WOLF]
        self.assertEqual(self.brain._cleanse_targets(s), [])

    # ------------------------------------------------------------- capsules
    def test_capsules_are_taken_out_and_opened(self):
        s = self.snap({"Ube": UNCHARGED})
        self.store(s, tool("DawnCapsule", 55), tool("AmberCapsule", 5))
        self.assertTrue(self.go(self.brain.capsule_step, s))
        self.assertEqual(self.brain.client.sent[-1]["itemId"], "DawnCapsule")
        self.assertFalse(self.go(self.brain.capsule_step, s))  # on its way
        s = self.snap({"Ube": UNCHARGED}, items=[tool("DawnCapsule", 55), tool("AmberCapsule", 5)])
        self.assertTrue(self.go(self.brain.capsule_step, s))
        self.assertEqual(self.brain.client.sent[-1], {"type": "OpenAllDawnCapsules"})
        sent = len(self.brain.client.sent)
        self.assertFalse(self.go(self.brain.capsule_step, s))
        self.assertEqual(len(self.brain.client.sent), sent)

    def test_capsules_wait_for_bag_room_and_for_a_use(self):
        pets = [{"itemType": "Pet", "id": str(i)} for i in range(95)]
        full = self.snap({"Ube": UNCHARGED}, items=[tool("DawnCapsule"), *pets])
        self.assertFalse(self.go(self.brain.capsule_step, full))
        done = self.snap({sp: ALL for sp in ("Daisy", "PurpleDaisy", "Lavender", "Saffron", "Eggplant", "Ube", "Dawnbreaker")},
                         items=[tool("DawnCapsule")])
        self.assertFalse(self.go(self.brain.capsule_step, done))

    def test_locked_capsules_stay_closed(self):
        s = self.snap({"Ube": UNCHARGED}, items=[tool("DawnCapsule")])
        s["locked"] = {"DawnCapsule"}
        self.assertFalse(self.go(self.brain.capsule_step, s))


del Base
