from automation import economy as eco
from tests.test_journal_completion import ALL, BEE, UNCHARGED, WORM, JournalCompletionTest as Base, plant

HOUR = 3_600_000


def pet(name, *abilities, scale=1, mutations=()):
    return {"id": name, "petSpecies": "Worm", "abilities": list(abilities), "hunger": 400,
            "mutations": list(mutations), "targetScale": scale}


class IncomeTest(Base):
    """Shares the Journal tests' fixtures (and re-runs none of them)."""

    # ---------------------------------------------------------- weather hold
    def harvested(self, s):
        return sorted(t for t, _, _ in self.brain._harvest_targets(s))

    def test_stamped_crop_waits_for_both_kinds_of_weather(self):
        s = self.snap({"Sunflower": ALL}, garden={
            "3": plant("Sunflower", "Rainbow"), "4": plant("Sunflower", "Rainbow", "Frozen"),
            "5": plant("Sunflower", "Gold", "Dawnlit"), "6": plant("Sunflower", "Rainbow", "Wet", "Ambershine"),
            "7": plant("Sunflower", "Rainbow", "Frozen", "Ambershine"),
            "8": plant("Sunflower", "Rainbow", "Thundercharged", "Dawncharged")})
        self.assertEqual(self.harvested(s), [7, 8])

    def test_the_wait_ends_and_starts_over_for_the_next_crop(self):
        s = self.snap({"Sunflower": ALL}, garden={"3": plant("Sunflower", "Rainbow")})
        self.assertEqual(self.harvested(s), [])
        s["now"] += 71 * HOUR
        self.assertEqual(self.harvested(s), [])
        s["now"] += HOUR
        self.assertEqual(self.harvested(s), [3])
        s["garden"]["3"]["slots"][0]["endTime"] = s["now"]  # regrown, stamped again
        self.assertEqual(self.harvested(s), [])

    def test_the_wait_counts_from_the_stamp_not_from_ripening(self):
        s = self.snap({"Sunflower": ALL}, garden={"3": plant("Sunflower")}, pets=[BEE])
        s["now"] = 500 * HOUR
        self.brain._harvest_targets(s)
        s["garden"]["3"]["slots"][0]["mutations"] = ["Rainbow"]
        self.assertEqual(self.harvested(s), [])

    def test_the_wait_survives_a_restart(self):
        s = self.snap({"Sunflower": ALL}, garden={"3": plant("Sunflower", "Rainbow")})
        self.assertEqual(self.harvested(s), [])
        self.brain._save_stamped_since()
        s["now"] += 40 * HOUR
        self.brain = self.make()
        self.assertEqual(self.harvested(s), [])
        s["now"] += 32 * HOUR
        self.assertEqual(self.harvested(s), [3])

    def test_an_empty_garden_or_a_broken_file_does_no_harm(self):
        s = self.snap({"Sunflower": ALL}, garden={"3": plant("Sunflower", "Rainbow")})
        self.harvested(s)
        self.brain._weather_holds({**s, "garden": {}})
        self.assertEqual(len(self.brain._stamped_since), 1)
        for bad in ("nonsense", [[1, 2]], [["a", 0, 0, 0]], 5):
            self.brain._save_errand(bad, "stamped_since")
            self.assertEqual(self.make()._stamped_since, {})

    def test_saving_the_waits_keeps_the_rest_of_the_state_file(self):
        self.brain._save_errand({"pet": "a"}, "thunder_errand")
        s = self.snap({"Sunflower": ALL}, garden={"3": plant("Sunflower", "Rainbow")})
        self.harvested(s)
        self.brain._save_stamped_since()
        self.assertEqual(self.make()._thunder_errand, {"pet": "a"})
        s["garden"] = {"3": plant("Sunflower")}
        self.harvested(s)
        self.brain._save_stamped_since()
        self.assertEqual(self.make()._stamped_since, {})

    def test_zero_hours_turns_the_wait_off(self):
        self.brain = self.make(stamped_weather_wait_hours=0)
        self.assertEqual(self.harvested(self.snap({"Sunflower": ALL}, garden={"3": plant("Sunflower", "Rainbow")})), [3])

    def test_journal_and_cheap_crops_never_wait(self):
        s = self.snap({"Sunflower": [v for v in UNCHARGED if v != "Rainbow"], "Corn": ALL}, garden={
            "3": plant("Sunflower", "Rainbow"),  # logs Rainbow now
            "4": plant("Sunflower", "Gold"), "5": plant("Corn", "Rainbow")})
        self.assertEqual(self.harvested(s), [3, 5])

    def test_binder_ring_is_never_blocked(self):
        s = self.snap({"Sunflower": ALL}, garden={
            "0": plant("DawnCelestial"), "1": plant("Sunflower", "Rainbow"), "150": plant("Sunflower", "Rainbow")})
        self.assertIn(1, self.brain._binder_rings(s))
        self.assertIn(1, self.harvested(s))
        self.assertNotIn(150, self.harvested(s))

    # ------------------------------------------------- weather on plain crops
    def plain_snap(self, garden, logged=ALL):
        for obj in garden.values():
            for sl in obj["slots"]:
                sl.setdefault("startTime", sl["endTime"] - 15 * HOUR)
        return self.snap({"Sunflower": logged, "Corn": ALL}, garden=garden, pets=[BEE])  # no stamping pet

    def test_plain_crop_waits_for_frozen_or_thunderstruck(self):
        s = self.plain_snap({
            "3": plant("Sunflower"), "4": plant("Sunflower", "Chilled"), "5": plant("Sunflower", "Dawnlit"),
            "6": plant("Sunflower", "Frozen"), "7": plant("Sunflower", "Thunderstruck"),
            "8": plant("Sunflower", "Thundercharged")})
        self.assertEqual(self.harvested(s), [6, 7, 8])

    def test_plain_wait_ends_twelve_hours_after_ripening(self):
        s = self.plain_snap({"3": plant("Sunflower")})
        s["now"] = 12 * HOUR - 1
        self.assertEqual(self.harvested(s), [])
        s["now"] = 12 * HOUR
        self.assertEqual(self.harvested(s), [3])

    def test_plain_wait_skips_cheap_fast_and_journal_crops(self):
        fast = plant("Sunflower")
        fast["slots"][0].update(startTime=1, endTime=HOUR)
        s = self.plain_snap({"3": plant("Pear"), "4": fast})
        s["now"] = HOUR
        self.assertEqual(self.harvested(s), [3, 4])
        s = self.plain_snap({"3": plant("Sunflower", "Wet")}, logged=[v for v in UNCHARGED if v != "Wet"])
        self.assertEqual(self.harvested(s), [3])

    def test_plain_wait_starts_at_four_hours_of_regrowing(self):
        for hours, sold in ((3.9, [3]), (4, [])):
            crop = plant("Sunflower")
            crop["slots"][0].update(startTime=1, endTime=1 + hours * HOUR)
            s = self.plain_snap({"3": crop})
            s["now"] = 5 * HOUR
            self.assertEqual(self.harvested(s), sold, hours)

    def test_nothing_is_held_for_a_stamp_but_the_journal_tile(self):
        s = self.snap({"Sunflower": [v for v in ALL if v != "Rainbow"], "Corn": ALL}, seeds=["Sunflower"],
                      garden={str(t): plant("Sunflower", "Frozen") for t in range(100, 140)}, pets=[WORM, BEE])
        self.assertEqual(len(self.harvested(s)), 39)

    def test_last_plant_without_a_seed_waits_for_the_journal(self):
        self.assertFalse(eco.is_multi_harvest("Dawnbreaker"))
        crop = lambda: {"3": plant("Dawnbreaker", "Frozen", "Ambershine"), "4": plant("Dawnbreaker", "Frozen", "Dawnlit")}
        lacks_rainbow = [v for v in ALL if v != "Rainbow"]
        s = self.snap({"Dawnbreaker": lacks_rainbow}, garden=crop(), pets=[WORM, BEE])
        self.assertEqual(self.harvested(s), [4])  # the better one stays for a Rainbow stamp
        s = self.snap({"Dawnbreaker": ALL}, garden=crop(), pets=[WORM, BEE])
        self.assertEqual(self.harvested(s), [3, 4])

    def test_zero_hours_turns_the_plain_wait_off(self):
        self.brain = self.make(plain_weather_wait_hours=0)
        self.assertEqual(self.harvested(self.plain_snap({"3": plant("Sunflower")})), [3])

    # --------------------------------------------------------- Rainbow team
    def swaps(self, brain, team, bag, locked=()):
        s = self.snap({"Corn": ["Normal"]}, garden={"3": plant("Corn")}, seeds=["Corn"], pets=team,
                      items=[{**p, "itemType": "Pet"} for p in bag])
        s["locked"] = set(locked)
        incoming, outgoing = brain._team_plan(s)
        return [p["id"] for p in incoming], [p["id"] for p in outgoing]

    def test_rainbow_team_is_off_by_default(self):
        self.assertFalse(self.brain.rainbow_team)
        frost = pet("frost", "FrostGranter")
        r = [pet(f"r{i}", "RainbowGranter", mutations=["Rainbow"]) for i in range(3)]
        self.assertNotEqual(self.swaps(self.brain, [r[0], r[1], frost], [r[2]])[0], ["r2"])

    def test_rainbow_team_fills_every_slot_and_settles(self):
        brain = self.make(rainbow_team=True)
        frost = pet("frost", "FrostGranter")
        r = [pet(f"r{i}", "RainbowGranter", mutations=["Rainbow"]) for i in range(3)]
        self.assertEqual(self.swaps(brain, [r[0], r[1], frost], [r[2]]), (["r2"], ["frost"]))
        self.assertEqual(self.swaps(brain, r, [frost]), ([], []))

    def test_rainbow_team_leaves_pinned_pets_and_spare_slots_alone(self):
        brain = self.make(rainbow_team=True)
        frost, plain = pet("frost", "FrostGranter"), pet("plain")
        r = pet("r", "RainbowGranter", mutations=["Rainbow"])
        self.assertEqual(self.swaps(brain, [frost, WORM], [r], locked=["frost"]), ([], []))  # worm is a granter too
        self.assertEqual(self.swaps(brain, [r, plain], [frost]), (["frost"], ["plain"]))  # Journal picks the rest
        self.assertEqual(self.swaps(brain, [r, frost], [plain]), ([], []))


# Only the new tests run from this class.
for name in [n for n in dir(Base) if n.startswith("test_")]:
    setattr(IncomeTest, name, None)
del Base
