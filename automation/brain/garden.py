"""Garden: harvest (valuable first), plant, and upgrade low-value tiles."""

from .common import *  # noqa: F401,F403
from .common import _now_ms  # noqa: F401
from .journal import PATCH_TILES
from .rolls import FAST_GROWERS

# A plant with no seed in the bag to regrow it isn't dug up for Journal room
# when a new seed costs this much.
COSTLY_SEED_PRICE = 200_000_000
# What a stamped crop waits for: the strong mutation of either weather kind.
WEATHER_WANTED = ("Frozen", "Thunderstruck", "Dawnlit", "Ambershine")
# What a plain crop waits for (x6 and x5, a few hours away on average), and the
# regrow time from which that beats selling it and growing the next one (they
# break even between 3 and 4 hours). Nothing waits for a Gold/Rainbow stamp to
# earn more: pets stamp growing crops too, so the next crop has the same odds.
PLAIN_WANTED = ("Frozen", "Thunderstruck")
PLAIN_WAIT_MIN_GROW_S = 4 * 3600
# A Starweaver's crop sells for 13 times a Sunflower's, so each seed held takes
# over a plain Sunflower's tile. No other money crop is ever dug up to upgrade.
SWAP_IN, SWAP_OUT = "Starweaver", "Sunflower"
# Egg tiles and Gold/Rainbow rolls take over plain Sunflowers too, but always
# leave this many to pay for the Journal.
MONEY_TILES_KEPT = 60
NOT_WORTH_PICKING = 1000  # coins; a multi-harvest crop below this stays on the plant


class GardenMixin:
    # --------------------------------------------------------------- harvest
    def _harvest_targets(self, s, cheap: Optional[bool] = None) -> List[Tuple[int, int, int]]:
        food_species = set(self._food_plan(s).values())
        hold = self._has_granters(s)
        hunted = self._variant_hunt_species(s)
        hunt = {sp for sp in hunted if self._stamp_wanted(s, sp)} if hold else set()
        rings = self._binder_rings(s)
        rolling, rolls_now = set(self._variant_rolls(s)) & FAST_GROWERS, self._rolls_allowed()
        held = self._weather_holds(s) | self._plain_holds(s) | self._last_plant_holds(s) | self._charge_holds(s)
        # One tile per hunted species waits for its missing variants. The rest
        # keep being harvested: a money crop can fill a hundred tiles and still
        # lack a charged variant.
        holder: Dict[str, Tuple[bool, int]] = {}
        for tile_id, obj in s["garden"].items():
            sp = (obj or {}).get("species")
            if sp in hunt:
                useless = not any(sl and self._can_still_log(s, sp, sl.get("mutations") or [])
                                  for sl in obj.get("slots") or [])
                holder[sp] = min((useless, int(tile_id)), holder.get(sp, (True, GARDEN_TILES)))
        out = []
        for tile_id, obj in s["garden"].items():
            if (obj or {}).get("objectType") != "plant":
                continue
            for idx, sl in enumerate(obj.get("slots") or []):
                if not sl or s["now"] < sl.get("endTime", 0):
                    continue
                sp = sl.get("species")
                key = (int(tile_id), idx)
                muts = sl.get("mutations") or []
                if key in self._pending_harvest or sp in self.never_harvest:
                    continue
                if sp in food_species and not eco.has_growth_mutation(muts):
                    continue  # pet food; a Gold/Rainbow-stamped one is sold like any money crop
                if key in held:
                    continue  # wait for weather, or for the Journal
                if self._rare_kept(s, sl):
                    continue  # Journal: no seed for it, so it waits for its other variants
                if sp in hunt and not eco.has_growth_mutation(muts) \
                        and holder.get(sp, (True, int(tile_id)))[1] == int(tile_id) and self._can_still_log(s, sp, muts) \
                        and not self._rolling_slot(s, obj, idx):
                    continue  # Journal: wait for the stamp this species hasn't logged
                if int(tile_id) in rings and self._ring_species_wanted(s, int(tile_id)) \
                        and eco.can_gain(muts, rings[int(tile_id)]):
                    continue  # Journal: next to a binder, waiting for its lunar weather
                value = eco.crop_value(sp, sl.get("size", 50), muts)
                # Rolling for Gold/Rainbow never goes before a money crop.
                roll = (sp in rolling or self._rolling_slot(s, obj, idx)) and not eco.has_growth_mutation(muts)
                # A crop that got in the way of the Journal still has to go.
                spoiled = (sp in hunted and not self._can_still_log(s, sp, muts)) or (
                    int(tile_id) in rings and not eco.can_gain(muts, rings[int(tile_id)]))
                if value < NOT_WORTH_PICKING and eco.is_multi_harvest(sp) and not (roll or spoiled):
                    continue  # regrows within minutes: picking it would never end
                low = roll or value < self.cheap_crop_value
                if cheap is not None and low != cheap:
                    continue
                if roll:
                    if rolls_now <= 0:
                        continue
                    rolls_now -= 1
                out.append((int(tile_id), idx, value))
        return out

    def _weather_holds(self, s) -> set:
        """Ripe Gold/Rainbow crops worth leaving on the plant: weather only
        lands on ripe crops, and it multiplies the stamp (a Rainbow x50 crop
        that turns Frozen and Ambershine sells for x550). Each waits until it
        has one mutation of both kinds, or the time limit. A crop that would
        log a Journal entry now never waits, nor does one on a tile the
        Journal needs back (binder rings, patch species)."""
        since, holds = {}, set()
        if self.weather_wait_h > 0:
            rings, patches = self._binder_rings(s), set(self._patch_hunt(s))
            for tile_id, obj in s["garden"].items():
                if (obj or {}).get("objectType") != "plant" or int(tile_id) in rings:
                    continue
                for idx, sl in enumerate(obj.get("slots") or []):
                    if not sl or s["now"] < sl.get("endTime", 0):
                        continue
                    sp, muts = sl.get("species"), sl.get("mutations") or []
                    if sp in patches or obj.get("species") in patches or eco.base_price(sp) < self.hold_min_base \
                            or not eco.has_growth_mutation(muts):
                        continue
                    key = (int(tile_id), idx, sl.get("endTime", 0))
                    since[key] = self._stamped_since.get(key, s["now"])
                    if not any(eco.can_gain(muts, v) for v in WEATHER_WANTED):
                        continue
                    if s["now"] - since[key] >= self.weather_wait_h * 3_600_000:
                        continue
                    if self._journal_active(s) and self._crop_new(s, sp, sl.get("size", 50), muts):
                        continue
                    holds.add((int(tile_id), idx))
        if s["garden"]:  # a state without a garden must not restart every wait
            self._stamped_since = since
        return holds

    def _load_stamped_since(self) -> Dict[Tuple[int, int, int], int]:
        """The waits a restart interrupted, so the time limit keeps counting."""
        out = {}
        try:
            for tile, idx, end, since in self._load_errand("stamped_since") or []:
                out[(int(tile), int(idx), end)] = int(since)
        except (TypeError, ValueError):
            return {}
        return out

    def _save_stamped_since(self):
        if self._stamped_since == self._stamped_saved:
            return
        try:
            self._save_errand([[*key, since] for key, since in sorted(self._stamped_since.items())], "stamped_since")
        except OSError as e:
            print(f"[brain] could not save the weather waits: {e!r}")
        self._stamped_saved = dict(self._stamped_since)

    def _plain_holds(self, s) -> set:
        """Ripe, unstamped, valuable crops that regrow slowly wait for Frozen or
        Thunderstruck, up to a limit counted from when they ripened. The same
        Journal exceptions as for stamped crops apply."""
        holds = set()
        if self.plain_wait_h <= 0:
            return holds
        rings, patches = self._binder_rings(s), set(self._patch_hunt(s))
        for tile_id, obj in s["garden"].items():
            if (obj or {}).get("objectType") != "plant" or int(tile_id) in rings or obj.get("species") in patches:
                continue
            for idx, sl in enumerate(obj.get("slots") or []):
                if not sl:
                    continue
                sp, muts, ripe_at = sl.get("species"), sl.get("mutations") or [], sl.get("endTime", 0)
                if not ripe_at <= s["now"] < ripe_at + self.plain_wait_h * 3_600_000:
                    continue
                if eco.base_price(sp) < self.hold_min_base or eco.has_growth_mutation(muts):
                    continue
                grow_s = (ripe_at - (sl.get("startTime") or ripe_at)) / 1000
                if grow_s < PLAIN_WAIT_MIN_GROW_S or not any(eco.can_gain(muts, v) for v in PLAIN_WANTED):
                    continue
                if self._journal_active(s) and self._crop_new(s, sp, sl.get("size", 50), muts):
                    continue
                holds.add((int(tile_id), idx))
        return holds

    def _last_plant_holds(self, s) -> set:
        """Valuable single-harvest crops with no seed left: harvesting the last
        one ends its Journal hunt, so one per species stays planted for as long
        as it can still log something."""
        best: Dict[str, Tuple[int, Tuple[int, int]]] = {}
        if not (self.journal_first_active and self._journal_active(s)):
            return set()
        seeds = self._usable_seeds(s)
        for tile_id, obj in s["garden"].items():
            species = (obj or {}).get("species")
            if (obj or {}).get("objectType") != "plant" or species in seeds or eco.is_multi_harvest(species):
                continue
            for idx, sl in enumerate(obj.get("slots") or []):
                if not sl or eco.base_price(sl.get("species")) < self.hold_min_base:
                    continue
                sp, muts = sl["species"], sl.get("mutations") or []
                if self._can_still_log(s, sp, muts) and not self._crop_new(s, sp, sl.get("size", 50), muts):
                    best[sp] = max(best.get(sp, (-1, (0, 0))),
                                   (eco.crop_value(sp, sl.get("size", 50), muts), (int(tile_id), idx)))
        return {key for _, key in best.values()}

    async def harvest_valuable_step(self, s) -> bool:
        return await self.harvest_batch_step(s, cheap=False)

    async def harvest_cheap_step(self, s) -> bool:
        return await self.harvest_batch_step(s, cheap=True)

    async def harvest_batch_step(self, s, cheap: Optional[bool] = None) -> bool:
        targets = self._harvest_targets(s, cheap)
        if not targets:
            return False
        free = INVENTORY_CAPACITY - self._bag_used(s)
        if free <= 0:
            return await self.sell_if_needed(s, force=True)
        slot_index = self.gs.get_user_slot_index()
        rolling = {sp for sp in FAST_GROWERS if self._rolls_left(s, sp)}
        done = 0
        # Most valuable first, then walk nearest-first through the rest.
        targets.sort(key=lambda t: -t[2])
        first = targets[0]
        rest = targets[1:]
        route = [first]
        while rest and len(route) < min(self.harvest_batch, free):
            here = tile_to_server(route[-1][0], slot_index)
            rest.sort(key=lambda t: distance(here, tile_to_server(t[0], slot_index)))
            route.append(rest.pop(0))
        for tile, idx, value in route:
            if not await self._harvest_slot(s, tile, idx):
                break
            done += 1
            if ((s["garden"].get(str(tile)) or {}).get("species")) in rolling:
                self._roll_times.append(time.time())
            await asyncio.sleep(random.uniform(0.2, 0.8))
        if done:
            self._log(f"harvested {done} crop(s)")
        return done > 0

    # ----------------------------------------------------------------- plant
    def _empty_tiles(self, s) -> List[int]:
        return [t for t in range(GARDEN_TILES) if str(t) not in s["garden"]]

    def _choose_seed(self, s) -> Optional[str]:
        seeds = self._usable_seeds(s)
        if not seeds:
            return None
        # Food farm first: N tiles of each pet's food crop.
        planted = {}
        for obj in s["garden"].values():
            sp = (obj or {}).get("species")
            if sp:
                planted[sp] = planted.get(sp, 0) + 1
        need: Dict[str, int] = {}
        for food in self._food_plan(s).values():
            need[food] = need.get(food, 0) + self.food_tiles_per_pet
        for food, n in need.items():
            if planted.get(food, 0) < n and seeds.get(food, 0) > 0:
                return food
        # Then the most valuable seed we have.
        return max(seeds, key=eco.planting_score)

    def _choose_planting(self, s) -> Optional[Tuple[str, str]]:
        """('seed', species) or ('egg', eggId) for the next empty tile."""
        seeds = self._usable_seeds(s)
        food_first = self._choose_seed(s)
        if food_first and food_first in set(self._food_plan(s).values()):
            planted = sum(1 for o in s["garden"].values() if (o or {}).get("species") == food_first)
            need = sum(self.food_tiles_per_pet for f in self._food_plan(s).values() if f == food_first)
            if planted < need:
                return ("seed", food_first)
        # Journal: one tile of every seed species we've never logged.
        wanted = self._journal_wanted_species(s)
        if wanted:
            growing = {(o or {}).get("species") for o in s["garden"].values()}
            journal_now = sum(1 for sp in growing if sp in wanted)
            todo = sorted((sp for sp in wanted if sp not in growing),
                          key=lambda sp: (-eco.CROPS[sp].get("seedPrice", 0), sp))
            cap = max(self.journal_tiles, 40) if self.journal_first_active else self.journal_tiles
            if todo and journal_now < cap:
                return ("seed", todo[0])
        # Journal: a rare form never logged is a missing species, so its patch
        # goes before any variant.
        for sp in self._patch_hunt(s):
            if self._logs_new_species(s, sp) and self._patch_tiles(s, sp) < PATCH_TILES:
                return ("seed", sp)
        # Journal: one tile of every logged species still missing a variant.
        hunt = self._variant_hunt_species(s)
        if hunt:
            growing = {(o or {}).get("species") for o in s["garden"].values()}
            todo = sorted((sp for sp in hunt if sp not in growing), key=lambda sp: (self._variant_rank(s, sp), sp))
            if todo:
                return ("seed", todo[0])
        # Journal: a few more tiles of patch species for their rare form.
        for sp in self._patch_hunt(s):
            if self._patch_tiles(s, sp) < PATCH_TILES:
                return ("seed", sp)
        # Journal: extra tiles that roll for a natural Gold or Rainbow.
        roll = self._roll_choice(s)
        if roll:
            return ("seed", roll)
        if len(self._egg_tiles(s)) < self.effective_egg_tiles:
            egg = self._choose_egg(s)
            if egg:
                return ("egg", egg)
        if seeds:
            return ("seed", max(seeds, key=eco.planting_score))
        return None

    async def plant_step(self, s) -> bool:
        empties = self._empty_tiles(s)
        if not empties:
            return False
        if not self._choose_planting(s):
            return False
        slot_index = self.gs.get_user_slot_index()
        here = current_position(self.gs)
        empties.sort(key=lambda t: distance(here, tile_to_server(t, slot_index)) if here else t)
        planted = 0
        rings = self._binder_rings(s)
        empties.sort(key=lambda t: t not in rings)  # binder ring first
        for tile in empties[: random.randint(3, 8)]:
            ring_sp = self._ring_choice(s, tile) if tile in rings else None
            choice = ("seed", ring_sp) if ring_sp else self._choose_planting(s)
            if not choice:
                break
            kind, species = choice
            if kind == "seed" and species not in self._seed_counts(s, bag_only=True):
                if planted:
                    break  # fetch it on the next pass
                return await self._fetch_seed(s, species)
            if not await walk_to_tile(self.client, self.gs, tile):
                break
            await self._select(s, species)
            if kind == "egg":
                await self.client.send_command({"type": "GrowEgg", "slot": tile, "eggId": species})
                s["garden"][str(tile)] = {"objectType": "egg", "eggId": species, "plantedAt": s["now"]}
                for it in s["items"]:
                    if it.get("itemType") == "Egg" and it.get("eggId") == species:
                        it["quantity"] = int(it.get("quantity", 1)) - 1
                planted += 1
                await asyncio.sleep(random.uniform(0.3, 0.9))
                continue
            nxt = self._next_item_id(s, species)
            await self.client.send_command(
                {"type": "PlantSeed", "slot": tile, "species": species},
                **({"successorItemId": nxt} if nxt else {}),
            )
            # local bookkeeping until the server frame lands
            s["garden"][str(tile)] = {"objectType": "plant", "species": species, "slots": []}
            for it in s["items"]:
                if it.get("itemType") == "Seed" and it.get("species") == species:
                    it["quantity"] = int(it.get("quantity", 1)) - 1
            planted += 1
            await asyncio.sleep(random.uniform(0.3, 0.9))
        if planted:
            self._log(f"planted {planted} tile(s)")
        return planted > 0

    # --------------------------------------------------------------- upgrade
    def _journal_room_candidates(self, s) -> List[int]:
        """Journal-first with a full garden: dig the cheapest unstamped plants
        so every variant-hunt species gets a tile."""
        hunt = self._variant_hunt_species(s)
        patches = self._patch_hunt(s)
        if not (hunt or patches) or self._empty_tiles(s):
            return []
        growing = {(o or {}).get("species") for o in s["garden"].values()}
        need = len([sp for sp in hunt if sp not in growing])
        # Food tiles for the team count too (a swapped-in pet eats new crops).
        planted: Dict[str, int] = {}
        for o in s["garden"].values():
            sp = (o or {}).get("species")
            if sp:
                planted[sp] = planted.get(sp, 0) + 1
        food_need: Dict[str, int] = {}
        for food in self._food_plan(s).values():
            food_need[food] = food_need.get(food, 0) + self.food_tiles_per_pet
        need += sum(max(0, n - planted.get(f, 0)) for f, n in food_need.items())
        # Patches make room out of cheap plants only, never a money crop.
        money_need = need
        need += sum(max(0, PATCH_TILES - self._patch_tiles(s, sp) - (sp in hunt and sp not in growing)) for sp in patches)
        if not need:
            return []
        # Tiles each species needs; what it grows beyond that may go.
        keep = {sp: 1 for sp in hunt | self._journal_wanted_species(s)}
        for sp in patches:
            # Tiles holding a rare crop come on top, or a patch that is short digs
            # up the seedling it just planted, over and over.
            held = planted.get(sp, 0) - self._patch_tiles(s, sp)
            keep[sp] = PATCH_TILES + (sp in hunt) + held
        for sp, tiles in self._variant_rolls(s).items():
            keep[sp] = keep.get(sp, 0) + tiles
        for food, n in food_need.items():
            keep[food] = max(keep.get(food, 0), n)
        rings = self._binder_rings(s)
        held_seeds = self._usable_seeds(s)
        last = self._irreplaceable_plants(s)
        priced = []
        extra: Dict[str, List[Tuple[int, int]]] = {}  # tiles of the species in keep
        for tile_id, obj in s["garden"].items():
            if (obj or {}).get("objectType") != "plant" or planted[obj.get("species")] <= keep.get(obj.get("species"), 0):
                continue
            if int(tile_id) in rings or self._protected_plant(obj) or self._holds_rare(s, obj):
                continue
            sp = obj.get("species")
            if sp not in held_seeds and (eco.CROPS.get(sp) or {}).get("seedPrice", 0) >= COSTLY_SEED_PRICE:
                continue
            if int(tile_id) in last:
                continue
            slots = [x for x in obj.get("slots") or [] if x]
            if any(x.get("locked") or eco.has_growth_mutation(x.get("mutations")) for x in slots):
                continue
            value = sum(eco.crop_value(x.get("species"), x.get("size", 50), x.get("mutations")) for x in slots)
            value += (eco.CROPS.get(obj.get("species")) or {}).get("seedPrice", 0)  # cost to replant
            (extra.setdefault(sp, []) if sp in keep else priced).append((value, int(tile_id)))
        for sp, tiles in extra.items():
            tiles.sort()
            priced += tiles[: planted[sp] - keep[sp]]  # the most valuable ones stay
        priced.sort()
        out = []
        for _, tile in priced:
            if len(out) >= min(need, self.upgrade_per_tick):
                break
            if eco.base_price(s["garden"][str(tile)].get("species")) >= self.hold_min_base:
                if money_need <= 0:
                    continue
                money_need -= 1
            out.append(tile)
        return out

    def _sunflower_to_swap(self, s) -> List[int]:
        """The plain Sunflower that loses the least, when the freed tile would get a
        Starweaver, a Journal egg or a Gold/Rainbow roll. One at a time."""
        if self._empty_tiles(s):
            return []
        # The Journal and hungry pets still need a few.
        keep = 1 + self.food_tiles_per_pet * sum(f == SWAP_OUT for f in self._food_plan(s).values())
        choice = self._choose_planting(s)
        if choice != ("seed", SWAP_IN):
            if not choice or not self.journal_first_active or not (
                    choice[0] == "egg" or (choice[1] == self._roll_choice(s) and not self._rolls_finishing(s))):
                return []
            keep = max(keep, MONEY_TILES_KEPT)
        rings = self._binder_rings(s)  # these tiles are replanted for charging
        total, plain = 0, []
        for tile_id, obj in s["garden"].items():
            if (obj or {}).get("objectType") != "plant" or obj.get("species") != SWAP_OUT:
                continue
            total += 1
            slots = [x for x in obj.get("slots") or [] if x]
            if int(tile_id) in rings or any(x.get("locked") or x.get("preserved")
                                            or eco.has_growth_mutation(x.get("mutations")) for x in slots):
                continue
            value = sum(eco.crop_value(x.get("species"), x.get("size", 50), x.get("mutations")) for x in slots)
            # A ripe crop is picked first, so only half-grown ones are lost.
            lost = sum(1 - (x["endTime"] - s["now"]) / max(1, x["endTime"] - (x.get("startTime") or s["now"]))
                       for x in slots if x.get("endTime", 0) > s["now"])
            plain.append((round(max(0, lost), 2), value, int(tile_id)))
        return [min(plain)[2]] if plain and total > keep else []

    def _irreplaceable_plants(self, s) -> set:
        """Tiles with plants the Journal still needs and no seed left to
        replace: one per species with an entry missing, and every patch still
        rolling for its rare form. The seeds alone don't show this: the last
        Holly seed is gone the moment it is planted."""
        if not (self.journal_first_active and self._journal_active(s)):
            return set()
        held, goal = self._usable_seeds(s), self._variant_goal(s)
        produce = self._journal(s).get("produce") or {}
        patches, seen, out = set(self._rare_patches_missing(s)), set(), set()
        for tile_id, obj in s["garden"].items():
            sp = (obj or {}).get("species")
            if (obj or {}).get("objectType") != "plant" or sp in held:
                continue
            missing = sp not in produce or goal - self._logged_crop_variants(s, sp)
            if sp in patches or (missing and sp not in seen):
                seen.add(sp)
                out.add(int(tile_id))
        return out

    def _upgrade_candidates(self, s) -> List[int]:
        ring = self._ring_dig_candidates(s)
        if ring:
            return ring[: self.upgrade_per_tick]
        room = self._journal_room_candidates(s)
        if room:
            return room
        swap = self._sunflower_to_swap(s)
        if swap:
            return swap
        seeds = self._usable_seeds(s)
        if not seeds:
            return []
        best = max(seeds, key=eco.planting_score)
        best_score = eco.planting_score(best)
        spare_seeds = seeds[best] - len(self._empty_tiles(s))
        if spare_seeds <= 0:
            return []
        rolls = self._variant_rolls(s)
        food = set(self._food_plan(s).values())
        last = self._irreplaceable_plants(s)
        out = []
        for tile_id, obj in s["garden"].items():
            if (obj or {}).get("objectType") != "plant":
                continue
            sp = obj.get("species")
            if sp in food or sp == best or eco.base_price(sp) >= self.hold_min_base:
                continue
            if sp in self._journal_wanted_species(s) or sp in self._variant_hunt_species(s) \
                    or sp in self._patch_hunt(s) or sp in rolls or self._holds_rare(s, obj):
                continue  # let it ripen and get logged first
            if int(tile_id) in last:
                continue
            if eco.planting_score(sp) * self.upgrade_factor > best_score:
                continue
            slots = [x for x in obj.get("slots") or [] if x]
            if any(x.get("locked") or eco.has_growth_mutation(x.get("mutations")) for x in slots):
                continue
            if any(s["now"] >= x.get("endTime", 0)
                   and eco.crop_value(sp, x.get("size", 50), x.get("mutations")) >= self.cheap_crop_value
                   for x in slots):
                continue  # a ripe crop worth having: harvest it first
            out.append(int(tile_id))
        out.sort(key=lambda t: eco.planting_score(s["garden"][str(t)].get("species")))
        return out[: min(self.upgrade_per_tick, spare_seeds)]

    async def upgrade_step(self, s) -> bool:
        return await self._dig(s, self._upgrade_candidates(s), "dug up {} low-value plant(s) ({}) to replant better")

    async def reroll_step(self, s) -> bool:
        """Runs last, when nothing else needs doing."""
        return await self._dig(s, self._reroll_candidates(s), "dug up {} plant(s) ({}) to roll for the rare form again")

    async def _dig(self, s, tiles: List[int], message: str) -> bool:
        if not tiles:
            return False
        removed = []
        free = INVENTORY_CAPACITY - self._bag_used(s)
        for tile in tiles:
            obj = s["garden"].get(str(tile)) or {}
            slots = obj.get("slots") or []
            ripe = [i for i, x in enumerate(slots) if x and s["now"] >= x.get("endTime", 0)
                    and (tile, i) not in self._pending_harvest]
            if len(ripe) > free:
                continue  # no room to save its crops: leave it for a later pass
            if not await walk_to_tile(self.client, self.gs, tile):
                break
            # The shovel destroys whatever hangs on the plant: pick that first.
            for i in ripe:
                if not await self._harvest_slot(s, tile, i):
                    return bool(removed)
                free -= 1
                await asyncio.sleep(random.uniform(0.3, 0.8))
            if ripe and not eco.is_multi_harvest(obj.get("species")) and len(ripe) == len([x for x in slots if x]):
                # A single-harvest plant is gone with its last crop.
                removed.append(s["garden"].pop(str(tile)).get("species"))
                continue
            await self._select(s, "Shovel")
            await self.client.send_command({"type": "RemoveGardenObject", "slot": tile, "slotType": "Dirt"})
            removed.append(s["garden"].pop(str(tile), {}).get("species"))
            await asyncio.sleep(random.uniform(0.5, 1.2))
        if removed:
            self._log(message.format(len(removed), ", ".join(sorted(set(filter(None, removed))))))
        return bool(removed)
