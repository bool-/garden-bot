"""Hatch team: field the hatch-boost pets for the moment eggs hatch.

Client ability table (build 2540), all with trigger "hatchEgg", so they only
count while the pet is on the team and fed:

    PetMutationBoost   I-III  more chance of a Gold or Rainbow pet
    PetHatchSizeBoost  I-III  12-16% chance of 2.4-4.6 more max strength
    DoubleHatch        I-II   3-5% chance of a second pet

Max strength runs from 80 to 100, and 100 is the Journal's "Max Weight" pet:
none of 4,891 unboosted hatches got there, so a size boost on a pet that is
already close is the way in.

The stamping pets give up their places only for the hatching itself. The swaps
are written to the state file first: if the bot stops halfway, the next run
puts the team back.
"""

from .common import *  # noqa: F401,F403
from .storage import HUTCH

HATCH_BATCH = 4  # eggs worth a round of pet swaps...
HATCH_WAIT_MS = 10 * 60 * 1000  # ... or this long since the first one was ready
BOOSTERS_KEPT = 3
HATCH_BACKOFF_S = 6 * 3600
STRENGTH_RANGE = 20  # max strength runs from 80 to 100
SWAP_COMMANDS = {"SwapPet", "SwapPetFromStorage"}


class HatchTeamMixin:
    # ------------------------------------------------------------ choosing
    @staticmethod
    def _hatch_gain(pet, growth: float, max_weight: float, double: float) -> float:
        """Expected extra Journal entries per egg from having this pet out.
        growth: odds of an unlogged Gold/Rainbow pet; max_weight: share of
        hatches whose species lacks Max Weight; double: entries per hatch."""
        gain = 0.0
        for name in pet.get("abilities") or []:
            info = (eco.GAME.get("abilities") or {}).get(name) or {}
            params, chance = info.get("parameters") or {}, (info.get("baseProbability") or 0) / 100
            if name.startswith("PetMutationBoost"):
                gain += params.get("mutationChanceIncreasePercentage", 0) / 100 * growth
            elif name.startswith("PetHatchSizeBoost"):
                # If sizes are spread evenly, this share is close enough to the top.
                gain += chance * params.get("maxStrengthIncreasePercentage", 0) / STRENGTH_RANGE * max_weight
            elif name.startswith("DoubleHatch"):
                gain += chance * double
        return gain

    def _hatch_booster_ids(self, s) -> set:
        """The few best hatch-boost pets we hold: never sold or evicted."""
        if not self.journal_enabled:
            return set()
        hutch = self._storage(s, HUTCH) or {}
        pets = [p for p in list(s["pets"]) + self._inventory_pets(s) + list(hutch.get("items") or [])
                if p and p.get("id") not in s["locked"]]
        scored = [(self._hatch_gain(p, 0.011, 1.0, 0.011), p["id"]) for p in pets]
        return {pid for gain, pid in sorted(scored, reverse=True)[:BOOSTERS_KEPT] if gain > 0}

    def _hatch_team(self, s, ready) -> List[Tuple[dict, str, dict]]:
        """[(pet, "bag" | "hutch", team pet it replaces)] for these eggs."""
        if not (self.journal_first_active and self._journal_active(s)) or time.time() < self._hatch_boost_off_until:
            return []
        rejected = [r for r in list(getattr(self.client, "rejection_log", []) or [])
                    if r["t"] > self._hatch_last_at and (r.get("command") or {}).get("type") in SWAP_COMMANDS]
        if self._hatch_last_at and rejected:
            self._hatch_last_at = 0.0
            self._hatch_boost_off_until = time.time() + HATCH_BACKOFF_S
            self._log(f"hatch boost: the server said no ({rejected[-1].get('code')}), trying again in 6 h")
            return []
        growth = max_weight = double = 0.0
        for _, obj in ready:
            weights = (eco.EGGS.get(obj.get("eggId")) or {}).get("weights") or {}
            total = sum(weights.values()) or 1
            for species, w in weights.items():
                logged = self._logged_pet(s, species)[0]
                share = w / total / len(ready)
                growth += share * sum(self.PET_VARIANT_ODDS[v] for v in ("Gold", "Rainbow") if v not in logged)
                max_weight += share * ("Max Weight" not in logged)
            double += self._egg_journal_value(s, obj.get("eggId")) / len(ready)
        hutch = self._storage(s, HUTCH) or {}
        found = [(p, "bag") for p in self._inventory_pets(s)]
        found += [(p, "hutch") for p in hutch.get("items") or [] if p.get("id") not in s["locked"]]

        def gain(p):
            return self._hatch_gain(p, growth, max_weight, double)
        found = [f for f in found if gain(f[0]) > 0 and float(f[0].get("hunger") or 0) > 0]
        found.sort(key=lambda f: -gain(f[0]))
        # Swap only for a pet that boosts more than the team pet it replaces.
        team = sorted((p for p in s["pets"] if p and p.get("id") not in s["locked"]), key=gain)
        return [(*f, old) for f, old in zip(found, team) if gain(f[0]) > gain(old)]

    # ------------------------------------------------------------- hatching
    async def _boosted_hatch(self, s, ready, room: int, team) -> bool:
        swaps = [{"pet": p["id"], "out": out["id"], "where": where} for p, where, out in team]
        self._hatch_errand = {"swaps": swaps}
        self._save_errand(self._hatch_errand, "hatch_errand")
        self._hatch_last_at = time.time()
        for swap in swaps:
            await self._swap_pet(swap["out"], swap["pet"], swap["where"])
            await asyncio.sleep(random.uniform(0.8, 1.6))
        await self._feed_boosters(s, [p for p, _, _ in team])
        hatched = await self._hatch_eggs(s, ready, room)
        for swap in reversed(swaps):
            await self._swap_pet(swap["pet"], swap["out"], swap["where"])
            await asyncio.sleep(random.uniform(0.8, 1.6))
        self._save_errand(None, "hatch_errand")
        self._hatch_errand = None
        self._log("hatch boost: " + ", ".join(p.get("petSpecies") for p, _, _ in team) + f" out for {hatched} egg(s)")
        return True

    async def _feed_boosters(self, s, pets):
        """They only eat while they are out, so top them up from the bag."""
        for pet in pets:
            info = eco.PETS.get(pet.get("petSpecies")) or {}
            deficit = info.get("hungerCap", 0) - float(pet.get("hunger") or 0)
            if deficit < info.get("hungerCap", 0) * 0.5:
                continue
            food = [(eco.crop_value(i["species"], i.get("size", 50), i.get("mutations")), i) for i in self._produce(s)
                    if i.get("species") in info.get("diet", ()) and not eco.has_growth_mutation(i.get("mutations"))
                    and not self._crop_new(s, i["species"], i.get("size", 50), i.get("mutations"))]
            food = [f for f in food if f[0] <= deficit]
            if not food:
                continue
            item = max(food, key=lambda f: f[0])[1]
            await self._select(s, item["id"])
            await self.client.send_command({"type": "FeedPet", "petItemId": pet["id"], "cropItemId": item["id"]})
            s["items"].remove(item)
            await asyncio.sleep(random.uniform(0.6, 1.4))

    async def finish_hatch_errand(self, s) -> bool:
        """Put the team back if a boosted hatch was cut short."""
        errand = self._hatch_errand
        if not errand:
            return False
        hutch = (self._storage(s, HUTCH) or {}).get("items") or []
        fielded = {p["id"] for p in s["pets"] if p}
        undone = 0
        for swap in reversed(errand["swaps"]):
            stored = {i.get("id") for i in (s["items"] if swap["where"] == "bag" else hutch)}
            if swap["pet"] in fielded and swap["out"] in stored:
                await self._swap_pet(swap["pet"], swap["out"], swap["where"])
                await asyncio.sleep(random.uniform(0.8, 1.6))
                undone += 1
        self._save_errand(None, "hatch_errand")
        self._hatch_errand = None
        if undone:
            self._log(f"hatch boost: put {undone} team pet(s) back")
        return undone > 0
