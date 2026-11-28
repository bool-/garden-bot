"""Pet care: keep every pet fed, put the best pets on the team, sell the rest."""

from .common import *  # noqa: F401,F403
from .common import _now_ms  # noqa: F401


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
            diet = set(info["diet"])

            # 1) food already in the bag
            options = []
            for it in self._produce(s):
                if it.get("species") in diet:
                    v = eco.crop_value(it["species"], it.get("size", 50), it.get("mutations"))
                    options.append((v, "inv", it, eco.has_growth_mutation(it.get("mutations"))))
            # 2) ripe diet crops in the garden (cheap ones only; never stamped ones)
            #    A harvest needs a free bag slot, or the server rejects it.
            bag_full = len(s["items"]) >= INVENTORY_CAPACITY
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
            if fitting:
                choice = max(fitting, key=lambda o: o[0])
                # Only bother when a feed fills a meaningful chunk (or pet is starving).
                if not starving and choice[0] < min(deficit, cap) * 0.5:
                    continue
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

    async def improve_team_step(self, s) -> bool:
        """Swap a better pet from the bag into the active team."""
        active = [p for p in s["pets"] if p and p.get("id") not in s["locked"]]
        bag = self._inventory_pets(s)
        if not active or not bag:
            return False
        if self.journal_first_active and self._journal_active(s):
            return await self._journal_team_step(s, active, bag)
        best_new = max(bag, key=eco.pet_score)
        worst = min(active, key=eco.pet_score)
        if eco.pet_score(best_new) <= eco.pet_score(worst) * 1.05:
            return False
        await self.client.send_command(
            {"type": "SwapPet", "petSlotId": worst["id"], "petInventoryId": best_new["id"]}
        )
        self._log(
            f"team: swapped in {self._pet_label(best_new)} for {self._pet_label(worst)}"
        )
        await asyncio.sleep(random.uniform(1.0, 2.0))
        return True

    async def _journal_team_step(self, s, active, bag) -> bool:
        """Journal-first: field the stamping pets that log the most variants."""
        counts = self._missing_variant_counts(s)
        locked_active = [p for p in s["pets"] if p and p.get("id") in s["locked"]]
        size = len([p for p in s["pets"] if p]) - len(locked_active)
        want = self._journal_team(active + bag, counts, size, {p["id"] for p in active}, locked_active)
        want_ids = {p["id"] for p in want}
        bag_ids = {p["id"] for p in bag}
        incoming = [p for p in want if p["id"] in bag_ids]
        outgoing = [p for p in active if p["id"] not in want_ids]
        if not incoming or not outgoing:
            return False
        new, old = incoming[0], min(outgoing, key=eco.pet_score)
        await self.client.send_command({"type": "SwapPet", "petSlotId": old["id"], "petInventoryId": new["id"]})
        self._log(f"team (journal): swapped in {self._pet_label(new)} for {self._pet_label(old)}")
        await asyncio.sleep(random.uniform(1.0, 2.0))
        return True

    @staticmethod
    def _pet_label(p) -> str:
        muts = "/".join(p.get("mutations") or [])
        strength = eco.pet_max_strength(p.get("petSpecies"), p.get("targetScale"))
        return f"{(muts + ' ') if muts else ''}{p.get('petSpecies')} (size {float(p.get('targetScale') or 1):.2f}, max str {strength})"

    def _pets_to_sell(self, s) -> List[dict]:
        bag = self._inventory_pets(s)
        active = [p for p in s["pets"] if p]
        floor = min((eco.pet_score(p) for p in active), default=0)
        spares = sorted((p for p in bag if eco.is_granter(p)), key=eco.pet_score, reverse=True)
        keep = {p["id"] for p in spares[: self.spare_granters]} | self._hutch_reserved(s)
        out = []
        for p in bag:
            if p["id"] in keep:
                continue
            if not self.sell_original_pets and p["id"] in (self._original_pets or set()):
                continue
            if eco.pet_score(p) > floor:  # about to be swapped in
                continue
            out.append(p)
        return out

    async def sell_pets_step(self, s) -> bool:
        sell = self._pets_to_sell(s)
        free = INVENTORY_CAPACITY - len(s["items"])
        if not sell or (len(sell) < self.sell_pets_at and free > 3):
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
