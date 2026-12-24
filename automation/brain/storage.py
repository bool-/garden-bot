"""Storage buildings: the Seed Silo and the Pet Hutch.

Seed Silo (bought once with magic dust, placed on the boardwalk) holds seed
stacks the bot will never plant again: species already in the Journal, not
hunted for a variant, not pet food, and not one of the two best seeds. The
shop stops buying those species, so the bag stays clear for harvests.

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

SILO = "SeedSilo"
CHARGED_SEEDS = 20  # enough stock of a species grown only for charged variants
PATCH_SEEDS = 200  # ... or for a rare patch form (cheap seeds)
# Seeds that leave the shop soon can still be planted afterwards, so what
# matters is having enough of them before the sale ends.
SEASON_SEEDS = 100
SEASON_PATCH_SEEDS = 600  # 3-5 crops each, against a rare crop every ~250
HUTCH = "PetHutch"
SILO_DUST_PRICE = 10_000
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
            if sp in patches:
                continue  # still rolling for its rare form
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
        """Seed species the shop should skip: ones in the silo and ones the
        Journal is done with (judged on the Journal, not on held stacks, so a
        stack that ran out or went to the silo isn't bought back)."""
        if not self.use_seed_silo:
            return set()
        silo = self._storage(s, SILO)
        stored = {i.get("species") for i in (silo or {}).get("items") or [] if i.get("itemType") == "Seed"}
        return stored | self._unused_seed_species(s, set(eco.CROPS) | set(self._usable_seeds(s))) \
            | self._enough_seeds(s)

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
            if held >= enough:
                out.add(sp)
        return out

    # ------------------------------------------------------------- seed silo
    async def silo_step(self, s) -> bool:
        if not self.use_seed_silo:
            return False
        silo = self._storage(s, SILO)
        if silo is None:
            if self._decor_in_bag(s, SILO):
                return await self._place_silo(s)
            return await self._buy_silo(s)
        stored = [i for i in silo.get("items") or [] if i.get("itemType") == "Seed"]
        back = self._silo_wanted_back(s, stored)
        if back:
            await go_home(self.client, self.gs)
            await asyncio.sleep(random.uniform(0.6, 1.4))
            for sp in back:
                await self.client.send_command({"type": "MoveItem", "from": SILO, "to": "inventory", "itemId": sp})
                await asyncio.sleep(random.uniform(0.4, 1.0))
            self._log(f"silo: took back {', '.join(back)} (Journal still wants them)")
            return True
        dead = self._dead_seeds(s)
        if not dead:
            return False
        # Species the silo already stores merge into their stack (no room
        # needed); new species only while there is room.
        in_silo = {i.get("species") for i in stored}
        merge = sorted(sp for sp in dead if sp in in_silo)
        room = int(silo.get("capacitySlots") or 0) - len(stored)
        moves = merge + sorted((sp for sp in dead if sp not in in_silo), key=lambda sp: dead[sp])[:max(0, room)]
        if not moves:
            return False
        await go_home(self.client, self.gs)
        await asyncio.sleep(random.uniform(0.6, 1.4))  # open the silo
        for sp in moves:
            await self.client.send_command({"type": "MoveItem", "from": "inventory", "to": SILO, "itemId": sp})
            await asyncio.sleep(random.uniform(0.4, 1.0))
        self._log(f"silo: stored {len(moves)} seed stack(s): {', '.join(moves)}")
        return True

    def _silo_wanted_back(self, s, stored) -> List[str]:
        """Stored seed species the Journal hunt wants again, as bag room allows."""
        if not (self.journal_first_active and self._journal_active(s)):
            return []
        free = INVENTORY_CAPACITY - len(s["items"]) - BAG_SLOTS_RESERVED
        goal = self._variant_goal(s)
        patches = set(self._rare_patches_missing(s))
        want = [i.get("species") for i in stored
                if i.get("species") in patches or goal - self._logged_crop_variants(s, i.get("species"))]
        return want[: max(0, free)]

    async def _buy_silo(self, s) -> bool:
        if time.time() - self._silo_tried_at < 600:
            return False
        if int(s["data"].get("magicDustCount") or 0) < SILO_DUST_PRICE:
            return False
        tool = s["shops"].get("tool") or {}
        if not any((e or {}).get("decorId") == SILO for e in tool.get("inventory") or []):
            return False
        self._silo_tried_at = time.time()
        stand = eco.STALLS["tool"]["stand"]
        seed_stand = eco.STALLS["seed"]["stand"]
        await teleport(self.client, self.gs, random.randint(*seed_stand["x"]), random.randint(*seed_stand["y"]))
        await walk_to(self.client, self.gs, random.randint(*stand["x"]), random.randint(*stand["y"]))
        await self._send({"scopePath": SCOPE, "type": "SetPlayerInteraction", "interaction": "tool"})
        await asyncio.sleep(random.uniform(1.2, 2.5))
        await self.client.send_command({"type": "PurchaseShopItem", "shop": "tool", "viewMode": "grid",
                                        "item": {"itemType": "Decor", "decorId": SILO}})
        await asyncio.sleep(random.uniform(0.8, 1.6))
        await self._send({"scopePath": SCOPE, "type": "SetPlayerInteraction", "interaction": None})
        self._log(f"silo: bought a Seed Silo for {SILO_DUST_PRICE:,} magic dust")
        await go_home(self.client, self.gs)
        return True

    async def _place_silo(self, s) -> bool:
        used = {int(t) for t, o in ((s["data"].get("garden") or {}).get("boardwalkTileObjects") or {}).items() if o}
        free = [i for i in range(BOARDWALK_TILES) if i not in used and i not in self._silo_bad_tiles]
        if not free:
            return False
        if self._silo_last_place is not None:
            # Last attempt didn't stick (silo still in the bag): skip that tile.
            if time.time() - self._silo_last_place[1] < 20:
                return False
            self._silo_bad_tiles.add(self._silo_last_place[0])
            free = [i for i in free if i != self._silo_last_place[0]] or free
        tile = free[0]
        await go_home(self.client, self.gs)
        item = next(i for i in s["items"] if i.get("itemType") == "Decor" and i.get("decorId") == SILO)
        await self._select(s, item.get("id") or SILO)
        await self.client.send_command({"type": "PlaceDecor", "tileType": "Boardwalk",
                                        "localTileIndex": tile, "decorId": SILO, "rotation": 0})
        self._silo_last_place = (tile, time.time())
        self._log(f"silo: placing the Seed Silo on boardwalk tile {tile}")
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
        originals = (self._original_pets or set()) | self._hatch_booster_ids(s)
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
