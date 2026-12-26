"""Storage buildings: the Seed Silo, the Tool Shack and the Pet Hutch.

Seed Silo (bought once with magic dust, placed on the boardwalk) holds seed
stacks the planner has no tile for: first the ones it will never plant again
(species done in the Journal, not pet food, not one of the two best seeds; the
shop stops buying those), then ones waiting their turn in the Journal hunt.
The planner still counts siloed seeds and takes a stack out to plant it.

Tool Shack (same price) holds the tools the bot never uses. New items join a
stack kept in storage without taking a bag slot.

Pet Hutch keeps the best pet of every species that isn't on the team. A
better one swaps the hutched one out (MoveItem with evictionItemId), and the
evicted pet goes back to the bag to be sold like any spare. Pets the account
had before the bot ever ran, and favorited pets, are never evicted; a better
pet of their species goes in next to them while there is room. Pets the keep
policy holds in the bag (PetsMixin._bench_keep) never go in. The hutch is a
collection: the team never draws from it.

Client schema (MoveItem): {from: "inventory" | decorId, to: "inventory" |
decorId, itemId, quantity?, beforeItemId?, evictionItemId?}; seed stacks are
keyed by species, pets by id. PlaceDecor: {tileType: "Boardwalk",
localTileIndex, decorId, rotation}.
"""

from .common import *  # noqa: F401,F403
from .journal import CHARGED_VARIANTS
from .rolls import ROLL_SEEDS

SILO = "SeedSilo"
SHACK = "ToolShack"
TROUGH = "FeedingTrough"
LABELS = {SILO: "Seed Silo", SHACK: "Tool Shack", TROUGH: "Feeding Trough"}
CHARGED_SEEDS = 20  # enough stock of a species grown only for charged variants
PATCH_SEEDS = 200  # ... or for a rare patch form (cheap seeds)
# Seeds that leave the shop soon can still be planted afterwards, so what
# matters is having enough of them before the sale ends.
SEASON_SEEDS = 100
SEASON_PATCH_SEEDS = 600  # 3-5 crops each, against a rare crop every ~250
HUTCH = "PetHutch"
BUILDING_DUST_PRICE = 10_000
FETCH_CONFIRM_S = 15  # a stack taken out shows up in the bag well before this
MOVE_RETRY_S = 300
SILO_BACKOFF_S = 6 * 3600
BOARDWALK_TILES = 76  # 23 x 12 border plus the middle column


class StorageMixin:
    # ------------------------------------------------------------- reading
    @staticmethod
    def _storage(s, decor_id) -> Optional[dict]:
        for st in (s["data"].get("inventory") or {}).get("storages") or []:
            if st.get("decorId") == decor_id:
                return st
        # A placed building has no storages entry until something goes in.
        placed = (s["data"].get("garden") or {}).get("boardwalkTileObjects") or {}
        if any((o or {}).get("decorId") == decor_id for o in placed.values()):
            base = ((eco.GAME.get("decor") or {}).get(decor_id) or {}).get("baseCapacitySlots")
            return {"decorId": decor_id, "items": [], "capacitySlots": base or 10}
        return None

    @staticmethod
    def _decor_in_bag(s, decor_id) -> bool:
        return any(i.get("itemType") == "Decor" and i.get("decorId") == decor_id for i in s["items"])

    def _unused_seed_species(self, s, candidates) -> set:
        """Of candidates, the seed species the bot has no use for, whether or
        not a stack is held: logged in the Journal with nothing left of the
        variant goal, not pet food, and not one of the two best seeds."""
        held = set(self._usable_seeds(s))
        produce = (s["data"].get("journal") or {}).get("produce") or {}
        goal = self._variant_goal(s) if self._journal_active(s) else set()
        food_now = set(self._food_plan(s).values())
        team = [p.get("petSpecies") for p in s["pets"] if p]
        patches = set(self._rare_patches_missing(s))
        out = set()
        for sp in candidates:
            if sp not in produce or sp not in eco.CROPS:
                continue  # never logged: the Journal wants it
            if goal - self._logged_crop_variants(s, sp):
                continue  # still hunting a variant on it
            if sp in patches or (self.journal_first_active and self._rolls_left(s, sp)):
                continue  # still rolling for its rare form, or for Gold/Rainbow
            pool = held | {sp}
            # Beyond food, Journal tiles and eggs the bot only plants its best
            # seed; keep the top two so the money field never runs dry.
            if sp in sorted(pool, key=eco.planting_score, reverse=True)[:2]:
                continue
            if sp in food_now or any(eco.best_food_species(t, list(pool)) == sp for t in team):
                continue
            out.add(sp)
        return out

    def _dead_seeds(self, s) -> Dict[str, float]:
        """species -> planting score, for held seeds the bot will never plant."""
        seeds = self._usable_seeds(s)
        if not seeds:
            return {}
        return {sp: eco.planting_score(sp) for sp in self._unused_seed_species(s, seeds)}

    def _never_buy_seeds(self, s) -> set:
        """Seed species the shop should skip: ones the Journal is done with
        (judged on the Journal, not on held stacks, so a stack that ran out or
        went to the silo isn't bought back) and ones with enough in stock."""
        if not self.use_seed_silo:
            return set()
        return self._unused_seed_species(s, set(eco.CROPS) | set(self._usable_seeds(s))) | self._enough_seeds(s)

    def _enough_seeds(self, s) -> set:
        """Species grown only for charged variants or a rare patch form need a
        few tiles, not every restock's whole stock: stop at a small supply."""
        if not (self.journal_first_active and self._journal_active(s)):
            return set()
        seeds = self._usable_seeds(s)
        food = set(self._food_plan(s).values())
        best = set(sorted(seeds, key=eco.planting_score, reverse=True)[:2])
        produce = self._journal(s).get("produce") or {}
        goal = self._variant_goal(s) - CHARGED_VARIANTS
        patches = set(self._rare_patches_missing(s))
        out = set()
        for sp, held in seeds.items():
            if sp not in produce or sp in food or sp in best or goal - self._logged_crop_variants(s, sp):
                continue
            cheap = (eco.CROPS.get(sp) or {}).get("seedPrice", 0) <= 1_000_000
            if eco.leaving_soon(sp, s["now"]) and cheap:
                enough = SEASON_PATCH_SEEDS if sp in patches else SEASON_SEEDS
            else:
                enough = PATCH_SEEDS if sp in patches and cheap else CHARGED_SEEDS
            if cheap and self._rolls_left(s, sp):
                enough = max(enough, ROLL_SEEDS)
            if held >= enough:
                out.add(sp)
        return out

    # ------------------------------------------------------------- seed silo
    def _silo_seeds(self, s) -> List[dict]:
        if time.time() < self._silo_off_until:
            return []
        return [i for i in (self._storage(s, SILO) or {}).get("items") or [] if i.get("itemType") == "Seed"]

    def _idle_seeds(self, s) -> set:
        """Held seeds the planner has no tile for right now. Journal hunts
        rotate through a few species at a time; the rest can wait in the silo."""
        seeds = self._usable_seeds(s)
        busy = set(self._food_plan(s).values()) | self._journal_wanted_species(s) \
            | self._variant_hunt_species(s) | set(self._patch_hunt(s)) | set(self._variant_rolls(s)) \
            | set(sorted(seeds, key=eco.planting_score, reverse=True)[:2])
        for target in set(self._binder_rings(s).values()):
            busy |= set(self._ring_needs(s, target))
        return set(seeds) - busy

    async def silo_step(self, s) -> bool:
        if not self.use_seed_silo or time.time() < self._silo_off_until:
            return False
        silo = self._storage(s, SILO)
        if silo is None:
            return await self._get_building(s, SILO)
        in_silo = {i.get("species") for i in self._silo_seeds(s)}
        in_bag = set(self._seed_counts(s, bag_only=True))
        dead = self._dead_seeds(s)
        idle = self._idle_seeds(s)
        # Seeds with no use left go first, then the ones just waiting a turn.
        order = sorted((dead.keys() | idle) & in_bag, key=lambda sp: (sp not in dead, eco.planting_score(sp), sp))
        moves = self._stackable(silo, SILO, order, in_silo)
        if not moves:
            return False
        await self._store(moves, SILO)
        self._log(f"silo: stored {len(moves)} seed stack(s): {', '.join(moves)}")
        return True

    async def _fetch_seed(self, s, species: str) -> bool:
        """Take a seed stack out of the silo so it can be planted."""
        waited = time.time() - self._moved_at.get(("inventory", species), 0.0)
        if waited < FETCH_CONFIRM_S:
            return False  # sent, not in the bag yet
        if waited < MOVE_RETRY_S:
            self._silo_off_until = time.time() + SILO_BACKOFF_S
            self._log(f"silo: {species} seeds did not come out, planting from the bag for 6 hours")
            return False
        if self._bag_used(s) >= INVENTORY_CAPACITY:
            return False
        await go_home(self.client, self.gs)
        await asyncio.sleep(random.uniform(0.6, 1.4))
        await self.client.send_command({"type": "MoveItem", "from": SILO, "to": "inventory", "itemId": species})
        self._moved_at[("inventory", species)] = time.time()
        self._moved_at.pop((SILO, species), None)
        self._log(f"silo: took out {species} seeds to plant")
        await asyncio.sleep(random.uniform(0.6, 1.2))
        return True

    # ------------------------------------------------------------- tool shack
    def _idle_tools(self, s) -> List[str]:
        """Tool stacks in the bag that the bot has no use for now. The Shovel,
        the Camera and mutation potions are only looked for in the bag."""
        used = {"Shovel", "Camera"} | set(eco.POTION_MUTATIONS) | self._tools_in_use(s)
        return sorted(i["toolId"] for i in s["items"]
                      if i.get("itemType") == "Tool" and i.get("toolId") and not i.get("id")
                      and i["toolId"] not in used and i["toolId"] not in s["locked"])

    async def shack_step(self, s) -> bool:
        if not self.use_tool_shack:
            return False
        if self._decor_in_bag(s, TROUGH) and self._storage(s, TROUGH) is None \
                and await self._place_building(s, TROUGH):
            return True
        shack = self._storage(s, SHACK)
        if shack is None:
            return await self._get_building(s, SHACK)
        stored = {i.get("toolId") for i in shack.get("items") or []}
        moves = self._stackable(shack, SHACK, self._idle_tools(s), stored)
        if not moves:
            return False
        await self._store(moves, SHACK)
        self._log(f"shack: stored {len(moves)} tool stack(s): {', '.join(moves)}")
        return True

    # ------------------------------------------------------------- shared
    def _stored_stacks(self, s) -> set:
        """Seed and tool stacks in the silo and the shack."""
        return {i.get("species") for i in self._silo_seeds(s)} | {
            i.get("toolId") for i in (self._storage(s, SHACK) or {}).get("items") or []}

    def _stackable(self, building: dict, name: str, keys: List[str], stored: set) -> List[str]:
        """Of keys, the stacks to send now: ones already stored merge (no room
        needed), new ones only while there is room. A stack sent a moment ago
        that is still in the bag waits before it is tried again."""
        keys = [k for k in keys if time.time() - self._moved_at.get((name, k), 0.0) >= MOVE_RETRY_S]
        room = max(0, int(building.get("capacitySlots") or 0) - len(building.get("items") or []))
        return [k for k in keys if k in stored] + [k for k in keys if k not in stored][:room]

    async def _store(self, keys: List[str], name: str):
        await go_home(self.client, self.gs)
        await asyncio.sleep(random.uniform(0.6, 1.4))  # open the building
        for key in keys:
            await self.client.send_command({"type": "MoveItem", "from": "inventory", "to": name, "itemId": key})
            self._moved_at[(name, key)] = time.time()
            self._moved_at.pop(("inventory", key), None)
            await asyncio.sleep(random.uniform(0.4, 1.0))

    async def _get_building(self, s, name: str) -> bool:
        if self._decor_in_bag(s, name):
            return await self._place_building(s, name)
        return await self._buy_building(s, name)

    async def _buy_building(self, s, name: str) -> bool:
        if time.time() - self._building_tried_at.get(name, 0.0) < 600:
            return False
        if int(s["data"].get("magicDustCount") or 0) < BUILDING_DUST_PRICE:
            return False
        tool = s["shops"].get("tool") or {}
        if not any((e or {}).get("decorId") == name for e in tool.get("inventory") or []):
            return False
        self._building_tried_at[name] = time.time()
        stand = eco.STALLS["tool"]["stand"]
        seed_stand = eco.STALLS["seed"]["stand"]
        await teleport(self.client, self.gs, random.randint(*seed_stand["x"]), random.randint(*seed_stand["y"]))
        await walk_to(self.client, self.gs, random.randint(*stand["x"]), random.randint(*stand["y"]))
        await self._send({"scopePath": SCOPE, "type": "SetPlayerInteraction", "interaction": "tool"})
        await asyncio.sleep(random.uniform(1.2, 2.5))
        await self.client.send_command({"type": "PurchaseShopItem", "shop": "tool", "viewMode": "grid",
                                        "item": {"itemType": "Decor", "decorId": name}})
        await asyncio.sleep(random.uniform(0.8, 1.6))
        await self._send({"scopePath": SCOPE, "type": "SetPlayerInteraction", "interaction": None})
        self._log(f"storage: buying a {LABELS[name]} for {BUILDING_DUST_PRICE:,} magic dust")
        await go_home(self.client, self.gs)
        return True

    async def _place_building(self, s, name: str) -> bool:
        used = {int(t) for t, o in ((s["data"].get("garden") or {}).get("boardwalkTileObjects") or {}).items() if o}
        last = self._building_last_place.get(name)
        if last:
            # Last attempt didn't stick (still in the bag): skip that tile.
            if time.time() - last[1] < 20:
                return False
            self._building_bad_tiles.add(last[0])
        free = [i for i in range(BOARDWALK_TILES) if i not in used and i not in self._building_bad_tiles]
        if not free:
            return False
        tile = free[0]
        await go_home(self.client, self.gs)
        item = next(i for i in s["items"] if i.get("itemType") == "Decor" and i.get("decorId") == name)
        await self._select(s, item.get("id") or name)
        await self.client.send_command({"type": "PlaceDecor", "tileType": "Boardwalk",
                                        "localTileIndex": tile, "decorId": name, "rotation": 0})
        self._building_last_place[name] = (tile, time.time())
        self._log(f"storage: placing the {LABELS[name]} on boardwalk tile {tile}")
        await asyncio.sleep(random.uniform(0.8, 1.5))
        return True

    # ------------------------------------------------------------- pet hutch
    def _hutch_plan(self, s, skip_species=frozenset(), room_used: int = 0, skip_ids=frozenset()
                    ) -> Optional[Tuple[dict, Optional[dict]]]:
        """(bag pet to hutch, hutched pet it replaces or None).

        skip_species / room_used let _hutch_reserved look past moves it has
        already counted without simulating the hutch contents. skip_ids are
        bag pets the keep policy holds in the bag (team next, unlogged,
        spare granters): the hutch never takes those."""
        if not self.hutch_best_per_species:
            return None
        hutch = self._storage(s, HUTCH)
        if hutch is None:
            return None
        stored = [i for i in hutch.get("items") or [] if i.get("itemType") == "Pet"]
        room = int(hutch.get("capacitySlots") or 0) - len(stored) - room_used
        # Hatch-boost pets are kept like the account's own: see hatchteam.py.
        originals = (self._original_pets or set()) | self._hatch_booster_ids(s) | self._displaced_ids()
        rank = lambda p: (eco.pet_score(p), float(p.get("targetScale") or 0))  # noqa: E731
        for p in sorted(self._inventory_pets(s), key=rank, reverse=True):
            sp = p.get("petSpecies")
            if sp in skip_species or p.get("id") in skip_ids:
                continue
            same = [h for h in stored if h.get("petSpecies") == sp]
            if not same:
                if room > 0:
                    return p, None
                continue
            # The account's own and favorited pets are never evicted; a better
            # pet may still sit next to them.
            free = [h for h in same if h.get("id") not in originals and h.get("id") not in s["locked"]]
            if free:
                worst = min(free, key=rank)
                if rank(p) > rank(worst):
                    return p, worst
                continue
            if room > 0 and all(rank(p) > rank(h) for h in same):
                return p, None
        return None

    def _hutch_reserved(self, s, skip_ids=frozenset()) -> set:
        """Bag pets about to go into the hutch (not for sale)."""
        # The hutch keeps one pet per species, so at most one bag pet per
        # species is reserved. (Simulating by only removing pets from the bag
        # reserved every duplicate better than the hutched one, so nothing got
        # sold, the bag filled and harvests - pet food too - all failed.)
        out, species, room_used = set(), set(), 0
        plan = self._hutch_plan(s, skip_ids=skip_ids)
        while plan:
            pet, evict = plan
            out.add(pet["id"])
            species.add(pet.get("petSpecies"))
            room_used += 0 if evict else 1
            plan = self._hutch_plan(s, frozenset(species), room_used, skip_ids)
        return out

    async def hutch_step(self, s) -> bool:
        plan = self._hutch_plan(s, skip_ids=frozenset(self._bench_keep_ids(s)))
        if not plan:
            return False
        pet, evict = plan
        await go_home(self.client, self.gs)
        await asyncio.sleep(random.uniform(0.6, 1.4))
        cmd = {"type": "MoveItem", "from": "inventory", "to": HUTCH, "itemId": pet["id"]}
        if evict:
            cmd["evictionItemId"] = evict["id"]
        await self.client.send_command(cmd)
        label = self._pet_label(pet)
        self._log(f"hutch: stored {label}" + (f" in place of {self._pet_label(evict)}" if evict else ""))
        await asyncio.sleep(random.uniform(0.5, 1.2))
        return True
