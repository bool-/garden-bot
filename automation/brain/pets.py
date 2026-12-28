"""Pet care: keep every pet fed, put the best pets on the team, sell the rest."""

from .common import *  # noqa: F401,F403
from .common import _now_ms  # noqa: F401

TEAM_HOLD_S = 3600  # a pet the Journal swapped in keeps its slot this long


class PetsMixin:
    # ------------------------------------------------------------------ pets
    async def care_for_pets(self, s) -> bool:
        plan = self._food_plan(s)
        for pet in s["pets"]:
            if not pet:
                continue
            species = pet.get("petSpecies")
            info = eco.PETS.get(species)
            if not info:
                continue
            cap = info["hungerCap"]
            hunger = float(pet.get("hunger") or 0)
            deficit = cap - hunger
            starving = hunger < cap * 0.2
            # Hysteresis: wait until the bar drops below `feed_below`, then
            # feed back up to full in one burst. Topping up a crop at a time
            # at the threshold is as spammy as topping up near full.
            if hunger < cap * self.feed_below:
                self._topping_up.add(pet["id"])
            topping = pet["id"] in self._topping_up
            if not starving and not topping:
                continue
            diet = set(info["diet"])

            # 1) food already in the bag
            options = []
            for it in self._produce(s):
                if it.get("species") in diet:
                    v = eco.crop_value(it["species"], it.get("size", 50), it.get("mutations"))
                    options.append((v, "inv", it, eco.has_growth_mutation(it.get("mutations"))))
            # 2) ripe diet crops in the garden (cheap ones only; never stamped ones)
            #    A harvest needs a free bag slot, or the server rejects it.
            bag_full = self._bag_used(s) >= INVENTORY_CAPACITY
            for tile_id, obj in ({} if bag_full else s["garden"]).items():
                if (obj or {}).get("objectType") != "plant":
                    continue
                for idx, sl in enumerate(obj.get("slots") or []):
                    if not sl or sl.get("species") not in diet or s["now"] < sl.get("endTime", 0):
                        continue
                    if (int(tile_id), idx) in self._pending_harvest:
                        continue
                    v = eco.crop_value(sl["species"], sl.get("size", 50), sl.get("mutations"))
                    options.append((v, "garden", (int(tile_id), idx), eco.has_growth_mutation(sl.get("mutations"))))

            # Never feed a Gold/Rainbow-stamped crop (that is money). Otherwise
            # avoid feeding something worth far more than a full bar, unless
            # the pet is starving: an empty bar switches its abilities off.
            options = [o for o in options if not o[3]]
            if not starving:
                options = [o for o in options if o[0] <= max(cap * 2, 1)]
            if not options:
                continue
            fitting = [o for o in options if o[0] <= deficit]
            if not fitting:
                self._topping_up.discard(pet["id"])  # as full as this food gets it
            if fitting:
                choice = max(fitting, key=lambda o: o[0])
            elif starving:
                choice = min(options, key=lambda o: o[0])
            else:
                continue

            value, where, ref, _stamped = choice
            if where == "inv":
                await self._select(s, ref["id"])
                crop_id = ref["id"]
            else:
                crop_id = await self._harvest_slot(s, *ref)
                if not crop_id:
                    return False
                await asyncio.sleep(random.uniform(0.6, 1.4))
            await self.client.send_command(
                {"type": "FeedPet", "petItemId": pet["id"], "cropItemId": crop_id},
                **({"successorItemId": nxt} if (nxt := self._next_item_id(s, crop_id)) else {}),
            )
            self._log(f"fed {species} ({int(hunger)}/{cap}) with {ref['species'] if where == 'inv' else 'fresh ' + plan.get(pet['id'], 'crop')} worth {value:,}")
            await asyncio.sleep(random.uniform(0.8, 2.0))
            return True
        return False

    # ------------------------------------------------------------------ pets
    def _inventory_pets(self, s) -> List[dict]:
        return [i for i in s["items"] if i.get("itemType") == "Pet" and i.get("id") not in s["locked"]]

    def _amber_pet(self, s) -> Optional[dict]:
        """The best pet we hold that turns crops Ambershine, while a crop is
        still missing Ambercharged (which only grows out of Ambershine)."""
        if not (self.journal_first_active and self._journal_active(s)):
            return None
        produce = self._journal(s).get("produce") or {}
        if all("Ambercharged" in self._logged_crop_variants(s, sp) for sp in produce):
            return None
        pets = [p for p in list(s["pets"]) + self._inventory_pets(s) if p and p.get("id") not in s["locked"]
                and "AmberlitGranter" in (p.get("abilities") or [])]
        return max(pets, key=eco.pet_score) if pets else None

    def _amber_pet_wanted(self, s) -> Optional[dict]:
        """That pet, once a Moonbinder has crops next to it to charge. It never
        takes the only slot we may change."""
        if self.rainbow_team or sum(1 for p in s["pets"] if p and p.get("id") not in s["locked"]) < 2:
            return None
        ring = [t for t, v in self._binder_rings(s).items() if v == "Ambercharged"]
        if not ring or not (self._ring_needs(s, "Ambercharged") or any(self._ring_species_wanted(s, t) for t in ring)):
            return None
        return self._amber_pet(s)

    def _team_plan(self, s) -> Tuple[List[dict], List[dict]]:
        """(bag pets the team step will field, team pets they replace), best
        swap first. The one place that decides team swaps: improve_team_step
        executes it and _bench_plan labels from it. Favorited team pets are
        pinned and never part of it."""
        active = [p for p in s["pets"] if p and p.get("id") not in s["locked"]]
        bag = self._inventory_pets(s)
        if not active or not bag:
            return [], []
        rainbow = []
        if self.rainbow_team:
            # The best Rainbow granters take the slots first; what follows
            # only decides the slots they leave over.
            current = {p["id"] for p in active}
            rainbow = [p for p in active + bag if "RainbowGranter" in (p.get("abilities") or [])]
            rainbow.sort(key=lambda p: (-eco.pet_score(p), p["id"] not in current))
            rainbow = rainbow[: len(active)]
            chosen = {p["id"] for p in rainbow}
            incoming = [p for p in rainbow if p["id"] not in current]
            if incoming:
                outgoing = sorted((p for p in active if p["id"] not in chosen), key=eco.pet_score)
                return incoming, outgoing[: len(incoming)]
            active = [p for p in active if p["id"] not in chosen]
            bag = [p for p in bag if p["id"] not in chosen]
            if not active or not bag:
                return [], []
        if self.journal_first_active and self._journal_active(s):
            # Journal-first: field the stamping pets that log the most variants
            # (only stamps that can still land on a crop count).
            counts = self._missing_variant_counts(s, landable=True)
            locked_active = [p for p in s["pets"] if p and p.get("id") in s["locked"]] + rainbow
            amber = self._amber_pet_wanted(s)
            first = [amber] if amber else []
            pool = [p for p in active + bag if p not in first]
            want = first + self._journal_team(pool, counts, len(active) - len(first), {p["id"] for p in active},
                                              locked_active + first)
            want_ids = {p["id"] for p in want}
            bag_ids = {p["id"] for p in bag}
            incoming = [p for p in want if p["id"] in bag_ids]
            outgoing = sorted((p for p in active if p["id"] not in want_ids), key=eco.pet_score)
            # What the garden still needs changes with every harvest: a pet that
            # just came in stays a while, unless a Moonbinder needs its slot.
            if not any(p["id"] in bag_ids for p in first):
                outgoing = [p for p in outgoing
                            if time.time() - self._team_joined.get(p["id"], 0.0) >= TEAM_HOLD_S]
            n = min(len(incoming), len(outgoing))
            return incoming[:n], outgoing[:n]
        # Profit: the best bag pet replaces the worst unpinned team pet while
        # it is better by more than 5%.
        team = sorted(active, key=eco.pet_score)
        pool = sorted(bag, key=eco.pet_score, reverse=True)
        incoming, outgoing = [], []
        while pool and team and eco.pet_score(pool[0]) > eco.pet_score(team[0]) * 1.05:
            new, old = pool.pop(0), team.pop(0)
            incoming.append(new)
            outgoing.append(old)
            team.append(new)
            team.sort(key=eco.pet_score)
        return incoming, outgoing

    async def improve_team_step(self, s) -> bool:
        """Swap a better pet from the bag into the active team."""
        if self._thunder_errand:
            return False  # the wolf is cooling down in a slot it gives back
        incoming, outgoing = self._team_plan(s)
        if not incoming or not outgoing:
            return False
        new, old = incoming[0], outgoing[0]
        await self.client.send_command({"type": "SwapPet", "petSlotId": old["id"], "petInventoryId": new["id"]})
        self._team_joined = {new["id"]: time.time(), **{k: t for k, t in self._team_joined.items()
                                                       if k != new["id"] and time.time() - t < TEAM_HOLD_S}}
        mode = " (journal)" if self.journal_first_active and self._journal_active(s) else ""
        self._log(f"team{mode}: swapped in {self._pet_label(new)} for {self._pet_label(old)}")
        await asyncio.sleep(random.uniform(1.0, 2.0))
        return True

    @staticmethod
    def _pet_label(p) -> str:
        muts = "/".join(p.get("mutations") or [])
        strength = eco.pet_max_strength(p.get("petSpecies"), p.get("targetScale"))
        return f"{(muts + ' ') if muts else ''}{p.get('petSpecies')} (size {float(p.get('targetScale') or 1):.2f}, max str {strength})"

    # ------------------------------------------------------------ keep policy
    # One map decides every bag pet's fate; selling, the hutch, the team step
    # and the UI all read it. First match wins:
    #   Locked in game > Swaps in next > Not in the Journal yet > Spare
    #   <stamp> granter > Going to the hutch > Kept, original pet > Sell.
    # Score alone never keeps a pet: a duplicate the team won't field is sold
    # however good it is (that is how the bag jammed at 100/100).
    SELL_REASON = "Sell on next trip"

    def _spare_granters(self, s, skip_ids) -> Dict[str, str]:
        """bag pet id -> 'Spare <variant> granter'. spare_granters_to_keep is
        per stamp: that many Gold granters and that many Rainbow granters,
        plus the best one for any other stamp the crop Journal still lacks."""
        missing = self._missing_variant_counts(s)
        by_variant: Dict[str, List[dict]] = {}
        for p in self._inventory_pets(s):
            if p["id"] in skip_ids:
                continue
            for a in p.get("abilities") or []:
                v = eco.VARIANT_GRANTERS.get(a)
                if v:
                    by_variant.setdefault(v, []).append(p)
        out: Dict[str, str] = {}
        for v in ["Gold", "Rainbow"] + sorted(set(by_variant) - {"Gold", "Rainbow"}):
            keep = self.spare_granters if v in ("Gold", "Rainbow") else (1 if missing.get(v, 0) > 0 else 0)
            pets = [p for p in by_variant.get(v, []) if p["id"] not in out]
            for p in sorted(pets, key=eco.pet_score, reverse=True)[: max(0, keep)]:
                out[p["id"]] = f"Spare {v} granter"
        return out

    def _bench_keep(self, s) -> Dict[str, str]:
        """Steps 2-4 of the keep policy: pets the hutch must not take."""
        out: Dict[str, str] = {pid: "Back on the team soon" for pid in self._displaced_ids()}
        incoming, _ = self._team_plan(s)
        for p in incoming:
            out[p["id"]] = "Swaps in next"
        if self._journal_active(s):
            for p in self._inventory_pets(s):
                if p["id"] not in out and self._pet_new(s, p):
                    out[p["id"]] = "Not in the Journal yet"
        amber = self._amber_pet(s)
        if amber and amber["id"] not in {p["id"] for p in s["pets"] if p}:
            out.setdefault(amber["id"], "Charges crops next to a Moonbinder")
        out.update(self._spare_granters(s, set(out)))
        boosters = self._hatch_booster_ids(s)
        for p in self._inventory_pets(s):
            if p["id"] in boosters:
                out.setdefault(p["id"], "Hatch booster")
        return out

    def _bench_keep_ids(self, s) -> set:
        return set(self._bench_keep(s))

    def _bench_plan(self, s) -> Dict[str, str]:
        """bag pet id -> what happens to it (see the keep policy above)."""
        plan: Dict[str, str] = {}
        for i in s["items"]:
            if i.get("itemType") == "Pet" and i.get("id") in s["locked"]:
                plan[i["id"]] = "Locked in game"
        keep = self._bench_keep(s)
        plan.update(keep)
        for pid in self._hutch_reserved(s, skip_ids=frozenset(keep)):
            plan.setdefault(pid, "Going to the hutch")
        originals = self._original_pets or set()
        for p in self._inventory_pets(s):
            if p["id"] in plan:
                continue
            if not self.sell_original_pets and p["id"] in originals:
                plan[p["id"]] = "Kept, original pet"
            else:
                plan[p["id"]] = self.SELL_REASON
        return plan

    def _pets_to_sell(self, s) -> List[dict]:
        plan = self._bench_plan(s)
        return [p for p in self._inventory_pets(s) if plan.get(p["id"]) == self.SELL_REASON]

    async def sell_pets_step(self, s) -> bool:
        sell = self._pets_to_sell(s)
        free = INVENTORY_CAPACITY - self._bag_used(s)
        # Sell in batches, but never let pets eat the slots kept for harvests.
        if not sell or (len(sell) < self.sell_pets_at and free > BAG_SLOTS_RESERVED):
            return False
        stand = eco.STALLS["sellPet"]["stand"]
        crop_stand = eco.STALLS["sellCrops"]["stand"]
        await teleport(self.client, self.gs, random.randint(*crop_stand["x"]), random.randint(*crop_stand["y"]))
        await walk_to(self.client, self.gs, random.randint(*stand["x"]), random.randint(*stand["y"]))
        await asyncio.sleep(random.uniform(0.5, 1.2))
        for p in sell:
            await self._select(s, p["id"])
            await self.client.send_command({"type": "SellPet", "itemId": p["id"]})
            await asyncio.sleep(random.uniform(0.6, 1.3))
        self._log(f"sold {len(sell)} pet(s): " + ", ".join(sorted({x.get('petSpecies') for x in sell})))
        await go_home(self.client, self.gs)
        return True
