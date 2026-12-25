import asyncio

from automation import economy as eco
from automation.brain.journal import PATCH_TILES
from tests.test_journal_completion import ALL, UNCHARGED, JournalCompletionTest as Base, plant


def patch(species, rare=False):
    """A growing patch plant, or a ripe one that rolled its rare form."""
    obj = plant(species)
    if rare:
        obj["slots"][0]["species"] = eco.RARE_PATCH[species]
    else:
        obj["slots"][0]["endTime"] = 10 ** 9
    return obj


class PatchDigLoopTest(Base):
    def full_garden(self, species="Snowdrop", rare=5, rolling=PATCH_TILES):
        """Sunflowers everywhere except `rare` + `rolling` patch tiles."""
        garden = {str(t): plant("Sunflower") for t in range(200)}
        for t in range(rare):
            garden[str(t)] = patch(species, rare=True)
        for t in range(rare, rare + rolling):
            garden[str(t)] = patch(species)
        logged = {species: ALL, eco.RARE_PATCH[species]: UNCHARGED[:1], "Sunflower": ALL}
        return self.snap(logged, garden=garden, seeds=[species, "Sunflower"])

    def test_a_short_patch_never_digs_its_own_tiles(self):
        for species in ("Snowdrop", "Daisy", "Clover", "Cattail"):
            s = self.full_garden(species, rolling=PATCH_TILES - 1)
            dug = self.brain._journal_room_candidates(s)
            self.assertEqual([s["garden"][str(t)]["species"] for t in dug], ["Sunflower"], species)

    def test_digging_and_planting_settle(self):
        s = self.full_garden(rolling=PATCH_TILES - 1)
        rounds = 0
        while True:
            dug = self.brain._journal_room_candidates(s)
            if not dug:
                break
            rounds += 1
            self.assertLess(rounds, 5, "digs and replants forever")
            for t in dug:
                s["garden"].pop(str(t))
            asyncio.run(self.brain.plant_step(s))
        self.assertEqual(rounds, 1)
        self.assertEqual(self.brain._patch_tiles(s, "Snowdrop"), PATCH_TILES)

    def test_a_patch_over_its_target_can_still_be_dug(self):
        s = self.full_garden(rolling=PATCH_TILES + 2)
        s["data"]["journal"]["produce"]["Corn"] = {"variantsLogged": [{"variant": "Normal"}]}
        s["items"].append({"species": "Corn", "itemType": "Seed", "quantity": 5})
        dug = self.brain._journal_room_candidates(s)
        self.assertEqual([s["garden"][str(t)]["species"] for t in dug], ["Snowdrop"])
