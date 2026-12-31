"""The Journal plan: potions that feed charging, Gold/Rainbow rolls, eggs by
their guaranteed hatch, and the Amberlit pet next to a Moonbinder."""
import asyncio
import time
from unittest import mock

from automation import economy as eco
from automation.brain import rolls
from automation.brain.garden import GARDEN_TILES, MONEY_TILES_KEPT
from tests.test_journal_completion import ALL, BEE, UNCHARGED, WOLF, WORM, JournalCompletionTest as Base, plant

DAWN, MOON = "DawnCelestial", "MoonCelestial"
HORSE = {"id": "horse", "itemType": "Pet", "petSpecies": "FireHorse", "abilities": ["AmberlitGranter"], "hunger": 150000,
         "mutations": [], "targetScale": 1}
WORM2 = {**WORM, "id": "worm2", "itemType": "Pet"}


def without(*variants):
    return [v for v in ALL if v not in variants]


def potion(tool, n=1):
    return {"toolId": tool, "itemType": "Tool", "quantity": n}


def egg(name, n=5):
    return {"itemType": "Egg", "eggId": name, "quantity": n}


async def arrive(*_):
    return True


class PlanBase(Base):
    def pity(self, s, kind, name, **misses):
        s["data"]["pityCounters"].setdefault(kind, {})[name] = {"growthMutation": misses}
        return s

    def pets(self, s, missing=None):
        """Every pet complete, except {species: [variants]}."""
        abilities = [{"ability": a} for a in eco.GAME["abilities"]]
        s["data"]["journal"]["pets"] = {
            n: {"variantsLogged": [{"variant": v} for v in ("Normal", "Gold", "Rainbow", "Max Weight")
                                   if v not in (missing or {}).get(n, ())], "abilitiesLogged": abilities}
            for n in eco.PETS}
        return s


class PotionFeedTest(PlanBase):
    # Tile 0 is a corner: tile 1 is next to it, tile 5 isn't.
    def ring(self, binder, tool, logged=UNCHARGED, tile=1, muts=(), n=1, **kw):
        return self.snap({"Corn": logged, binder: ALL}, items=[potion(tool, n)], seeds=["Corn"],
                         garden={"0": plant(binder), str(tile): plant("Corn", *muts)}, **kw)

    def test_dawnlit_and_amberlit_go_on_the_matching_ring(self):
        for binder, tool, source in ((DAWN, "DawnlitPotion", "Dawnlit"), (MOON, "AmberlitPotion", "Ambershine")):
            self.assertEqual(self.brain._potion_targets(self.ring(binder, tool)), [(tool, source, 1, 0)])
        for s in (self.ring(DAWN, "AmberlitPotion"), self.ring(DAWN, "DawnlitPotion", tile=5),
                  self.ring(DAWN, "DawnlitPotion", logged=ALL)):
            self.assertEqual(self.brain._potion_targets(s), [])

    def test_never_replaces_or_repeats_a_mutation(self):
        for muts in (["Ambershine"], ["Dawnlit"], ["Dawncharged"]):
            self.assertEqual(self.brain._potion_targets(self.ring(DAWN, "DawnlitPotion", muts=muts)), [], muts)

    def test_first_entries_come_first(self):
        s = self.ring(DAWN, "DawnlitPotion")
        s["garden"]["9"] = plant("Beet")
        s["data"]["journal"]["produce"]["Beet"] = {"variantsLogged": [{"variant": "Normal"}]}
        self.assertEqual([t[2] for t in self.brain._potion_targets(s)], [9])
        s["items"].append(potion("DawnlitPotion"))
        self.assertEqual([t[2] for t in self.brain._potion_targets(self.with_two(s))], [9, 1])

    @staticmethod
    def with_two(s):
        s["items"][:] = [i for i in s["items"] if i.get("toolId") != "DawnlitPotion"] + [potion("DawnlitPotion", 2)]
        return s

    def test_thunderstruck_needs_the_wolf(self):
        garden = {"3": plant("Corn"), "4": plant("Corn")}
        s = self.snap({"Corn": UNCHARGED}, garden=garden, items=[potion("ThunderstruckPotion", 5)], seeds=["Corn"])
        self.assertEqual(self.brain._potion_targets(s), [])
        s["items"].append(WOLF)
        self.assertEqual(self.brain._potion_targets(s), [("ThunderstruckPotion", "Thunderstruck", 3, 0)])

    def test_plant_without_seeds_keeps_its_group_free(self):
        s = self.snap({"PurpleDaisy": without("Frozen", "Thundercharged")}, garden={"3": plant("PurpleDaisy")},
                      items=[potion("ThunderstruckPotion"), WOLF])
        self.assertEqual(self.brain._potion_targets(s), [])

    def test_buys_potions_to_feed(self):
        logged = {"Corn": UNCHARGED, "Beet": UNCHARGED, DAWN: ALL}
        s = self.snap(logged, garden={"0": plant(DAWN)}, items=[potion("DawnlitPotion")])
        self.assertEqual(self.brain._potions_wanted(s, "DawnlitPotion"), 1)
        self.assertEqual(self.brain._potions_wanted(self.snap(logged), "DawnlitPotion"), 0)

    def test_crop_waits_for_the_wolf(self):
        garden = {"3": plant("Beet", "Thunderstruck"), "4": plant("Beet", "Thunderstruck"), "2": plant("Beet")}
        s = self.snap({"Beet": UNCHARGED}, garden=garden, items=[WOLF], pets=[])
        self.assertEqual(sorted(t for t, _, _ in self.brain._harvest_targets(s)), [2, 4])
        garden["9"] = plant("Beet", "Thundercharged")
        self.assertIn(3, [t for t, _, _ in self.brain._harvest_targets(s)])

    def full_ring(self, **tiles):
        """A Dawnbinder whose ring holds Starweavers, except for these tiles."""
        s = self.snap({"Corn": UNCHARGED, "Aloe": ALL}, seeds=["Corn", "Aloe"], garden={"0": plant(DAWN)})
        for t in self.brain._binder_rings(s):
            s["garden"][str(t)] = plant(tiles.pop(f"t{t}", "Starweaver"))
        self.assertFalse(tiles)
        return s

    def test_ring_keeps_a_plant_nothing_can_replace(self):
        self.assertEqual(self.brain._ring_dig_candidates(self.full_ring(t1="Aloe")), [1])
        # 2026-12-31: every species that needed charging was on the ring already, so
        # each freed tile got an ordinary plant and was dug up again, 700 times.
        self.assertEqual(self.brain._ring_dig_candidates(self.full_ring(t1="Aloe", t20="Corn")), [])

    def test_ring_frees_only_as_many_tiles_as_it_has_species_for(self):
        s = self.full_ring(t1="Aloe", t20="Aloe")
        self.assertEqual(len(self.brain._ring_dig_candidates(s)), 1)
        del s["garden"]["20"]  # an empty tile takes the one species there is
        self.assertEqual(self.brain._ring_dig_candidates(s), [])

    def test_ring_lets_go_of_a_crop_it_cannot_charge(self):
        for muts, held in (([], True), (["Dawnlit"], True), (["Ambershine"], False)):
            s = self.snap({"Corn": UNCHARGED, DAWN: ALL}, pets=[], garden={"0": plant(DAWN), "1": plant("Corn", *muts)})
            self.assertEqual(1 not in [t for t, _, _ in self.brain._harvest_targets(s)], held, muts)


class RollTest(PlanBase):
    LOGGED = {"Beet": without("Rainbow"), "Gentian": without("Gold"), "Sunflower": ALL}

    def test_gold_first_then_fewest_rolls(self):
        s = self.snap({**self.LOGGED, "Leek": without("Rainbow")}, seeds=["Beet", "Gentian", "Leek"], pets=[])
        self.pity(s, "growSlot", "Leek", Rainbow=1900)
        self.assertEqual(self.brain._roll_choice(s), "Gentian")
        s["data"]["journal"]["produce"]["Gentian"] = {"variantsLogged": [{"variant": v} for v in ALL]}
        self.assertEqual(self.brain._roll_choice(s), "Leek")

    def test_slow_pines_only_for_gold(self):
        s = self.snap({"PineTree": without("Gold"), "DouglasFir": without("Rainbow")},
                      seeds=["PineTree", "DouglasFir"], pets=[])
        self.assertEqual(self.brain._variant_rolls(s), {"PineTree": 10})

    def test_seed_reserve_and_finished_species(self):
        s = self.snap(self.LOGGED, seeds=["Beet"], pets=[])
        s["items"][-1]["quantity"] = rolls.ROLL_SEED_RESERVE
        self.assertIsNone(self.brain._roll_choice(s))
        self.assertEqual(self.brain._variant_rolls(self.snap({"Beet": ALL}, seeds=["Beet"])), {})

    def test_one_tile_waits_and_the_rest_roll_after_money_crops(self):
        garden = {str(t): plant("Beet") for t in range(5)}
        s = self.snap(self.LOGGED, garden=garden, seeds=["Beet"])
        self.assertEqual(sorted(t for t, _, _ in self.brain._harvest_targets(s, True)), [1, 2, 3, 4])
        self.brain.cheap_crop_value = 0
        self.assertEqual(self.brain._harvest_targets(s, False), [])

    def test_roll_tiles_are_not_dug_up_again(self):
        garden = {str(t): plant("Sunflower", "Gold") for t in range(GARDEN_TILES)}
        garden.update({str(t): plant("Gentian") for t in range(rolls.ROLL_TILES)})
        s = self.snap(self.LOGGED, garden=garden, seeds=["Gentian", "Sunflower"], pets=[])
        self.assertEqual(self.brain._upgrade_candidates(s), [])

    def test_seeds_stay_useful_while_gold_is_missing_without_a_gold_pet(self):
        s = self.snap({**self.LOGGED, "Starweaver": ALL}, seeds=["Gentian", "Sunflower", "Starweaver"], pets=[])
        self.assertNotIn("Gentian", self.brain._dead_seeds(s))
        self.assertNotIn("Gentian", self.brain._idle_seeds(s))

    def test_keeps_buying_seeds_to_roll_with_up_to_a_limit(self):
        self.brain = self.make(use_seed_silo=True)
        s = self.snap({**self.LOGGED, "Starweaver": ALL}, seeds=["Sunflower", "Starweaver", "Gentian"], pets=[])
        self.assertNotIn("Gentian", self.brain._never_buy_seeds(s))
        s["items"][-1]["quantity"] = rolls.ROLL_SEEDS
        self.assertIn("Gentian", self.brain._never_buy_seeds(s))

    def test_rolls_are_paced(self):
        s = self.snap(self.LOGGED, garden={str(t): plant("Beet") for t in range(5)}, seeds=["Beet"])
        self.brain._roll_times.extend([time.time()] * (rolls.ROLLS_PER_HOUR - 2))
        self.assertEqual(len(self.brain._harvest_targets(s)), 2)
        self.brain._roll_times[0] -= 3601
        self.assertEqual(len(self.brain._harvest_targets(s)), 3)

    def test_rolling_for_gold_needs_no_gold_pet(self):
        gold = {"id": "gold", "itemType": "Pet", "petSpecies": "Sheep", "abilities": ["GoldGranter"], "hunger": 9,
                "mutations": [], "targetScale": 1}
        for sp, want in (("Gentian", []), ("Mushroom", ["gold"])):
            s = self.snap({sp: without("Gold")}, seeds=[sp], items=[gold])
            self.assertEqual([p["id"] for p in self.brain._team_plan(s)[0]], want)

    def test_guaranteed_roll_counts(self):
        self.assertAlmostEqual(rolls.expected_rolls("Gold", 199), 1)
        self.assertGreater(rolls.expected_rolls("Gold", 200), 80)

    def test_crops_worth_next_to_nothing_stay_on_a_bush(self):
        s = self.snap({"Blueberry": ALL, "Beet": ALL}, garden={"3": plant("Blueberry"), "4": plant("Beet")}, pets=[])
        self.assertEqual([t for t, _, _ in self.brain._harvest_targets(s)], [4])

    def test_next_species_waits_for_the_tiles_of_the_last_one(self):
        self.brain = self.make(food_tiles_per_pet=0, egg_tiles=0)
        garden = {str(t): plant("Sunflower") for t in range(GARDEN_TILES)}
        s = self.snap({**self.LOGGED, "Lavender": ALL}, garden=garden, seeds=["Gentian"], pets=[])
        garden["0"] = plant("Gentian")
        self.assertEqual(len(self.brain._upgrade_candidates(s)), 1)
        garden["1"], garden["2"] = plant("Lavender"), plant("Lavender")
        self.assertEqual(self.brain._sunflower_to_swap(s), [])

    def test_multi_harvest_keeps_a_few_crops_waiting(self):
        bush = plant("Grape")
        bush["slots"] = [{**bush["slots"][0], "slotId": i} for i in range(7)]
        s = self.snap({"Grape": without("Rainbow")}, garden={"3": bush}, seeds=["Grape"])
        self.assertEqual([i for _, i, _ in self.brain._harvest_targets(s)], [4, 5, 6])


class EggTest(PlanBase):
    def test_closest_to_the_guarantee_first(self):
        s = self.pets(self.snap({}, items=[egg("DawnEgg"), egg("SnowEgg")]),
                      {p: ["Gold"] for p in ("Sheep", "Horse", "Ostrich", "SnowFox", "Stoat", "WhiteCaribou")})
        self.pity(self.pity(s, "egg", "DawnEgg", Gold=20), "egg", "SnowEgg", Gold=190)
        self.assertEqual(self.brain._choose_egg(s), "SnowEgg")
        # Enough of those are on tiles to reach it, so the next one is Dawn.
        s["garden"] = {str(t): {"objectType": "egg", "eggId": "SnowEgg"} for t in range(10)}
        self.assertEqual(self.brain._choose_egg(s), "DawnEgg")

    def test_never_logged_pet_still_goes_first(self):
        s = self.pets(self.snap({}, items=[egg("AmberEgg"), egg("SnowEgg")]), {"SnowFox": ["Gold"]})
        self.pity(s, "egg", "SnowEgg", Gold=199)
        del s["data"]["journal"]["pets"]["Phoenix"]
        self.assertEqual(self.brain._choose_egg(s), "AmberEgg")

    def test_quick_eggs_get_a_few_tiles_only(self):
        s = self.pets(self.snap({}, items=[egg("CommonEgg")]), {"Worm": ["Gold"]})
        self.assertEqual(self.brain._choose_egg(s), "CommonEgg")
        s["garden"] = {str(t): {"objectType": "egg", "eggId": "CommonEgg"} for t in range(8)}
        self.assertIsNone(self.brain._choose_egg(s))

    def field(self, sunflowers):
        garden = {str(t): plant("Sunflower" if t < sunflowers else "Starweaver", "Gold") for t in range(GARDEN_TILES)}
        garden["9"] = plant("Sunflower")
        s = self.snap({"Sunflower": ALL, "Starweaver": ALL}, garden=garden, pets=[], items=[egg("SnowEgg", 99)])
        return self.pets(s, {"SnowFox": ["Gold"]})

    def test_eggs_take_over_sunflowers_down_to_the_floor(self):
        self.brain = self.make(egg_tiles=40, food_tiles_per_pet=0)
        self.assertEqual(self.brain._upgrade_candidates(self.field(120)), [9])
        self.assertEqual(self.brain._upgrade_candidates(self.field(MONEY_TILES_KEPT)), [])
        self.assertEqual(self.brain._upgrade_candidates(self.pets(self.field(120))), [])  # nothing left to hatch

    def test_the_sunflower_that_just_started_over_goes_first(self):
        self.brain = self.make(egg_tiles=40, food_tiles_per_pet=0)
        s = self.field(120)
        del s["garden"]["9"]
        for tile, start in ((9, -900), (8, 0)):  # of 1,000 ms to grow
            s["garden"][str(tile)] = plant("Sunflower")
            s["garden"][str(tile)]["slots"][0].update(startTime=start, endTime=start + 1000)
        self.assertEqual(self.brain._upgrade_candidates(s), [8])

    def test_full_garden_settles_at_the_egg_tiles(self):
        self.brain = self.make(egg_tiles=5, food_tiles_per_pet=0)
        s = self.field(120)
        for t in range(30):
            s["garden"][str(t)] = plant("Sunflower")
        with mock.patch("automation.brain.garden.walk_to_tile", arrive):
            for _ in range(12):
                asyncio.run(self.brain.upgrade_step(s))
                asyncio.run(self.brain.plant_step(s))
        self.assertEqual(len(self.brain._egg_tiles(s)), 5)
        self.assertEqual(len(s["garden"]), GARDEN_TILES)


class AmberPetTest(PlanBase):
    def team(self, garden, logged=UNCHARGED, pets=(WORM, WORM2), locked=(), **cfg):
        self.brain = self.make(**cfg)
        s = self.snap({"Corn": logged, MOON: ALL}, garden=garden, seeds=["Corn"], items=[HORSE], pets=list(pets))
        s["locked"] = set(locked)
        return s, [p["id"] for p in self.brain._team_plan(s)[0]], [p["id"] for p in self.brain._team_plan(s)[1]]

    MOONLIT = {"0": plant(MOON), "1": plant("Corn")}

    def test_takes_one_rainbow_slot_once_a_moonbinder_grows(self):
        s, incoming, outgoing = self.team(self.MOONLIT)
        self.assertEqual((incoming, len(outgoing)), (["horse"], 1))
        self.assertEqual(self.team({"1": plant("Corn")})[1], [])
        self.assertEqual(self.team(self.MOONLIT, logged=ALL)[1], [])
        self.assertEqual(self.team(self.MOONLIT, rainbow_team=True)[1], [])

    def test_locked_pets_and_the_last_free_slot_stay(self):
        fly = {**BEE, "id": "fly", "petSpecies": "Butterfly"}
        _, incoming, outgoing = self.team(self.MOONLIT, pets=(fly, WORM, WORM2), locked=["fly"])
        self.assertEqual(incoming, ["horse"])
        self.assertNotIn("fly", outgoing)
        self.assertEqual(self.team(self.MOONLIT, pets=(fly, WORM), locked=["fly"])[1], [])

    def test_stays_on_the_team_then_gives_the_slot_back(self):
        for logged, want in ((UNCHARGED, []), (ALL, ["worm2"])):
            self.brain = self.make()
            s = self.snap({"Corn": logged, "Beet": without("Rainbow"), MOON: ALL}, garden=self.MOONLIT,
                          seeds=["Corn", "Beet"], items=[WORM2], pets=[WORM, HORSE])
            self.assertEqual([p["id"] for p in self.brain._team_plan(s)[0]], want)

    def test_never_sold_while_ambercharged_is_missing(self):
        s = self.pets(self.team({})[0])
        self.assertNotIn("horse", [p["id"] for p in self.brain._pets_to_sell(s)])
        s = self.pets(self.team({}, logged=ALL)[0])
        self.assertIn("horse", [p["id"] for p in self.brain._pets_to_sell(s)])


del Base, PlanBase
