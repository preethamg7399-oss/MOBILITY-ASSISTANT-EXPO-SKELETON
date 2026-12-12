from datetime import datetime
from app.models.user import utcnow


class WinsScheduler:
    """
    Multi-factor intelligent priority scheduler for WINS (P0..P4).
    Considers priority tier, urgency/deadline proximity, freshness,
    anti-starvation waiting time, and payload size efficiency.
    """

    BASE_TIER_SCORE = {
        0: 10000.0,  # P0: Critical patient emergency
        1: 2500.0,   # P1: Serious health warning or device fault
        2: 700.0,    # P2: Latest health readings
        3: 300.0,    # P3: Recent movement information
        4: 80.0,     # P4: Historical information
    }

    @classmethod
    def score_item(cls, item, now: datetime | None = None) -> tuple[float, str]:
        now_dt = now or utcnow()
        rank = int(getattr(item, "priority_rank", 2))
        base = cls.BASE_TIER_SCORE.get(rank, 100.0)

        created_at = getattr(item, "created_at", None) or now_dt
        wait_s = max(0.0, (now_dt - created_at).total_seconds())
        payload_bytes = max(32, int(getattr(item, "payload_bytes", 128)))
        retry_count = int(getattr(item, "retry_count", 0))

        # Freshness favors recent P2/P3 telemetry; aging prevents routine starvation
        freshness = max(0.0, 50.0 - wait_s * 0.25) if rank in (2, 3) else 0.0
        aging_cap = 500.0 if rank >= 2 else 900.0
        aging_bonus = min(wait_s * 4.0, aging_cap)

        # Urgency boost if a deadline is configured and approaching
        urgency_bonus = 0.0
        deadline_at = getattr(item, "deadline_at", None)
        if deadline_at is not None:
            remaining_s = (deadline_at - now_dt).total_seconds()
            if remaining_s <= 0:
                urgency_bonus = 350.0
            elif remaining_s < 30:
                urgency_bonus = (30.0 - remaining_s) * 8.0

        # Compact records get a slight edge inside the same priority tier
        size_bonus = max(0.0, 40.0 - (payload_bytes / 64.0))

        # Gentle retry backoff penalty for non-P0 items after repeated transient failures
        retry_penalty = 0.0 if rank == 0 else min(retry_count * 15.0, 90.0)

        total_score = base + urgency_bonus + freshness + aging_bonus + size_bonus - retry_penalty

        # Construct transparent, human-readable selection reason
        priority_label = getattr(item, "priority", f"P{rank}")
        if rank == 0:
            reason = f"{priority_label} Critical Emergency: immediate top-priority dispatch (wait={wait_s:.1f}s, {payload_bytes}B)"
        elif rank == 1:
            reason = f"{priority_label} Health/Device Fault: high urgency (wait={wait_s:.1f}s, retries={retry_count})"
        elif aging_bonus > 120:
            reason = f"{priority_label} Anti-starvation boost after {wait_s:.1f}s wait ({payload_bytes}B)"
        else:
            reason = f"{priority_label} Balanced urgency+freshness+compactness ({payload_bytes}B, wait={wait_s:.1f}s)"

        return round(total_score, 2), reason

    @classmethod
    def select_next(cls, candidates: list, now: datetime | None = None):
        """Return (best_item, score, reason) or (None, 0.0, '') if empty."""
        if not candidates:
            return None, 0.0, ""
        now_dt = now or utcnow()
        best_item = None
        best_score = float("-inf")
        best_reason = ""
        for item in candidates:
            sc, reason = cls.score_item(item, now=now_dt)
            if sc > best_score:
                best_score = sc
                best_item = item
                best_reason = reason
        return best_item, best_score, best_reason

