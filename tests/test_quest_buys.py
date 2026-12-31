import unittest
from unittest import mock

from automation import economy as eco
from automation.brain import quests
from tests.test_journal_completion import JournalCompletionTest as Base

CROPS = {"Cheap": ("Mythic", 150_000), "Pricier": ("Divine", 1_000_000), "Costly": ("Divine", 100_000_000),
         "Plain": ("Legendary", 1000), "NoWeb": ("Mythic", 10)}


class QuestBuysTest(Base):
    def setUp(self):
        super().setUp()
        table = {**eco.CROPS, **{k: {"rarity": r, "seedPrice": p, "harvestType": "Single", "baseSellPrice": 1}
                                 for k, (r, p) in CROPS.items()}}
        table["NoWeb"]["webUnavailable"] = True
        eggs = {"TestEgg": {"price": 1_000_000, "hatchS": 600, "weights": {}}}
        for name, value in (("CROPS", table), ("EGGS", {**eco.EGGS, **eggs})):
            p = mock.patch.object(eco, name, value)
            p.start()
            self.addCleanup(p.stop)
        rarity = mock.patch.dict(quests.EGG_RARITY, {"TestEgg": "Rare"})
        rarity.start()
        self.addCleanup(rarity.stop)

    def buys(self, stock, objective, progress=0, reward=None, coins=10 ** 10, wanted=None, held=None, done=False):
        kind, field = ("Egg", "eggId") if objective["kind"] == "buyEggs" else ("Seed", "species")
        s = self.snap({}, coins=coins, shops={"seed": {"restockId": "r1", "inventory": [
            {"itemType": kind, field: k, "initialStock": n} for k, n in stock.items()]}})
        s["data"]["dailyQuests"] = {"quests": [{
            "instanceId": "d:2", "objective": objective, "progress": progress, "completedAt": 1 if done else None,
            "reward": reward or {"kind": "coins", "amount": 800_000_000}}]}
        self.s, wanted = s, wanted if wanted is not None else {}
        self.brain._add_quest_buys(s, wanted, set(stock) if held is None else held, coins)
        return {i[field]: n for i, n in wanted.get("seed", [])}

    MYTHICAL = {"kind": "buySeeds", "target": 12, "minRarity": "Mythical"}

    def test_buys_the_cheapest_seeds_that_count_and_no_more_than_needed(self):
        self.assertEqual(self.buys({"Pricier": 9, "Cheap": 7, "Plain": 50}, self.MYTHICAL, 2), {"Cheap": 7, "Pricier": 3})
        self.assertEqual(self.buys({"Cheap": 50}, self.MYTHICAL, 2), {"Cheap": 10})

    def test_a_finished_quest_buys_nothing(self):
        self.assertEqual(self.buys({"Cheap": 50}, self.MYTHICAL, 12, done=True), {})

    def test_never_pays_much_compared_to_the_reward(self):
        self.assertEqual(self.buys({"Costly": 5}, self.MYTHICAL), {})
        small = {"kind": "coins", "amount": 1_000_000}
        self.assertEqual(self.buys({"Cheap": 5}, self.MYTHICAL, reward=small), {})
        dust = {"kind": "dust", "amount": 1500}
        self.assertEqual(self.buys({"Cheap": 5, "Costly": 5}, self.MYTHICAL, reward=dust), {"Cheap": 5})

    def test_what_is_already_on_the_list_counts(self):
        wanted = {"seed": [({"itemType": "Seed", "species": "Cheap"}, 4)]}
        self.assertEqual(self.buys({"Cheap": 50}, self.MYTHICAL, 2, wanted=wanted), {"Cheap": 10})
        full = {"seed": [({"itemType": "Seed", "species": "Pricier"}, 12)]}
        self.assertEqual(self.buys({"Cheap": 50, "Pricier": 12}, self.MYTHICAL, wanted=full), {"Pricier": 12})

    def test_no_new_stacks_and_nothing_we_cannot_buy(self):
        self.assertEqual(self.buys({"Cheap": 5}, self.MYTHICAL, held=set()), {})
        self.assertEqual(self.buys({"NoWeb": 5}, self.MYTHICAL), {})
        self.brain._unbuyable.add(("seed", "Cheap"))
        self.assertEqual(self.buys({"Cheap": 5}, self.MYTHICAL), {})
        self.brain._unbuyable.clear()
        self.brain._bought_restocks.add(("seed", "r1"))
        self.assertEqual(self.buys({"Cheap": 5}, self.MYTHICAL), {})

    def test_only_spends_coins_there_are(self):
        self.assertEqual(self.buys({"Cheap": 5}, self.MYTHICAL, coins=320_000), {"Cheap": 2})

    def test_one_named_species_and_eggs(self):
        self.assertEqual(self.buys({"Cheap": 5, "Plain": 5}, {"kind": "buySeeds", "target": 3, "speciesId": "Plain"}),
                         {"Plain": 3})
        self.assertEqual(self.buys({"TestEgg": 5}, {"kind": "buyEggs", "target": 2, "minRarity": "Rare"}), {"TestEgg": 2})
        self.assertEqual(self.buys({"TestEgg": 5}, {"kind": "buyEggs", "target": 2, "minRarity": "Legendary"}), {})

    def test_rare_eggs_for_an_item_reward(self):
        # 2026-12-30: 3 eggs at 10M each, paid with 2 Rare Eggs (and stars, and the bonus).
        goal, reward = {"kind": "buyEggs", "target": 3, "minRarity": "Rare"}, {"kind": "eggs", "eggId": "RareEgg", "quantity": 2}
        self.assertEqual(self.buys({"RareEgg": 1, "LegendaryEgg": 1}, goal, reward=reward), {"RareEgg": 1})

    def test_legendary_eggs_that_pay_for_themselves(self):
        # 2026-12-31: 3 eggs at 100M each, paid with 800M.
        goal = {"kind": "buyEggs", "target": 3, "eggId": "LegendaryEgg"}
        self.assertEqual(self.buys({"LegendaryEgg": 1}, goal), {"LegendaryEgg": 1})
        self.assertEqual(self.buys({"LegendaryEgg": 1}, goal, reward={"kind": "coins", "amount": 400_000_000}), {})

    def test_other_quests_and_unknown_rarities_are_ignored(self):
        self.assertEqual(self.buys({"Cheap": 5}, {"kind": "plantSeeds", "target": 5}), {})
        self.assertEqual(self.buys({"Cheap": 5}, {"kind": "buySeeds", "target": 5, "minRarity": "Ultra"}), {})

    DECOR = {"kind": "buyDecor", "target": 3, "minRarity": "Uncommon"}

    def decor(self, stock, objective=None, progress=0, bag=0, coins=10 ** 10):
        s = self.snap({}, coins=coins, shops={"decor": {"restockId": "d1", "inventory": [
            {"itemType": "Decor", "decorId": k, "initialStock": n} for k, n in stock.items()]}})
        s["items"] += [{"itemType": "Plant", "id": str(i)} for i in range(bag - self.brain._bag_used(s))]
        s["data"]["dailyQuests"] = {"quests": [{
            "instanceId": "d:0", "objective": objective or self.DECOR, "progress": progress, "completedAt": None,
            "reward": {"kind": "dust", "amount": 800}}]}
        return {i["decorId"]: n for i, n in self.brain._shopping_list(s).get("decor", [])}

    def test_buys_cheap_decor_only_for_a_decor_quest(self):
        stock = {"SmallRock": 5, "StoneBench": 2, "StoneArch": 2, "MarbleArch": 1}
        self.assertEqual(self.decor(stock), {"StoneBench": 2, "StoneArch": 1})
        self.assertEqual(self.decor(stock, progress=2), {"StoneBench": 1})
        self.assertEqual(self.decor(stock, objective={"kind": "plantSeeds", "target": 3}), {})
        self.assertEqual(self.decor({"SmallRock": 5, "MarbleArch": 3}), {})
        self.assertEqual(self.decor(stock, objective={**self.DECOR, "minRarity": "Rare"}), {})

    def test_decor_never_fills_the_last_bag_slots(self):
        stock = {"StoneBench": 2, "StoneArch": 2}
        limit = quests.INVENTORY_CAPACITY - quests.CLAIM_FREE_SLOTS
        self.assertEqual(self.decor(stock, bag=limit), {})
        self.assertEqual(self.decor(stock, bag=limit - 1), {"StoneBench": 2})

    def test_the_shopping_list_includes_them(self):
        self.buys({"Cheap": 50}, self.MYTHICAL)
        self.s["items"].append({"itemType": "Seed", "species": "Cheap", "quantity": 9000})
        with mock.patch.object(type(self.brain), "_never_buy_seeds", return_value={"Cheap"}):
            self.assertEqual([(i["species"], n) for i, n in self.brain._shopping_list(self.s)["seed"]], [("Cheap", 12)])


# Only the new tests run from this class.
for name in [n for n in dir(Base) if n.startswith("test_")]:
    setattr(QuestBuysTest, name, None)
del Base


if __name__ == "__main__":
    unittest.main()
