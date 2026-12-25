import asyncio
import time

from automation import economy as eco
from automation.brain import storage
from automation.brain.storage import SHACK, SILO, TROUGH
from tests.test_journal_completion import ALL, UNCHARGED, JournalCompletionTest as Base


def tool(name, quantity=5):
    return {"itemType": "Tool", "toolId": name, "quantity": quantity}


def seed(species, quantity=50):
    return {"itemType": "Seed", "species": species, "quantity": quantity}


class StorageTest(Base):
    def setUp(self):
        super().setUp()
        self.brain = self.make(use_seed_silo=True, use_tool_shack=True)

    def store(self, s, name, items=(), slots=10):
        s["data"]["inventory"]["storages"].append({"decorId": name, "items": list(items), "capacitySlots": slots})

    def moves(self):
        return [(c["to"], c["itemId"]) for c in self.brain.client.sent if c["type"] == "MoveItem"]

    def run_step(self, step, *args):
        return asyncio.run(step(*args))

    # ---------------------------------------------------------------- bag
    def test_tool_ring_items_take_no_bag_slot(self):
        s = self.snap({}, items=[tool("Shovel"), tool("WateringCan"), {"itemType": "Pet", "id": "p"}])
        self.assertEqual(self.brain._bag_used(s), 4)
        s["data"]["inventory"]["toolRing"] = [{"itemType": "Tool", "id": "Shovel"}, {"itemType": "Tool", "id": "Camera"},
                                              {"itemType": "Tool", "id": "HydroCleanser"}]
        self.assertEqual(self.brain._bag_used(s), 2)

    # --------------------------------------------------------------- shack
    def test_shack_is_bought_once_with_dust_then_placed(self):
        shop = {"tool": {"inventory": [{"itemType": "Decor", "decorId": SHACK, "initialStock": 1}]}}
        s = self.snap({}, shops=shop)
        self.assertFalse(self.run_step(self.brain.shack_step, s))  # no dust
        s["data"]["magicDustCount"] = 10_000
        with_walk = [self.run_step(self.brain.shack_step, s), self.run_step(self.brain.shack_step, s)]
        self.assertEqual(with_walk, [True, False])
        self.assertEqual([c["item"]["decorId"] for c in self.brain.client.sent if c["type"] == "PurchaseShopItem"], [SHACK])
        s["items"].append({"itemType": "Decor", "decorId": SHACK})
        s["data"]["garden"] = {"boardwalkTileObjects": {"0": {"decorId": "PetHutch"}, "1": {"decorId": SILO}}}
        self.assertTrue(self.run_step(self.brain.shack_step, s))
        placed = [c for c in self.brain.client.sent if c["type"] == "PlaceDecor"]
        self.assertEqual([(c["decorId"], c["localTileIndex"]) for c in placed], [(SHACK, 2)])

    def test_shack_is_never_bought_unless_enabled(self):
        brain = self.make()
        s = self.snap({}, shops={"tool": {"inventory": [{"itemType": "Decor", "decorId": SHACK}]}})
        s["data"]["magicDustCount"] = 10 ** 6
        self.assertFalse(self.run_step(brain.shack_step, s))
        self.assertEqual(brain.client.sent, [])

    def test_shack_takes_only_tools_the_bot_never_uses(self):
        s = self.snap({}, items=[tool("Shovel"), tool("WetPotion"), tool("WateringCan"), tool("XPShard"), tool("HungerShard"),
                                 {**tool("SomeChip"), "id": "x"}])
        s["locked"] = {"XPShard"}
        self.store(s, SHACK)
        self.assertTrue(self.run_step(self.brain.shack_step, s))
        self.assertEqual(self.moves(), [(SHACK, "HungerShard"), (SHACK, "WateringCan")])
        self.assertFalse(self.run_step(self.brain.shack_step, s))  # not sent twice while the state catches up

    def test_full_shack_only_takes_stacks_it_already_holds(self):
        s = self.snap({}, items=[tool("WateringCan"), tool("XPShard")])
        self.store(s, SHACK, [tool("XPShard")], slots=1)
        self.run_step(self.brain.shack_step, s)
        self.assertEqual(self.moves(), [(SHACK, "XPShard")])

    def test_trough_in_the_bag_is_placed(self):
        s = self.snap({}, items=[{"itemType": "Decor", "decorId": TROUGH}])
        self.assertTrue(self.run_step(self.brain.shack_step, s))
        self.assertEqual(self.brain.client.sent[-1]["decorId"], TROUGH)

    def test_reward_for_a_stored_tool_needs_no_bag_slot(self):
        fill = [{"itemType": "Pet", "id": str(i)} for i in range(95)]
        s = self.snap({"Pear": ALL[:5]}, items=fill)  # LunarCleanser
        self.assertEqual(self.brain._claimable_milestones(s), [])
        self.store(s, SHACK, [tool("LunarCleanser", 3)])
        self.assertEqual([c[0] for c in self.brain._claimable_milestones(s)], ["Pear"])
        s["data"]["inventory"]["storages"][-1]["items"][0]["quantity"] = 98
        self.assertEqual(self.brain._claimable_milestones(s), [])

    # ---------------------------------------------------------------- silo
    def many(self):
        species = [sp for sp in eco.CROPS if sp not in eco.RARE_PATCH][:30]
        return species, {sp: UNCHARGED for sp in species}

    def test_silo_takes_seeds_waiting_their_turn_and_the_plan_stays_the_same(self):
        species, logged = self.many()
        s = self.snap(logged, seeds=species)
        self.store(s, SILO)
        hunt, choice = self.brain._variant_hunt_species(s), self.brain._choose_planting(s)
        self.assertTrue(self.run_step(self.brain.silo_step, s))
        sent = {sp for _, sp in self.moves()}
        self.assertEqual(len(sent), 10)
        self.assertFalse(sent & (hunt | set(self.brain._food_plan(s).values())))
        s["data"]["inventory"]["storages"][-1]["items"] = [i for i in s["items"] if i.get("species") in sent]
        s["items"][:] = [i for i in s["items"] if i.get("species") not in sent]
        self.assertEqual(self.brain._variant_hunt_species(s), hunt)
        self.assertEqual(self.brain._choose_planting(s), choice)
        self.brain._moved_at.clear()
        self.assertFalse(self.run_step(self.brain.silo_step, s))  # full, and nothing goes back and forth

    def test_seeds_with_no_use_left_go_first(self):
        species, logged = self.many()
        done = "Leek"  # not pet food for this team, not a top seed
        logged[done] = ALL
        s = self.snap(logged, seeds=species)
        self.assertEqual(set(self.brain._dead_seeds(s)), {done})
        self.store(s, SILO, slots=1)
        self.run_step(self.brain.silo_step, s)
        self.assertEqual(self.moves(), [(SILO, done)])

    def test_a_siloed_seed_is_taken_out_before_planting(self):
        s = self.snap({"Corn": ["Normal"]}, seeds=[], pets=[])
        self.store(s, SILO, [seed("Corn")])
        self.assertTrue(self.run_step(self.brain.plant_step, s))
        self.assertEqual([c["type"] for c in self.brain.client.sent], ["MoveItem"])
        self.assertEqual(self.moves(), [("inventory", "Corn")])
        self.assertFalse(self.run_step(self.brain.plant_step, s))  # waiting for the state
        s["items"].append(s["data"]["inventory"]["storages"][-1]["items"].pop())
        self.assertTrue(self.run_step(self.brain.plant_step, s))
        self.assertIn("PlantSeed", [c["type"] for c in self.brain.client.sent])

    def test_a_seed_that_does_not_come_out_stops_the_silo(self):
        s = self.snap({"Corn": ["Normal"], "Beet": ALL}, seeds=["Beet"], pets=[])
        self.store(s, SILO, [seed("Corn")])
        self.run_step(self.brain.plant_step, s)
        self.brain._moved_at[("inventory", "Corn")] = time.time() - storage.FETCH_CONFIRM_S - 1
        self.assertFalse(self.run_step(self.brain.plant_step, s))
        self.assertEqual(self.brain._choose_planting(s), ("seed", "Beet"))
        self.assertFalse(self.run_step(self.brain.silo_step, s))

    def test_a_full_bag_leaves_the_silo_alone(self):
        s = self.snap({"Corn": ["Normal"]}, pets=[], items=[{"itemType": "Pet", "id": str(i)} for i in range(99)])
        self.store(s, SILO, [seed("Corn")])
        self.assertFalse(self.run_step(self.brain.plant_step, s))
        self.assertEqual(self.brain.client.sent, [])

    def test_stored_seeds_are_still_restocked_with_a_full_bag(self):
        shop = {"seed": {"restockId": "seed:1", "inventory": [
            {"itemType": "Seed", "species": sp, "initialStock": 3} for sp in ("Corn", "Beet")]}}
        s = self.snap({"Corn": ["Normal"], "Beet": ["Normal"]}, coins=10 ** 9, shops=shop,
                      items=[{"itemType": "Pet", "id": str(i)} for i in range(98)])
        self.store(s, SILO, [seed("Corn", 1)])
        self.assertEqual([i["species"] for i, _ in self.brain._shopping_list(s).get("seed", [])], ["Corn"])


del Base
