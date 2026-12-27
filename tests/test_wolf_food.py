"""The ThunderWolf's bar is empty after an hour on the team, and pets only eat
there: a hungry one has to come out for a meal or it never charges again."""
import asyncio
from unittest import mock

from automation import economy as eco
from tests.test_journal_completion import ALL, BEE, UNCHARGED, WOLF, WORM, JournalCompletionTest as Base, plant

HUNGRY = {**WOLF, "hunger": 0, "abilityCooldowns": {"Thundercharger": 31000}}
MEAL = "PricklyPear"
FULL = {**WORM, "hunger": 500}


class WolfFoodTest(Base):
    def setUp(self):
        super().setUp()
        pets = {**eco.PETS, "ThunderWolf": {**(eco.PETS.get("ThunderWolf") or {}), "hungerCap": 150000,
                                            "diet": [MEAL, "Date", "DragonFruit"]}}
        p = mock.patch.object(eco, "PETS", pets)
        p.start()
        self.addCleanup(p.stop)

    def struck(self, meal=None, **kw):
        garden = {"21": plant("Corn", "Thunderstruck")}
        if meal:
            garden["90"] = meal
        return self.snap({"Corn": UNCHARGED, MEAL: ALL}, garden=garden, **kw)

    def growing(self):
        p = plant(MEAL)
        p["slots"][0]["endTime"] = 99
        return p

    def go(self, step, s):
        if self.brain._thunder_last_at:
            self.brain._thunder_last_at -= 20
        return asyncio.run(step(s))

    def test_hungry_wolf_comes_out_eats_and_charges(self):
        self.assertTrue(self.go(self.brain.thundercharge_step, self.struck(plant(MEAL), hutch=[HUNGRY])))
        self.assertEqual(self.kinds(), ["SwapPetFromStorage"])
        out = self.struck(plant(MEAL), pets=[FULL, HUNGRY], hutch=[BEE])
        self.assertFalse(self.go(self.brain.thundercharge_step, out))  # not before it has eaten
        with mock.patch.object(type(self.brain), "_harvest_slot", new=mock.AsyncMock(return_value="pear")):
            self.assertTrue(asyncio.run(self.brain.care_for_pets(out)))
        self.assertEqual(self.brain.client.sent[-1], {"type": "FeedPet", "petItemId": "wolf", "cropItemId": "pear"})
        self.assertTrue(self.go(self.brain.thundercharge_step, self.struck(pets=[FULL, WOLF], hutch=[BEE])))
        self.assertIn("Thundercharge", self.kinds())
        self.assertIsNone(self.brain._load_errand())

    def test_it_stays_in_while_nothing_is_ripe_to_eat(self):
        for meal in (None, self.growing(), plant(MEAL, "Gold")):
            self.assertFalse(self.go(self.brain.thundercharge_step, self.struck(meal, hutch=[HUNGRY])))
        self.assertEqual(self.brain.client.sent, [])

    def test_it_stays_in_while_no_crop_needs_it(self):
        s = self.snap({"Corn": ALL, MEAL: ALL}, garden={"90": plant(MEAL)}, hutch=[HUNGRY])
        self.assertFalse(self.go(self.brain.thundercharge_step, s))

    def test_a_meal_and_the_thunderstruck_crop_are_kept_for_it(self):
        self.assertEqual(self.brain._charge_holds(self.struck(plant(MEAL), hutch=[HUNGRY])), {(21, 0), (90, 0)})
        self.assertEqual(self.brain._charge_holds(self.struck(self.growing(), hutch=[HUNGRY])), {(21, 0)})
        self.assertEqual(self.brain._charge_holds(self.struck(hutch=[HUNGRY])), set())
        self.assertEqual(self.brain._charge_holds(self.struck(plant(MEAL), hutch=[WOLF])), {(21, 0)})

    def test_a_wolf_that_never_eats_gives_the_slot_back(self):
        self.go(self.brain.thundercharge_step, self.struck(plant(MEAL), hutch=[HUNGRY]))
        self.brain._thunder_since -= 60 * 60
        out = self.struck(plant(MEAL), pets=[FULL, HUNGRY], hutch=[BEE])
        self.assertTrue(self.go(self.brain.thundercharge_step, out))
        self.assertEqual(self.brain.client.sent[-1]["petSlotId"], "wolf")
        self.assertFalse(self.go(self.brain.thundercharge_step, self.struck(plant(MEAL), hutch=[HUNGRY])))

    def test_the_meal_that_fits_goes_first(self):
        s = self.struck(plant(MEAL), hutch=[HUNGRY])
        s["garden"]["91"] = plant(MEAL)
        s["garden"]["90"]["slots"][0]["size"] = 100  # worth more than a full bar
        self.assertEqual(self.brain._wolf_meals(s, HUNGRY)[0], (91, 0))

    def test_its_food_plants_stay_while_it_is_off_the_team(self):
        # A plant takes a day to bear and then regrows in 3 h, so digging it up
        # each time the wolf leaves the team starves it.
        s = self.struck(plant(MEAL), hutch=[WOLF], seeds={MEAL: 5})
        self.assertEqual(self.brain._food_plan(s).get("wolf"), MEAL)
        self.assertNotIn((90, 0), {(t, i) for t, i, _ in self.brain._harvest_targets(s)})
        done = self.snap({"Corn": ALL, MEAL: ALL}, garden={"90": plant(MEAL)}, hutch=[WOLF], seeds={MEAL: 5})
        self.assertNotIn("wolf", self.brain._food_plan(done))  # nothing left to charge


# Only the new tests run from this class.
for name in [n for n in dir(Base) if n.startswith("test_")]:
    setattr(WolfFoodTest, name, None)
del Base
