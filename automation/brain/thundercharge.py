"""Thundercharged Journal variants from the ThunderWolf's ability.

Thundercharger is player-activated: with the pet active, fed and off cooldown
(300 s), it turns Thunderstruck into Thundercharged on every crop within one
tile of the player (client ability table, build 2540). The real client only
offers the button while riding the pet, so the errand is:

    swap the wolf in -> RidePet -> Thundercharge -> DismountPet -> swap it back

The wolf only takes a team slot for those few seconds, so the Gold/Rainbow
granters keep their places. The swap is written to the state file first: if
the bot stops halfway, the next run puts the displaced pet back.
"""

from utils.private_file import write_private_json

from .common import *  # noqa: F401,F403
from .storage import HUTCH

ABILITY = "Thundercharger"
COOLDOWN_S = 300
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

    def _thunder_spot(self, s) -> Optional[Tuple[int, set]]:
        """(tile to stand on, species that would log Thundercharged there)."""
        slot_index = self.gs.get_user_slot_index()
        if slot_index is None:
            return None
        wanted: Dict[Tuple[int, int], set] = {}
        spoiled = set()  # tiles whose Thunderstruck entry isn't logged yet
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
                if "Thundercharged" not in logged:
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
        return stuck

    # -------------------------------------------------------------- the step
    async def thundercharge_step(self, s) -> bool:
        if await self._finish_errand(s):
            return True
        if not (self.journal_first_active and self._journal_active(s)) or time.time() < self._thunder_next_at:
            return False
        found = self._thunder_pet(s)
        if not found:
            return False
        pet, where = found
        if float(pet.get("hunger") or 0) <= 0 or float((pet.get("abilityCooldowns") or {}).get(ABILITY) or 0) > 0:
            return False
        rejected = [r for r in list(getattr(self.client, "rejection_log", []) or [])
                    if r["t"] > self._thunder_last_at and (r.get("command") or {}).get("type") in ERRAND_COMMANDS]
        if self._thunder_last_at and rejected:
            self._thunder_last_at = 0.0
            self._thunder_next_at = time.time() + REJECTED_BACKOFF_S
            self._log(f"thundercharge: the server said no ({rejected[-1].get('code')}), trying again in 6 h")
            return False
        spot = self._thunder_spot(s)
        if not spot:
            return False
        tile, species = spot
        out = None
        if where != "team":
            team = [p for p in s["pets"] if p and p.get("id") not in s["locked"]]
            if not team:
                return False
            out = min(team, key=eco.pet_score)
        if not await walk_to_tile(self.client, self.gs, tile):
            return False
        x, y = tile_to_server(tile, self.gs.get_user_slot_index())
        self._thunder_last_at = time.time()
        self._thunder_next_at = time.time() + COOLDOWN_S + random.uniform(5, 30)
        if out:
            self._thunder_errand = {"pet": pet["id"], "out": out["id"], "where": where}
            self._save_errand(self._thunder_errand)
            await self._swap_pet(out["id"], pet["id"], where)
            await asyncio.sleep(random.uniform(1.0, 2.0))
        await self.client.send_command({"type": "RidePet", "petItemId": pet["id"]})
        await asyncio.sleep(random.uniform(0.8, 1.6))
        await self.client.send_command({"type": "Thundercharge", "petItemId": pet["id"],
                                        "position": {"x": x, "y": y}})
        await asyncio.sleep(random.uniform(0.8, 1.6))
        await self.client.send_command({"type": "DismountPet"})
        if out:
            await asyncio.sleep(random.uniform(0.8, 1.6))
            await self._swap_pet(pet["id"], out["id"], where)
            self._save_errand(None)
            self._thunder_errand = None
        self._log("thundercharge: used on " + ", ".join(sorted(species)))
        return True
