"""Claims the rewards for logging enough variants of one species.

The Journal gives a crop species rewards at 5 and 10 logged variants and a pet
species at 2 and 4. The server lists claimed ones in milestonesClaimed. The
table is copied from the game client (build 2540).
"""

from .common import *  # noqa: F401,F403
from .storage import SHACK

CLAIM_CONFIRM_S = 30  # the server state shows a claim well within this
CLAIM_BACKOFF_S = 6 * 3600  # after a rejection or an unconfirmed claim
CLAIM_FREE_SLOTS = BAG_SLOTS_RESERVED + 4  # a reward never opens a stack beyond this
STACK_MAX = {"WateringCan": 99, "HydroCleanser": 99, "LunarCleanser": 99, "ReplenishPotion": 99, "XPPotion": 99,
             "GoldPotion": 99, "WetPotion": 99, "ChilledPotion": 99, "FrozenPotion": 99, "ThunderstruckPotion": 99,
             "ThunderchargedPotion": 99, "DawnlitPotion": 99, "DawnboundPotion": 99, "AmberlitPotion": 99,
             "AmberboundPotion": 99}
# What gets a new bag slot first: things the bot uses. The rest follow.
NEW_STACK_ORDER = ["AmberEgg", "MythicalEgg", "ThunderEgg", "GoldPotion", "ThunderchargedPotion", "DawnboundPotion",
                   "AmberboundPotion", "AmberlitPotion", "DawnlitPotion", "ThunderstruckPotion", "FrozenPotion",
                   "ChilledPotion", "WetPotion", "FrostlightEgg", "SnowEgg", "DawnEgg", "LegendaryEgg", "RareEgg"]

# species -> {milestone: (kind, id, amount)}; kind is coins, dust, Egg, Tool or Decor
MILESTONES = {
    "Carrot": {5: ("Egg", "CommonEgg", 1), 10: ("Egg", "CommonEgg", 3)},
    "Cabbage": {5: ("Egg", "CommonEgg", 1), 10: ("Tool", "PlanterPot", 10)},
    "Strawberry": {5: ("Egg", "CommonEgg", 1), 10: ("Tool", "WateringCan", 20)},
    "Aloe": {5: ("Egg", "CommonEgg", 1), 10: ("Tool", "ReplenishPotion", 3)},
    "Beet": {5: ("Egg", "CommonEgg", 1), 10: ("Tool", "HydroCleanser", 3)},
    "Daisy": {5: ("Egg", "CommonEgg", 2), 10: ("Egg", "UncommonEgg", 2)},
    "PurpleDaisy": {5: ("Tool", "DawnCapsule", 10), 10: ("Egg", "DawnEgg", 1)},
    "Clover": {5: ("Egg", "CommonEgg", 2), 10: ("Egg", "UncommonEgg", 2)},
    "FourLeafClover": {5: ("Tool", "RainWardShard", 3), 10: ("Egg", "LegendaryEgg", 1)},
    "Rose": {5: ("Egg", "CommonEgg", 2), 10: ("Egg", "UncommonEgg", 2)},
    "FavaBean": {5: ("Tool", "PlanterPot", 10), 10: ("Tool", "HydroCleanser", 6)},
    "Delphinium": {5: ("Egg", "CommonEgg", 2), 10: ("Egg", "UncommonEgg", 2)},
    "Snowdrop": {5: ("Egg", "CommonEgg", 2), 10: ("Egg", "UncommonEgg", 2)},
    "SnowdropDouble": {5: ("Tool", "FrozenPotion", 3), 10: ("Egg", "SnowEgg", 2)},
    "Blueberry": {5: ("Tool", "XPPotion", 3), 10: ("Tool", "HydroCleanser", 6)},
    "Apple": {5: ("Tool", "ChilledPotion", 3), 10: ("Tool", "HydroCleanser", 6)},
    "OrangeTulip": {5: ("Egg", "CommonEgg", 2), 10: ("Egg", "UncommonEgg", 2)},
    "Tomato": {5: ("Tool", "HungerShard", 1), 10: ("Tool", "HydroCleanser", 6)},
    "Daffodil": {5: ("Egg", "UncommonEgg", 2), 10: ("Tool", "XPShard", 1)},
    "Corn": {5: ("Tool", "LunarCleanser", 3), 10: ("Tool", "WateringCan", 25)},
    "Watermelon": {5: ("Tool", "WetPotion", 3), 10: ("Egg", "RareEgg", 2)},
    "Echeveria": {5: ("Egg", "UncommonEgg", 2), 10: ("Tool", "HungerShard", 2)},
    "Pumpkin": {5: ("Tool", "CarvingKnife", 5), 10: ("Tool", "CarvingKnife", 10)},
    "Cattail": {5: ("Tool", "ThunderstruckPotion", 3), 10: ("Egg", "RareEgg", 1)},
    "VariegatedCattail": {5: ("Tool", "ThunderstruckPotion", 3), 10: ("Egg", "ThunderEgg", 1)},
    "Pear": {5: ("Tool", "LunarCleanser", 3), 10: ("coins", None, 2000000)},
    "Gentian": {5: ("Egg", "UncommonEgg", 2), 10: ("Egg", "RareEgg", 2)},
    "Lavender": {5: ("Tool", "DawnCapsule", 5), 10: ("Egg", "RareEgg", 2)},
    "Coconut": {5: ("Tool", "HydroCleanser", 6), 10: ("Egg", "RareEgg", 1)},
    "PineTree": {5: ("Tool", "SnowWardShard", 2), 10: ("Egg", "SnowEgg", 1)},
    "Banana": {5: ("Tool", "ReplenishPotion", 3), 10: ("Egg", "RareEgg", 1)},
    "Leek": {5: ("Tool", "ChilledPotion", 6), 10: ("Egg", "SnowEgg", 1)},
    "Lily": {5: ("Tool", "WetPotion", 6), 10: ("Egg", "LegendaryEgg", 1)},
    "Saffron": {5: ("Tool", "DawnCapsule", 10), 10: ("Egg", "DawnEgg", 1)},
    "Cardoon": {5: ("Tool", "ThunderWardShard", 2), 10: ("Egg", "ThunderEgg", 1)},
    "Camellia": {5: ("dust", None, 1000), 10: ("Tool", "LunarCleanser", 6)},
    "Squash": {5: ("Tool", "SnowWardShard", 2), 10: ("Tool", "FrozenPotion", 3)},
    "Peach": {5: ("coins", None, 5000000), 10: ("Egg", "RareEgg", 1)},
    "BurrosTail": {5: ("coins", None, 5000000), 10: ("Egg", "RareEgg", 1)},
    "Persimmon": {5: ("Tool", "AmberCapsule", 5), 10: ("Tool", "HungerShard", 3)},
    "Mushroom": {5: ("Tool", "RainWardShard", 3), 10: ("Decor", "MiniFairyCottage", 1)},
    "Cactus": {5: ("dust", None, 2000), 10: ("Egg", "LegendaryEgg", 1)},
    "Bamboo": {5: ("Egg", "LegendaryEgg", 1), 10: ("Tool", "XPPotion", 6)},
    "Eggplant": {5: ("Tool", "DawnlitPotion", 3), 10: ("Tool", "DawnCapsule", 15)},
    "PricklyPear": {5: ("Tool", "ThunderWardShard", 3), 10: ("Tool", "ThunderstruckPotion", 6)},
    "VioletCort": {5: ("Tool", "WetPotion", 9), 10: ("Tool", "HydroCleanser", 9)},
    "Chrysanthemum": {5: ("coins", None, 50000000), 10: ("Tool", "LunarCleanser", 9)},
    "Date": {5: ("Tool", "ReplenishPotion", 6), 10: ("Egg", "LegendaryEgg", 2)},
    "Grape": {5: ("Tool", "XPShard", 1), 10: ("Egg", "LegendaryEgg", 1)},
    "Poinsettia": {5: ("Tool", "ChilledPotion", 9), 10: ("Egg", "SnowEgg", 1)},
    "Habanero": {5: ("Tool", "HungerShard", 2), 10: ("Tool", "AmberlitPotion", 3)},
    "Pepper": {5: ("dust", None, 3000), 10: ("Egg", "LegendaryEgg", 2)},
    "Ube": {5: ("Tool", "DawnCapsule", 15), 10: ("Egg", "DawnEgg", 2)},
    "Milkcap": {5: ("Tool", "ThunderWardShard", 5), 10: ("Decor", "MiniFairyForge", 1)},
    "Lemon": {5: ("Tool", "XPPotion", 6), 10: ("Egg", "MythicalEgg", 1)},
    "PassionFruit": {5: ("coins", None, 100000000), 10: ("Tool", "LunarCleanser", 12)},
    "DragonFruit": {5: ("Tool", "HungerShard", 3), 10: ("Tool", "XPShard", 2)},
    "Cacao": {5: ("dust", None, 3000), 10: ("Egg", "LegendaryEgg", 2)},
    "Lychee": {5: ("Tool", "StrengthShard", 1), 10: ("Egg", "MythicalEgg", 1)},
    "Sunflower": {5: ("Tool", "DawnlitPotion", 6), 10: ("Egg", "LegendaryEgg", 2)},
    "Marigold": {5: ("Tool", "AmberlitPotion", 3), 10: ("Egg", "AmberEgg", 1)},
    "Dawnbreaker": {5: ("Tool", "DawnboundPotion", 1), 10: ("Egg", "MythicalEgg", 1)},
    "Emberbloom": {5: ("Tool", "AmberboundPotion", 1), 10: ("Egg", "AmberEgg", 1)},
    "Embercrown": {5: ("Tool", "AmberboundPotion", 1), 10: ("Egg", "AmberEgg", 2)},
    "Starweaver": {5: ("dust", None, 4000), 10: ("Egg", "MythicalEgg", 1)},
    "ThunderCelestial": {5: ("Tool", "ThunderchargedPotion", 1), 10: ("Egg", "ThunderEgg", 2)},
    "ThunderCelestialShroomPlant": {5: ("Egg", "ThunderEgg", 1), 10: ("Decor", "MiniFairyKeep", 1)},
    "DawnCelestial": {5: ("Tool", "DawnboundPotion", 1), 10: ("Tool", "GoldPotion", 1)},
    "MoonCelestial": {5: ("Tool", "AmberboundPotion", 1), 10: ("Tool", "GoldPotion", 1)},
    "GhostPlant": {5: ("Decor", "HauntLamp", 1), 10: ("Tool", "LunarCleanser", 6)},
    "Foxfire": {5: ("Tool", "AmberCapsule", 10), 10: ("Egg", "LegendaryEgg", 2)},
    "Witchfire": {5: ("Tool", "StrengthShard", 1), 10: ("Egg", "MythicalEgg", 1)},
    "DeadlyNightshade": {5: ("Decor", "Spiderweb", 1), 10: ("Egg", "MythicalEgg", 1)},
    "Potato": {5: ("Egg", "CommonEgg", 2), 10: ("Egg", "UncommonEgg", 2)},
    "ScrubFir": {5: ("Tool", "FrostCapsule", 5), 10: ("Egg", "RareEgg", 2)},
    "ScrubFirDecorated": {5: ("Decor", "ColoredStringLights", 1), 10: ("Egg", "SnowEgg", 2)},
    "BlackTruffle": {5: ("Tool", "FrostCapsule", 10), 10: ("Egg", "SnowEgg", 1)},
    "DouglasFir": {5: ("Tool", "SnowWardShard", 2), 10: ("Egg", "SnowEgg", 1)},
    "Holly": {5: ("Tool", "FrostCapsule", 20), 10: ("Egg", "SnowEgg", 2)},
    "Enoki": {5: ("Tool", "FrostCapsule", 15), 10: ("Egg", "SnowEgg", 1)},
    "VelvetEnoki": {5: ("Tool", "FrostCapsule", 20), 10: ("Egg", "SnowEgg", 2)},
    "Worm": {2: ("Tool", "ReplenishPotion", 3), 4: ("Egg", "RareEgg", 2)},
    "Snail": {2: ("Tool", "HungerShard", 1), 4: ("Egg", "RareEgg", 3)},
    "Bee": {2: ("Tool", "XPPotion", 3), 4: ("Egg", "RareEgg", 5)},
    "Chicken": {2: ("Tool", "XPShard", 1), 4: ("Egg", "LegendaryEgg", 2)},
    "Bunny": {2: ("Tool", "ReplenishPotion", 6), 4: ("Egg", "LegendaryEgg", 3)},
    "Dragonfly": {2: ("Tool", "HungerShard", 2), 4: ("Egg", "LegendaryEgg", 5)},
    "Pig": {2: ("Tool", "StrengthShard", 1), 4: ("Egg", "SnowEgg", 2)},
    "Cow": {2: ("Tool", "HungerShard", 2), 4: ("Egg", "DawnEgg", 2)},
    "Turkey": {2: ("Tool", "XPPotion", 3), 4: ("Egg", "ThunderEgg", 3)},
    "Squirrel": {2: ("Tool", "ReplenishPotion", 6), 4: ("Egg", "DawnEgg", 2)},
    "Turtle": {2: ("Tool", "XPShard", 2), 4: ("Egg", "DawnEgg", 3)},
    "Goat": {2: ("Tool", "XPPotion", 3), 4: ("Egg", "DawnEgg", 5)},
    "SnowFox": {2: ("Tool", "HungerShard", 2), 4: ("Egg", "SnowEgg", 4)},
    "Stoat": {2: ("Tool", "XPShard", 2), 4: ("Egg", "SnowEgg", 5)},
    "WhiteCaribou": {2: ("Tool", "XPPotion", 3), 4: ("Egg", "MythicalEgg", 2)},
    "Pony": {2: ("Tool", "XPShard", 2), 4: ("Egg", "MythicalEgg", 2)},
    "Sheep": {2: ("Tool", "XPShard", 1), 4: ("Egg", "DawnEgg", 3)},
    "Horse": {2: ("Tool", "XPShard", 2), 4: ("Egg", "DawnEgg", 4)},
    "Ostrich": {2: ("Tool", "XPPotion", 6), 4: ("Egg", "MythicalEgg", 3)},
    "Rooster": {2: ("Tool", "XPShard", 1), 4: ("Egg", "AmberEgg", 1)},
    "RedFox": {2: ("Tool", "XPShard", 2), 4: ("Egg", "AmberEgg", 2)},
    "FireHorse": {2: ("Tool", "XPPotion", 3), 4: ("Egg", "AmberEgg", 3)},
    "Phoenix": {2: ("Tool", "XPPotion", 6), 4: ("Egg", "AmberEgg", 3)},
    "Butterfly": {2: ("Tool", "HungerShard", 2), 4: ("Egg", "MythicalEgg", 2)},
    "Peacock": {2: ("Tool", "XPShard", 2), 4: ("Egg", "MythicalEgg", 3)},
    "Capybara": {2: ("Tool", "XPPotion", 6), 4: ("Egg", "AmberEgg", 2)},
    "Bat": {2: ("Tool", "StrengthShard", 1), 4: ("Egg", "ThunderEgg", 3)},
    "Platypus": {2: ("Tool", "XPShard", 2), 4: ("Egg", "ThunderEgg", 4)},
    "ThunderWolf": {2: ("Tool", "XPPotion", 6), 4: ("Egg", "MythicalEgg", 4)},
    "Moth": {2: ("Tool", "HungerShard", 2), 4: ("Egg", "MythicalEgg", 3)},
    "Snake": {2: ("Tool", "XPShard", 1), 4: ("Egg", "MythicalEgg", 2)},
    "Toad": {2: ("Tool", "XPShard", 2), 4: ("Egg", "AmberEgg", 2)},
    "Hedgehog": {2: ("Tool", "HungerShard", 1), 4: ("Egg", "FrostlightEgg", 2)},
    "Puffin": {2: ("Tool", "XPShard", 1), 4: ("Egg", "FrostlightEgg", 3)},
    "MuskOx": {2: ("Tool", "XPPotion", 3), 4: ("Egg", "AmberEgg", 2)},
}


class MilestonesMixin:
    def _reward_stacks(self, s) -> collections.Counter:
        """How many of each tool, egg and decor a reward could be added to."""
        held = collections.Counter()
        for i in s["items"]:
            key = i.get("toolId") or i.get("eggId") or i.get("decorId")
            if key:
                held[key] += int(i.get("quantity", 1))
        for i in (self._storage(s, SHACK) or {}).get("items") or []:
            if i.get("toolId") and i["toolId"] not in held:
                held[i["toolId"]] = int(i.get("quantity", 1))  # the reward joins the shack's stack
        return held

    def _claimable_milestones(self, s) -> List[Tuple[str, int, tuple]]:
        """Rewards that fit the bag, best first: coins and dust, then whatever
        joins a stack already held, then new stacks while there is room."""
        journal = s["data"].get("journal") or {}
        held = self._reward_stacks(s)
        room = INVENTORY_CAPACITY - self._bag_used(s) > CLAIM_FREE_SLOTS
        found = []
        for section in ("produce", "pets"):
            for sp, entry in (journal.get(section) or {}).items():
                logged = len((entry or {}).get("variantsLogged") or [])
                claimed = (entry or {}).get("milestonesClaimed") or []
                for milestone, reward in MILESTONES.get(sp, {}).items():
                    if logged < milestone or milestone in claimed:
                        continue
                    kind, key, amount = reward
                    if kind in ("coins", "dust"):
                        rank = 0
                    elif held[key] + amount > STACK_MAX.get(key, 10 ** 9):
                        continue
                    elif held[key] and kind != "Decor":
                        rank = 1
                    elif room:
                        rank = 2 + (NEW_STACK_ORDER.index(key) if key in NEW_STACK_ORDER else len(NEW_STACK_ORDER))
                    else:
                        continue
                    found.append((rank, sp, milestone, reward))
        return [(sp, m, r) for _, sp, m, r in sorted(found, key=lambda f: f[:3])]

    async def milestone_step(self, s) -> bool:
        """One claim at a time, each confirmed by the server state before the
        next one. A rejected or unconfirmed claim stops this for a while."""
        now = time.time()
        if now < self._claim_off_until:
            return False
        if self._claim_pending:
            sp, milestone, reward, sent = self._claim_pending
            journal = s["data"].get("journal") or {}
            entry = (journal.get("produce") or {}).get(sp) or (journal.get("pets") or {}).get(sp) or {}
            if milestone in (entry.get("milestonesClaimed") or []):
                kind, key, amount = reward
                self._log(f"journal reward: {sp} {milestone} variants, {amount:,} {key or kind}")
                self._claim_pending = None
            else:
                rejected = any(r["t"] >= sent and (r.get("command") or {}).get("type") == "ClaimJournalSpeciesMilestone"
                               for r in list(getattr(self.client, "rejection_log", []) or []))
                if not rejected and now - sent < CLAIM_CONFIRM_S:
                    return False
                self._log(f"journal reward: {sp} {milestone} variants "
                          f"{'was rejected' if rejected else 'was not confirmed'}, trying again in 6 hours")
                self._claim_pending = None
                self._claim_off_until = now + CLAIM_BACKOFF_S
                return False
        claims = self._claimable_milestones(s)
        if not claims:
            return False
        sp, milestone, reward = claims[0]
        self._claim_pending = (sp, milestone, reward, now)
        await self.client.send_command(
            {"type": "ClaimJournalSpeciesMilestone", "speciesId": sp, "milestone": milestone})
        return True
