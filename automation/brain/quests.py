"""Claims daily quest rewards.

The game gives three quests a day (easy, medium, hard) and a bonus once all
three are finished. A finished quest shows completedAt, a claimed one also
claimedAt. New quests replace the old ones at midnight UTC, and rewards that
were not claimed by then are gone. The bot doesn't play for quests: it only
collects those its normal play finishes.
"""

from .common import *  # noqa: F401,F403
from .milestones import CLAIM_CONFIRM_S, CLAIM_FREE_SLOTS, STACK_MAX

BONUS = "bonus"
QUEST_RETRY_S = 3600  # after a rejection or an unconfirmed claim


class QuestsMixin:
    def _quest_reward_fits(self, s, reward) -> bool:
        kind, amount = reward.get("kind"), int(reward.get("quantity") or 0)
        if kind in ("coins", "dust"):
            return True
        free = INVENTORY_CAPACITY - self._bag_used(s)
        if kind == "decor":  # nothing the bot uses, so only when the bag has space to spare
            return free > CLAIM_FREE_SLOTS
        if kind == "seeds":
            held = sum(int(i.get("quantity", 1)) for i in s["items"]
                       if i.get("itemType") == "Seed" and i.get("species") == reward.get("speciesId"))
        else:
            key = reward.get("toolId") or reward.get("eggId")
            held = self._reward_stacks(s)[key]
            if held + amount > STACK_MAX.get(key, 10 ** 9):
                return False
        return held > 0 or free > BAG_SLOTS_RESERVED

    def _claimable_quests(self, s) -> List[Tuple[str, dict]]:
        """(claim id, reward) for finished, unclaimed quests that fit the bag:
        coins and dust first, the bonus last."""
        daily = s["data"].get("dailyQuests") or {}
        quests = daily.get("quests") or []
        open_ = [(q["instanceId"], q.get("reward") or {}) for q in quests
                 if q.get("completedAt") is not None and q.get("claimedAt") is None]
        open_.sort(key=lambda c: c[1].get("kind") not in ("coins", "dust"))
        if quests and daily.get("bonusClaimedAt") is None and all(q.get("completedAt") is not None for q in quests):
            open_.append((f"{daily.get('dayUTC')}:{BONUS}", daily.get("bonusReward") or {}))
        return [(cid, reward) for cid, reward in open_ if self._quest_reward_fits(s, reward)]

    def _quest_claim_state(self, s, cid) -> str:
        """"claimed", "open", or "gone" when a new day replaced it."""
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
            if state == "claimed":
                self._log(f"daily quest reward: {gives}")
            elif state == "open":
                rejected = any(r["t"] >= sent and self._quest_command(cid) == (r.get("command") or {})
                               for r in list(getattr(self.client, "rejection_log", []) or []))
                if not rejected and now - sent < CLAIM_CONFIRM_S:
                    return False
                self._log(f"daily quest reward: {gives} {'was rejected' if rejected else 'was not confirmed'}, "
                          "trying again in an hour")
                self._quest_retry_at[cid] = now + QUEST_RETRY_S
            self._quest_pending = None
        claims = [c for c in self._claimable_quests(s) if self._quest_retry_at.get(c[0], 0) <= now]
        if not claims:
            return False
        cid, reward = claims[0]
        what = reward.get("toolId") or reward.get("eggId") or reward.get("decorId") or reward.get("speciesId")
        gives = f"{int(reward.get('amount') or reward.get('quantity') or 0):,} {what or reward.get('kind')}"
        self._quest_pending = (cid, gives + (" (bonus)" if cid.endswith(BONUS) else ""), now)
        await self.client.send_command(self._quest_command(cid))
        return True

    @staticmethod
    def _quest_command(cid) -> dict:
        if cid.endswith(f":{BONUS}"):
            return {"type": "ClaimDailyQuestBonus"}
        return {"type": "ClaimDailyQuestReward", "instanceId": cid}
