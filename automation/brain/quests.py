"""Claims daily quest rewards, and the Winter Trail rewards their stars unlock.

The game gives three quests a day (easy, medium, hard) and a bonus once all
three are finished. A finished quest shows completedAt, a claimed one also
claimedAt. New quests replace the old ones at midnight UTC, and rewards
that were not claimed by then are gone. Normal play finishes most quests. The
only ones the bot works towards are "buy seeds", "buy eggs" and "buy decor", when
that costs next to nothing compared to the reward, "place crystals" from shards
it holds, "water plants" with cans it holds, and "grow" or "hatch" a named egg it
holds.
"""

import datetime

from .common import *  # noqa: F401,F403
from .milestones import CLAIM_CONFIRM_S, CLAIM_FREE_SLOTS, STACK_MAX
from .storage import BOARDWALK_TILES
from .trail import SEASON_INDEX

BONUS = "bonus"
TRAIL_ID = "trail:"  # claim ids of trail steps start with this
QUEST_RETRY_S = 3600  # after a rejection or an unconfirmed claim
QUEST_COST_SHARE = 0.1  # of a coin reward: the most a buying quest may cost in all
QUEST_COST_OTHER = 40_000_000  # the same for dust and item rewards: 3 Rare Eggs cost 30M
# Quests say "Mythical", the client's tables "Mythic".
RARITIES = {"Common": 0, "Uncommon": 1, "Rare": 2, "Legendary": 3, "Mythic": 4, "Mythical": 4, "Divine": 5,
            "Celestial": 6}
# Our egg table has no rarity (client build 2540).
EGG_RARITY = {
    "CommonEgg": "Common",
    "UncommonEgg": "Uncommon",
    "RareEgg": "Rare",
    "LegendaryEgg": "Legendary",
    "SnowEgg": "Legendary",
    "DawnEgg": "Legendary",
    "ThunderEgg": "Legendary",
    "AmberEgg": "Mythic",
    "HorseEgg": "Legendary",
    "MythicalEgg": "Mythic",
    "SpookyEgg": "Mythic",
    "FrostlightEgg": "Mythic",
    "WinterEgg": "Legendary",
}
# The decor shop's cheap pieces that count for "Uncommon or better" (client
# build 2540). The bot has no use for decor, so it only ever buys these.
QUEST_DECOR = {
    "StoneBench": {"rarity": "Uncommon", "price": 1_000_000},
    "StoneArch": {"rarity": "Uncommon", "price": 4_000_000},
    "StoneBridge": {"rarity": "Uncommon", "price": 5_000_000},
}
# Shard -> crystal, in the order they are used (client build 2540). They help
# the pets a little. The ward shards are left out: they block weather mutations.
# One of each may run at a time; another shard then only adds time to it.
QUEST_CRYSTALS = {"XPShard": "XP", "HungerShard": "Hunger", "StrengthShard": "Strength"}
CRYSTAL_SECONDS = 4 * 3600  # one shard
CRYSTAL_SECONDS_MAX = 3 * CRYSTAL_SECONDS
CRYSTAL_RETRY_S = 600  # when a placed crystal did not count
WATERING_CAN = "WateringCan"
WATER_MIN_LEFT_MS = 5 * 60_000  # what one can takes off (client build 2540)
WATER_RETRY_S = 600  # when watered plants did not count
QUEST_EGG_MARGIN_MS = 3600_000  # between the hatch and midnight UTC


class QuestsMixin:
    def _quest_reward_fits(self, s, reward) -> bool:
        kind, amount = reward.get("kind"), int(reward.get("quantity") or 0)
        if kind not in ("tools", "eggs", "seeds", "decor"):
            return True  # coins, dust, donuts and cosmetics take no room
        free = INVENTORY_CAPACITY - self._bag_used(s)
        if kind == "decor":  # nothing the bot uses, so only when the bag has space to spare
            return free > CLAIM_FREE_SLOTS
        if kind == "seeds":
            held = sum(int(i.get("quantity", 1)) for i in s["items"]
                       if i.get("itemType") == "Seed" and i.get("species") == reward.get("speciesId"))
            if self._logs_new_species(s, reward.get("speciesId") or ""):
                return held > 0 or free > 0  # the Journal misses it: any slot will do
        else:
            key = reward.get("toolId") or reward.get("eggId")
            held = self._reward_stacks(s)[key]
            if held + amount > STACK_MAX.get(key, 10 ** 9):
                return False
        return held > 0 or free > BAG_SLOTS_RESERVED

    def _claimable_quests(self, s) -> List[Tuple[str, dict]]:
        """(claim id, reward) for finished, unclaimed quests that fit the bag:
        coins and dust first, the bonus after them, Winter Trail steps last."""
        daily = s["data"].get("dailyQuests") or {}
        quests = daily.get("quests") or []
        open_ = [(q["instanceId"], q.get("reward") or {}) for q in quests
                 if q.get("completedAt") is not None and q.get("claimedAt") is None]
        open_.sort(key=lambda c: c[1].get("kind") not in ("coins", "dust"))
        if quests and daily.get("bonusClaimedAt") is None and all(q.get("completedAt") is not None for q in quests):
            open_.append((f"{daily.get('dayUTC')}:{BONUS}", daily.get("bonusReward") or {}))
        open_ += [(f"{TRAIL_ID}{step}", reward) for step, reward in self._claimable_trail(s)]
        return [(cid, reward) for cid, reward in open_ if self._quest_reward_fits(s, reward)]

    def _add_quest_buys(self, s, wanted, held, coins):
        """Adds what today's "buy seeds", "buy eggs" and "buy decor" quests
        still need to a shopping list, cheapest first, even if we have plenty:
        12 seeds for 2M can pay 800M. Seeds and eggs only top up stacks we
        already hold (`held`); decor may open a stack while the bag has room."""
        for q in (s["data"].get("dailyQuests") or {}).get("quests") or []:
            goal, reward = q.get("objective") or {}, q.get("reward") or {}
            target, floor = int(goal.get("target") or 0), RARITIES.get(goal.get("minRarity") or "Common")
            if goal.get("kind") not in ("buySeeds", "buyEggs", "buyDecor") or target <= 0 or floor is None \
                    or q.get("completedAt") is not None:
                continue
            if goal["kind"] == "buySeeds":
                kind, table, field, price_field = "Seed", eco.CROPS, "species", "seedPrice"
                rarity = {k: v.get("rarity") for k, v in table.items()}
            elif goal["kind"] == "buyDecor":
                kind, table, field, price_field = "Decor", QUEST_DECOR, "decorId", "price"
                rarity = {k: v["rarity"] for k, v in table.items()}
            else:
                kind, table, field, price_field, rarity = "Egg", eco.EGGS, "eggId", "price", EGG_RARITY
            only = goal.get("speciesId") or goal.get("eggId") or goal.get("decorId")
            counts = {k for k in table if (k == only if only else RARITIES.get(rarity.get(k), -1) >= floor)}
            left = target - int(q.get("progress") or 0) - sum(
                n for items in wanted.values() for i, n in items if i.get("itemType") == kind and i.get(field) in counts)
            budget = reward.get("amount", 0) * QUEST_COST_SHARE if reward.get("kind") == "coins" else QUEST_COST_OTHER
            # Stacks this list opens already count against the room for decor.
            opened = {i.get("species") or i.get("eggId") or i.get("toolId") or i.get("decorId")
                      for items in wanted.values() for i, _ in items} - set(held)
            room = INVENTORY_CAPACITY - self._bag_used(s) - CLAIM_FREE_SLOTS - len(opened) if kind == "Decor" else 0
            offers = []
            for shop_key in (["decor"] if kind == "Decor" else self._shop_keys()):
                shop, mine = s["shops"].get(shop_key) or {}, s["purchases"].get(shop_key) or {}
                restock = shop.get("restockId")
                if not restock or self.STALL_FOR.get(shop_key) not in eco.STALLS \
                        or (shop_key, restock) in self._bought_restocks:
                    continue
                bought = (mine.get("purchases") or {}) if mine.get("restockId") == restock else {}
                for entry in shop.get("inventory") or []:
                    key = (entry or {}).get(field)
                    if key not in counts or entry.get("itemType") != kind or key in s["locked"] \
                            or (key not in held and kind != "Decor") \
                            or (shop_key, key) in self._unbuyable or table[key].get("webUnavailable"):
                        continue
                    listed = sum(n for i, n in wanted.get(shop_key, []) if i.get(field) == key)
                    stock = int(entry.get("initialStock", 0)) - int(bought.get(key, 0)) - listed
                    price = table[key].get(price_field) or 0
                    if stock > 0 and 0 < price <= budget / target:
                        offers.append((price, shop_key, key, stock, entry))
            for price, shop_key, key, stock, entry in sorted(offers, key=lambda o: o[:3]):
                n = min(left, stock, max(0, int((coins - self.min_coins) // price)))
                if n <= 0 or (key not in held and room <= 0):
                    continue
                room -= key not in held
                left, coins = left - n, coins - price * n
                items = wanted.setdefault(shop_key, [])
                for i, (item, count) in enumerate(items):
                    if item.get(field) == key:
                        items[i] = (item, count + n)
                        break
                else:
                    items.append(({k: v for k, v in entry.items() if k != "initialStock"}, n))

    @staticmethod
    def _open_goals(s, *kinds) -> List[Tuple[dict, int]]:
        """(objective, how many are left) of today's unfinished quests."""
        out = []
        for q in (s["data"].get("dailyQuests") or {}).get("quests") or []:
            goal = q.get("objective") or {}
            left = int(goal.get("target") or 0) - int(q.get("progress") or 0)
            if goal.get("kind") in kinds and q.get("completedAt") is None and left > 0:
                out.append((goal, left))
        return out

    def _quest_egg(self, s, eggs) -> Optional[str]:
        """The egg a "grow" or "hatch" quest names, if we hold enough and it can
        hatch before the day ends. Quests without a name finish by themselves."""
        try:
            day = datetime.datetime.strptime(s["data"]["dailyQuests"]["dayUTC"], "%Y-%m-%d")
        except (KeyError, TypeError, ValueError):
            return None
        ends = (day.replace(tzinfo=datetime.timezone.utc).timestamp() + 86400) * 1000
        for goal, left in self._open_goals(s, "growEggs", "hatchEggs"):
            egg = goal.get("eggId")
            if egg not in eggs:
                continue
            if goal["kind"] == "hatchEggs":
                left -= sum(1 for _, o in self._egg_tiles(s) if o.get("eggId") == egg)
                if s["now"] + eco.egg_hatch_seconds(egg) * 1000 + QUEST_EGG_MARGIN_MS > ends:
                    continue
            if 0 < left <= min(eggs[egg], self.effective_egg_tiles):
                return egg
        return None

    def _quest_crystal(self, s) -> Optional[Tuple[str, int, dict]]:
        """(shard, boardwalk tile, intent) for a "place crystals" quest."""
        if not self._open_goals(s, "placeCrystals"):
            return None
        garden = s["data"].get("garden") or {}
        walk = {int(t): o for t, o in (garden.get("boardwalkTileObjects") or {}).items() if o}
        placed = [o.get("crystalType") for o in list(walk.values()) + list(s["garden"].values()) if o]
        shards = sorted((k for k in QUEST_CRYSTALS if self._tool_place(s, k)),
                        key=lambda k: self._tool_place(s, k) != "bag")
        free = next((t for t in range(BOARDWALK_TILES) if t not in walk), None)
        if free is not None:
            for shard in shards:
                if QUEST_CRYSTALS[shard] not in placed:
                    return shard, free, {"type": "place"}
        for shard in shards:
            for tile, o in walk.items():
                gain = min(CRYSTAL_SECONDS, int(CRYSTAL_SECONDS_MAX - float(o.get("remainingActiveSeconds") or 0)))
                if o.get("crystalType") == QUEST_CRYSTALS[shard] and gain > 0:
                    return shard, tile, {"type": "merge", "mergeGainSeconds": gain}
        return None

    async def crystal_step(self, s) -> bool:
        """Places shards on the boardwalk, where they take no planting tile,
        while a daily quest asks for crystals."""
        progress = [left for _, left in self._open_goals(s, "placeCrystals")]
        last = self._crystal_last
        if last and last[0] == progress and time.time() - last[1] < CRYSTAL_RETRY_S:
            return False
        plan = self._quest_crystal(s)
        if not plan:
            return False
        shard, tile, intent = plan
        if self._tool_place(s, shard) == "shack":
            return await self._fetch_tool(s, shard)
        await go_home(self.client, self.gs)
        await self._select(s, shard)
        await self.client.send_command({"type": "PlaceCrystal", "tileType": "Boardwalk", "localTileIndex": tile,
                                        "item": {"itemType": "Tool", "toolId": shard}, "intent": intent})
        self._crystal_last = (progress, time.time())
        self._log(f"daily quest: placing a {QUEST_CRYSTALS[shard]} crystal on boardwalk tile {tile}")
        await asyncio.sleep(random.uniform(1.0, 2.0))
        return True

    def _quest_water(self, s) -> List[int]:
        """Tiles to water for a "water plants" quest, nearest first. A can takes
        five minutes off the whole plant, ripe crops included, and their waiting
        timers go by that time, so plants with a ripe crop are left alone."""
        need = sum(left for _, left in self._open_goals(s, "waterPlants"))
        if not need or not self._tool_place(s, WATERING_CAN):
            return []
        tiles = []
        for tile, obj in s["garden"].items():
            slots = [x for x in (obj or {}).get("slots") or [] if x] if (obj or {}).get("objectType") == "plant" else []
            if slots and all(x.get("endTime", 0) > s["now"] + WATER_MIN_LEFT_MS for x in slots):
                tiles.append(int(tile))
        slot_index, here = self.gs.get_user_slot_index(), current_position(self.gs)
        tiles.sort(key=lambda t: distance(here, tile_to_server(t, slot_index)) if here else t)
        return tiles[:need]

    async def water_step(self, s) -> bool:
        """Waters growing plants while a daily quest asks for it."""
        progress = [left for _, left in self._open_goals(s, "waterPlants")]
        last = self._water_last
        if last and last[0] == progress and time.time() - last[1] < WATER_RETRY_S:
            return False
        tiles = self._quest_water(s)
        if not tiles:
            return False
        if self._tool_place(s, WATERING_CAN) == "shack":
            return await self._fetch_tool(s, WATERING_CAN)
        cans = sum(int(i.get("quantity", 1)) for i in s["items"] if i.get("toolId") == WATERING_CAN)
        watered = 0
        for tile in tiles[:cans]:
            if not await walk_to_tile(self.client, self.gs, tile):
                break
            await self._select(s, WATERING_CAN)
            await self.client.send_command({"type": "WaterPlant", "slot": tile})
            watered += 1
            await asyncio.sleep(random.uniform(0.6, 1.3))
        self._water_last = (progress, time.time())
        if watered:
            self._log(f"daily quest: watered {watered} plant(s)")
            await asyncio.sleep(random.uniform(1.5, 2.5))  # let the quest count them
        return bool(watered)

    def _quest_claim_state(self, s, cid) -> str:
        """"claimed", "open", or "gone" when a new day replaced it."""
        if cid.startswith(TRAIL_ID):
            return "claimed" if self._trail_claimed(s, int(cid[len(TRAIL_ID):])) else "open"
        daily = s["data"].get("dailyQuests") or {}
        if cid == f"{daily.get('dayUTC')}:{BONUS}":
            return "open" if daily.get("bonusClaimedAt") is None else "claimed"
        for q in daily.get("quests") or []:
            if q.get("instanceId") == cid:
                return "open" if q.get("claimedAt") is None else "claimed"
        return "gone"

    async def quest_step(self, s) -> bool:
        """One claim at a time, each confirmed by the server state before the
        next. A claim that fails waits an hour; the others go on."""
        now = time.time()
        if self._quest_pending:
            cid, gives, sent = self._quest_pending
            state = self._quest_claim_state(s, cid)
            label = "winter trail reward" if cid.startswith(TRAIL_ID) else "daily quest reward"
            if state == "claimed":
                self._log(f"{label}: {gives}")
            elif state == "open":
                rejected = any(r["t"] >= sent and self._quest_command(cid) == (r.get("command") or {})
                               for r in list(getattr(self.client, "rejection_log", []) or []))
                if not rejected and now - sent < CLAIM_CONFIRM_S:
                    return False
                self._log(f"{label}: {gives} {'was rejected' if rejected else 'was not confirmed'}, "
                          "trying again in an hour")
                self._quest_retry_at[cid] = now + QUEST_RETRY_S
            self._quest_pending = None
        claims = [c for c in self._claimable_quests(s) if self._quest_retry_at.get(c[0], 0) <= now]
        if not claims:
            return False
        cid, reward = claims[0]
        what = reward.get("toolId") or reward.get("eggId") or reward.get("decorId") or reward.get("speciesId") \
            or reward.get("cosmeticId") or reward.get("cosmeticFilename")
        gives = f"{int(reward.get('amount') or reward.get('quantity') or 1):,} {what or reward.get('kind')}"
        self._quest_pending = (cid, gives + (" (bonus)" if cid.endswith(BONUS) else ""), now)
        await self.client.send_command(self._quest_command(cid))
        return True

    @staticmethod
    def _quest_command(cid) -> dict:
        if cid.startswith(TRAIL_ID):
            return {"type": "ClaimSeasonReward", "seasonIndex": SEASON_INDEX, "stepIndex": int(cid[len(TRAIL_ID):])}
        if cid.endswith(f":{BONUS}"):
            return {"type": "ClaimDailyQuestBonus"}
        return {"type": "ClaimDailyQuestReward", "instanceId": cid}
