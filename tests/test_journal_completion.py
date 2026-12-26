import asyncio
import json
import os
import tempfile
import unittest
from unittest import mock

from automation import economy as eco
from automation import gamedata
from automation.brain import Brain
from automation.movement import tile_to_server

WOLF = {"id": "wolf", "petSpecies": "ThunderWolf", "abilities": ["Thundercharger"], "hunger": 150000,
        "abilityCooldowns": {}, "mutations": [], "targetScale": 1}
WORM = {"id": "worm", "petSpecies": "Worm", "abilities": ["RainbowGranter"], "hunger": 400,
        "mutations": ["Rainbow"], "targetScale": 1}
BEE = {"id": "bee", "petSpecies": "Bee", "abilities": [], "hunger": 400, "mutations": [], "targetScale": 1}
UNCHARGED = ["Normal", "Gold", "Rainbow", "Wet", "Chilled", "Frozen", "Thunderstruck", "Dawnlit",
             "Ambershine", "Max Weight"]
ALL = UNCHARGED + ["Dawncharged", "Ambercharged", "Thundercharged"]


class Client:
    is_connected = True

    def __init__(self):
        self.sent, self.rejection_log, self.rejected_commands = [], [], []

    async def send_command(self, cmd, **_):
        self.sent.append(cmd)

    async def send(self, _):
        pass


class State:
    def __init__(self):
        self.pos = dict(zip("xy", tile_to_server(0, 0)))

    def get_user_slot_index(self):
        return 0

    def get_player_position(self):
        return self.pos

    def set_player_position(self, x, y):
        self.pos = {"x": x, "y": y}


def plant(species, *mutations):
    return {"objectType": "plant", "species": species,
            "slots": [{"species": species, "endTime": 0, "size": 50, "mutations": list(mutations), "slotId": 0}]}


class JournalCompletionTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state_file = os.path.join(folder.name, "bot_state.json")
        for target in ("automation.brain.thundercharge.STATE_FILE", "automation.brain.shopping.STATE_FILE"):
            p = mock.patch(target, self.state_file)
            p.start()
            self.addCleanup(p.stop)

        async def no_sleep(*_):
            pass
        p = mock.patch("asyncio.sleep", no_sleep)
        p.start()
        self.addCleanup(p.stop)
        self.brain = self.make()

    def make(self, **cfg):
        return Brain(Client(), State(), {"focus": "journal", "journal": True, "journal_potions": True, **cfg})

    def snap(self, logged, garden=None, seeds=(), pets=None, hutch=(), items=(), coins=0, shops=None):
        bag = [{"toolId": "Camera", "itemType": "Tool"}, *items] + [
            {"species": sp, "itemType": "Seed", "quantity": 50} for sp in seeds]
        data = {"journal": {"produce": {sp: {"variantsLogged": [{"variant": v} for v in vs]}
                                        for sp, vs in logged.items()}, "pets": {}},
                "inventory": {"items": bag, "storages": [
                    {"decorId": "PetHutch", "items": list(hutch), "capacitySlots": 50}]},
                "pityCounters": {"growSlot": {"Clover": {"species": {"FourLeafClover": 331}},
                                              "Daisy": {"species": {"PurpleDaisy": 269}}}}}
        return {"data": data, "items": bag, "locked": set(), "garden": garden or {}, "coins": coins, "now": 10,
                "pets": [WORM, BEE] if pets is None else pets, "shops": shops or {}, "purchases": {}, "held": None}

    # ------------------------------------------------------------- charged
    def test_species_missing_only_charged_variants_are_hunted_up_to_the_cap(self):
        species = [sp for sp in eco.CROPS if sp not in eco.RARE_PATCH][:30]
        s = self.snap({sp: UNCHARGED for sp in species}, seeds=species)
        self.assertEqual(len(self.brain._variant_hunt_species(s)), 16)
        self.assertEqual(self.brain._dead_seeds(s), {})
        done = self.snap({sp: ALL for sp in species}, seeds=species)
        self.assertEqual(self.brain._variant_hunt_species(done), set())

    def test_growing_species_keeps_its_place_under_the_cap(self):
        species = [sp for sp in eco.CROPS if sp not in eco.RARE_PATCH][:30]
        for sp in species:
            s = self.snap({x: UNCHARGED for x in species}, garden={"5": plant(sp)}, seeds=species)
            self.assertIn(sp, self.brain._variant_hunt_species(s))

    def test_dawnbound_potion_lands_on_free_or_dawnlit_crops_only(self):
        held = [{"toolId": "DawnboundPotion", "itemType": "Tool", "quantity": 1}]
        for muts, ok in (([], True), (["Dawnlit"], True), (["Ambershine"], False), (["Frozen"], True)):
            s = self.snap({"Corn": UNCHARGED}, garden={"3": plant("Corn", *muts)}, items=held)
            self.assertEqual(bool(self.brain._potion_targets(s)), ok, muts)

    def test_wet_potion_still_never_combines(self):
        held = [{"toolId": "WetPotion", "itemType": "Tool", "quantity": 1}]
        s = self.snap({"Corn": ["Normal"]}, garden={"3": plant("Corn", "Chilled")}, items=held)
        self.assertEqual(self.brain._potion_targets(s), [])

    def test_potions_are_bought_before_eggs_and_respect_the_reserve(self):
        stock = {"amber": {"restockId": "amber:1", "inventory": [
            {"itemType": "Egg", "eggId": "AmberEgg", "initialStock": 2},
            {"itemType": "Tool", "toolId": "AmberboundPotion", "initialStock": 2}]}}
        s = self.snap({"Corn": UNCHARGED, "Beet": UNCHARGED}, coins=20_250_000_000, shops=stock)
        got = [(i.get("toolId") or i.get("eggId"), n) for i, n in self.brain._shopping_list(s).get("amber", [])]
        self.assertEqual(got, [("AmberboundPotion", 2)])
        s["coins"] = 20_000_000_000
        self.assertEqual(self.brain._shopping_list(s), {})

    def test_crop_that_cannot_gain_anything_is_released(self):
        s = self.snap({"Corn": UNCHARGED}, seeds=["Corn", "Sunflower"], garden={
            "3": plant("Corn", "Dawnlit", "Frozen"),
            "5": plant("Corn", "Dawncharged", "Frozen")})
        self.assertEqual([t for t, _, _ in self.brain._harvest_targets(s)], [5])

    def test_a_few_seeds_are_enough_for_charged_only_species(self):
        s = self.snap({"Corn": UNCHARGED, "Beet": ["Normal"], "Pear": ALL}, seeds=["Corn", "Beet", "Sunflower", "Starweaver"])
        brain = self.make(use_seed_silo=True)
        self.assertIn("Corn", brain._never_buy_seeds(s))
        self.assertNotIn("Beet", brain._never_buy_seeds(s))
        next(i for i in s["items"] if i.get("species") == "Corn")["quantity"] = 5
        self.assertNotIn("Corn", brain._never_buy_seeds(s))

    def test_last_plant_without_seeds_is_not_dug_up_while_it_can_still_log(self):
        garden = {str(t): plant("Sunflower") for t in range(200)}
        garden["7"], garden["8"] = plant("Milkcap"), plant("Milkcap")
        s = self.snap({"Milkcap": ["Normal"], "Sunflower": ALL, "Corn": ["Normal"], "Beet": ["Normal"]},
                      seeds=["Corn", "Beet"], garden=garden)
        dug = self.brain._journal_room_candidates(s)
        self.assertEqual(len(dug), 2)
        self.assertFalse({7, 8} <= set(dug))

    def test_eggs_with_a_never_logged_pet_hatch_first(self):
        eggs = [{"itemType": "Egg", "eggId": e, "quantity": 1} for e in ("RareEgg", "MythicalEgg")]
        s = self.snap({}, items=eggs)
        s["data"]["journal"]["pets"] = {p: {} for p in eco.EGGS["RareEgg"]["weights"]}
        self.assertEqual(self.brain._choose_egg(s), "MythicalEgg")

    # ------------------------------------------------------- rare patches
    def test_patch_species_get_extra_tiles_closest_to_guaranteed_first(self):
        s = self.snap({"Daisy": ALL, "Clover": ALL}, seeds=["Daisy", "Clover"])
        self.assertEqual(self.brain._patch_hunt(s), ["Clover", "Daisy"])
        order = []
        for tile in range(6):
            _, sp = self.brain._choose_planting(s)
            s["garden"][str(tile)] = plant(sp)
            order.append(sp)
        self.assertEqual(order, ["Clover"] * 3 + ["Daisy"] * 3)
        self.assertFalse({"Daisy", "Clover"} & self.brain._unused_seed_species(s, {"Daisy", "Clover"}))

    def test_patch_hunt_ends_once_the_rare_form_has_every_variant(self):
        s = self.snap({"Daisy": ALL, "PurpleDaisy": ["Normal"]}, seeds=["Daisy"])
        self.assertEqual(self.brain._patch_hunt(s), ["Daisy"])
        s = self.snap({"Daisy": ALL, "PurpleDaisy": ALL}, seeds=["Daisy"])
        self.assertEqual(self.brain._patch_hunt(s), [])

    def test_a_hunted_money_crop_is_still_harvested(self):
        self.brain = self.make(plain_weather_wait_hours=0)
        s = self.snap({"Sunflower": UNCHARGED, "Corn": ["Normal"]}, seeds=["Sunflower", "Corn"],
                      garden={str(t): plant("Sunflower") for t in range(200)})
        self.assertEqual(len(self.brain._harvest_targets(s)), 199)  # one waits for the Journal
        self.assertTrue(self.brain._journal_room_candidates(s))  # and makes room for Corn

    def test_the_held_tile_is_one_that_can_still_log(self):
        s = self.snap({"Pear": [v for v in ALL if v != "Thundercharged"]}, seeds=["Pear", "Sunflower"],
                      garden={"3": plant("Pear", "Frozen"), "4": plant("Pear"), "5": plant("Pear")})
        self.assertEqual(sorted(t for t, _, _ in self.brain._harvest_targets(s)), [3, 5])

    def dig(self, *plants, items=()):
        garden = {str(t): plant("Sunflower") for t in range(200)}
        garden.update({str(t): p for t, p in enumerate(plants)})
        s = self.snap({"Sunflower": ["Normal"], "Corn": ["Normal"]}, seeds=["Corn", "Sunflower"], garden=garden, items=items)
        with mock.patch.object(self.brain, "_upgrade_candidates", return_value=list(range(len(plants)))):
            asyncio.run(self.brain.upgrade_step(s))
        return [c["type"] for c in self.brain.client.sent if c["type"] in ("HarvestCrop", "RemoveGardenObject")]

    def test_ripe_crops_are_picked_before_digging(self):
        self.assertTrue(eco.is_multi_harvest("Tomato"))
        self.assertFalse(eco.is_multi_harvest("Carrot"))
        self.assertEqual(self.dig(plant("Tomato")), ["HarvestCrop", "RemoveGardenObject"])
        self.brain = self.make()
        self.assertEqual(self.dig(plant("Carrot")), ["HarvestCrop"])  # nothing left to dig
        unripe = plant("Tomato")
        unripe["slots"][0]["endTime"] = 99
        self.brain = self.make()
        self.assertEqual(self.dig(unripe), ["RemoveGardenObject"])

    def test_nothing_is_dug_when_the_bag_cannot_take_its_crops(self):
        full = [{"itemType": "Pet", "id": str(i)} for i in range(97)]
        self.assertEqual(self.dig(plant("Tomato"), items=full), [])

    def test_costly_plants_are_not_dug_for_journal_room(self):
        for price, dug in ((250_000_000, False), (1000, True)):
            with mock.patch.object(eco, "CROPS", {**eco.CROPS, "Tomato": {**eco.CROPS["Tomato"], "seedPrice": price}}):
                s = self.snap({"Tomato": ALL, "Corn": ["Normal"], "Sunflower": ALL}, seeds=["Corn", "Sunflower"],
                              garden={str(t): plant("Tomato" if t == 9 else "Starweaver") for t in range(200)})
                self.assertEqual(9 in self.brain._journal_room_candidates(s), dug)

    def test_only_one_patch_tile_is_held(self):
        s = self.snap({"Daisy": UNCHARGED}, seeds=["Daisy", "Sunflower"],
                      garden={str(t): plant("Daisy") for t in (3, 4, 5)})
        self.assertEqual(sorted(t for t, _, _ in self.brain._harvest_targets(s)), [4, 5])

    # ------------------------------------------------------- thundercharge
    def kinds(self):
        return [c["type"] for c in self.brain.client.sent]

    def test_errand_swaps_rides_charges_and_swaps_back(self):
        s = self.snap({"Corn": UNCHARGED, "Beet": UNCHARGED}, hutch=[WOLF],
                      garden={"21": plant("Corn", "Thunderstruck"), "23": plant("Beet", "Thunderstruck")})
        self.assertTrue(asyncio.run(self.brain.thundercharge_step(s)))
        self.assertEqual(self.kinds(), ["SwapPetFromStorage", "RidePet", "Thundercharge", "DismountPet",
                                        "SwapPetFromStorage"])
        first, _, charge, _, last = self.brain.client.sent
        self.assertEqual((first["petSlotId"], first["storagePetId"]), ("bee", "wolf"))
        self.assertEqual((last["petSlotId"], last["storagePetId"]), ("wolf", "bee"))
        for tile in (21, 23):  # one spot covers both
            x, y = tile_to_server(tile, 0)
            self.assertLessEqual(max(abs(x - charge["position"]["x"]), abs(y - charge["position"]["y"])), 1)
        self.assertIsNone(self.brain._load_errand())
        self.assertFalse(asyncio.run(self.brain.thundercharge_step(s)))  # cooling down

    def test_unlogged_thunderstruck_crops_are_not_used_up(self):
        s = self.snap({"Corn": ["Normal"]}, hutch=[WOLF], garden={"21": plant("Corn", "Thunderstruck")})
        self.assertFalse(asyncio.run(self.brain.thundercharge_step(s)))
        self.assertEqual(self.kinds(), [])

    def test_locked_wolf_is_left_alone(self):
        s = self.snap({"Corn": UNCHARGED}, hutch=[WOLF], garden={"21": plant("Corn", "Thunderstruck")})
        s["locked"] = {"wolf"}
        self.assertFalse(asyncio.run(self.brain.thundercharge_step(s)))

    def test_rejection_backs_off(self):
        s = self.snap({"Corn": UNCHARGED}, hutch=[WOLF], garden={"21": plant("Corn", "Thunderstruck")})
        asyncio.run(self.brain.thundercharge_step(s))
        self.brain.client.rejection_log.append(
            {"t": self.brain._thunder_last_at + 1, "command": {"type": "Thundercharge"}, "code": "nope"})
        self.brain._thunder_next_at = 0
        sent = len(self.brain.client.sent)
        self.assertFalse(asyncio.run(self.brain.thundercharge_step(s)))
        self.assertFalse(asyncio.run(self.brain.thundercharge_step(s)))
        self.assertEqual(len(self.brain.client.sent), sent)

    def test_restart_mid_errand_puts_the_pet_back(self):
        with open(self.state_file, "w", encoding="utf-8") as f:
            json.dump({"original_pets": ["x"]}, f)
        self.brain._save_errand({"pet": "wolf", "out": "bee", "where": "hutch"})
        self.brain = self.make()
        s = self.snap({}, pets=[WORM, WOLF], hutch=[BEE])
        self.assertTrue(asyncio.run(self.brain.thundercharge_step(s)))
        self.assertEqual(self.brain.client.sent, [{"type": "SwapPetFromStorage", "petSlotId": "wolf",
                                                   "storagePetId": "bee", "storageId": "PetHutch"}])
        with open(self.state_file, encoding="utf-8") as f:
            self.assertEqual(json.load(f), {"original_pets": ["x"]})

    # ----------------------------------------------------------- game data
    def test_rideable_pets_are_extracted(self):
        src = ("Bat:{name:`Bat`,coinsToFullyReplenishHunger:300,innateAbilityWeights:{A:25},diet:[`Clover`]},"
               "ThunderWolf:{name:`Thunder Wolf`,isRideable:!0,coinsToFullyReplenishHunger:15e4,"
               "innateAbilityWeights:{Thundercharger:1/0,B:5},diet:[`Date`]}")
        self.assertEqual(set(gamedata.extract({"a.js": src})["pets"]), {"Bat", "ThunderWolf"})


if __name__ == "__main__":
    unittest.main()
