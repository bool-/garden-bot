"""Saving up for one expensive seed (save_for_seed)."""
from automation import economy as eco
from tests.test_journal_completion import JournalCompletionTest as Base, plant

MOON, BILLION = "MoonCelestial", 10 ** 9


class SavingTest(Base):
    def setUp(self):
        super().setUp()
        self.brain = self.make(save_for_seed=MOON, egg_coin_reserve=20 * BILLION, egg_stock_days=0)
        self.addCleanup(eco.STALLS.update, dict(eco.STALLS))
        eco.STALLS.setdefault("weather", eco.STALLS["seed"])

    def bought(self, coins, *stock, garden=None, seeds=(), brain=None):
        shop = {"amber": {"restockId": "r", "inventory": list(stock)}}
        s = self.snap({}, coins=int(coins * BILLION), shops=shop, garden=garden, seeds=seeds)
        # Every pet has an entry: eggs only add variants here.
        s["data"]["journal"]["pets"] = {p: {"variantsLogged": [{"variant": "Normal"}]} for p in eco.PETS}
        got = (brain or self.brain)._shopping_list(s).get("amber", [])
        return {i.get("species") or i.get("eggId") or i.get("toolId"): n for i, n in got}

    EGG = {"itemType": "Egg", "eggId": "AmberEgg", "initialStock": 5}
    SEED = {"itemType": "Seed", "species": MOON, "initialStock": 2}
    DAWN = {"itemType": "Seed", "species": "DawnCelestial", "initialStock": 1}

    def test_eggs_and_big_seeds_wait_until_the_goal_is_banked(self):
        self.assertEqual(self.bought(45, self.EGG, self.DAWN), {})
        self.assertEqual(self.bought(45, self.EGG, brain=self.make(egg_stock_days=0)), {"AmberEgg": 5})

    def test_only_the_surplus_buys_eggs(self):
        self.assertEqual(self.bought(57, self.EGG), {"AmberEgg": 2})

    def test_the_goal_is_bought_once_and_first_in_line(self):
        self.assertEqual(self.bought(50, self.EGG, self.DAWN, self.SEED), {MOON: 1})
        self.assertEqual(self.bought(49, self.SEED), {})

    def test_saving_ends_when_the_seed_is_held_or_growing(self):
        self.assertEqual(self.bought(30, self.EGG, seeds=[MOON]), {"AmberEgg": 5})
        self.assertEqual(self.bought(30, self.EGG, garden={"3": plant(MOON)}), {"AmberEgg": 5})

    def test_unknown_goal_changes_nothing(self):
        self.assertEqual(self.bought(30, self.EGG, brain=self.make(save_for_seed="Nope", egg_stock_days=0)), {"AmberEgg": 5})


del Base
