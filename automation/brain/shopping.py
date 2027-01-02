"""Shopping: buy every restock (seed/egg stalls; tool shop only what's needed)."""

from utils.private_file import write_private_json

from .common import *  # noqa: F401,F403
from .common import _now_ms  # noqa: F401


BIG_SEED_PRICE = 1_000_000_000  # seeds this expensive wait while saving up
EARNS_WHILE_SAVING = {"Starweaver"}  # ... except these: each pays its price back within days
SAVINGS_CUSHION = 1.05  # small purchases must not leave us just short of the goal


class ShoppingMixin:
    def _saving_for(self, s) -> Optional[str]:
        """The seed we are saving up for, until we hold or grow one."""
        sp = self.save_for_seed
        crop = eco.CROPS.get(sp) or {}
        if not crop.get("seedPrice") or crop.get("webUnavailable") or sp in self._seed_counts(s) \
                or any((o or {}).get("species") == sp for o in s["garden"].values()):
            return None
        return sp

    def _savings_floor(self, s) -> int:
        """Coins that eggs and other big seeds must leave alone."""
        sp = self._saving_for(s)
        return int(eco.CROPS[sp]["seedPrice"] * SAVINGS_CUSHION) if sp else 0

    # ------------------------------------------------------------------ shop
    def _tool_needed(self, s, tool_id) -> bool:
        """Tool shop: only what the bot actually uses (config tools_to_buy), plus
        a Shovel if the account somehow has none."""
        if tool_id in self.tools_to_buy:
            return True
        if self.journal_potions and tool_id in eco.POTION_MUTATIONS:
            return self._potions_wanted(s, tool_id) > 0
        if tool_id == "Shovel":
            return not any(i.get("toolId") == "Shovel" for i in s["items"])
        return False

    @staticmethod
    def _owned_decor(s) -> set:
        owned = {i.get("decorId") for i in s["items"] if i.get("decorId")}
        garden = (s["data"].get("garden") or {})
        for objs in (garden.get("tileObjects") or {}, garden.get("boardwalkTileObjects") or {}):
            owned |= {o.get("decorId") for o in objs.values() if o and o.get("decorId")}
        return owned

    # Shop key -> stall the player stands at. Event shops only stock while
    # their weather (or the Spooky season) is on; the weather stall serves
    # whichever weather shop is active.
    STALL_FOR = {"seed": "seed", "egg": "egg", "tool": "tool", "decor": "decor",
                 "rain": "weather", "snow": "weather", "dawn": "weather", "amber": "weather",
                 "thunder": "weather", "spooky": "spooky"}
    EVENT_SHOPS = ("rain", "snow", "dawn", "amber", "thunder", "spooky")

    def _shop_keys(self):
        keys = list(self.shops)
        if self.buy_event_shops:
            keys += [k for k in self.EVENT_SHOPS if k not in keys]
        return keys

    def _shopping_list(self, s) -> Dict[str, List[Tuple[dict, int]]]:
        wanted: Dict[str, List[Tuple[dict, int]]] = {}
        coins = s["coins"]
        skip_seeds = self._never_buy_seeds(s)  # siloed / Journal-complete species
        self._slot_blocked = set()  # shops holding a missing species we have no bag slot for
        goal, floor = self._saving_for(s), self._savings_floor(s)
        goal_price = (eco.CROPS.get(goal) or {}).get("seedPrice", 0)
        in_stock = goal and any((e or {}).get("species") == goal and int(e.get("initialStock", 0)) > 0
                                for k in self._shop_keys() if self.STALL_FOR.get(k) in eco.STALLS
                                for e in (s["shops"].get(k) or {}).get("inventory") or [])
        set_aside = goal_price if in_stock and coins - self.min_coins >= goal_price else 0
        coins -= set_aside  # it is here and we can pay: nothing else may spend this
        # Items that would take a new bag slot are skipped while the bag is
        # nearly full; stacks the bag already holds still fill up.
        free_slots = INVENTORY_CAPACITY - self._bag_used(s) - BAG_SLOTS_RESERVED
        held = {i.get("species") or i.get("eggId") or i.get("toolId") or i.get("decorId")
                for i in s["items"] if i.get("itemType") in ("Seed", "Egg", "Tool", "Decor")}
        # A purchase joins a stack kept in storage without touching the bag.
        held |= self._stored_stacks(s)
        for shop_key in self._shop_keys():
            if self.STALL_FOR.get(shop_key) not in eco.STALLS:
                continue  # no stall for it on this map (e.g. Spooky out of season)
            shop = s["shops"].get(shop_key) or {}
            restock = shop.get("restockId")
            if not restock:
                continue
            mine = s["purchases"].get(shop_key) or {}
            bought = (mine.get("purchases") or {}) if mine.get("restockId") == restock else {}
            # What can log a missing species first. Then potions: each one is a
            # sure Journal entry for a fraction of an egg's price, so eggs must
            # not spend the balance down before them.
            stock = sorted((e for e in shop.get("inventory") or [] if e), key=lambda e: (
                not self._logs_new_species(s, e.get("species") or e.get("eggId") or ""),
                e.get("toolId") not in eco.POTION_MUTATIONS))
            for entry in stock:
                key = entry.get("species") or entry.get("eggId") or entry.get("toolId") or entry.get("decorId")
                left = int(entry.get("initialStock", 0)) - int(bought.get(key, 0))
                if left <= 0:
                    continue
                if entry.get("itemType") == "Decor":
                    continue  # buildings: one-time purchases, never bought automatically
                if shop_key == "tool" and not self._tool_needed(s, key):
                    continue
                if (shop_key, key) in self._unbuyable or (shop_key, restock) in self._bought_restocks:
                    continue
                kind = entry.get("itemType")
                if kind == "Seed" and key in skip_seeds:
                    continue
                # Favorited stacks and never-use settings: the bot never plants
                # or hatches them, so don't buy more.
                if kind == "Seed" and (key in s["locked"] or key in self.never_plant):
                    continue
                # The seed we saved up for is a one-off: never buy a second one.
                if kind == "Seed" and key == self.save_for_seed and key != goal:
                    continue
                if kind == "Egg" and (key in s["locked"] or key in self.never_hatch):
                    continue
                # Journal-first only grows eggs that can still log something,
                # so an egg with nothing left to log just piles up in the bag.
                if kind == "Egg" and self._journal_active(s) and self._egg_journal_value(s, key) <= 0:
                    continue
                if kind == "Egg":
                    left = min(left, self._egg_buy_limit(s, key, coins))
                    if left <= 0:
                        continue
                if key not in held:
                    # Seeds about to leave the shop may use the reserved slots.
                    last_chance = kind == "Seed" and eco.leaving_soon(key, s["now"]) \
                        and free_slots + BAG_SLOTS_RESERVED > 1
                    # A missing species may take any slot there is.
                    if self._logs_new_species(s, key):
                        if free_slots + BAG_SLOTS_RESERVED <= 0:
                            self._slot_blocked.add(shop_key)
                            continue
                    elif free_slots <= 0 and not last_chance:
                        continue
                    free_slots -= 1
                if (kind == "Seed" and eco.CROPS.get(key, {}).get("webUnavailable")) or (
                        kind == "Egg" and eco.EGGS.get(key, {}).get("webUnavailable")):
                    continue  # not sold to web clients; the server would reject it
                price = (eco.CROPS.get(key, {}).get("seedPrice", 0) if kind == "Seed"
                         else eco.EGGS.get(key, {}).get("price", 0) if kind == "Egg"
                         else eco.POTION_COIN_PRICES.get(key, 0) if kind == "Tool" else 0)
                if kind == "Tool" and key in eco.POTION_MUTATIONS:
                    # Journal potions: only as many as species still need, and
                    # never dipping into the coin reserve.
                    left = min(left, self._potions_wanted(s, key))
                    if price:
                        left = min(left, max(0, int((coins - self.potion_coin_reserve) // price)))
                    if left <= 0:
                        continue
                if kind == "Seed" and key == goal:
                    left = min(left, 1)
                    coins, set_aside = coins + set_aside, 0
                elif kind == "Seed" and price >= BIG_SEED_PRICE:
                    if key in EARNS_WHILE_SAVING:
                        # Once the goal's price is banked it stays banked.
                        keep = goal_price if coins >= goal_price else 0
                    else:
                        # With nothing to save for, a copy of a seed we already
                        # logged still leaves the coin reserve alone.
                        keep = floor if self._logs_new_species(s, key) else max(floor, self.egg_coin_reserve)
                    left = min(left, max(0, int((coins - keep) // price)))
                    if left <= 0:
                        continue
                if price:
                    affordable = int((coins - self.min_coins) // price)
                    left = min(left, max(0, affordable))
                    if left <= 0:
                        continue
                    coins -= price * left
                elif coins < max(self.min_coins, 1_000_000):
                    continue  # tools only once the account has some money
                item = {k: v for k, v in entry.items() if k != "initialStock"}
                wanted.setdefault(shop_key, []).append((item, left))
        self._add_quest_buys(s, wanted, held, coins)
        return wanted

    @staticmethod
    def _load_unbuyable() -> set:
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                saved = json.load(f).get("unbuyable", [])
        except (OSError, ValueError):
            return set()
        now = time.time()
        return {(shop, key) for shop, key, at in saved if now - at < REJECTION_TTL_S}

    def _learn_rejections(self):
        learned = False
        while self.client.rejected_commands:
            cmd = self.client.rejected_commands.pop()
            if cmd.get("type") == "PurchaseShopItem":
                item = cmd.get("item") or {}
                key = item.get("species") or item.get("eggId") or item.get("toolId") or item.get("decorId")
                if (cmd.get("shop"), key) not in self._unbuyable:
                    self._unbuyable.add((cmd.get("shop"), key))
                    learned = True
        if learned:
            try:
                try:
                    with open(STATE_FILE, encoding="utf-8") as f:
                        state = json.load(f)
                except (OSError, ValueError):
                    state = {}
                known = {(s_, k) for s_, k, _ in state.get("unbuyable", [])}
                now = time.time()
                state["unbuyable"] = [x for x in state.get("unbuyable", []) if now - x[2] < REJECTION_TTL_S] + [
                    [s_, k, now] for s_, k in self._unbuyable if (s_, k) not in known
                ]
                write_private_json(STATE_FILE, state)
            except OSError:
                pass

    async def shop_if_restocked(self, s) -> bool:
        if not self.shops:
            return False
        self._learn_rejections()
        wanted = self._shopping_list(s)
        if self._slot_blocked and await self.sell_if_needed(s, force=True):
            self._log("shop: sold crops to make room for something the Journal is missing")
            return True
        if not wanted:
            return False
        for k in wanted.keys() - self._slot_blocked:  # one trip per restock per stall, even if the server lags
            self._bought_restocks.add((k, (s["shops"].get(k) or {}).get("restockId")))

        stall_seed = eco.STALLS["seed"]["stand"]
        await teleport(self.client, self.gs,
                       random.randint(*stall_seed["x"]), random.randint(*stall_seed["y"]))
        order = [k for k in ("seed", "egg", "tool", "decor") + self.EVENT_SHOPS if k in wanted]
        total = 0
        for shop_key in order:
            stand = eco.STALLS[self.STALL_FOR[shop_key]]["stand"]
            here = current_position(self.gs)
            if not (here and stand["x"][0] <= here[0] <= stand["x"][1] and stand["y"][0] <= here[1] <= stand["y"][1]):
                await walk_to(self.client, self.gs, random.randint(*stand["x"]), random.randint(*stand["y"]))
                await asyncio.sleep(random.uniform(0.3, 0.8))
            await self._send({"scopePath": SCOPE, "type": "SetPlayerInteraction", "interaction": shop_key})
            await asyncio.sleep(random.uniform(0.9, 1.8))
            for item, count in wanted[shop_key]:
                if not self.client.is_connected:
                    return True
                # "Buy all": one purchase for the whole stack, like the shop's button.
                cmd = {"type": "PurchaseShopItem", "shop": shop_key, "viewMode": "grid", "item": item}
                if count > 1:
                    cmd["quantity"] = count
                await self.client.send_command(cmd)
                total += count
                await asyncio.sleep(random.uniform(0.4, 1.0))
                self._learn_rejections()
                await asyncio.sleep(random.uniform(0.3, 0.9))
            await self._send({"scopePath": SCOPE, "type": "SetPlayerInteraction", "interaction": None})
            await asyncio.sleep(random.uniform(0.4, 1.0))
        self._log(f"restock: bought {total} item(s) from {', '.join(order)}")
        await go_home(self.client, self.gs)
        return True
