"""The Winter Trail: rewards for stars earned by claiming daily quests.

A quest claim gives 1, 2 or 3 stars (easy, medium, hard) and the daily bonus 5;
Mondays (UTC) count double. Each step of the trail unlocks at a star total.
Claiming spends no stars and there is nothing to choose. Past the last step,
every 10 stars unlock one more prize ("lap"), which the server names in
loop.nextPrize. Table copied from the game client (build 2540).
"""

from .common import *  # noqa: F401,F403

SEASON_INDEX = 1000
SEASON_ENDS_MS = 1_800_403_200_000  # 2027-01-20 00:00 UTC
# The bot has no use for decor and it fills the bag, so it is claimed last.
DECOR_FROM_MS = SEASON_ENDS_MS - 2 * 86400 * 1000
LAP_STARS = 10


def _seeds(species, n=1):
    return {"kind": "seeds", "speciesId": species, "quantity": n}


def _tools(tool, n):
    return {"kind": "tools", "toolId": tool, "quantity": n}


def _decor(decor, n=1):
    return {"kind": "decor", "decorId": decor, "quantity": n}


def _donuts(n):
    return {"kind": "donuts", "amount": n}


def _cosmetic(kind, name):
    return {"kind": kind, "cosmeticId": name, "quantity": 1}


REWARDS = [
    _seeds("Potato", 3), _decor("ColoredStringLights", 2), _donuts(15), _seeds("ScrubFir"), _decor("WinterDecor1"),
    _tools("ChilledPotion", 3), _donuts(20), _decor("GreenStringLights", 2), _seeds("DouglasFir"),
    _cosmetic("petCosmetic", "FrostScarf"),
    _tools("FrostCapsule", 5), _donuts(30), _decor("BlueStringLights", 2), _seeds("BlackTruffle"),
    _decor("MarbleCaribou"), _donuts(35), _tools("FrozenPotion", 2), _decor("YellowStringLights", 2), _donuts(40),
    _cosmetic("petCosmetic", "SnowBeanie"),
    _donuts(50), _seeds("DouglasFir", 2), _decor("PurpleStringLights", 2), _seeds("Enoki"), _decor("WinterDecor4"),
    _donuts(60), _decor("RedStringLights", 2), _tools("FrostCapsule", 10), _seeds("Holly"),
    _cosmetic("avatarCosmetic", "Top_YetiCrown.png"),
]


def _with_totals(rewards):
    total, out = 0, []
    for i, reward in enumerate(rewards):
        total += 3 if i < 5 else 5 if i < 10 else 8 if i < 20 else 12
        out.append((total, reward))
    return out


TRAIL = _with_totals(REWARDS)  # (stars needed, reward) per step


class TrailMixin:
    def _trail(self, s) -> dict:
        """The server's trail state, or {} when it isn't this season's."""
        season = s["data"].get("season") or {}
        return season if season.get("seasonIndex") == SEASON_INDEX and s["now"] < SEASON_ENDS_MS else {}

    def _claimable_trail(self, s) -> List[Tuple[int, dict]]:
        """(step, reward) for steps reached and not claimed yet."""
        season = self._trail(s)
        stars, claimed = int(season.get("stars") or 0), {c.get("step") for c in season.get("claims") or []}
        out = [(step, reward) for step, (need, reward) in enumerate(TRAIL) if stars >= need and step not in claimed]
        loop = season.get("loop") or {}
        laps = int(loop.get("laps") or 0)
        if loop.get("nextPrize") and stars >= TRAIL[-1][0] + LAP_STARS * (laps + 1):
            out.append((len(TRAIL) + laps, loop["nextPrize"]))
        return [(step, r) for step, r in out if r.get("kind") != "decor" or s["now"] >= DECOR_FROM_MS]

    def _trail_claimed(self, s, step: int) -> bool:
        season = self._trail(s)
        if step >= len(TRAIL):
            return int((season.get("loop") or {}).get("laps") or 0) > step - len(TRAIL)
        return any(c.get("step") == step for c in season.get("claims") or [])
