import asyncio
import time
from unittest import mock

from automation import economy as eco
from automation.brain import pets
from tests.test_journal_completion import JournalCompletionTest as Base

GROWN = 144 * 3600


def pet(name, species, ability, scale, xp=GROWN):
    return {"itemType": "Pet", "id": name, "petSpecies": species, "abilities": [ability], "hunger": 400,
            "mutations": [], "targetScale": scale, "xp": xp}


# The live team and bag on 2026-12-28.
BIG = pet("big", "Worm", "RainbowGranter", 1.87)
SMALL = pet("small", "Worm", "RainbowGranter", 1.65)
YOUNG_HORSE = pet("horse", "FireHorse", "AmberlitGranter", 1.52, xp=25_000)
TABLE = {"Worm": {"maxScale": 2, "hoursToMature": 12}, "FireHorse": {"maxScale": 2.5, "hoursToMature": 144}}


class TeamStrengthTest(Base):
    def setUp(self):
        super().setUp()
        for species, info in TABLE.items():
            patch = mock.patch.dict(eco.PETS, {species: {**(eco.PETS.get(species) or {}), **info}})
            patch.start()
            self.addCleanup(patch.stop)
        probs = {"RainbowGranter": {"baseProbability": 0.72}, "AmberlitGranter": {"baseProbability": 2}}
        patch = mock.patch.dict(eco.GAME, {"abilities": {**(eco.GAME.get("abilities") or {}), **probs}})
        patch.start()
        self.addCleanup(patch.stop)

    def plan(self, team, bag, rainbow, amber=1):
        s = self.snap({"Corn": ["Normal"]}, pets=list(team), items=list(bag))
        self.brain._missing_variant_counts = lambda *a, **k: {"Rainbow": rainbow, "Ambershine": amber}
        return s, [p["id"] for p in self.brain._team_plan(s)[0]]

    def test_strength_grows_over_the_hours_to_mature(self):
        self.assertEqual([eco.pet_strength(p) for p in (BIG, SMALL, YOUNG_HORSE)], [97, 93, 57])
        self.assertEqual(eco.pet_strength({**BIG, "xp": 0}), 67)
        self.assertEqual(eco.pet_strength({**YOUNG_HORSE, "xp": GROWN}), 86)

    def test_a_grown_worm_beats_a_young_horse(self):
        self.assertEqual(self.plan([BIG, SMALL], [YOUNG_HORSE], rainbow=4)[1], [])
        self.assertEqual(self.plan([BIG, YOUNG_HORSE], [SMALL], rainbow=4)[1], ["small"])

    def test_the_horse_still_comes_in_when_it_logs_clearly_more(self):
        self.assertEqual(self.plan([BIG, SMALL], [YOUNG_HORSE], rainbow=2)[1], ["horse"])

    def test_a_near_tie_swaps_nothing(self):
        twin = {**SMALL, "id": "twin", "targetScale": 1.7}
        self.assertEqual(self.plan([BIG, SMALL], [twin], rainbow=4)[1], [])

    def test_a_pet_that_just_came_in_keeps_its_slot_for_an_hour(self):
        s, incoming = self.plan([BIG, SMALL], [YOUNG_HORSE], rainbow=2)
        self.assertEqual(incoming, ["horse"])
        with mock.patch.object(pets.asyncio, "sleep", mock.AsyncMock()):
            self.assertTrue(asyncio.run(self.brain.improve_team_step(s)))
        self.assertEqual(self.plan([BIG, YOUNG_HORSE], [SMALL], rainbow=7)[1], [])
        self.brain._team_joined["horse"] = time.time() - pets.TEAM_HOLD_S - 1
        self.assertEqual(self.plan([BIG, YOUNG_HORSE], [SMALL], rainbow=7)[1], ["small"])
