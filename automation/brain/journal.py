"""Journal: log every crop and pet variant the account comes across.

The in-game Journal records, per species, each "variant" seen: every mutation
on a crop or pet, "Normal" (no mutations) and "Max Weight" (max size), plus
each ability a pet species has shown. The real client logs an item with
LogItem {target}; targets (from the client's own schema, build 2071):

    {"kind": "growSlot", "slot": tile, "slotsIndex": slotId}   crop on a plant
    {"kind": "petSlot", "petId": id}                            active pet
    {"kind": "inventoryItem", "itemId": id}                     crop/pet in the bag

The sell screen asks "Capture X before you sell it?" for unlogged crops; the
brain does that before every sale, photographs garden crops and pets with new
variants, grows one of every seed species it has never logged, and prefers
eggs whose pets are missing from the Journal.
"""

from .common import *  # noqa: F401,F403


WEATHER_VARIANTS = {"Wet", "Chilled", "Frozen", "Dawnlit", "Ambershine"}
CHARGED_VARIANTS = set(eco.CHARGED_FROM)
# Species missing nothing but charged variants get at most this many tiles at
# a time. Those variants trickle in (two potions per event shop, a binder ring,
# one Thundercharge per five minutes), so growing all of them at once would
# only take tiles from the money crops that fund the Journal.
CHARGED_ONLY_TILES = 16
# Rare patch forms: tiles per patch species, and how many species at once.
PATCH_TILES = 3
PATCH_SPECIES = 4
TEAM_STAY_BONUS = 1.1  # how much better a pet must be to take a team slot
# A planted patch shows at once whether it rolled the rare form, so a cheap one
# is dug up and planted again until RARE_WAITING rare crops wait for variants
# (RARE_WAITING_MAX when a missing variant fits none of those).
RARE_WAITING = 3
RARE_WAITING_MAX = 6
REROLL_SEED_PRICE = 10_000
REROLL_SEED_RESERVE = 50


class JournalMixin:
    # ------------------------------------------------------------ reading
    @staticmethod
    def _journal(s) -> dict:
        return s["data"].get("journal") or {}

    def _logged_crop_variants(self, s, species) -> set:
        entry = (self._journal(s).get("produce") or {}).get(species) or {}
        return {v.get("variant") for v in entry.get("variantsLogged") or []}

    def _logged_pet(self, s, species):
        entry = (self._journal(s).get("pets") or {}).get(species) or {}
        return (
            {v.get("variant") for v in entry.get("variantsLogged") or []},
            {a.get("ability") for a in entry.get("abilitiesLogged") or []},
        )

    @staticmethod
    def _variants_of(mutations, at_max: bool) -> List[str]:
        out = list(mutations or [])
        if not out:
            out.append("Normal")
        if at_max:
            out.append("Max Weight")
        return out

    def _crop_new(self, s, species, size, mutations) -> List[str]:
        logged = self._logged_crop_variants(s, species)
        try:
            at_max = float(size) >= 100
        except (TypeError, ValueError):
            at_max = False
        return [v for v in self._variants_of(mutations, at_max) if v not in logged
                and (species, v) not in self._journal_pending]

    def _pet_new(self, s, pet) -> List[str]:
        species = pet.get("petSpecies")
        variants, abilities = self._logged_pet(s, species)
        max_scale = (eco.PETS.get(species) or {}).get("maxScale", 99)
        at_max = float(pet.get("targetScale") or 0) >= max_scale
        new = [v for v in self._variants_of(pet.get("mutations"), at_max) if v not in variants]
        new += [f"ability:{a}" for a in pet.get("abilities") or [] if a not in abilities]
        return [v for v in new if (species, v) not in self._journal_pending]

    def _has_camera(self, s) -> bool:
        """LogItem needs the Camera. It isn't sold anywhere: an NPC brings it
        (see camera_step), so until then only the Camera errand runs."""
        inv = s["data"].get("inventory") or {}
        return any(i.get("toolId") == "Camera" for i in s["items"]) or any(
            t.get("id") == "Camera" for t in inv.get("toolRing") or [])

    def _my_npc_visit(self, s) -> Optional[dict]:
        visits = (self.gs.get_full_state() or {}).get("child", {}).get("data", {}).get("npcVisits") or {}
        me = self.gs.get_player_id()
        for v in (visits.values() if isinstance(visits, dict) else visits):
            if isinstance(v, dict) and v.get("forUserId") == me:
                return v
        return None

    async def camera_step(self, s) -> bool:
        """Get the Camera the way the game hands it out: trying to harvest a
        crop with a variant the Journal lacks, with no Camera, summons an NPC
        (RequestNpcVisit, trigger "harvest") who offers one; accept the gift."""
        if not self.journal_enabled or self._has_camera(s):
            return False
        visit = self._my_npc_visit(s)
        if visit:
            if (visit.get("phase") == "offering" and visit.get("bringsCamera")
                    and not visit.get("gaveCamera") and not self._camera_accepted):
                await asyncio.sleep(random.uniform(1.0, 2.5))  # read the offer
                await self.client.send_command({"type": "AcceptNpcVisitGift"})
                self._camera_accepted = True
                self._log(f"journal: accepted the Camera from {visit.get('npcId', 'a visitor')}")
                return True
            return False  # visitor on the way; wait for the offer
        self._camera_accepted = False
        if time.time() - self._camera_asked_at < 300:
            return False
        for tile_id, obj in s["garden"].items():
            if (obj or {}).get("objectType") != "plant":
                continue
            for sl in obj.get("slots") or []:
                if not sl or s["now"] < sl.get("endTime", 0) or sl.get("locked"):
                    continue
                if not self._crop_new(s, sl.get("species"), sl.get("size", 50), sl.get("mutations")):
                    continue
                if not await walk_to_tile(self.client, self.gs, int(tile_id)):
                    return False
                await self.client.send_command({"type": "RequestNpcVisit", "trigger": {
                    "kind": "harvest", "crop": sl.get("species"), "mutations": list(sl.get("mutations") or [])}})
                self._camera_asked_at = time.time()
                self._log(f"journal: no Camera yet, a visitor is bringing one (asked at a {sl.get('species')})")
                return True
        return False

    def _journal_active(self, s) -> bool:
        return self.journal_enabled and self._has_camera(s)

    def _journal_wanted_species(self, s) -> set:
        """Seed species we hold but have never logged at all (one-time: once a
        species is in the Journal it is never grown for the Journal again)."""
        if not self._journal_active(s):
            return set()
        produce = self._journal(s).get("produce") or {}
        return {sp for sp in self._usable_seeds(s) if sp not in produce}

    # Anthony's order: species with no entry at all first, then variants, the
    # hardest first in both. Hardest variant first here (potion stock, stamp
    # odds, then weather that comes by itself).
    VARIANT_DIFFICULTY = ("Ambercharged", "Rainbow", "Dawncharged", "Gold", "Max Weight", "Thundercharged",
                          "Ambershine", "Dawnlit", "Thunderstruck", "Frozen", "Wet", "Chilled", "Normal")

    def _variant_rank(self, s, species) -> tuple:
        """Sort key: the species missing the hardest variants comes first."""
        logged = self._logged_crop_variants(s, species)
        missing = [i for i, v in enumerate(self.VARIANT_DIFFICULTY) if v not in logged]
        return (*missing, len(self.VARIANT_DIFFICULTY))

    def _logs_new_species(self, s, key: str) -> bool:
        """This seed or egg can still log a crop or pet with no entry at all
        (a patch seed counts while its rare form was never logged)."""
        if not (self.journal_first_active and self._journal_active(s)):
            return False
        journal = self._journal(s)
        if key in eco.EGGS:
            logged = journal.get("pets") or {}
            return any(p not in logged for p in eco.EGGS[key].get("weights") or {})
        logged = journal.get("produce") or {}
        return key in eco.CROPS and (key not in logged or eco.RARE_PATCH.get(key, key) not in logged)

    def _variant_hunt_species(self, s, any_focus: bool = False) -> set:
        """Journal-first: logged species whose seeds we hold but that still
        lack a variant the team can produce (Normal, plus Gold/Rainbow when a
        granter of that kind is on the team). One tile each is grown and its
        crop held until stamped, so the stamp gets logged."""
        if not ((any_focus or self.journal_first_active) and self._journal_active(s)):
            return set()
        # Weather (Rain, Snow, Dawn, Amber Moon) mutates any crop sitting in
        # the garden, so those variants are worth a held tile too.
        goal = self._variant_goal(s)
        produce = self._journal(s).get("produce") or {}
        hunt, charged_only = set(), []
        for sp in self._usable_seeds(s):
            missing = goal - self._logged_crop_variants(s, sp) if sp in produce else set()
            if missing - CHARGED_VARIANTS:
                hunt.add(sp)
            elif missing:
                charged_only.append((sp, self._variant_rank(s, sp)))
        growing = {(o or {}).get("species") for o in s["garden"].values()}
        # Planted with the last seed (Holly): its crops wait for weather and
        # stamps too. A money crop without seeds keeps earning instead.
        for sp in growing & set(produce) & set(eco.CROPS) - set(self._usable_seeds(s)):
            if eco.base_price(sp) < self.hold_min_base and goal - self._logged_crop_variants(s, sp) - CHARGED_VARIANTS:
                hunt.add(sp)
        # What already grows keeps its tile; then the hardest variants.
        charged_only.sort(key=lambda c: (c[0] not in growing, not eco.leaving_soon(c[0], s["now"]), c[1], c[0]))
        return hunt | {sp for sp, _ in charged_only[:CHARGED_ONLY_TILES]}

    def _rare_patches_missing(self, s, any_focus: bool = False) -> List[str]:
        """Patch species whose rare form still lacks a Journal entry: never
        logged first, then the ones about to leave the shop, then whichever is
        closest to the guaranteed pull. One rare crop can't carry every
        variant, so the rolling goes on after the first one."""
        if not ((any_focus or self.journal_first_active) and self._journal_active(s)):
            return []
        goal = self._variant_goal(s)
        produce = self._journal(s).get("produce") or {}
        pity = (s["data"].get("pityCounters") or {}).get("growSlot") or {}

        def misses(sp):
            return ((pity.get(sp) or {}).get("species") or {}).get(eco.RARE_PATCH[sp]) or 0
        out = [sp for sp, rare in eco.RARE_PATCH.items()
               if sp in produce and goal - self._logged_crop_variants(s, rare)]
        return sorted(out, key=lambda sp: (eco.RARE_PATCH[sp] in produce, not eco.leaving_soon(sp, s["now"]),
                                           -misses(sp), sp))

    def _patch_hunt(self, s, any_focus: bool = False) -> List[str]:
        """Patch species to grow several tiles of right now, for the rare form."""
        seeds = self._usable_seeds(s)
        return [sp for sp in self._rare_patches_missing(s, any_focus)
                if sp in seeds and (any_focus or not self._enough_rares(s, sp))][:PATCH_SPECIES]

    def _enough_rares(self, s, species) -> bool:
        """Enough rare crops of this patch are waiting to log what is missing."""
        rare = eco.RARE_PATCH[species]
        waiting = [sl.get("mutations") or [] for o in s["garden"].values() for sl in (o or {}).get("slots") or []
                   if sl and sl.get("species") == rare and self._rare_kept(s, sl)]
        if len(waiting) < RARE_WAITING or len(waiting) >= RARE_WAITING_MAX:
            return len(waiting) >= RARE_WAITING_MAX
        missing = (self._variant_goal(s) - self._logged_crop_variants(s, rare)) & set(eco.MUTATIONS)
        return all(any(eco.can_gain(muts, v) for muts in waiting) for v in missing)

    def _reroll_candidates(self, s) -> List[int]:
        """Cheap patch plants that came up without the rare form."""
        seeds, rings = self._usable_seeds(s), self._binder_rings(s)
        hunt, out = self._variant_hunt_species(s), []
        for sp in self._patch_hunt(s):
            if (eco.CROPS.get(sp) or {}).get("seedPrice", 0) > REROLL_SEED_PRICE or seeds[sp] <= REROLL_SEED_RESERVE:
                continue
            tiles = []
            for tile_id, obj in s["garden"].items():
                slots = [x for x in (obj or {}).get("slots") or [] if x]
                if (obj or {}).get("species") != sp or not slots or int(tile_id) in rings or self._holds_rare(s, obj):
                    continue  # no slots: the server hasn't shown the roll yet
                if any(x.get("locked") or eco.has_growth_mutation(x.get("mutations")) for x in slots):
                    continue
                tiles.append((min(x.get("endTime", 0) for x in slots), int(tile_id)))
            tiles.sort()
            if sp in hunt:
                tiles = tiles[1:]  # the oldest one grows on for the plain form's own variants
            out += [t for _, t in tiles][: seeds[sp] - REROLL_SEED_RESERVE]
        return out[: self.upgrade_per_tick]

    def _rare_kept(self, s, slot) -> bool:
        """A rare patch crop that can still pick up a variant its species
        lacks. There is no seed for it, so it stays on the plant until then."""
        species = (slot or {}).get("species")
        return species in eco.RARE_FORMS and self.journal_first_active and self._journal_active(s) \
            and self._can_still_log(s, species, slot.get("mutations") or [])

    def _holds_rare(self, s, obj) -> bool:
        return any(self._rare_kept(s, sl) for sl in (obj or {}).get("slots") or [])

    def _patch_tiles(self, s, species) -> int:
        """Tiles rolling for the rare form (one held for a rare crop isn't)."""
        return sum(1 for o in s["garden"].values()
                   if (o or {}).get("species") == species and not self._holds_rare(s, o))

    def _variant_goal(self, s) -> set:
        """Crop variants a held tile can still pick up: Normal, whatever the
        team's stamping pets grant, and the weather mutations."""
        goal = {"Normal"} | self._team_variants(s) | WEATHER_VARIANTS
        # Crop Size Boost pets grow held crops toward size 100 (Max Weight).
        if any(a.startswith("ProduceScaleBoost") or a == "SnowyCropSizeBoost"
               for p in s["pets"] for a in (p or {}).get("abilities") or []):
            goal.add("Max Weight")
        if self.journal_potions:
            goal |= CHARGED_VARIANTS  # each has a potion in its event shop
        else:
            goal |= set(self._binder_rings(s, any_focus=True).values())
            if self._thunder_pet(s):
                goal.add("Thundercharged")
        return goal

    @staticmethod
    def _team_variants(s) -> set:
        """Crop variants the active team's stamping pets can grant."""
        out = set()
        for p in s["pets"]:
            for a in (p or {}).get("abilities") or []:
                if a in eco.VARIANT_GRANTERS:
                    out.add(eco.VARIANT_GRANTERS[a])
        return out

    def _missing_variant_counts(self, s, landable: bool = False) -> Dict[str, int]:
        """variant -> how many logged species we hold seeds for still lack it.

        landable (the team picker): skip a (species, variant) when the species
        is growing and every one of its grow slots already carries a mutation
        of that variant's group - a crop holds one mutation per group, so a
        stamp can't land there (e.g. Thunderstruck on Frozen Beet and
        Lavender). Species not planted yet still count. Gold doesn't count for
        a species that is rolling: that finds it without a team slot."""
        produce = self._journal(s).get("produce") or {}
        slots: Dict[str, List[dict]] = {}
        if landable:
            for obj in s["garden"].values():
                if (obj or {}).get("objectType") != "plant":
                    continue
                for sl in obj.get("slots") or []:
                    if sl and sl.get("species"):
                        slots.setdefault(sl["species"], []).append(sl)
        rolling = self._variant_rolls(s) if landable else {}
        counts: Dict[str, int] = {}
        for sp in self._usable_seeds(s):
            if sp not in produce:
                continue
            logged = self._logged_crop_variants(s, sp) | ({"Gold"} if sp in rolling else set())
            for v in set(eco.VARIANT_GRANTERS.values()) - logged:
                group = (eco.MUTATIONS.get(v) or {}).get("group")
                if landable and group and slots.get(sp) and all(
                        any((eco.MUTATIONS.get(m) or {}).get("group") == group for m in sl.get("mutations") or [])
                        for sl in slots[sp]):
                    continue
                counts[v] = counts.get(v, 0) + 1
        return counts

    def _journal_team(self, candidates: List[dict], counts: Dict[str, int], size: int,
                      current: Optional[set] = None, fixed: Optional[List[dict]] = None) -> List[dict]:
        """Greedy: each pick is the pet adding the most expected new variant
        stamps per minute at its strength now; a variant already covered by an
        earlier pick counts half, so the team spreads across variants. A pet on
        the team counts TEAM_STAY_BONUS more, so near ties swap nothing."""
        probs = {n: ((eco.GAME.get("abilities") or {}).get(n) or {}).get("baseProbability") or 0 for n in eco.VARIANT_GRANTERS}
        chosen, covered = [], {}
        for p in fixed or []:  # locked team pets: their stamps already count
            for a in p.get("abilities") or []:
                if a in eco.VARIANT_GRANTERS:
                    v = eco.VARIANT_GRANTERS[a]
                    covered[v] = covered.get(v, 0) + 1
        pool = list(candidates)
        while pool and len(chosen) < size:
            def gain(p):
                g = 0.0
                for a in p.get("abilities") or []:
                    v = eco.VARIANT_GRANTERS.get(a)
                    if v:
                        g += probs.get(a, 0) * counts.get(v, 0) * (0.5 ** covered.get(v, 0))
                g *= eco.pet_strength(p) / 100
                here = p.get("id") in (current or ())
                # Ties: keep who is already on the team, then the money score.
                return g * (TEAM_STAY_BONUS if here else 1) + (1e-6 if here else 0) + eco.pet_score(p) * 1e-12
            best = max(pool, key=gain)
            if gain(best) <= 0 and chosen:
                break
            pool.remove(best)
            chosen.append(best)
            for a in best.get("abilities") or []:
                if a in eco.VARIANT_GRANTERS:
                    v = eco.VARIANT_GRANTERS[a]
                    covered[v] = covered.get(v, 0) + 1
        return chosen

    def _stamp_wanted(self, s, species) -> bool:
        """A ripe crop of this species should wait for a Gold/Rainbow stamp."""
        if species not in self._variant_hunt_species(s):
            return False
        return bool((self._variant_goal(s) - {"Normal"}) - self._logged_crop_variants(s, species))

    def _can_still_log(self, s, species, mutations) -> bool:
        """This very crop can still pick up a variant its species lacks. A
        Frozen crop never turns Thunderstruck, so holding it for that would
        block the tile for good."""
        missing = (self._variant_goal(s) - {"Normal"}) - self._logged_crop_variants(s, species)
        return any(v == "Max Weight" or eco.can_gain(mutations, v) for v in missing)

    # ------------------------------------------------------------ potions
    def _potion_targets(self, s) -> List[Tuple[str, str, int, int]]:
        """(toolId, mutation, tile, slot index): one held potion per crop
        species still missing that variant, on a crop with no mutation of
        the same group (so nothing gets combined or replaced)."""
        held = {i.get("toolId"): int(i.get("quantity", 1)) for i in s["items"]
                if i.get("itemType") == "Tool" and i.get("toolId") in eco.POTION_MUTATIONS}
        if not held:
            return []
        now = time.time()
        self._potion_pending = {k: t for k, t in self._potion_pending.items() if now - t < 900}
        out, used, dosed = [], {}, set()  # dosed: (tile, slot) given a potion this pass
        # Potions are few: rare patch crops first (no seed to regrow them),
        # then species about to leave the shop.
        tiles = sorted(s["garden"].items(), key=lambda t: (
            not self._holds_rare(s, t[1]), not eco.leaving_soon((t[1] or {}).get("species"), s["now"])))
        for tool, mutation in eco.POTION_MUTATIONS.items():
            if held.get(tool, 0) <= 0:
                continue
            group = (eco.MUTATIONS.get(mutation) or {}).get("group")
            done_species = set()
            for tile_id, obj in tiles:
                if (obj or {}).get("objectType") != "plant":
                    continue
                for idx, sl in enumerate(obj.get("slots") or []):
                    if not sl or used.get(tool, 0) >= held[tool]:
                        continue
                    if s["now"] < sl.get("endTime", 0):
                        continue  # the server only takes potions on ripe crops
                    sp = sl.get("species")
                    if sp in done_species or (sp, mutation) in self._potion_pending:
                        continue
                    if (int(tile_id), idx) in dosed:
                        continue
                    if mutation in self._logged_crop_variants(s, sp):
                        continue
                    muts = sl.get("mutations") or []
                    source = eco.CHARGED_FROM.get(mutation)
                    if source and sp in eco.RARE_FORMS and source not in self._logged_crop_variants(s, sp):
                        continue  # one rare crop can log the source first, then this
                    # Never combine or overwrite, except a charged variant
                    # landing on its own source (Dawnbound on Dawnlit).
                    if any((eco.MUTATIONS.get(m) or {}).get("group") == group
                           and m != eco.CHARGED_FROM.get(mutation) for m in muts):
                        continue
                    # The server addresses a crop by its slotId, not list position.
                    out.append((tool, mutation, int(tile_id), sl.get("slotId", idx)))
                    dosed.add((int(tile_id), idx))
                    used[tool] = used.get(tool, 0) + 1
                    done_species.add(sp)
        return out + self._charge_feed(s, tiles, held, used, dosed)

    def _charge_sources(self, s) -> Dict[str, str]:
        """Source mutation -> charged variant something in the garden can turn
        it into: a binder on its ring, or the ThunderWolf anywhere."""
        out = {eco.CHARGED_FROM[v]: v for v in set(self._binder_rings(s).values())}
        wolf = self._thunder_pet(s)
        if self.journal_first_active and wolf and self._wolf_ready(s, wolf[0]):
            out["Thunderstruck"] = "Thundercharged"
        return out

    def _charge_feed(self, s, tiles, held, used, dosed) -> List[Tuple[str, str, int, int]]:
        """Potions left over once every first entry had its turn: Dawnlit,
        Amberlit and Thunderstruck crops are what the binders and the
        ThunderWolf charge, so one ripe crop per species still missing the
        charged variant gets its source mutation. Continues used and dosed."""
        out, sources, rings = [], self._charge_sources(s), self._binder_rings(s)
        seeds, goal = self._usable_seeds(s), self._variant_goal(s)
        for tool, source in eco.POTION_MUTATIONS.items():
            charged = sources.get(source)
            if not charged or used.get(tool, 0) >= held.get(tool, 0):
                continue
            lunar = charged != "Thundercharged"
            here = [(int(t), o) for t, o in tiles if (o or {}).get("objectType") == "plant"
                    and (not lunar or rings.get(int(t)) == charged)]
            # A crop that already carries either one only has to wait.
            done = {sl.get("species") for _, o in here for sl in o.get("slots") or []
                    if sl and {source, charged} & set(sl.get("mutations") or [])}
            group = (eco.MUTATIONS.get(source) or {}).get("group")
            for tile, obj in here:
                for idx, sl in enumerate(obj.get("slots") or []):
                    if used.get(tool, 0) >= held[tool]:
                        break
                    if not sl or s["now"] < sl.get("endTime", 0) or sl.get("locked") or sl.get("preserved"):
                        continue
                    sp, muts = sl.get("species"), sl.get("mutations") or []
                    logged = self._logged_crop_variants(s, sp)
                    if sp in done or (tile, idx) in dosed or (sp, source) in self._potion_pending \
                            or source not in logged or charged in logged:
                        continue
                    if any((eco.MUTATIONS.get(m) or {}).get("group") == group for m in muts):
                        continue
                    # No seed to grow another: its other variants of this group
                    # come first, because this one takes their place for good.
                    if sp not in seeds and any((eco.MUTATIONS.get(v) or {}).get("group") == group
                                               and v not in eco.CHARGED_FROM for v in goal - logged):
                        continue
                    out.append((tool, source, tile, sl.get("slotId", idx)))
                    dosed.add((tile, idx))
                    used[tool] = used.get(tool, 0) + 1
                    done.add(sp)
        return out

    def _potions_wanted(self, s, tool: str) -> int:
        """How many more of a potion the Journal could use."""
        mutation = eco.POTION_MUTATIONS.get(tool)
        if not mutation or not self.journal_first_active:
            return 0
        produce = self._journal(s).get("produce") or {}
        missing = sum(1 for sp in produce if mutation not in self._logged_crop_variants(s, sp))
        charged = self._charge_sources(s).get(mutation)
        if charged:  # one more for each species it can get charged on
            missing += sum(1 for sp in produce if charged not in self._logged_crop_variants(s, sp))
        held = sum(int(i.get("quantity", 1)) for i in s["items"] if i.get("toolId") == tool)
        return max(0, missing - held)

    async def potion_step(self, s) -> bool:
        if not (self.journal_potions and self._journal_active(s)):
            return False
        targets = self._potion_targets(s)
        if not targets:
            return False
        slot_index = self.gs.get_user_slot_index()
        here = current_position(self.gs)
        targets.sort(key=lambda t: distance(here, tile_to_server(t[2], slot_index)) if here else t[2])
        applied = []
        for tool, mutation, tile, idx in targets[: random.randint(3, 6)]:
            if not await walk_to_tile(self.client, self.gs, tile):
                break
            await self._select(s, tool)
            await self.client.send_command({"type": "MutationPotion", "mutation": mutation,
                                            "tileObjectIdx": tile, "growSlotIdx": idx})
            sp = (s["garden"].get(str(tile)) or {}).get("species")
            self._potion_pending[(sp, mutation)] = time.time()
            applied.append(f"{sp} {mutation}")
            await asyncio.sleep(random.uniform(0.6, 1.3))
        if applied:
            self._log("journal potion: " + ", ".join(applied))
        return bool(applied)

    # ------------------------------------------------------------ targets
    def _journal_targets(self, s) -> List[Tuple[dict, str, List[str], Optional[int]]]:
        """(target, species, new variants, tile-or-None); one target per new
        (species, variant) so nothing is logged twice in a pass."""
        claimed = set()
        out = []

        def take(target, species, new, tile=None):
            fresh = [v for v in new if (species, v) not in claimed]
            if fresh:
                claimed.update((species, v) for v in fresh)
                out.append((target, species, fresh, tile))

        for it in s["items"]:
            if it.get("itemType") == "Produce" and it.get("id"):
                take({"kind": "inventoryItem", "itemId": it["id"]}, it.get("species"),
                     self._crop_new(s, it.get("species"), it.get("size", 50), it.get("mutations")))
            elif it.get("itemType") == "Pet" and it.get("id"):
                take({"kind": "inventoryItem", "itemId": it["id"]}, it.get("petSpecies"), self._pet_new(s, it))
        for p in s["pets"]:
            if p and p.get("id"):
                take({"kind": "petSlot", "petId": p["id"]}, p.get("petSpecies"), self._pet_new(s, p))
        for tile_id, obj in s["garden"].items():
            if (obj or {}).get("objectType") != "plant":
                continue
            for idx, sl in enumerate(obj.get("slots") or []):
                if not sl or s["now"] < sl.get("endTime", 0):
                    continue
                take({"kind": "growSlot", "slot": int(tile_id), "slotsIndex": sl.get("slotId", idx)},
                     sl.get("species"), self._crop_new(s, sl.get("species"), sl.get("size", 50), sl.get("mutations")),
                     int(tile_id))
        return out

    # ------------------------------------------------------------ action
    async def journal_step(self, s) -> bool:
        if not self._journal_active(s):
            return False
        # Forget pending entries the server has now recorded.
        self._journal_pending = {
            (sp, v) for sp, v in self._journal_pending
            if not (v in self._logged_crop_variants(s, sp)
                    or v in self._logged_pet(s, sp)[0]
                    or (v.startswith("ability:") and v[8:] in self._logged_pet(s, sp)[1]))
        }
        targets = self._journal_targets(s)
        if not targets:
            return False
        # Hold the Camera and take the photo, like the real client, then log.
        await self._select(s, "Camera")
        await self._send({"scopePath": SCOPE, "type": "TakePhoto"})
        await asyncio.sleep(random.uniform(0.3, 0.8))
        # Bag and pets first (no walking), then garden crops nearest-first.
        slot_index = self.gs.get_user_slot_index()
        here = current_position(self.gs)
        targets.sort(key=lambda t: (t[3] is not None,
                                    distance(here, tile_to_server(t[3], slot_index)) if (t[3] is not None and here) else 0))
        logged = []
        for target, species, new, tile in targets[: random.randint(4, 8)]:
            if tile is not None and not await walk_to_tile(self.client, self.gs, tile):
                break
            await self.client.send_command({"type": "LogItem", "target": target})
            self._journal_pending.update((species, v) for v in new)
            logged.append(f"{species} ({', '.join(v.replace('ability:', '') for v in new)})")
            await asyncio.sleep(random.uniform(0.4, 1.0))
        if logged:
            self._log("journal: " + "; ".join(logged))
        return bool(logged)
