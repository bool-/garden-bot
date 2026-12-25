import asyncio

from automation import economy as eco
from automation.brain.journal import PATCH_TILES, RARE_WAITING, RARE_WAITING_MAX, REROLL_SEED_RESERVE
from tests.test_journal_completion import ALL, JournalCompletionTest as Base, plant

LATER = 10 ** 9


def growing(species):
    obj = plant(species)
    obj["slots"][0]["endTime"] = LATER
    return obj


def rare(species, *mutations):
    obj = plant(species, *mutations)
    obj["slots"][0]["species"] = eco.RARE_PATCH[species]
    return obj


class RarePatchTest(Base):
    def field(self, *plants, species="Snowdrop", filler="Sunflower", logged=("Normal",)):
        """A full garden: `plants`, then `filler` on every other tile."""
        garden = {str(t): growing(filler) for t in range(200)}
        garden.update({str(t): p for t, p in enumerate(plants)})
        s = self.snap({species: ALL, eco.RARE_PATCH[species]: list(logged), "Sunflower": ALL, "Carrot": ALL},
                         garden=garden, seeds=[species, "Sunflower"])
        next(i for i in s["items"] if i.get("species") == species)["quantity"] = 500
        return s

    def species_at(self, s, tiles):
        return [s["garden"][str(t)]["species"] for t in tiles]

    # ------------------------------------------------------------ making room
    def test_a_short_patch_never_digs_its_own_tiles(self):
        for species in ("Snowdrop", "Daisy", "Clover", "Cattail"):
            plants = [rare(species)] * 2 + [growing(species)] * (PATCH_TILES - 1)
            s = self.field(*plants, species=species, filler="Carrot")
            self.assertEqual(self.species_at(s, self.brain._journal_room_candidates(s)), ["Carrot"], species)

    def test_a_patch_never_digs_a_money_crop(self):
        s = self.field(rare("Snowdrop"), growing("Snowdrop"))
        self.assertEqual(self.brain._journal_room_candidates(s), [])
        s["garden"]["150"] = growing("Carrot")
        self.assertEqual(self.brain._journal_room_candidates(s), [150])

    def test_a_hunted_species_still_gets_its_one_tile(self):
        s = self.field(rare("Snowdrop"), growing("Snowdrop"))
        s["data"]["journal"]["produce"]["Corn"] = {"variantsLogged": [{"variant": "Normal"}]}
        s["items"].append({"species": "Corn", "itemType": "Seed", "quantity": 5})
        self.assertEqual(self.species_at(s, self.brain._journal_room_candidates(s)), ["Sunflower"])

    def test_digging_for_room_settles(self):
        s = self.field(rare("Snowdrop"), *[growing("Snowdrop")] * (PATCH_TILES - 1), filler="Carrot")
        dug = self.brain._journal_room_candidates(s)
        self.assertEqual(len(dug), 1)
        s["garden"].pop(str(dug[0]))
        asyncio.run(self.brain.plant_step(s))
        self.assertEqual(self.brain._patch_tiles(s, "Snowdrop"), PATCH_TILES)
        self.assertEqual(self.brain._journal_room_candidates(s), [])

    # -------------------------------------------------------------- rerolling
    def test_plants_without_the_rare_form_are_rolled_again(self):
        s = self.field(rare("Snowdrop"), growing("Snowdrop"), growing("Snowdrop"))
        self.assertEqual(self.brain._reroll_candidates(s), [1, 2])
        s["garden"]["1"]["slots"] = []  # just planted: the roll isn't known yet
        self.assertEqual(self.brain._reroll_candidates(s), [2])

    def test_reroll_digs_then_plants_the_same_patch(self):
        s = self.field(growing("Snowdrop"))
        self.assertTrue(asyncio.run(self.brain.reroll_step(s)))
        self.assertTrue(asyncio.run(self.brain.plant_step(s)))
        sent = [(c["type"], c["slot"]) for c in self.brain.client.sent if c["type"] in ("RemoveGardenObject", "PlantSeed")]
        self.assertEqual(sent, [("RemoveGardenObject", 0), ("PlantSeed", 0)])
        self.assertEqual(s["garden"]["0"]["species"], "Snowdrop")

    def test_rolling_stops_once_enough_rare_crops_wait(self):
        s = self.field(*[rare("Snowdrop")] * RARE_WAITING, growing("Snowdrop"))
        self.assertEqual(self.brain._patch_hunt(s), [])
        self.assertEqual(self.brain._patch_hunt(s, any_focus=True), ["Snowdrop"])  # the Journal isn't done
        self.assertEqual(self.brain._reroll_candidates(s), [])

    def test_rolling_goes_on_while_a_missing_variant_fits_no_waiting_crop(self):
        stuck = [rare("Snowdrop", "Frozen", "Dawnlit")]
        logged = [v for v in ALL if v not in ("Ambershine", "Rainbow")]
        s = self.field(*stuck * RARE_WAITING, growing("Snowdrop"), logged=logged)
        self.assertEqual(self.brain._reroll_candidates(s), [RARE_WAITING])
        s = self.field(*stuck * RARE_WAITING_MAX, growing("Snowdrop"), logged=logged)
        self.assertEqual(self.brain._reroll_candidates(s), [])

    def test_costly_or_scarce_seeds_are_not_rerolled(self):
        s = self.field(growing("Snowdrop"))
        next(i for i in s["items"] if i.get("species") == "Snowdrop")["quantity"] = REROLL_SEED_RESERVE
        self.assertEqual(self.brain._reroll_candidates(s), [])
        self.assertGreater(eco.CROPS["Emberbloom"]["seedPrice"], 10_000)
        self.assertEqual(self.brain._reroll_candidates(self.field(growing("Emberbloom"), species="Emberbloom")), [])


# Only the new tests run from this class.
for name in [n for n in dir(Base) if n.startswith("test_")]:
    setattr(RarePatchTest, name, None)
del Base
