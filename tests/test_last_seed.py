"""Plants grown from the last seed stay until the Journal has what they can log."""
from automation.brain.garden import GARDEN_TILES
from tests.test_journal_completion import ALL, UNCHARGED, JournalCompletionTest as Base, plant


class LastSeedTest(Base):
    def field(self, species, logged, seeds=("Sunflower",), end=99, tiles=(9,)):
        garden = {str(t): plant("Sunflower", "Gold") for t in range(GARDEN_TILES)}
        for t in tiles:
            garden[str(t)] = plant(species)
            garden[str(t)]["slots"][0]["endTime"] = end
        return self.snap({"Sunflower": ALL, **logged}, garden=garden, seeds=seeds)

    def test_a_never_logged_plant_is_not_dug_up_for_money(self):
        # Eight Holly seeds were bought, planted and dug up again before 12-23.
        s = self.field("Holly", {})
        self.assertEqual(self.brain._upgrade_candidates(s), [])

    def test_nor_for_journal_room(self):
        s = self.field("Holly", {"Corn": ["Normal"]}, seeds=("Sunflower", "Corn"))
        self.assertNotIn(9, self.brain._journal_room_candidates(s))

    def test_one_plant_stays_while_a_variant_is_missing(self):
        s = self.field("Cardoon", {"Cardoon": ["Normal"]}, tiles=(9, 10))
        self.assertNotIn(9, self.brain._upgrade_candidates(s))
        self.assertEqual(self.brain._irreplaceable_plants(s), {9})
        s = self.field("Cardoon", {"Cardoon": ALL}, tiles=(9, 10))
        self.assertEqual(self.brain._upgrade_candidates(s), [9, 10])

    def test_every_patch_keeps_rolling_for_its_rare_form(self):
        s = self.field("Enoki", {"Enoki": ALL}, tiles=(9, 10))
        self.assertEqual(self.brain._upgrade_candidates(s), [])
        s = self.field("Enoki", {"Enoki": ALL, "VelvetEnoki": ALL}, tiles=(9, 10))
        self.assertEqual(self.brain._upgrade_candidates(s), [9, 10])

    def test_its_ripe_crop_waits_for_the_missing_variants(self):
        ripe = lambda logged: [t for t, _, _ in self.brain._harvest_targets(self.field("Cardoon", logged, end=0))]
        self.assertNotIn(9, ripe({"Cardoon": ["Normal"]}))
        self.assertIn(9, ripe({"Cardoon": UNCHARGED}))


del Base
