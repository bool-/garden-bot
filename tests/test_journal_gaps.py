import asyncio
import copy
import json
import unittest
from unittest import mock

from automation import economy as eco
from automation import gamedata
from tests import test_journal_completion as base
from tests.test_journal_completion import ALL, BEE, UNCHARGED, WORM, plant

DAY = 86400 * 1000
PIG = {"id": "pig", "petSpecies": "Pig", "itemType": "Pet", "abilities": ["PetHatchSizeBoost"], "hunger": 50000,
       "mutations": [], "targetScale": 2}
ROOSTER = {"id": "rooster", "petSpecies": "Rooster", "itemType": "Pet", "hunger": 1000, "mutations": [],
           "abilities": ["PetMutationBoostIII", "DoubleHatchII"], "targetScale": 2}
ABILITIES = {
    "PetHatchSizeBoost": {"baseProbability": 12, "parameters": {"maxStrengthIncreasePercentage": 2.4}},
    "PetMutationBoostIII": {"baseProbability": None, "parameters": {"mutationChanceIncreasePercentage": 13}},
    "DoubleHatchII": {"baseProbability": 5, "parameters": {}},
}


class JournalGapsTest(unittest.TestCase):
    make = base.JournalCompletionTest.make
    kinds = base.JournalCompletionTest.kinds

    def setUp(self):
        base.JournalCompletionTest.setUp(self)
        crops = copy.deepcopy(eco.CROPS)
        for sp in crops:
            crops[sp].pop("saleEndsAt", None)
        # Winter crops: newer than the bundled data, so built from a plain one.
        for sp in ("ScrubFir", "BlackTruffle"):
            crops[sp] = {**crops["Carrot"], "seedPrice": 5000, "saleEndsAt": 26 * DAY}
        for target, value in (("CROPS", crops), ("GAME", {**eco.GAME, "abilities": ABILITIES})):
            p = mock.patch.object(eco, target, value)
            p.start()
            self.addCleanup(p.stop)

    def snap(self, *args, count=50, **kw):
        s = base.JournalCompletionTest.snap(self, *args, **kw)
        for i in s["items"]:
            if i["itemType"] == "Seed":
                i["quantity"] = count
        return s

    # ------------------------------------------------------ leaving the shop
    def test_leaving_soon(self):
        self.assertTrue(eco.leaving_soon("ScrubFir", 0))
        self.assertFalse(eco.leaving_soon("ScrubFir", 27 * DAY))  # already gone
        self.assertFalse(eco.leaving_soon("ScrubFir", -90 * DAY))  # next year's
        self.assertFalse(eco.leaving_soon("Corn", 0))

    def test_bigger_stock_of_seeds_that_leave_the_shop(self):
        logged = {"ScrubFir": UNCHARGED, "BlackTruffle": UNCHARGED, "Corn": UNCHARGED, "Daisy": UNCHARGED,
                  "Sunflower": ALL, "Starweaver": ALL}
        seeds = list(logged)
        for count, enough in ((50, {"Corn"}), (100, {"Corn", "BlackTruffle"}),
                              (200, {"Corn", "BlackTruffle", "Daisy"}),
                              (600, {"Corn", "BlackTruffle", "Daisy", "ScrubFir"})):
            s = self.snap(logged, seeds=seeds, count=count)
            self.assertEqual(self.brain._enough_seeds(s) & {"Corn", "BlackTruffle", "Daisy", "ScrubFir"}, enough)

    def test_nearly_full_bag_still_takes_seeds_that_leave(self):
        shop = {"snow": {"restockId": "r", "inventory": [
            {"itemType": "Seed", "species": sp, "initialStock": 1} for sp in ("Corn", "ScrubFir")]}}
        with mock.patch.object(eco, "STALLS", {**eco.STALLS, "weather": {}}):
            for free, bought in ((6, ["ScrubFir"]), (1, []), (8, ["Corn", "ScrubFir"])):
                junk = [{"itemType": "Pet", "id": str(i)} for i in range(100 - 1 - free)]
                # All logged: a species with no entry may use the last slots.
                logged = {sp: ["Normal"] for sp in ("Corn", "ScrubFir", eco.RARE_PATCH.get("ScrubFir", "ScrubFir"))}
                s = self.snap(logged, items=junk, shops=shop, coins=10 ** 10)
                got = [i["species"] for i, _ in self.brain._shopping_list(s).get("snow", [])]
                self.assertEqual(got, bought, free)

    def test_leaving_species_come_first(self):
        species = [sp for sp in eco.CROPS if sp not in eco.RARE_PATCH and sp != "BlackTruffle"][:30]
        s = self.snap({sp: UNCHARGED for sp in species + ["BlackTruffle"]}, seeds=species + ["BlackTruffle"])
        self.assertIn("BlackTruffle", self.brain._variant_hunt_species(s))
        held = [{"toolId": "DawnboundPotion", "itemType": "Tool", "quantity": 1}]
        s = self.snap({"Corn": UNCHARGED, "BlackTruffle": UNCHARGED}, items=held,
                      garden={"3": plant("Corn"), "9": plant("BlackTruffle")})
        self.assertEqual([t[2] for t in self.brain._potion_targets(s)], [9])
        s = self.snap({"Clover": ALL, "ScrubFir": ALL}, seeds=["Clover", "ScrubFir"])
        self.assertEqual(self.brain._patch_hunt(s), ["ScrubFir", "Clover"])

    def test_sale_end_is_read_across_renamed_chunks(self):
        table = ("import{a as h,b as n}from\"./dates-AAAAAAAA.js\";var x={Holly:{name:`Holly`,seed:{sprite:q.Holly,"
                 "coinPrice:1e7,rarity:M.Divine,availableFromDate:h,expiryDate:n},plant:{harvestType:R.Multiple,"
                 "secondsToMature:9},crop:{baseSellPrice:5,maxSizeMultiplier:2}}};"
                 "var y={IceEgg:{sprite:q.Ice,name:`Ice`,coinPrice:8e8,secondsToHatch:9,faunaSpawnWeights:{A:1},"
                 "speciesPityThresholdPulls:{A:P},expiryDate:n,eligibleShops:[e.Snow]},OldEgg:{sprite:q.Old,"
                 "name:`Old`,coinPrice:1,secondsToHatch:9,faunaSpawnWeights:{B:1}}}")
        dates = "var p=new Date(`2026-12-01T00:00:00.000Z`),m=new Date(`2027-01-20T00:00:00.000Z`);export{p as a,m as b}"
        data = gamedata.extract({"core-CCCCCCCC.js": table, "dates-BBBBBBBB.js": dates})
        self.assertEqual(data["crops"]["Holly"]["saleEndsAt"], 1800403200000)
        self.assertEqual(data["eggs"]["IceEgg"]["saleEndsAt"], 1800403200000)
        self.assertNotIn("saleEndsAt", data["eggs"]["OldEgg"])

    # ----------------------------------------------------- rare patch crops
    def rare(self, *mutations):
        tile = plant("Daisy")
        tile["slots"].append({"species": "PurpleDaisy", "endTime": 0, "size": 50, "mutations": list(mutations),
                              "slotId": 1})
        return tile

    def test_rare_crop_waits_while_it_can_log_something(self):
        for logged, muts, kept in ((["Normal"], [], True), (["Normal", "Gold"], ["Gold"], True), (ALL, [], False)):
            s = self.snap({"Daisy": ALL, "PurpleDaisy": logged}, seeds=["Daisy"], garden={"4": self.rare(*muts)})
            slots = [i for _, i, _ in self.brain._harvest_targets(s)]
            self.assertEqual(1 not in slots, kept, (logged, muts))
            self.assertIn(0, slots)  # the ordinary crop next to it is harvested

    def test_tile_holding_a_rare_crop_is_not_dug_and_another_one_rolls(self):
        logged = {"Daisy": ALL, "PurpleDaisy": ["Normal"], "Corn": ["Normal"]}
        garden = {str(t): plant("Sunflower") for t in range(200)}
        garden["7"] = self.rare()
        s = self.snap(logged, garden=garden, seeds=["Corn"])
        self.assertNotIn(7, self.brain._journal_room_candidates(s))
        s = self.snap(logged, garden={"7": self.rare()}, seeds=["Daisy", "Sunflower"])
        self.assertEqual(self.brain._patch_tiles(s, "Daisy"), 0)

    def test_charged_potion_waits_for_the_source_on_a_rare_crop(self):
        held = [{"toolId": "DawnboundPotion", "itemType": "Tool", "quantity": 1}]
        for logged, ok in ((["Normal"], False), (["Normal", "Dawnlit"], True)):
            s = self.snap({"Daisy": ALL, "PurpleDaisy": logged}, garden={"4": self.rare("Dawnlit")}, items=held)
            self.assertEqual(bool(self.brain._potion_targets(s)), ok)

    # ----------------------------------------------------------- hatch team
    def eggs(self, n, ripe_for=0):
        return {str(t): {"objectType": "egg", "eggId": "CommonEgg", "plantedAt": 0, "maturedAt": 10 - ripe_for}
                for t in range(n)}

    def test_boosters_are_out_only_while_hatching(self):
        s = self.snap({}, garden=self.eggs(5), hutch=[PIG, ROOSTER])
        self.assertTrue(asyncio.run(self.brain.hatch_step(s)))
        kinds = self.kinds()
        self.assertEqual(kinds, ["SwapPetFromStorage"] * 2 + ["HatchEgg"] * 5 + ["SwapPetFromStorage"] * 2)
        sent = self.brain.client.sent
        into = {(c["petSlotId"], c["storagePetId"]) for c in sent[:2]}
        self.assertEqual({a for _, a in into}, {"pig", "rooster"})
        self.assertEqual({(c["storagePetId"], c["petSlotId"]) for c in sent[-2:]}, into)
        self.assertIsNone(self.brain._load_errand("hatch_errand"))

    def test_few_eggs_wait_a_little_for_a_batch(self):
        self.assertFalse(asyncio.run(self.brain.hatch_step(self.snap({}, garden=self.eggs(2), hutch=[PIG]))))
        late = self.snap({}, garden=self.eggs(2, ripe_for=11 * 60 * 1000), hutch=[PIG])
        self.assertTrue(asyncio.run(self.brain.hatch_step(late)))

    def test_without_usable_boosters_hatching_is_as_before(self):
        for s in (self.snap({}, garden=self.eggs(1)), self.snap({}, garden=self.eggs(1), hutch=[PIG])):
            s["locked"] = {"pig"}
            self.brain.client.sent.clear()
            self.assertTrue(asyncio.run(self.brain.hatch_step(s)))
            self.assertEqual(self.kinds(), ["HatchEgg"])

    def test_rejected_swap_turns_the_boost_off(self):
        asyncio.run(self.brain.hatch_step(self.snap({}, garden=self.eggs(4), hutch=[PIG])))
        self.brain.client.rejection_log.append(
            {"t": self.brain._hatch_last_at + 1, "command": {"type": "SwapPetFromStorage"}, "code": "nope"})
        self.brain.client.sent.clear()
        asyncio.run(self.brain.hatch_step(self.snap({}, garden=self.eggs(4), hutch=[PIG])))
        self.assertEqual(set(self.kinds()), {"HatchEgg"})

    def test_restart_mid_hatch_restores_only_what_was_swapped(self):
        with open(self.state_file, "w", encoding="utf-8") as f:
            json.dump({"original_pets": ["x"]}, f)
        self.brain._save_errand({"swaps": [{"pet": "pig", "out": "bee", "where": "hutch"},
                                           {"pet": "rooster", "out": "worm", "where": "hutch"}]}, "hatch_errand")
        self.brain = self.make()
        s = self.snap({}, pets=[WORM, PIG], hutch=[BEE, ROOSTER])
        self.assertTrue(asyncio.run(self.brain.finish_hatch_errand(s)))
        self.assertEqual([(c["petSlotId"], c["storagePetId"]) for c in self.brain.client.sent], [("pig", "bee")])
        with open(self.state_file, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"original_pets": ["x"]})

    def test_boosters_are_not_sold(self):
        dull = {**PIG, "id": "dull", "abilities": []}
        s = self.snap({}, items=[PIG, dull])
        with mock.patch.object(self.brain, "_pet_new", return_value=[]):
            self.brain._original_pets = set()
            self.assertEqual([p["id"] for p in self.brain._pets_to_sell(s)], ["dull"])


if __name__ == "__main__":
    unittest.main()
