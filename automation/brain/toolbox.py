"""Tools that unblock Journal entries: cleansers and seed capsules.

Cleansers: a crop holds one Hydro and one Lunar mutation, so a Frozen crop can
never take the Wet Potion its species still needs. A Hydro or Lunar Cleanser
clears that group (CropCleanser {toolId, tileObjectIdx, growSlotIdx}), then
potion_step uses the potion. Only mutations already in the Journal are removed.

Capsules: Dawn and Frost Capsules open into seeds, some of which are not sold
to web players or almost never in stock (Ube, Dawnbreaker). OpenAll*Capsules
takes no arguments (client command schema).

Both kinds of tool may sit in the Tool Shack; they come out when needed.
"""

from .common import *  # noqa: F401,F403
from .quests import WATERING_CAN
from .storage import FETCH_CONFIRM_S, MOVE_RETRY_S, SHACK

CLEANSERS = {"Hydro": "HydroCleanser", "Lunar": "LunarCleanser"}
# Client tool table (floraSpawnWeights). Amber Capsules only hold ward shards.
CAPSULE_SEEDS = {
    "DawnCapsule": ("Daisy", "Lavender", "Saffron", "Eggplant", "Ube", "Dawnbreaker"),
    "FrostCapsule": ("Snowdrop", "ScrubFir", "PineTree", "Leek", "DouglasFir", "BlackTruffle", "Enoki"),
}
OPEN_CAPSULES = {"DawnCapsule": "OpenAllDawnCapsules", "FrostCapsule": "OpenAllFrostCapsules"}
CLEANSE_RETRY_S = 900
CAPSULE_RETRY_S = 6 * 3600


class ToolboxMixin:
    def _tool_place(self, s, tool: str) -> Optional[str]:
        """"bag", "shack" or None. Favorited tools are left alone."""
        if tool in s["locked"]:
            return None
        if any(i.get("toolId") == tool for i in s["items"]):
            return "bag"
        if any(i.get("toolId") == tool for i in (self._storage(s, SHACK) or {}).get("items") or []):
            return "shack"
        return None

    async def _fetch_tool(self, s, tool: str) -> bool:
        waited = time.time() - self._moved_at.get(("inventory", tool), 0.0)
        if waited < MOVE_RETRY_S or self._bag_used(s) >= INVENTORY_CAPACITY - BAG_SLOTS_RESERVED:
            return False
        await go_home(self.client, self.gs)
        await asyncio.sleep(random.uniform(0.6, 1.4))
        await self.client.send_command({"type": "MoveItem", "from": SHACK, "to": "inventory", "itemId": tool})
        self._moved_at[("inventory", tool)] = time.time()
        self._moved_at.pop((SHACK, tool), None)
        self._log(f"shack: took out {tool}")
        await asyncio.sleep(random.uniform(0.6, 1.2))
        return True

    def _tools_in_use(self, s) -> set:
        """Tools the shack must not take back right now."""
        busy = {tool for tool, *_ in self._cleanse_targets(s)} | set(self._capsules_wanted(s))
        crystal = self._quest_crystal(s)
        if crystal:
            busy.add(crystal[0])
        if self._quest_water(s):
            busy.add(WATERING_CAN)
        # A stack taken out a moment ago is there for a reason.
        return busy | {k for (to, k), t in self._moved_at.items()
                       if to == "inventory" and time.time() - t < FETCH_CONFIRM_S}

    # ----------------------------------------------------------- cleansers
    def _cleanse_targets(self, s) -> List[Tuple[str, str, int, int, str]]:
        """(cleanser, species, tile, slot id, variant the potion will add)."""
        if not (self.journal_potions and self.journal_first_active and self._journal_active(s)):
            return []
        now = time.time()
        self._cleansed_at = {k: t for k, t in self._cleansed_at.items() if now - t < CLEANSE_RETRY_S}
        potions = {i["toolId"]: int(i.get("quantity", 1)) for i in s["items"]
                   if i.get("toolId") in eco.POTION_MUTATIONS and i["toolId"] not in s["locked"]}
        if not potions:
            return []
        served = collections.Counter()
        covered = set()
        for tool, mutation, tile, _ in self._potion_targets(s):
            served[tool] += 1
            covered.add(((s["garden"].get(str(tile)) or {}).get("species"), mutation))
        rings = self._binder_rings(s)
        wolf = self._thunder_pet(s) is not None
        out, taken = [], set()
        for tool, left in potions.items():
            mutation = eco.POTION_MUTATIONS[tool]
            group = (eco.MUTATIONS.get(mutation) or {}).get("group")
            cleanser = CLEANSERS.get(group)
            if not cleanser or not self._tool_place(s, cleanser):
                continue
            for tile_id, obj in s["garden"].items():
                if (obj or {}).get("objectType") != "plant":
                    continue
                if group == "Lunar" and int(tile_id) in rings:
                    continue  # waiting there for its binder
                for idx, sl in enumerate(obj.get("slots") or []):
                    if not sl or s["now"] < sl.get("endTime", 0) or sl.get("locked") or sl.get("preserved"):
                        continue
                    sp, key = sl.get("species"), (int(tile_id), sl.get("slotId", idx))
                    logged = self._logged_crop_variants(s, sp)
                    if served[tool] >= left or mutation in logged or (sp, mutation) in covered \
                            or (sp, mutation) in self._potion_pending or key in taken or key in self._cleansed_at:
                        continue
                    clash = [m for m in sl.get("mutations") or []
                             if (eco.MUTATIONS.get(m) or {}).get("group") == group]
                    if not clash or any(m not in logged for m in clash):
                        continue
                    if wolf and "Thunderstruck" in clash and "Thundercharged" not in logged:
                        continue  # the ThunderWolf can still use it
                    out.append((cleanser, sp, *key, mutation))
                    taken.add(key)
                    covered.add((sp, mutation))
                    served[tool] += 1
        return out

    async def cleanse_step(self, s) -> bool:
        targets = self._cleanse_targets(s)
        if not targets:
            return False
        ready = [t for t in targets if self._tool_place(s, t[0]) == "bag"]
        if not ready:
            return await self._fetch_tool(s, targets[0][0])
        cleanser, sp, tile, slot_id, mutation = ready[0]
        if not await walk_to_tile(self.client, self.gs, tile):
            return False
        await self._select(s, cleanser)
        await self.client.send_command({"type": "CropCleanser", "toolId": cleanser,
                                        "tileObjectIdx": tile, "growSlotIdx": slot_id})
        self._cleansed_at[(tile, slot_id)] = time.time()
        self._log(f"journal: cleansed a {sp} so it can take a {mutation} potion")
        await asyncio.sleep(random.uniform(1.5, 2.5))  # let the state catch up before the potion
        return True

    # ------------------------------------------------------------ capsules
    def _capsules_wanted(self, s) -> List[str]:
        """Capsules whose seeds can still log something, with room to open."""
        if not (self.journal_first_active and self._journal_active(s)):
            return []
        # Opening can add a stack per species it holds; most are already held.
        held = set(self._seed_counts(s))
        free = INVENTORY_CAPACITY - self._bag_used(s) - BAG_SLOTS_RESERVED
        goal = self._variant_goal(s)
        out = []
        for tool, species in CAPSULE_SEEDS.items():
            if not self._tool_place(s, tool) or time.time() - self._capsules_opened_at.get(tool, 0.0) < CAPSULE_RETRY_S:
                continue
            forms = set(species) | {eco.RARE_PATCH[sp] for sp in species if sp in eco.RARE_PATCH}
            if len(set(species) - held) < free and any(goal - self._logged_crop_variants(s, sp) for sp in forms):
                out.append(tool)
        return out

    async def capsule_step(self, s) -> bool:
        for tool in self._capsules_wanted(s):
            if self._tool_place(s, tool) == "shack":
                if await self._fetch_tool(s, tool):
                    return True
                continue
            count = sum(int(i.get("quantity", 1)) for i in s["items"] if i.get("toolId") == tool)
            await go_home(self.client, self.gs)
            await self._select(s, tool)
            await self.client.send_command({"type": OPEN_CAPSULES[tool]})
            self._capsules_opened_at[tool] = time.time()
            self._log(f"opened {count} {tool}(s) for their seeds")
            await asyncio.sleep(random.uniform(1.0, 2.0))
            return True
        return False
