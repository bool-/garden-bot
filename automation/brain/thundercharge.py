"""Thundercharged Journal variants from the ThunderWolf's ability.

Thundercharger is player-activated: with the pet active, fed and off cooldown,
it turns Thunderstruck into Thundercharged on every crop within one
tile of the player (client ability table, build 2540). The real client only
offers the button while riding the pet, so the errand is:

    swap the wolf in -> RidePet -> Thundercharge -> DismountPet -> swap it back

A cooldown only runs down while the pet is on the team, so a wolf put away
right after use would never be ready again. It is swapped in as soon as a crop
is waiting, cools down there while the bot does other work, and stays until no
crop is left to charge. An hour on the team empties its food bar, and pets only
eat there, so a hungry wolf waits for a ripe meal, comes out for it and is fed
by care_for_pets. The swap is written to the state file first: if the
bot stops halfway, the next run puts the displaced pet back.
"""

from utils.private_file import write_private_json

from .common import *  # noqa: F401,F403
from .storage import HUTCH

ABILITY = "Thundercharger"
# 300 s divided by the pet's strength, so a young wolf needs over 10 minutes.
# Only the game's own countdown says when it is ready.
COOLING_GIVE_UP_S = 45 * 60
STATE_LAG_S = 15
REJECTED_BACKOFF_S = 6 * 3600
ERRAND_COMMANDS = {"Thundercharge", "RidePet", "SwapPet", "SwapPetFromStorage"}


class ThunderchargeMixin:
    def _thunder_pet(self, s) -> Optional[Tuple[dict, str]]:
        """(pet, "team" | "bag" | "hutch") for the best charger we may use."""
        hutch = self._storage(s, HUTCH) or {}
        places = (("team", s["pets"]), ("bag", s["items"]), ("hutch", hutch.get("items") or []))
        for where, pets in places:
            found = [p for p in pets if p and ABILITY in (p.get("abilities") or [])
                     and p.get("id") not in s["locked"]]
            if found:
                return max(found, key=lambda p: float(p.get("hunger") or 0)), where
        return None

    def _wolf_meals(self, s, pet, growing: bool = False) -> List[Tuple[int, int]]:
        """Crops on the plant that can fill the wolf's bar, biggest that fits
        first. Never a Gold or Rainbow one, or one the Journal still misses."""
        info = eco.PETS.get(pet.get("petSpecies")) or {}
        cap, out = info.get("hungerCap", 0), []
        for tile_id, obj in s["garden"].items():
            if (obj or {}).get("objectType") != "plant":
                continue
            for idx, sl in enumerate(obj.get("slots") or []):
                if not sl or sl.get("species") not in info.get("diet", ()) or sl.get("preserved") \
                        or not (growing or s["now"] >= sl.get("endTime", 0)):
                    continue
                sp, size, muts = sl["species"], sl.get("size", 50), sl.get("mutations") or []
                if eco.has_growth_mutation(muts) or self._crop_new(s, sp, size, muts):
                    continue
                value = eco.crop_value(sp, size, muts)
                out.append((value > cap, abs(cap - value), int(tile_id), idx))
        return [(tile, idx) for _, _, tile, idx in sorted(out)]

    def _wolf_ready(self, s, pet) -> bool:
        """It has food in its bar, or can be fed right now."""
        return float(pet.get("hunger") or 0) > 0 \
            or (self._bag_used(s) < INVENTORY_CAPACITY and bool(self._wolf_meals(s, pet)))

    def _thunder_spot(self, s, skip=frozenset()) -> Optional[Tuple[int, set]]:
        """(tile to stand on, species that would log Thundercharged there)."""
        slot_index = self.gs.get_user_slot_index()
        if slot_index is None:
            return None
        wanted: Dict[Tuple[int, int], set] = {}
        spoiled = set()  # tiles whose Thunderstruck entry isn't logged yet
        # A charged crop that is still growing logs its entry once ripe.
        done = set(skip) | {sl.get("species") for o in s["garden"].values() for sl in (o or {}).get("slots") or []
                            if sl and "Thundercharged" in (sl.get("mutations") or [])}
        for tile_id, obj in s["garden"].items():
            if (obj or {}).get("objectType") != "plant":
                continue
            pos = tile_to_server(int(tile_id), slot_index)
            for sl in obj.get("slots") or []:
                if not sl or sl.get("preserved") or "Thunderstruck" not in (sl.get("mutations") or []):
                    continue
                logged = self._logged_crop_variants(s, sl.get("species"))
                if "Thunderstruck" not in logged:
                    spoiled.add(pos)
                if "Thundercharged" not in logged and sl.get("species") not in done:
                    wanted.setdefault(pos, set()).add(sl.get("species"))
        if not wanted:
            return None
        here = current_position(self.gs)
        best = None
        for tile in range(GARDEN_TILES):
            x, y = tile_to_server(tile, slot_index)
            around = [(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
            if any(p in spoiled for p in around):
                continue
            species = set().union(*(wanted.get(p, set()) for p in around))
            if not species:
                continue
            rank = (len(species), -distance(here, (x, y)) if here else 0)
            if best is None or rank > best[0]:
                best = (rank, tile, species)
        return (best[1], best[2]) if best else None

    def _charge_holds(self, s) -> set:
        """One ripe Thunderstruck crop per species still missing Thundercharged
        stays on its plant until the ThunderWolf gets to it, and so does one
        meal while the wolf is hungry."""
        found = self._thunder_pet(s) if self.journal_first_active and self._journal_active(s) else None
        if not found:
            return set()
        hungry = float(found[0].get("hunger") or 0) <= 0
        if hungry and not self._wolf_meals(s, found[0], growing=True):
            return set()  # nothing to feed it: don't wait for it
        best, done = {}, set()
        for tile_id, obj in s["garden"].items():
            for idx, sl in enumerate((obj or {}).get("slots") or []):
                sp, muts = (sl or {}).get("species"), (sl or {}).get("mutations") or []
                if "Thundercharged" in muts:
                    done.add(sp)  # logs the entry once it is ripe
                elif sl and "Thunderstruck" in muts and not sl.get("preserved") and s["now"] >= sl.get("endTime", 0) \
                        and "Thundercharged" not in self._logged_crop_variants(s, sp):
                    best[sp] = min(best.get(sp, (GARDEN_TILES, 0)), (int(tile_id), idx))
        return {key for sp, key in best.items() if sp not in done} \
            | set(self._wolf_meals(s, found[0])[:1] if hungry else [])

    # ---------------------------------------------------- unfinished errand
    @staticmethod
    def _save_errand(errand: Optional[dict], key: str = "thunder_errand"):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = {}
        if errand:
            state[key] = errand
        else:
            state.pop(key, None)
        write_private_json(STATE_FILE, state)

    @staticmethod
    def _load_errand(key: str = "thunder_errand") -> Optional[dict]:
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                return json.load(f).get(key)
        except (OSError, ValueError):
            return None

    async def _swap_pet(self, slot_pet_id: str, other_id: str, where: str):
        if where == "hutch":
            cmd = {"type": "SwapPetFromStorage", "petSlotId": slot_pet_id,
                   "storagePetId": other_id, "storageId": HUTCH}
        else:
            cmd = {"type": "SwapPet", "petSlotId": slot_pet_id, "petInventoryId": other_id}
        await self.client.send_command(cmd)

    async def _finish_errand(self, s) -> bool:
        """Put the displaced pet back if an errand was cut short."""
        errand = self._thunder_errand
        if not errand:
            return False
        stored = s["items"] if errand["where"] == "bag" else (self._storage(s, HUTCH) or {}).get("items") or []
        stuck = any(p and p.get("id") == errand["pet"] for p in s["pets"]) \
            and any(p.get("id") == errand["out"] for p in stored)
        if stuck:
            await self._swap_pet(errand["pet"], errand["out"], errand["where"])
            self._log("thundercharge: put the displaced team pet back")
        self._save_errand(None)
        self._thunder_errand = None
        self._thunder_since = 0.0
        return stuck

    def _displaced_ids(self) -> set:
        """The team pet waiting for its slot back: never sold or evicted."""
        return {self._thunder_errand["out"]} if self._thunder_errand else set()

    # -------------------------------------------------------------- the step
    async def thundercharge_step(self, s) -> bool:
        if self._thunder_errand and not self._thunder_since:
            return await self._finish_errand(s)  # cut short by a restart
        if not (self.journal_first_active and self._journal_active(s)):
            return await self._finish_errand(s)
        rejected = [r for r in list(getattr(self.client, "rejection_log", []) or [])
                    if r["t"] > self._thunder_last_at and (r.get("command") or {}).get("type") in ERRAND_COMMANDS]
        if self._thunder_last_at and rejected:
            self._thunder_last_at = 0.0
            self._thunder_next_at = time.time() + REJECTED_BACKOFF_S
            self._log(f"thundercharge: the server said no ({rejected[-1].get('code')}), trying again in 6 h")
            return await self._finish_errand(s)
        if time.time() - self._thunder_last_at < STATE_LAG_S:
            return False  # the garden and the team may not show the last charge yet
        found = self._thunder_pet(s)
        spot = self._thunder_spot(s) if found and self._wolf_ready(s, found[0]) else None
        if not spot:
            return await self._finish_errand(s)
        pet, where = found
        if self._thunder_errand and where != "team":
            return await self._finish_errand(s)  # someone moved it; start over
        cooldown = float((pet.get("abilityCooldowns") or {}).get(ABILITY) or 0) / 1000
        waited = time.time() - self._thunder_since if self._thunder_since else 0.0
        hungry = float(pet.get("hunger") or 0) <= 0
        cooling = cooldown > 0 or hungry  # both only pass on the team
        if time.time() < self._thunder_next_at:
            return False  # backing off
        if where == "team" and cooling:
            if waited < COOLING_GIVE_UP_S:
                return False
            self._thunder_next_at = time.time() + REJECTED_BACKOFF_S
            self._log(f"thundercharge: the ThunderWolf isn't {'eating' if hungry else 'cooling down'}, trying again in 6 h")
            return await self._finish_errand(s)
        if where != "team":
            team = [p for p in s["pets"] if p and p.get("id") not in s["locked"]]
            if not team:
                return False
            out = min(team, key=eco.pet_score)
            self._thunder_errand = {"pet": pet["id"], "out": out["id"], "where": where}
            self._thunder_since = self._thunder_last_at = time.time()
            self._save_errand(self._thunder_errand)
            await self._swap_pet(out["id"], pet["id"], where)
            await asyncio.sleep(random.uniform(1.0, 2.0))
            if cooling:
                self._thunder_last_at = time.time()
                self._log(f"thundercharge: the ThunderWolf takes {out.get('petSpecies')}'s place to {'eat' if hungry else 'cool down'}")
                return True
        tile, species = spot
        if not await walk_to_tile(self.client, self.gs, tile):
            return False
        x, y = tile_to_server(tile, self.gs.get_user_slot_index())
        self._thunder_last_at = time.time()
        await self.client.send_command({"type": "RidePet", "petItemId": pet["id"]})
        await asyncio.sleep(random.uniform(0.8, 1.6))
        await self.client.send_command({"type": "Thundercharge", "petItemId": pet["id"],
                                        "position": {"x": x, "y": y}})
        await asyncio.sleep(random.uniform(0.8, 1.6))
        await self.client.send_command({"type": "DismountPet"})
        self._log("thundercharge: used on " + ", ".join(sorted(species)))
        if self._thunder_errand:
            if self._thunder_spot(s, skip=species):
                self._thunder_since = time.time()  # more to charge: cool down right here
            else:
                await asyncio.sleep(random.uniform(0.8, 1.6))
                errand = self._thunder_errand
                await self._swap_pet(errand["pet"], errand["out"], errand["where"])
                self._save_errand(None)
                self._thunder_errand = None
                self._thunder_since = 0.0
        return True
