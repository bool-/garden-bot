"""Eggs: grow and hatch eggs; every hatch is a roll for a Gold/Rainbow pet."""

import math

from .common import *  # noqa: F401,F403
from .common import _now_ms  # noqa: F401
from .hatchteam import HATCH_BATCH, HATCH_WAIT_MS
from .rolls import PITY, expected_rolls

# The bot has crops to tend too, so eggs that hatch within minutes only get as
# many tiles as this many hatches a day can use (but never fewer than the min).
JOURNAL_HATCHES_PER_DAY = 400
FAST_EGG_TILES_MIN = 8


class EggsMixin:
    # ------------------------------------------------------------------ eggs
    def _egg_tiles(self, s) -> List[Tuple[int, dict]]:
        return [(int(t), o) for t, o in s["garden"].items() if (o or {}).get("objectType") == "egg"]

    @staticmethod
    def _egg_ready(s, obj) -> bool:
        ready_at = obj.get("maturedAt")
        if ready_at is None and obj.get("plantedAt") is not None:
            ready_at = obj["plantedAt"] + eco.egg_hatch_seconds(obj.get("eggId")) * 1000
        return ready_at is not None and s["now"] >= ready_at

    def _usable_eggs(self, s) -> Dict[str, int]:
        return {
            i["eggId"]: int(i.get("quantity", 1))
            for i in s["items"]
            if i.get("itemType") == "Egg" and i.get("eggId") and int(i.get("quantity", 1)) > 0
            and i["eggId"] not in s["locked"] and i["eggId"] not in self.never_hatch
            and i["eggId"] in eco.EGGS
        }

    async def hatch_step(self, s) -> bool:
        ready = [(t, o) for t, o in self._egg_tiles(s) if self._egg_ready(s, o)]
        if not ready:
            return False
        # Every hatch adds a pet to the bag. Keep BAG_SLOTS_RESERVED free so
        # harvests (pet food too) always have room; selling frees it first.
        room = INVENTORY_CAPACITY - self._bag_used(s) - BAG_SLOTS_RESERVED
        if room <= 0:
            return False
        team = self._hatch_team(s, ready)
        if team:
            # Worth swapping pets for a batch, not for each single egg.
            waited = s["now"] - min(o.get("maturedAt") or s["now"] for _, o in ready)
            if len(ready) < min(HATCH_BATCH, room) and waited < HATCH_WAIT_MS:
                return False
            return await self._boosted_hatch(s, ready, room, team)
        return await self._hatch_eggs(s, ready, min(random.randint(2, 5), room)) > 0

    async def _hatch_eggs(self, s, ready, count: int) -> int:
        slot_index = self.gs.get_user_slot_index()
        here = current_position(self.gs)
        ready.sort(key=lambda to: distance(here, tile_to_server(to[0], slot_index)) if here else to[0])
        hatched = 0
        for tile, obj in ready[:count]:
            if not await walk_to_tile(self.client, self.gs, tile):
                break
            await self.client.send_command({"type": "HatchEgg", "slot": tile})
            s["garden"].pop(str(tile), None)
            hatched += 1
            await asyncio.sleep(random.uniform(0.6, 1.4))
        if hatched:
            self._log(f"hatched {hatched} egg(s)")
        return hatched

    # Rough per-hatch odds for pet Journal variants (Gold matches the crop
    # base chance). No Max Weight: no pet reached max scale in 4,891 hatches,
    # and that guess alone kept CommonEgg "worth" a tile once Worm, Snail
    # and Bee were complete.
    PET_VARIANT_ODDS = {"Normal": 0.98, "Gold": 0.01, "Rainbow": 0.001}

    def _egg_journal_value(self, s, egg_id: str) -> float:
        """Expected new pet Journal entries from hatching one egg."""
        weights = (eco.EGGS.get(egg_id) or {}).get("weights") or {}
        total = sum(weights.values()) or 1
        value = 0.0
        for species, w in weights.items():
            info = eco.PETS.get(species) or {}
            variants, abilities = self._logged_pet(s, species)
            gain = sum(p for v, p in self.PET_VARIANT_ODDS.items() if v not in variants)
            ab_w = info.get("abilityWeights") or {}
            ab_total = sum(ab_w.values()) or 1
            gain += sum(aw / ab_total for a, aw in ab_w.items() if a not in abilities)
            value += (w / total) * gain
        return value

    def _egg_entry_rate(self, s, egg_id: str, growing: int = 0) -> float:
        """Expected new pet Journal entries per hatching second. Counts how
        close this egg is to its guaranteed Gold or Rainbow; the ones already
        growing use up misses, so the tiles spread over several eggs."""
        weights = (eco.EGGS.get(egg_id) or {}).get("weights") or {}
        total = sum(weights.values()) or 1
        pity = (((s["data"].get("pityCounters") or {}).get("egg") or {}).get(egg_id) or {}).get("growthMutation") or {}
        rate = self._egg_journal_value(s, egg_id)
        for variant in PITY:
            missing = sum(w for sp, w in weights.items() if variant not in self._logged_pet(s, sp)[0]) / total
            rate += missing * (1 / expected_rolls(variant, int(pity.get(variant) or 0) + growing)
                               - self.PET_VARIANT_ODDS[variant])
        return rate / max(1, eco.egg_hatch_seconds(egg_id))

    def _egg_difficulty(self, s, egg_id: str) -> float:
        """Expected hatching seconds for this egg's hardest missing variant."""
        weights = (eco.EGGS.get(egg_id) or {}).get("weights") or {}
        total = sum(weights.values()) or 1
        odds = [w / total * p for species, w in weights.items() for v, p in self.PET_VARIANT_ODDS.items()
                if w > 0 and v not in self._logged_pet(s, species)[0]]
        return round(eco.egg_hatch_seconds(egg_id) / min(odds)) if odds else 0

    def _egg_buy_limit(self, s, egg_id: str, coins: int) -> int:
        """Most of this egg worth buying now, given the balance left to spend."""
        info = eco.EGGS.get(egg_id) or {}
        price = info.get("price") or 0
        limit = 10 ** 9
        if self.egg_stock_days > 0:
            # What the egg tiles could hatch in that time, growing nothing else.
            per_tile = self.egg_stock_days * 86400 / max(1, eco.egg_hatch_seconds(egg_id))
            held = sum(int(i.get("quantity", 1)) for i in s["items"] if i.get("eggId") == egg_id)
            limit = math.ceil(self.effective_egg_tiles * per_tile) - held
        reserve = max(self.egg_coin_reserve, self._savings_floor(s))
        if self._logs_new_species(s, egg_id):
            # A pet never logged is worth as much as the seed we save for: both
            # go on side by side. Once the seed's price is banked it stays banked.
            goal = (eco.CROPS.get(self._saving_for(s)) or {}).get("seedPrice", 0)
            reserve = max(self.egg_coin_reserve, goal if coins >= goal else 0)
        if price and reserve > 0:
            limit = min(limit, int((coins - reserve) // price))
        if (self.egg_max_cost_per_entry > 0 and self.journal_first_active and self._journal_active(s)
                and price > self.egg_max_cost_per_entry * self._egg_journal_value(s, egg_id)):
            logged = self._journal(s).get("pets") or {}
            if all(species in logged for species in info.get("weights") or {}):
                return 0
        return max(0, limit)

    def _choose_egg(self, s) -> Optional[str]:
        """Journal-first: eggs with a never-logged pet first (the hardest one
        of those first), then the egg that logs the most per hour on a tile,
        and none at all once no egg can log anything (the tiles go to crops
        instead of hatching duplicates to sell).

        Otherwise most egg tiles hatch the fastest egg (every hatch is a
        Gold/Rainbow roll); a share hatches the biggest eggs owned, whose pets
        carry sell boosts, coin finders, weather granters and pet-mutation
        boosts."""
        eggs = self._usable_eggs(s)
        if not eggs:
            return None
        quest = self._quest_egg(s, eggs)
        if quest:
            return quest
        journal = self._journal_active(s)
        if self.journal_first_active and journal:
            growing = collections.Counter(o.get("eggId") for _, o in self._egg_tiles(s))
            logged = self._journal(s).get("pets") or {}
            ranks = {}
            for e in eggs:
                rate = self._egg_entry_rate(s, e, growing[e])
                room = JOURNAL_HATCHES_PER_DAY * eco.egg_hatch_seconds(e) / 86400
                if self._egg_journal_value(s, e) <= 0 or growing[e] >= max(FAST_EGG_TILES_MIN, room):
                    continue
                new = any(p not in logged for p in (eco.EGGS.get(e) or {}).get("weights") or {})
                ranks[e] = (new, self._egg_difficulty(s, e) if new else 0, rate)
            return max(ranks, key=ranks.get) if ranks else None
        fast = min(eggs, key=eco.egg_hatch_seconds)
        logged_pets = set((s["data"].get("journal") or {}).get("pets") or {})

        def unlogged(e):  # chance-weighted share of this egg's pets missing from the Journal
            w = eco.EGGS[e].get("weights") or {}
            total = sum(w.values()) or 1
            return sum(v for k, v in w.items() if k not in logged_pets) / total

        big = max(eggs, key=lambda e: (unlogged(e) > 0 and journal, eco.EGGS[e]["price"],
                                       -eco.egg_hatch_seconds(e)))
        if big != fast:
            growing = [o.get("eggId") for _, o in self._egg_tiles(s)]
            big_now = sum(1 for e in growing if e != fast)
            share = max(self.big_egg_share, 0.5) if self.journal_first_active else self.big_egg_share
            if big_now < round(self.effective_egg_tiles * share):
                return big
        return fast
