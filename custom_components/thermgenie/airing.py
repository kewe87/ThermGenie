"""How fast a room may warm up again after airing, learned from what happened the last times."""
from __future__ import annotations

from typing import Any

from .const import AIRING_RISE_K_PER_H

RATE_MIN = 0.4  # K per hour
RATE_MAX = 2.0
WATCH_SEC = 90 * 60  # the radiators' afterglow shows within this time after arriving
OVERSHOOT_TOO_MUCH = 0.3  # K beyond the target: next time slower
OVERSHOOT_NONE = 0.1  # K: it could have been a little faster
SLOWER = 0.8
FASTER = 1.1


class AiringLearner:
    """Learns the rise after airing: slower when the room overshot, a little faster when it did not."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        data = data or {}
        self.rate = float(data.get("rate", AIRING_RISE_K_PER_H))
        self.count = int(data.get("count", 0))
        self.last_overshoot: float | None = data.get("last_overshoot")
        # The running watch is kept as well: Home Assistant restarts several times a day, and every
        # restart within the 90 minutes threw the measurement away
        self.watch: dict[str, float] | None = _kept_watch(data.get("watch"))

    def arrived(self, now: float, target: float, room: float, wish: float | None = None) -> None:
        """The ramp reached the target: watch how far the afterglow carries the room.

        wish is what was asked for. It is the target itself, unless the target moves by itself
        on top of it (Thermal Wellbeing), then it is what the target sits on.
        """
        self.watch = {"until": now + WATCH_SEC, "wish": target if wish is None else wish, "target": target, "over": room - target}

    def cancel(self) -> None:
        """A window or a new setpoint spoils the measurement."""
        self.watch = None

    def observe(self, now: float, room: float | None, target: float, wish: float | None = None) -> bool:
        """Follow the room after arriving; return True when the rate was learned anew."""
        watch = self.watch
        if watch is None:
            return False
        if (target if wish is None else wish) != watch["wish"] or now - watch["until"] > WATCH_SEC:
            # Something else was asked for, or the watch ran out long ago and nobody looked at the room
            self.watch = None
            return False
        # A target that moves by itself is no new wish, the watch goes on. Above a target that sank
        # the room lies without any afterglow, so the highest one the heating aimed at counts.
        watch["target"] = max(watch["target"], target)
        if room is not None:
            watch["over"] = max(watch["over"], room - watch["target"])
        if now < watch["until"]:
            return False
        self.watch = None
        overshoot = round(watch["over"], 2)
        self.last_overshoot = overshoot
        self.count += 1
        if overshoot > OVERSHOOT_TOO_MUCH:
            self.rate = max(RATE_MIN, self.rate * SLOWER)
        elif overshoot < OVERSHOOT_NONE:
            self.rate = min(RATE_MAX, self.rate * FASTER)
        self.rate = round(self.rate, 3)
        return True

    def reset(self) -> None:
        self.rate, self.count, self.last_overshoot, self.watch = AIRING_RISE_K_PER_H, 0, None, None

    def as_dict(self) -> dict[str, Any]:
        return {"rate": self.rate, "count": self.count, "last_overshoot": self.last_overshoot, "watch": self.watch}


def _kept_watch(data: Any) -> dict[str, float] | None:
    """Return the watch that was running when Home Assistant stopped, None if there was none or it is damaged."""
    try:
        return {key: float(data[key]) for key in ("until", "wish", "target", "over")}
    except (KeyError, TypeError, ValueError):
        return None
