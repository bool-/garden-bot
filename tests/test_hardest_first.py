"""Journal order: missing species first (hardest first), then variants."""
import asyncio

from automation import economy as eco
from tests.test_journal_completion import ALL, UNCHARGED, JournalCompletionTest as Base, plant

BILLION = 10 ** 9
MOON = "MoonCelestial"


def egg(name, n=5):
    return {"itemType": "Egg", "eggId": name, "quantity": n}


class OrderTest(Base):
    def setUp(self):
        super().setUp()
        self.addCleanup(eco.STALLS.update, dict(eco.STALLS))
        eco.STALLS.setdefault("weather", eco.STALLS["seed"])
        self.brain = self.make(save_for_seed=MOON, egg_stock_days=0)

    def shop(self, coins, *stock, fill=0, logged=None, items=()):
        pets = [{"itemType": "Pet", "id": str(i)} for i in range(fill)]
        return self.snap(logged or {}, coins=int(coins * BILLION), items=[*pets, *items],
                         shops={"amber": {"restockId": "r", "inventory": [dict(x) for x in stock]}})

    def bought(self, s):
        return [(i.get("species") or i.get("eggId"), n) for i, n in self.brain._shopping_list(s).get("amber", [])]

    AMBER = {"itemType": "Egg", "eggId": "AmberEgg", "initialStock": 2}
    DAWN = {"itemType": "Egg", "eggId": "DawnEgg", "initialStock": 2}
    SEED = {"itemType": "Seed", "species": MOON, "initialStock": 1}

    def pets(self, s, *names, variants=("Normal", "Gold", "Rainbow", "Max Weight")):
        abilities = [{"ability": a} for a in eco.GAME.get("abilities") or {}]
        s["data"]["journal"]["pets"] = {n: {"variantsLogged": [{"variant": v} for v in variants],
                                            "abilitiesLogged": abilities} for n in names}
        return s

    def test_eggs_with_a_missing_pet_are_bought_while_saving(self):
        s = self.pets(self.shop(30, self.AMBER, self.DAWN), *(p for p in eco.PETS if p != "Phoenix"), variants=("Normal",))
        self.assertEqual(self.bought(s), [("AmberEgg", 2)])

    def test_the_banked_price_stays_banked(self):
        s = self.pets(self.shop(51, self.AMBER), *(p for p in eco.PETS if p != "Phoenix"))
        self.assertEqual(self.bought(s), [])
        s["coins"] = 53 * BILLION
        self.assertEqual(self.bought(s), [("AmberEgg", 1)])

    def test_missing_species_may_use_the_last_bag_slots(self):
        for fill, want in ((93, [(MOON, 1)]), (98, [(MOON, 1)]), (99, [])):  # plus the Camera
            self.assertEqual(self.bought(self.shop(60, self.SEED, fill=fill)), want, fill)

    def test_logged_species_still_leave_the_reserve_free(self):
        corn = {"itemType": "Seed", "species": "Corn", "initialStock": 1}
        self.assertEqual(self.bought(self.shop(60, corn, fill=95, logged={"Corn": ["Normal"]})), [])

    def test_a_full_bag_sells_crops_to_make_room(self):
        crop = {"itemType": "Produce", "id": "c", "species": "Corn", "size": 50, "mutations": []}
        s = self.shop(60, self.SEED, fill=98, logged={"Corn": ALL}, items=[crop])
        self.assertTrue(asyncio.run(self.brain.shop_if_restocked(s)))
        self.assertIn("SellAllCrops", self.kinds())
        self.assertNotIn(("amber", "r"), self.brain._bought_restocks)  # comes back for it

    def test_never_logged_rare_form_goes_before_variants(self):
        s = self.snap({"Daisy": ALL, "Beet": ["Normal"]}, seeds=["Daisy", "Beet"], pets=[])
        self.assertEqual(self.brain._choose_planting(s), ("seed", "Daisy"))
        s["data"]["journal"]["produce"]["PurpleDaisy"] = {"variantsLogged": [{"variant": "Normal"}]}
        self.assertEqual(self.brain._choose_planting(s), ("seed", "Beet"))

    def test_hardest_missing_species_and_variants_are_planted_first(self):
        s = self.snap({}, seeds=["Carrot", "Starweaver"], pets=[])
        self.assertEqual(self.brain._choose_planting(s), ("seed", "Starweaver"))
        easy = [v for v in ALL if v != "Wet"]
        hard = [v for v in ALL if v != "Rainbow"]
        s = self.snap({"Beet": easy, "Tomato": hard}, seeds=["Beet", "Tomato"], pets=[])
        self.assertLess(self.brain._variant_rank(s, "Tomato"), self.brain._variant_rank(s, "Beet"))

    def test_egg_order_is_missing_pet_then_most_entries_per_hour(self):
        everyone = [p for p in eco.PETS if p != "Phoenix"]
        s = self.pets(self.snap({}, items=[egg("DawnEgg"), egg("MythicalEgg"), egg("AmberEgg"), egg("CommonEgg")]),
                      *everyone, variants=("Normal",))
        self.assertEqual(self.brain._choose_egg(s), "AmberEgg")
        s["items"][:] = [i for i in s["items"] if i.get("eggId") != "AmberEgg"]
        self.assertEqual(self.brain._choose_egg(s), "CommonEgg")


del Base
