"""Charged Journal variants from celestial "binder" plants.

DawnCelestial (Dawnbinder) and MoonCelestial (Amberbinder) carry a weather
ability: during their lunar weather (Dawn / Amber Moon) they replace the
source mutation with the charged one on crops within one tile, at 25% per
minute (client ability table, build 2222):

    DawnKisser  Dawnlit    -> Dawncharged   during Dawn
    MoonKisser  Ambershine -> Ambercharged  during Amber Moon

The lunar weather itself grants Dawnlit / Ambershine, so a crop that sits
next to a binder through one event can log both. Journal-first keeps every
tile around a binder planted with species still missing that charged
variant, holds those crops, and rotates a species out once it is logged.
Thundercharged comes from the ThunderWolf pet instead (thundercharge.py).
"""

from .common import *  # noqa: F401,F403

BINDERS = {"DawnCelestial": "Dawncharged", "MoonCelestial": "Ambercharged"}
# Never dig these for a ring tile: rare celestial plants and anything whose
# seed costs this much or more.
PROTECTED_SEED_PRICE = 1_000_000_000


class BindersMixin:
    def _binder_rings(self, s, any_focus: bool = False) -> Dict[int, str]:
        """Garden tile -> charged variant a crop there can get."""
        if not ((any_focus or self.journal_first_active) and self._journal_active(s)):
            return {}
        slot_index = self.gs.get_user_slot_index()
        if slot_index is None:
            return {}
        rings: Dict[int, str] = {}
        binders = [(int(t), BINDERS[o["species"]]) for t, o in s["garden"].items()
                   if (o or {}).get("objectType") == "plant" and o.get("species") in BINDERS]
        if not binders:
            return {}
        pos = {t: tile_to_server(t, slot_index) for t in range(GARDEN_TILES)}
        for bt, target in binders:
            bx, by = pos[bt]
            for t, (x, y) in pos.items():
                if t != bt and max(abs(x - bx), abs(y - by)) <= 1:
                    rings.setdefault(t, target)
        return rings

    def _protected_plant(self, obj) -> bool:
        sp = (obj or {}).get("species")
        if sp in BINDERS or "Celestial" in str(sp) or sp == "Starweaver":
            return True
        crop = eco.CROPS.get(sp) or {}
        return crop.get("seedPrice", 0) >= PROTECTED_SEED_PRICE or crop.get("webUnavailable", False)

    def _ring_needs(self, s, target: str) -> List[str]:
        """Seed species we hold that still lack the charged variant."""
        out = [sp for sp in self._usable_seeds(s)
               if target not in self._logged_crop_variants(s, sp)
               and not ((eco.CROPS.get(sp) or {}).get("seedPrice", 0) >= PROTECTED_SEED_PRICE)]
        # Species missing the source variant too log two entries per event.
        source = {"Dawncharged": "Dawnlit", "Ambercharged": "Ambershine"}.get(target)
        out.sort(key=lambda sp: (source in self._logged_crop_variants(s, sp), sp))
        return out

    def _ring_waiting(self, s, target: str) -> List[str]:
        """The needed species that are not on a ring yet."""
        on_ring = {(s["garden"].get(str(t)) or {}).get("species") for t in self._binder_rings(s)}
        return [sp for sp in self._ring_needs(s, target) if sp not in on_ring]

    def _ring_species_wanted(self, s, tile: int) -> bool:
        """The plant on this ring tile still has a charged variant to log."""
        target = self._binder_rings(s).get(tile)
        obj = s["garden"].get(str(tile))
        if not target or not obj:
            return False
        return target not in self._logged_crop_variants(s, obj.get("species"))

    def _ring_choice(self, s, tile: int) -> Optional[str]:
        """Species to plant on an empty ring tile, or None."""
        target = self._binder_rings(s).get(tile)
        if not target:
            return None
        waiting = self._ring_waiting(s, target)
        return waiting[0] if waiting else None

    def _ring_dig_candidates(self, s) -> List[int]:
        """Ring tiles holding a plant that can't log anything there."""
        rings = self._binder_rings(s)
        # A freed tile must get a species that needs it. With all of those on the
        # ring already, an ordinary plant goes in and is dug up again, for hours.
        room = {target: len(self._ring_waiting(s, target)) - sum(
            1 for t, r in rings.items() if r == target and not s["garden"].get(str(t))) for target in set(rings.values())}
        out = []
        for t, target in rings.items():
            if room[target] <= 0:
                continue
            obj = s["garden"].get(str(t))
            if not obj or obj.get("objectType") != "plant" or self._protected_plant(obj) \
                    or self._holds_rare(s, obj):
                continue
            if target not in self._logged_crop_variants(s, obj.get("species")):
                continue  # still useful here
            slots = [x for x in obj.get("slots") or [] if x]
            if any(x.get("locked") or eco.has_growth_mutation(x.get("mutations")) for x in slots):
                continue  # a stamped crop: let it be harvested and sold first
            out.append(t)
            room[target] -= 1
        return out
