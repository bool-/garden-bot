"""The Brain: one loop that plays the whole game (see common.py for the overview)."""

from utils.private_file import write_private_json

from .common import *  # noqa: F401,F403
from .common import _now_ms  # noqa: F401
from .eggs import EggsMixin
from .garden import GardenMixin
from .hatchteam import HatchTeamMixin
from .journal import JournalMixin
from .milestones import MilestonesMixin
from .pets import PetsMixin
from .quests import QuestsMixin
from .rolls import RollsMixin
from .selling import SellingMixin
from .shopping import ShoppingMixin
from .storage import StorageMixin
from .binders import BindersMixin
from .thundercharge import ThunderchargeMixin
from .toolbox import ToolboxMixin
from .trail import TrailMixin


class Brain(PetsMixin, ShoppingMixin, SellingMixin, GardenMixin, EggsMixin, JournalMixin, StorageMixin, BindersMixin,
            ThunderchargeMixin, HatchTeamMixin, MilestonesMixin, ToolboxMixin, QuestsMixin, TrailMixin, RollsMixin):
    def __init__(self, client, game_state, cfg: Dict[str, Any]):
        self.client = client
        self.gs = game_state
        self.cfg = dict(cfg)
        self._apply_cfg(self.cfg)
        # Read by the UI (another thread): plain attributes, replaced not mutated.
        self.paused = False
        self.action = "starting"
        self.events = collections.deque(maxlen=200)  # (epoch seconds, text)
        self.counters = collections.Counter()
        self.last_plan: Dict[str, Any] = {}
        self.requests = collections.deque()  # one-off actions queued by the UI ("sell", "shop")
        self._pending_harvest = {}  # (tile, slotIndex) -> time sent, not yet removed by server
        self._bought_restocks = set()  # (shop, restockId) we already shopped
        self._original_pets = None  # ids of pets the account had when the bot started
        self._journal_pending = set()  # (species, variant) logged, not yet in server state
        self._camera_asked_at = 0.0
        self._rejections_seen = 0.0  # time of the newest rejection already logged
        self._journal_done = False
        self._camera_accepted = False
        self._data_build = str(eco.GAME.get("build"))
        self._unbuyable = self._load_unbuyable()
        self._slot_blocked = set()
        self._potion_pending = {}  # (species, mutation) -> time a potion was used
        self._thunder_errand = self._load_errand()  # wolf swap a restart cut short
        self._hatch_errand = self._load_errand("hatch_errand")  # hatch-boost swaps to undo
        self._hatch_last_at = 0.0
        self._hatch_boost_off_until = 0.0
        self._claim_pending = None  # (species, milestone, reward, time sent)
        self._claim_off_until = 0.0
        self._quest_pending = None  # (claim id, what it gives, time sent)
        self._water_last = None  # (plants the quests still needed, time) of the last watering
        self._crystal_last = None  # (crystals the quests still needed, time) of the last one placed
        self._quest_retry_at = {}  # claim id -> earliest next try
        self._team_joined = {}  # pet id -> time the team step swapped it in
        self._thunder_last_at = 0.0
        self._thunder_next_at = 0.0
        self._thunder_since = 0.0  # when the wolf joined the team to cool down; 0 = it didn't
        self._cleansed_at = {}  # (tile, slot id) -> time a cleanser was used
        self._capsules_opened_at = {}
        self._building_tried_at = {}  # storage building -> time we tried to buy it
        self._building_bad_tiles = set()
        self._building_last_place = {}  # storage building -> (tile, time) of the last try
        self._moved_at = {}  # (destination, item key) -> time a stack was sent there
        self._silo_off_until = 0.0  # a stack would not come out: plant from the bag only
        self._bag_full_logged_at = 0.0
        # (tile, slotIndex, endTime) -> when we first saw it ripe and stamped
        self._stamped_since = self._load_stamped_since()
        self._stamped_saved = dict(self._stamped_since)
        self._roll_times = collections.deque()  # when fast crops were harvested to roll again
        self._topping_up = set()  # pet ids being fed back to a full bar

    # ------------------------------------------------------------- settings
    # Every setting the UI can edit: config key -> (attribute, type).
    SETTINGS = {
        "min_coins_to_keep": ("min_coins", int),
        "buy_shops": ("shops", list),
        "hold_for_gold_min_base_price": ("hold_min_base", int),
        # A ripe Gold/Rainbow crop waits up to this many hours for the weather
        # and lunar mutations it still lacks. 0 = harvest it once ripe.
        "stamped_weather_wait_hours": ("weather_wait_h", float),
        # A ripe crop without a stamp waits up to this many hours for Frozen or
        # Thunderstruck, if it is valuable and slow to regrow. 0 = don't wait.
        "plain_weather_wait_hours": ("plain_wait_h", float),
        # Field Rainbow granters in every team slot, ahead of Journal pets.
        "rainbow_team": ("rainbow_team", bool),
        "food_tiles_per_pet": ("food_tiles_per_pet", int),
        # Feed a pet only once its hunger bar drops below this share of full
        # (a starving pet is always fed).
        "feed_pets_below": ("feed_below", float),
        "sell_when_produce_count": ("sell_at_produce", int),
        "sell_when_value_over": ("sell_at_value", int),
        "harvest_batch": ("harvest_batch", int),
        "never_plant": ("never_plant", set),
        "never_harvest": ("never_harvest", set),
        "tools_to_buy": ("tools_to_buy", set),
        "egg_tiles": ("egg_tiles", int),
        "big_egg_share": ("big_egg_share", float),
        "cheap_crop_value": ("cheap_crop_value", int),
        "never_hatch": ("never_hatch", set),
        "sell_original_pets": ("sell_original_pets", bool),
        # Per stamp: keep this many Gold granters AND this many Rainbow
        # granters in the bag (plus the best one for any other stamp the crop
        # Journal still lacks). Before 2026-12 it meant the top N overall.
        "spare_granters_to_keep": ("spare_granters", int),
        "sell_pets_when_count": ("sell_pets_at", int),
        "upgrade_when_better_by": ("upgrade_factor", float),
        "upgrades_per_tick": ("upgrade_per_tick", int),
        "journal": ("journal_enabled", bool),
        "journal_tiles": ("journal_tiles", int),
        "focus": ("focus", str),
        "buy_event_shops": ("buy_event_shops", bool),
        "use_seed_silo": ("use_seed_silo", bool),
        # Buy a Tool Shack once (magic dust), keep the tools the bot never
        # uses in it, and put a Feeding Trough from the bag on the boardwalk.
        "use_tool_shack": ("use_tool_shack", bool),
        "hutch_best_per_species": ("hutch_best_per_species", bool),
        "journal_potions": ("journal_potions", bool),
        "potion_coin_reserve": ("potion_coin_reserve", int),
        # Egg buying limits. Eggs never take the balance below the reserve;
        # an egg is restocked only up to what the egg tiles can hatch in this
        # many days; and Journal-first skips eggs whose price per expected new
        # Journal entry is higher than this, unless they can still hatch a
        # species never logged. 0 turns a limit off.
        "egg_coin_reserve": ("egg_coin_reserve", int),
        "egg_stock_days": ("egg_stock_days", float),
        # Save up for this seed (e.g. MoonCelestial): eggs and other very
        # expensive seeds leave its price alone until we hold or grow it.
        "save_for_seed": ("save_for_seed", str),
        "egg_max_cost_per_entry": ("egg_max_cost_per_entry", int),
    }
    DEFAULTS = {
        "min_coins_to_keep": 0, "buy_shops": ["seed", "egg"], "hold_for_gold_min_base_price": 100_000,
        "stamped_weather_wait_hours": 72, "plain_weather_wait_hours": 12,
        "rainbow_team": False, "feed_pets_below": 0.8,
        "food_tiles_per_pet": 2, "sell_when_produce_count": 20, "sell_when_value_over": 5_000_000,
        "harvest_batch": 12, "never_plant": [], "never_harvest": [], "tools_to_buy": [], "egg_tiles": 8,
        "big_egg_share": 0.25, "cheap_crop_value": 10_000, "never_hatch": [], "sell_original_pets": False,
        "spare_granters_to_keep": 2, "sell_pets_when_count": 4, "upgrade_when_better_by": 10,
        "upgrades_per_tick": 3, "journal": True, "journal_tiles": 6, "focus": "journal_then_profit", "buy_event_shops": True,
        "use_seed_silo": False, "use_tool_shack": False, "hutch_best_per_species": False,
        "journal_potions": False, "potion_coin_reserve": 20_000_000_000,
        "save_for_seed": "",
        "egg_coin_reserve": 20_000_000_000, "egg_stock_days": 2.0, "egg_max_cost_per_entry": 2_000_000_000,
    }

    def _apply_cfg(self, cfg: Dict[str, Any]):
        for key, (attr, kind) in self.SETTINGS.items():
            value = cfg.get(key, self.DEFAULTS[key])
            setattr(self, attr, kind(value))

    def settings(self) -> Dict[str, Any]:
        """Current value of every editable setting (for the UI)."""
        return {key: self.cfg.get(key, self.DEFAULTS[key]) for key in self.SETTINGS}

    def apply_settings(self, updates: Dict[str, Any], save: bool = True):
        """Change settings live (UI thread safe: plain attribute swaps) and
        persist them to the brain section of bot_config.json."""
        updates = {k: v for k, v in updates.items() if k in self.SETTINGS}
        if not updates:
            return
        cfg = dict(self.cfg)
        cfg.update(updates)
        self.cfg = cfg
        self._apply_cfg(cfg)
        self._log("settings: " + ", ".join(f"{k}={v}" for k, v in updates.items()))
        if save:
            from config import save_brain_settings
            save_brain_settings(updates)

    @staticmethod
    def _describe_command(cmd: Dict[str, Any]) -> str:
        kind = cmd.get("type", "command")
        if kind == "PurchaseShopItem":
            item = cmd.get("item") or {}
            name = item.get("species") or item.get("eggId") or item.get("toolId") or item.get("decorId") or "item"
            noun = {"Seed": " seed", "Egg": "", "Tool": "", "Decor": ""}.get(item.get("itemType"), "")
            return f"buy {name}{noun}"
        if kind == "HarvestCrop":
            return f"harvest tile {cmd.get('slot')}"
        if kind == "PlantSeed":
            return f"plant {cmd.get('species')} on tile {cmd.get('slot')}"
        if kind == "FeedPet":
            return "feed a pet"
        if kind == "LogItem":
            return "log a Journal entry"
        return kind

    def _log_rejections(self):
        """Every server rejection becomes a readable Activity line (what + why)."""
        for r in list(getattr(self.client, "rejection_log", []) or []):
            if r["t"] <= self._rejections_seen:
                continue
            self._rejections_seen = r["t"]
            self._log(f"rejected by server: {self._describe_command(r['command'])} ({r['code']})")

    def request(self, action: str):
        """Queue a one-off action from the UI: "sell" or "shop"."""
        if action in ("sell", "shop"):
            self.requests.append(action)

    def request_unlock(self, item_ids):
        """Queue unlocking items (the in-game lock that keeps them from being
        sold or fed). Only items that are currently locked get toggled."""
        ids = [str(i) for i in item_ids or [] if i]
        if ids:
            self.requests.append(("unlock", ids))

    async def _handle_requests(self, s) -> bool:
        if not self.requests:
            return False
        action = self.requests.popleft()
        if isinstance(action, tuple) and action[0] == "unlock":
            self.action = "unlocking items (requested)"
            done = 0
            for item_id in action[1]:
                if item_id in s["locked"]:  # ToggleLockItem flips: never lock by mistake
                    await self.client.send_command({"type": "ToggleLockItem", "itemId": item_id})
                    s["locked"].discard(item_id)
                    done += 1
                    await asyncio.sleep(random.uniform(0.4, 0.9))
            self._log(f"unlocked {done} item(s)" if done else "unlock: those items weren't locked")
            return True
        if action == "sell":
            self.action = "selling (requested)"
            if not await self.sell_if_needed(s, force=True):
                self._log("sell now: nothing to sell")
            return True
        if action == "shop":
            self.action = "shopping (requested)"
            self._bought_restocks.clear()
            if not await self.shop_if_restocked(s):
                self._log("shop now: nothing left to buy this restock")
            return True
        return False

    # ------------------------------------------------------------------ state
    def _snapshot(self):
        slot = self.gs.get_player_slot()
        full = self.gs.get_full_state()
        if not slot or not full:
            return None
        data = slot.get("data") or {}
        inv = data.get("inventory") or {}
        if self._original_pets is None:
            self._original_pets = self._load_original_pets(data, inv)
        return {
            "slot": slot,
            "data": data,
            "items": inv.get("items") or [],
            "locked": set(inv.get("favoritedItemIds") or []),
            "garden": (data.get("garden") or {}).get("tileObjects") or {},
            "pets": data.get("petSlots") or [],
            "coins": data.get("coinsCount", 0),
            "held": (slot.get("heldItem") or {}).get("itemId"),
            "shops": full["child"]["data"].get("shops") or {},
            "purchases": data.get("shopPurchases") or {},
            "now": _now_ms(full),
        }

    def _seed_counts(self, s, bag_only: bool = False) -> Dict[str, int]:
        """Seeds in the bag, plus the ones in the Seed Silo (planting one of
        those takes it out first, see _fetch_seed)."""
        out: Dict[str, int] = {}
        for i in s["items"] + ([] if bag_only else self._silo_seeds(s)):
            if i.get("itemType") == "Seed" and i.get("species"):
                out[i["species"]] = out.get(i["species"], 0) + int(i.get("quantity", 1))
        return out

    @staticmethod
    def _bag_used(s) -> int:
        """Bag slots in use. Items pinned to the tool ring don't take one."""
        ring = {(p.get("itemType"), p.get("id"))
                for p in (s["data"].get("inventory") or {}).get("toolRing") or [] if p}
        if not ring:
            return len(s["items"])
        return sum(1 for i in s["items"] if (i.get("itemType"), i.get("id") or i.get("species") or i.get("toolId")
                                             or i.get("eggId") or i.get("decorId")) not in ring)

    def _usable_seeds(self, s) -> Dict[str, int]:
        return {
            sp: q for sp, q in self._seed_counts(s).items()
            if q > 0 and sp not in s["locked"] and sp not in self.never_plant and sp in eco.CROPS
        }

    @staticmethod
    def _load_original_pets(data, inv) -> set:
        """Pets the account had before the bot's first run. Saved once, so a
        restart doesn't mark every pet the bot hatched as unsellable."""
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = {}
        if "original_pets" in state:
            return set(state["original_pets"])
        pets = {p.get("id") for p in (data.get("petSlots") or []) if p} | {
            i.get("id") for i in (inv.get("items") or []) if i.get("itemType") == "Pet"
        }
        state["original_pets"] = sorted(x for x in pets if x)
        try:
            write_private_json(STATE_FILE, state)
        except OSError:
            pass
        return pets

    @staticmethod
    def _produce(s) -> List[dict]:
        return [i for i in s["items"] if i.get("itemType") == "Produce" and i.get("id") not in s["locked"]]

    def _has_granters(self, s) -> bool:
        """A Gold/Rainbow pet is on the team (fed or not: the bot feeds it).
        This, not current hunger, decides whether valuable crops are held
        for a stamp; a hungry moment must not trigger a sell-everything."""
        return any(eco.GRANTER_ABILITIES & set(p.get("abilities") or []) for p in s["pets"] if p)

    FOCUSES = ("journal_then_profit", "profit", "journal", "pets")

    @property
    def journal_first_active(self) -> bool:
        if not self.journal_enabled:
            return False
        if self.focus == "journal":
            return True
        return self.focus == "journal_then_profit" and not self._journal_done

    @property
    def effective_egg_tiles(self) -> int:
        """Pets focus: many more hatch rolls for Gold/Rainbow pets."""
        return max(self.egg_tiles, 30) if self.focus == "pets" else self.egg_tiles

    def _update_journal_goal(self, s):
        """Journal-first ends by itself once nothing loggable is left."""
        if self.focus != "journal_then_profit" or not self.journal_enabled or not self._has_camera(s):
            return
        unlogged_eggs = False
        logged_pets = set((s["data"].get("journal") or {}).get("pets") or {})
        for egg in self._usable_eggs(s):
            if any(p not in logged_pets for p in (eco.EGGS.get(egg) or {}).get("weights") or {}):
                unlogged_eggs = True
                break
        growing_unlogged = any((o or {}).get("species") in self._journal_wanted_species(s)
                               for o in s["garden"].values())
        done = not self._journal_wanted_species(s) and not unlogged_eggs and not growing_unlogged \
            and not self._journal_targets(s) and not self._variant_hunt_species(s, any_focus=True) \
            and not self._patch_hunt(s, any_focus=True) and not self._variant_rolls(s, any_focus=True) \
            and not any(self._ring_needs(s, t) for t in set(self._binder_rings(s, any_focus=True).values()))
        if done and not self._journal_done:
            self._log("journal: nothing left the bot can log, switching to profit")
        self._journal_done = done

    def _granters_working(self, s) -> bool:
        return any(
            (p.get("hunger") or 0) > 0 and eco.GRANTER_ABILITIES & set(p.get("abilities") or [])
            for p in s["pets"] if p
        )

    def _food_plan(self, s) -> Dict[str, str]:
        """pet id -> crop species we farm for it."""
        seeds = self._usable_seeds(s)
        plan = {}
        pets = [p for p in s["pets"] if p]
        # The ThunderWolf mostly waits in the hutch. Its plants take a day to
        # bear, so they stay while the Journal still has crops for it to charge.
        wolf = self._thunder_pet(s) if self.journal_first_active and self._journal_active(s) else None
        if wolf and wolf[1] != "team" and any(
                "Thundercharged" not in self._logged_crop_variants(s, sp) for sp in self._journal(s).get("produce") or {}):
            pets.append(wolf[0])
        for p in pets:
            food = eco.best_food_species(p.get("petSpecies"), list(seeds))
            if food:
                plan[p["id"]] = food
        return plan

    def _log(self, text: str):
        self.events.append((time.time(), text))
        print(f"[brain] {text}")

    def _summarize(self, s) -> Dict[str, Any]:
        """Snapshot of the brain's view for the UI."""
        held = len(self._weather_holds(s) | self._plain_holds(s))
        pets = {p.get("petSpecies"): self._food_plan(s).get(p["id"]) for p in s["pets"] if p}
        return {
            "coins": s["coins"],
            "granters_working": self._granters_working(s),
            "held_for_weather": held,
            "ready_to_harvest": len(self._harvest_targets(s)),
            "egg_tiles": len(self._egg_tiles(s)),
            "goal": "journal" if self.journal_first_active else ("pets" if self.focus == "pets" else "profit"),
            "journal_crops": len((s["data"].get("journal") or {}).get("produce") or {}),
            "journal_hunt_species": len(self._variant_hunt_species(s)),
            "journal_pets": len((s["data"].get("journal") or {}).get("pets") or {}),
            "journal_total_crops": len(eco.CROPS),
            "journal_total_pets": len(eco.PETS),
            "empty_tiles": len(self._empty_tiles(s)),
            "food_plan": pets,
            "inventory": f"{self._bag_used(s)}/{INVENTORY_CAPACITY}",
        }

    # --------------------------------------------------------------- actions
    async def _send(self, msg):
        await self.client.send(msg)

    async def _select(self, s, item_id: str):
        """Hotbar/inventory click: hold an item (seed species or item uuid)."""
        if s["held"] == item_id:
            return
        await self.client.send_command({"type": "SetSelectedItem", "itemId": item_id, "decorRotation": 0})
        await self._send({"scopePath": SCOPE, "type": "PickupObject"})
        s["held"] = item_id
        await asyncio.sleep(random.uniform(0.25, 0.7))

    def _next_item_id(self, s, after_key: str) -> Optional[str]:
        """What the hand switches to if the held stack runs out (the real client
        always sends this)."""
        keys = [i.get("id") or i.get("species") or i.get("toolId") or i.get("eggId") for i in s["items"]]
        keys = [k for k in keys if k]
        if after_key in keys:
            idx = keys.index(after_key)
            for k in keys[idx + 1:] + keys[:idx]:
                if k != after_key:
                    return k
        return None

    async def _harvest_slot(self, s, tile: int, slot_index: int) -> Optional[str]:
        if not await walk_to_tile(self.client, self.gs, tile):
            return None
        crop_id = str(uuid.uuid4())
        # The server addresses a grow slot by its slotId, which stops matching
        # the list position once earlier slots have been harvested.
        slots = ((s.get("garden") or {}).get(str(tile)) or {}).get("slots") or []
        slot_id = slot_index
        if 0 <= slot_index < len(slots):
            slot_id = slots[slot_index].get("slotId", slot_index)
        await self.client.send_command(
            {"type": "HarvestCrop", "slot": tile, "slotsIndex": slot_id, "cropItemId": crop_id}
        )
        self._pending_harvest[(tile, slot_index)] = time.time()
        s["held"] = crop_id
        return crop_id

    # ------------------------------------------------------------------ loop
    async def tick(self) -> bool:
        s = self._snapshot()
        if not s:
            return False
        # Forget pending harvests the server has now removed or regrown.
        # A harvest the server rejected (full bag) leaves the crop ripe; retry
        # it after a while instead of skipping that tile forever.
        still = {}
        for (tile, idx), sent in self._pending_harvest.items():
            if time.time() - sent > PENDING_HARVEST_TTL_S:
                continue
            obj = s["garden"].get(str(tile))
            sl = ((obj or {}).get("slots") or [None] * (idx + 1))
            sl = sl[idx] if idx < len(sl) else None
            if sl and s["now"] >= sl.get("endTime", 0):
                still[(tile, idx)] = sent
        self._pending_harvest = still

        self._log_rejections()
        try:
            self._update_journal_goal(s)
        except Exception as e:
            print(f"[brain] journal goal check failed: {e!r}")
        try:
            plan = self._summarize(s)
        except Exception:
            plan = None
        if plan is not None:
            # Bench labels come from the brain's own keep policy (the UI used
            # to mirror an old copy). Own try: a bug here must not freeze the plan.
            try:
                plan["bench"] = self._bench_plan(s)
            except Exception as e:
                print(f"[brain] bench plan failed: {e!r}")
            self.last_plan = plan
        self._save_stamped_since()
        names = {"care_for_pets": "feeding pets", "improve_team_step": "improving team",
                 "shop_if_restocked": "shopping", "sell_if_needed": "selling",
                 "sell_pets_step": "selling pets", "hatch_step": "hatching eggs", "finish_hatch_errand": "restoring the team",
                 "harvest_valuable_step": "harvesting", "plant_step": "planting",
                 "upgrade_step": "upgrading tiles", "reroll_step": "rerolling rare patches", "harvest_cheap_step": "harvesting cheap crops",
                 "journal_step": "logging journal", "camera_step": "getting the Camera",
                 "hutch_step": "filling the hutch", "silo_step": "storing seeds", "shack_step": "storing tools",
                 "potion_step": "using journal potions", "milestone_step": "claiming journal rewards", "thundercharge_step": "thundercharging crops",
                 "quest_step": "claiming quest rewards", "crystal_step": "placing a quest crystal",
                 "water_step": "watering for a quest",
                 "cleanse_step": "cleansing crops", "capsule_step": "opening capsules"}
        if await self._handle_requests(s):
            return True
        steps = [self.finish_hatch_errand, self.care_for_pets, self.improve_team_step, self.camera_step, self.journal_step, self.milestone_step,
                 self.quest_step, self.crystal_step, self.water_step,
                 self.thundercharge_step,
                 self.potion_step, self.cleanse_step, self.capsule_step,
                 self.shop_if_restocked, self.sell_if_needed, self.hutch_step, self.silo_step, self.shack_step,
                 self.sell_pets_step, self.hatch_step,
                 self.harvest_valuable_step, self.plant_step, self.upgrade_step,
                 self.harvest_cheap_step, self.reroll_step]
        if self._bag_used(s) >= INVENTORY_CAPACITY:
            # Full bag: every harvest (pet food included) is rejected until
            # something is sold, so make room first. Log new Journal entries
            # before that (LogItem needs no room) so nothing is sold unlogged.
            first = [self.finish_hatch_errand, self.journal_step, self.sell_pets_step, self.sell_if_needed]
            steps = first + [x for x in steps if x not in first]
        for step in steps:
            self.action = names.get(step.__name__, step.__name__)
            if await step(s):
                self.counters[self.action] += 1
                return True
        self.action = "idle"
        if self._bag_used(s) >= INVENTORY_CAPACITY:
            self._log_bag_full(s)
        return False

    def _log_bag_full(self, s):
        """A full bag with nothing to sell stops every harvest: say why, at
        most every 10 minutes. Log only; kept pets are never auto-sold."""
        if time.time() - getattr(self, "_bag_full_logged_at", 0.0) < 600:
            return
        self._bag_full_logged_at = time.time()
        try:
            reasons = collections.Counter(self._bench_plan(s).values())
        except Exception as e:
            reasons = collections.Counter({f"unknown ({e!r})": 1})
        kept = sum(n for r, n in reasons.items() if r != self.SELL_REASON)
        seeds = sum(1 for i in s["items"] if i.get("itemType") == "Seed")
        detail = ", ".join(f"{n} {r}" for r, n in reasons.most_common())
        self._log(f"bag full, nothing to sell: {kept} pets kept ({detail}), {seeds} seed stacks")

    async def _refresh_game_data_if_needed(self):
        """New game build -> re-extract the tables from the client and reload."""
        build = str(getattr(self.client, "version", "") or "")
        if not build or build == self._data_build:
            return
        from automation import gamedata
        room = self.gs.get("room_id") or "MG1"
        self._data_build = build  # don't retry every tick if extraction fails
        await asyncio.to_thread(gamedata.ensure_current, room)
        self._log(f"game data reloaded for build {eco.reload()}")

    async def run(self):
        try:
            await asyncio.sleep(random.uniform(14, 22))  # page load + look around
            while True:
                did = False
                await self._refresh_game_data_if_needed()
                if self.paused:
                    self.action = "paused"
                    await asyncio.sleep(1.0)
                    continue
                try:
                    async with self.client.body_lock:
                        did = await self.tick()
                except RuntimeError:
                    break  # connection lost
                except Exception as e:  # keep playing; log and carry on
                    self._log(f"error: {e!r}")
                await asyncio.sleep(random.uniform(1.5, 4.0) if did else random.uniform(8, 20))
        except asyncio.CancelledError:
            pass
