"""Extra tiles that roll for a natural Gold or Rainbow crop.

Every new crop has a 1% chance to come up Gold and 0.1% Rainbow, and the game
guarantees one after 200 and 2000 misses in a row, counted per species
(pityCounters). A crop that ripens within minutes can therefore be harvested
and replanted until its species has both. Waiting for a pet's stamp on one held
tile takes days. The held tile stays as it is: these tiles come on top of it.
"""

from .common import *  # noqa: F401,F403

# Seconds don't matter here, only that these ripen in about half an hour or
# less (client grow times, build 2540). Patch species have their own rolls.
FAST_GROWERS = frozenset((
    "Aloe", "Apple", "Beet", "BlackTruffle", "Blueberry", "BurrosTail", "Cabbage", "Cardoon", "Carrot", "Corn",
    "Daffodil", "Delphinium", "DragonFruit", "Echeveria", "FavaBean", "Gentian", "Grape", "Habanero", "Holly",
    "Lavender", "Leek", "Lily", "Lychee", "OrangeTulip", "Pepper", "Poinsettia", "Potato", "Pumpkin", "Saffron",
    "Squash", "Strawberry", "Tomato", "Watermelon"))
ROLL_TILES = 8  # shared by the fast growers, best species first
# These take 22 hours, so they need more tiles at once. Gold only.
SLOW_ROLL_TILES = {"PineTree": 10, "DouglasFir": 4}
ROLLS_PER_HOUR = 60  # the other work needs the bot's time too
ROLL_SEED_RESERVE = 10  # left for the variants that need a held tile
ROLL_SEEDS = 2000  # stop buying seeds to roll with at this many
# On a fast multi-harvest plant this many crops wait for weather and stamps;
# the others keep rolling.
ROLL_HELD_SLOTS = 4
# variant -> (chance per crop or pet, misses in a row that guarantee it)
PITY = {"Gold": (0.01, 200), "Rainbow": (0.001, 2000)}


def expected_rolls(variant: str, misses: int) -> float:
    """Average number of rolls until this variant, given the misses so far."""
    chance, cap = PITY[variant]
    left = cap - misses % cap
    return (1 - (1 - chance) ** left) / chance


class RollsMixin:
    def _rolls_left(self, s, species) -> set:
        """Gold/Rainbow entries this species can still get by rolling."""
        if species not in (self._journal(s).get("produce") or {}):
            return set()
        missing = set(PITY) - self._logged_crop_variants(s, species)
        if species in SLOW_ROLL_TILES:
            return missing & {"Gold"}
        return missing if species in FAST_GROWERS else set()

    def _variant_rolls(self, s, any_focus: bool = False) -> Dict[str, int]:
        """species -> tiles to roll on, best first: Gold before Rainbow, then
        whichever needs the fewest rolls."""
        if not ((any_focus or self.journal_first_active) and self._journal_active(s)):
            return {}
        pity = (s["data"].get("pityCounters") or {}).get("growSlot") or {}
        seeds, food = self._usable_seeds(s), set(self._food_plan(s).values())
        planted = collections.Counter((o or {}).get("species") for o in s["garden"].values())

        def rank(sp):
            misses, left = (pity.get(sp) or {}).get("growthMutation") or {}, self._rolls_left(s, sp)
            return ("Gold" not in left, min(expected_rolls(v, int(misses.get(v) or 0)) for v in left), sp)
        out, free = {}, ROLL_TILES
        for sp in sorted((sp for sp in seeds if sp not in food and self._rolls_left(s, sp)), key=rank):
            slow = SLOW_ROLL_TILES.get(sp)
            tiles = min(slow or free, max(0, seeds[sp] + planted[sp] - ROLL_SEED_RESERVE))
            if tiles > 0:
                out[sp] = tiles
                free -= 0 if slow else tiles
        return out

    def _rolls_allowed(self) -> int:
        """Rolling crops that may still be harvested this hour."""
        while self._roll_times and time.time() - self._roll_times[0] > 3600:
            self._roll_times.popleft()
        return ROLLS_PER_HOUR - len(self._roll_times)

    def _roll_choice(self, s) -> Optional[str]:
        """Species to plant on one more rolling tile, or None."""
        rolls = self._variant_rolls(s)
        if not rolls:
            return None
        hunt, seeds = self._variant_hunt_species(s), self._usable_seeds(s)
        for sp, tiles in rolls.items():
            now = sum((o or {}).get("species") == sp for o in s["garden"].values()) - (sp in hunt)
            if now < tiles and seeds[sp] > ROLL_SEED_RESERVE:
                return sp
        return None

    def _rolls_finishing(self, s) -> bool:
        """Tiles of a species that is done rolling are about to come free."""
        rolls, food = self._variant_rolls(s), set(self._food_plan(s).values())
        planted = collections.Counter((o or {}).get("species") for o in s["garden"].values())
        return any(n > 1 and sp in FAST_GROWERS and sp not in rolls and sp not in food
                   and not eco.is_multi_harvest(sp) for sp, n in planted.items())

    def _rolling_slot(self, s, obj, idx: int) -> bool:
        """This crop of a fast multi-harvest plant rolls instead of waiting."""
        species = (obj or {}).get("species")
        return idx >= ROLL_HELD_SLOTS and species in FAST_GROWERS and eco.is_multi_harvest(species) \
            and "Normal" in self._logged_crop_variants(s, species) and bool(self._rolls_left(s, species))
