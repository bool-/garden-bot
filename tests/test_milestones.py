import asyncio
import time

from automation import economy as eco
from automation.brain import milestones
from tests.test_journal_completion import ALL, JournalCompletionTest as Base


class MilestonesTest(Base):
    def egg(self, name, quantity=1):
        return {"itemType": "Egg", "eggId": name, "quantity": quantity}

    def claims(self, s):
        return [(sp, m) for sp, m, _ in self.brain._claimable_milestones(s)]

    def step(self, s):
        asyncio.run(self.brain.milestone_step(s))
        return [(c["speciesId"], c["milestone"]) for c in self.brain.client.sent]

    def test_every_species_has_two_rewards(self):
        self.assertEqual({len(r) for r in milestones.MILESTONES.values()}, {2})
        for sp in eco.PETS:
            self.assertEqual(sorted(milestones.MILESTONES.get(sp, {2: 0, 4: 0})), [2, 4])

    def test_only_reached_and_unclaimed_rewards_count(self):
        s = self.snap({"Carrot": ALL[:4], "Pear": ALL[:10], "Peach": ALL[:5], "Cabbage": ALL[:5]},
                      items=[self.egg("CommonEgg")])
        s["data"]["journal"]["produce"]["Peach"]["milestonesClaimed"] = [5]
        # Pear 10 is coins; Cabbage 5 joins the held eggs; Pear 5 needs a new slot.
        self.assertEqual(self.claims(s), [("Pear", 10), ("Cabbage", 5), ("Pear", 5)])

    def test_new_stacks_stop_when_the_bag_runs_low(self):
        fill = [{"itemType": "Pet", "id": str(i)} for i in range(100 - milestones.CLAIM_FREE_SLOTS - 1)]
        s = self.snap({"Cabbage": ALL[:5], "Pear": ALL[:10]}, items=fill)
        self.assertEqual(self.claims(s), [("Pear", 10)])

    def test_a_full_stack_is_left_alone(self):
        s = self.snap({"Strawberry": ALL[:10]}, items=[
            self.egg("CommonEgg"), {"itemType": "Tool", "toolId": "WateringCan", "quantity": 90}])
        self.assertEqual(self.claims(s), [("Strawberry", 5)])

    def test_the_next_claim_waits_for_the_last_to_show_up(self):
        s = self.snap({"Pear": ALL[:10], "Peach": ALL[:5]})
        self.assertEqual(self.step(s), [("Peach", 5)])
        self.assertEqual(self.step(s), [("Peach", 5)])
        s["data"]["journal"]["produce"]["Peach"]["milestonesClaimed"] = [5]
        self.assertEqual(self.step(s), [("Peach", 5), ("Pear", 10)])

    def test_a_rejection_stops_claiming(self):
        s = self.snap({"Pear": ALL[:10], "Peach": ALL[:5]})
        self.step(s)
        self.brain.client.rejection_log.append(
            {"t": time.time() + 1, "command": {"type": "ClaimJournalSpeciesMilestone"}, "code": "x"})
        self.assertEqual(len(self.step(s)), 1)
        self.assertEqual(len(self.step(s)), 1)

    def test_an_unconfirmed_claim_stops_claiming(self):
        s = self.snap({"Pear": ALL[:10], "Peach": ALL[:5]})
        self.step(s)
        self.brain._claim_pending = self.brain._claim_pending[:3] + (time.time() - 60,)
        self.assertEqual(len(self.step(s)), 1)
        self.assertGreater(self.brain._claim_off_until, time.time())


# Only the new tests run from this class.
for name in [n for n in dir(Base) if n.startswith("test_")]:
    setattr(MilestonesTest, name, None)
del Base
