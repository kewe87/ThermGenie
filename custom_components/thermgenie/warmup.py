"""How fast a room warms up before the alarm, learned from the last mornings and the outdoor temperature then."""
from __future__ import annotations

from typing import Any

RATE_MIN = 0.3  # K per hour, a slower rise would start the heating half a night ahead
RATE_MAX = 6.0
KEEP = 12  # mornings kept
REACHED = 0.1  # K below the target that count as warm
MIN_RISE = 0.3  # K, a smaller rise says nothing about the speed
MIN_HOURS = 0.1
SPREAD = 4.0  # K of outdoor temperature between the mornings, from which a straight line is drawn
NEAR = 3.0  # K, mornings this much colder or warmer count half
MARGIN_MIN = 15.0  # minutes on top: the room should be warm at the alarm, not just then
LONGEST_MIN = 180.0


class WarmupLearner:
    """Learns the rise of the room while it heats up for the alarm, depending on the outdoor temperature."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        data = data or {}
        self.points: list[tuple[float, float]] = [(float(o), float(r)) for o, r in data.get("points") or []][-KEEP:]
        self.watch: dict[str, float] | None = _kept_watch(data.get("watch"))

    def rate_at(self, outdoor: float) -> float | None:
        """Return the expected rise in K per hour at this outdoor temperature, None before the first morning."""
        if not self.points:
            return None
        outdoors = [o for o, _ in self.points]
        if len(self.points) >= 3 and max(outdoors) - min(outdoors) >= SPREAD:
            # Colder outside, slower rise: a straight line through the mornings, also a little beyond them
            n = len(self.points)
            mean_o = sum(outdoors) / n
            mean_r = sum(r for _, r in self.points) / n
            var = sum((o - mean_o) ** 2 for o in outdoors)
            slope = sum((o - mean_o) * (r - mean_r) for o, r in self.points) / var
            slope = max(slope, 0.0)  # a warmer day never warms the room slower
            low, high = min(outdoors) - SPREAD, max(outdoors) + SPREAD
            rate = mean_r + slope * (min(max(outdoor, low), high) - mean_o)
        else:
            weights = [1.0 / (1.0 + abs(o - outdoor) / NEAR) for o in outdoors]
            rate = sum(w * r for w, (_, r) in zip(weights, self.points)) / sum(weights)
            colder = min(outdoors) - outdoor
            if colder > 0.0:
                rate *= max(0.5, 1.0 - 0.03 * colder)  # colder than ever seen: a little slower to be safe
        return min(max(rate, RATE_MIN), RATE_MAX)

    def minutes(self, room: float, target: float, outdoor: float) -> float | None:
        """Return how long before the alarm the heating should start, None when nothing was learned yet."""
        rate = self.rate_at(outdoor)
        if rate is None:
            return None
        if room >= target - REACHED:
            return 0.0
        return min((target - room) / rate * 60.0 + MARGIN_MIN, LONGEST_MIN)

    def start(self, now: float, room: float | None, outdoor: float, until: float) -> None:
        """The heating starts for the alarm: watch how fast the room rises."""
        self.watch = None if room is None else {"start": now, "room": room, "outdoor": outdoor, "until": until}

    def cancel(self) -> None:
        """A window, another preset or the end of heating spoil the measurement."""
        self.watch = None

    @property
    def active(self) -> bool:
        return self.watch is not None

    def observe(self, now: float, room: float | None, target: float) -> bool:
        """Follow the room while it heats up; return True when a morning was learned."""
        watch = self.watch
        if watch is None or room is None:
            return False
        reached = room >= target - REACHED
        if not reached and now < watch["until"]:
            return False
        self.watch = None
        rise = room - watch["room"]
        hours = (now - watch["start"]) / 3600.0
        if rise < MIN_RISE or hours < MIN_HOURS:
            return False
        rate = min(max(rise / hours, RATE_MIN), RATE_MAX)
        self.points = [*self.points, (round(watch["outdoor"], 1), round(rate, 3))][-KEEP:]
        return True

    def reset(self) -> None:
        self.points, self.watch = [], None

    def as_dict(self) -> dict[str, Any]:
        return {"points": [list(p) for p in self.points], "watch": self.watch}


def _kept_watch(data: Any) -> dict[str, float] | None:
    """Return the watch that was running when Home Assistant stopped, None if there was none or it is damaged."""
    try:
        return {key: float(data[key]) for key in ("start", "room", "outdoor", "until")}
    except (KeyError, TypeError, ValueError):
        return None
