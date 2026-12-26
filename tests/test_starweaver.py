"""Starweaver: bought while saving up, and planted in place of a plain Sunflower."""
import asyncio

from automation import economy as eco
from automation.brain.garden import GARDEN_TILES
from tests.test_journal_completion import ALL, JournalCompletionTest as Base, plant

MOON, STAR, BILLION = "MoonCelestial", "Starweaver", 10 ** 9


class StarweaverTest(Base):
    def setUp(self):
        super().setUp()
        self.brain = self.make(save_for_seed=MOON, food_tiles_per_pet=0)
        self.addCleanup(eco.STALLS.update, dict(eco.STALLS))
        eco.STALLS.setdefault("weather", eco.STALLS["seed"])

    # ------------------------------------------------------------- buying
    def bought(self, coins, *species):
        stock = [{"itemType": "Seed", "species": sp, "initialStock": 2} for sp in species]
        s = self.snap({sp: ["Normal"] for sp in species if sp != MOON}, coins=int(coins * BILLION),
                      shops={"seed": {"restockId": "r", "inventory": stock}})
        return {i["species"]: n for i, n in self.brain._shopping_list(s).get("seed", [])}

    def test_bought_while_saving_but_other_big_seeds_wait(self):
        self.assertEqual(self.bought(27, STAR, "DawnCelestial"), {STAR: 2})
        self.assertEqual(self.bought(0.5, STAR), {})

    def test_never_takes_a_banked_goal_below_its_price(self):
        self.assertEqual(self.bought(50.5, STAR), {})
        self.assertEqual(self.bought(51.5, STAR), {STAR: 1})
        self.assertEqual(self.bought(50.5, STAR, MOON), {MOON: 1})

    # ----------------------------------------------------------- swapping
    def field(self, seeds=(STAR,), special=None):
        garden = {str(t): plant("Sunflower", "Gold") for t in range(GARDEN_TILES)}
        garden.update(special or {})
        return self.snap({STAR: ALL, "Sunflower": ALL}, garden=garden, seeds=seeds, pets=[])

    def test_digs_the_least_valuable_plain_sunflower(self):
        s = self.field(special={"7": plant("Sunflower", "Frozen"), "9": plant("Sunflower")})
        self.assertEqual(self.brain._upgrade_candidates(s), [9])

    def test_gold_rainbow_and_locked_sunflowers_stay(self):
        locked = plant("Sunflower")
        locked["slots"][0]["locked"] = True
        s = self.field(special={"3": locked, "4": plant("Sunflower", "Rainbow")})
        self.assertEqual(self.brain._upgrade_candidates(s), [])

    def test_no_dig_without_a_seed_or_with_a_free_tile(self):
        plain = {"9": plant("Sunflower")}
        self.assertEqual(self.brain._upgrade_candidates(self.field(seeds=["Sunflower"], special=plain)), [])
        s = self.field(special=plain)
        del s["garden"]["20"]
        self.assertEqual(self.brain._upgrade_candidates(s), [])

    def test_no_dig_when_the_tile_would_go_to_something_else(self):
        s = self.field(seeds=[STAR, "Carrot"], special={"9": plant("Sunflower")})  # Carrot was never logged
        self.assertEqual(self.brain._choose_planting(s), ("seed", "Carrot"))
        self.assertEqual(self.brain._upgrade_candidates(s), [])

    def test_the_last_sunflower_stays(self):
        garden = {str(t): plant(STAR) for t in range(GARDEN_TILES)}
        garden["9"] = plant("Sunflower")
        s = self.field(special=garden)
        self.assertEqual(self.brain._upgrade_candidates(s), [])

    def test_one_seed_swaps_exactly_one_sunflower(self):
        s = self.field(special={str(t): plant("Sunflower") for t in range(5)})
        next(i for i in s["items"] if i.get("species") == STAR)["quantity"] = 1

        async def arrive(*_):
            return True
        from unittest import mock
        with mock.patch("automation.brain.garden.walk_to_tile", arrive):
            for _ in range(4):
                asyncio.run(self.brain.upgrade_step(s))
                asyncio.run(self.brain.plant_step(s))
        species = [o["species"] for o in s["garden"].values()]
        self.assertEqual((species.count(STAR), species.count("Sunflower"), len(species)),
                         (1, GARDEN_TILES - 1, GARDEN_TILES))


del Base
