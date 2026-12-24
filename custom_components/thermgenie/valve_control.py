"""Valve control: drives the radiator valves itself and learns how the room behaves. No Home Assistant imports.

The room is described by a small heat balance, in kelvin per hour:

    dT/dt = a * h - b * (T - T_out) + c

h is the heat the radiators give off. It follows what the valve lets through times the
flow temperature above the room with a delay, because a radiator warms up and
cools down slowly. A radiator valve is no straight line: below some opening nothing
flows, and well before it is fully open the radiator gets all it can (a bedroom valve
gave nothing below 22 % and everything from 35 %). A radiator also gives off more than
twice the heat at twice the flow temperature above the room. Both are learned or built in. a says how strongly the radiators heat the room, b how fast it
loses heat to the outside, c what else warms it (sun, people, the neighbours).

The model learns a, b and c all the time with recursive least squares, for several
radiator delays at once, and keeps the delay that predicts best. With it the valve
opening is planned ahead: the opening that keeps the room closest to the target over
the next two hours wins, an overshoot counts more than being a little too cold.
Until the model knows the room well enough a simple PI regulator drives the valves.
"""

from collections import deque
from dataclasses import dataclass
from math import exp, inf, isfinite, sqrt
from typing import Any

FLOW_NORM = 40.0  # K of flow above the room that count as one unit of heat
FLOW_DEFAULT = 55.0  # assumed flow without a sensor
TAUS_MIN = (10.0, 25.0, 45.0, 75.0, 110.0)  # radiator delays that are tried, in minutes
# Valve curves that are tried: below the first opening nothing flows, from the second the radiator gets
# all it can. Replayed on a week of the bedroom, a straight valve line overshot by 4.4 Kh a day: the
# model saw 20 % do nothing, opened further, and the next 10 % gave the full radiator.
# Only the straight line and clearly steep curves are tried: mildly bent ones fitted as well as the straight
# line wherever the valve never opened far, and planned with them the living room got no better.
CURVES = ((0.0, 100.0), (20.0, 60.0), (15.0, 40.0), (20.0, 35.0))
TIE_RMSE = 1.05  # fits this close to the best count as equally good
CURVE_RMSE = 0.85  # share of the fit of the straight valve line a bent one must reach to be used
FLOW_EXPONENT = 1.25  # a radiator gives off more than in proportion to how much warmer it is than the room
WINDOW_SEC = 15 * 60  # the slope of the room temperature is measured over this time
MIN_STEP_SEC = 60  # samples closer than this are skipped
MAX_GAP_SEC = 30 * 60  # a longer gap starts the measurement again
MAX_SLOPE = 6.0  # K/h, a faster change is a sensor jump or an open window
FORGET = 0.997  # forgetting factor of the least squares, about two days of memory
P_START = 50.0
P_MAX = 1000.0
ERROR_SMOOTH = 0.03
BIAS_SMOOTH = 0.15
READY_SAMPLES = 48
READY_HEATING = 8  # samples with the radiators clearly warm
READY_COOLING = 8  # samples with the radiators clearly cold
READY_RMSE = 0.8  # K/h
# Once planning, the model keeps it until it fits clearly worse: right at the limit a room changed
# between model and PI regulator 13 times in three days, each with the other's correction out of date
KEEP_RMSE = 1.0  # K/h
HEATING_HEAT = 0.3  # heat of a sample with the radiators clearly warm, at the full range of the valve
COOLING_HEAT = 0.05  # and clearly cold
BOUNDS = ((0.02, 30.0), (0.0, 2.0), (-3.0, 3.0))
START = (1.0, 0.1, 0.0)  # a, b and c before anything was learned
RAW_MAX = 1e6  # an estimate beyond this is broken

HORIZON_MIN = 120
PLAN_STEP_MIN = 5
SETTLE_MIN = 15  # the first minutes of the plan cannot be changed any more
OVERSHOOT_FREE = 0.1  # K above the target that cost like being too cold
OVERSHOOT_WEIGHT = 5.0
MOVE_WEIGHT = 1e-4  # per squared percent of valve change
TRIM_GAIN = 2.0  # percent per kelvin hour
TRIM_FAST_GAIN = 20.0  # percent per kelvin hour, while the room plainly does not do what the model expects
TRIM_FAST_ERROR = 0.3  # K below the target from which a room that does not warm counts as starved
TRIM_FAST_SLOPE = 0.1  # K/h, a room rising slower than this is not warming
TRIM_FAST_WAIT_MAX = 45 * 60  # s, a slow room (long delay) must not keep a cold room waiting for hours
TRIM_MAX = 40.0
# Warming up: far below the target the radiator gives everything it has. The plan held a bath at 5 to 20 %
# for an hour and a half after the wake-up preset (10 Dec 2026) and it was not warm in time.
WARMUP_START = 0.5  # K below the target from which the valve opens fully
WARMUP_END = 0.15  # K: it closes down once the room, or where it is heading, is this close
FLOW_RATIO_MIN = 0.3  # the flow factor the correction is converted with, kept within reason
FLOW_RATIO_MAX = 3.0
BURST_MIN = (15.0, 30.0, 60.0)  # how long a burst may last before it is taken back
BURST_STEEP_FULL = 60.0  # a valve curve that is full from this opening on is steep enough for bursts
HEAT_COMING_SHARE = 0.8  # heat still building up in the radiator that lifts the room this share of the way is enough
# The slow correction learns only what stays off near the target. Far from it the plan is on its way
# there: a target raised by 2 K wound it up by 7.5 in one evening (living room, 3 Dec), and 80 % of
# what it moved in a week came from such ways up and down, not from the room being off the model.
TRIM_BAND = 0.5  # K
# Another radiator delay takes over only when it predicts clearly better. The four lie within a few
# percent of each other, and the plain best one changed 26 to 52 times a week per room. Every change
# swaps the heat the radiator is thought to hold and the room it is planned with, and the plan jumps.
SWITCH_RMSE = 0.9  # share of the fit of the delay in use that another one must reach
NO_HEAT_VALVE = 50.0  # percent, from this opening a cold room must warm
NO_HEAT_SEC = 60 * 60  # this long open without the room rising is a fault
NO_HEAT_RISE = 0.1  # K the room must at least rise in that time

PI_KP = 40.0  # percent per kelvin
PI_KI = 10.0  # percent per kelvin hour
PI_I_MAX = 70.0
PI_REOPEN = 0.1  # a room above the target opens again only this close to it
# A warm evening (cooking, guests, afterglow) bleeds the integral to nothing, and at night
# the small distance below the target fills it again only over hours. So it keeps a share
# of the rough need from the outdoor temperature that it does not fall below.
PI_FLOOR_SHARE = 0.5
# The PI regulator looks ahead: radiators keep heating long after the valve closed, so a
# room that is rising fast is braked by where it will be, not by where it is.
TREND_SEC = 20 * 60  # the rise of the room is measured over this time
TREND_MIN_SEC = 8 * 60  # a shorter stretch says nothing yet
LEAD_OF_DELAY = 0.6  # how far ahead it looks, as a share of the learned radiator delay
LEAD_MIN_H = 0.25
LEAD_MAX_H = 0.75
LEAD_FALLING = 0.5  # a falling room opens a little earlier, but more carefully
VALVE_STEP = 5.0  # valve positions are rounded to this
VALVE_MIN_GAP_SEC = 10 * 60  # a valve is moved at most this often, closing excepted
VALVE_SMALL_GAP_SEC = 30 * 60  # a move of one step waits this long
CURVE_OUTDOOR = (-10.0, -5.0, 0.0, 5.0, 10.0, 15.0)


def valve_share(valve: float, curve: tuple[float, float] = CURVES[0]) -> float:
    """Return the share of the full flow a valve lets through at an opening in percent."""
    start, full = curve
    return _clamp((valve - start) / max(full - start, 1.0), 0.0, 1.0)


def flow_factor(room: float, flow: float | None) -> float:
    """Return how much heat a radiator gives for its flow, one unit at FLOW_NORM above the room."""
    if flow is None:
        return 1.0
    factor: float = (max(flow - room, 0.0) / FLOW_NORM) ** FLOW_EXPONENT
    return factor


def heat_input(valve: float, room: float, flow: float | None, curve: tuple[float, float] = CURVES[0]) -> float:
    """Return what the radiators give the room for an opening in percent, before their delay."""
    return valve_share(valve, curve) * flow_factor(room, flow)


def valve_for_share(share: float, curve: tuple[float, float]) -> float:
    """Return the opening in percent that lets the share of the full flow through."""
    start, full = curve
    if share <= 0.0:
        return 0.0
    return _clamp(start + share * (full - start), 0.0, 100.0)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _curve(value: Any) -> tuple[float, float]:
    """Read a stored valve curve, the straight line for anything else."""
    if isinstance(value, (list, tuple)) and len(value) == 2:
        start, full = _number(value[0], -1.0), _number(value[1], -1.0)
        for curve in CURVES:
            if curve == (start, full):
                return curve
    return CURVES[0]


def _number(value: Any, default: float) -> float:
    """Read a stored number, the default for anything else."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if isfinite(number) else default


def round_valve(value: float) -> float:
    """Round to the valve step and keep within 0 to 100 percent."""
    return float(_clamp(round(value / VALVE_STEP) * VALVE_STEP, 0.0, 100.0))


def _solve(matrix: list[list[float]], right: list[float]) -> list[float] | None:
    """Solve a small linear system, None when it has no clear answer."""
    size = len(right)
    rows = [list(matrix[i]) + [right[i]] for i in range(size)]
    for col in range(size):
        pivot = max(range(col, size), key=lambda r: abs(rows[r][col]))
        if abs(rows[pivot][col]) < 1e-12:
            return None
        rows[col], rows[pivot] = rows[pivot], rows[col]
        for r in range(col + 1, size):
            factor = rows[r][col] / rows[col][col]
            rows[r] = [a - factor * b for a, b in zip(rows[r], rows[col])]
    result = [0.0] * size
    for i in reversed(range(size)):
        result[i] = (rows[i][size] - sum(rows[i][j] * result[j] for j in range(i + 1, size))) / rows[i][i]
    return result


def _within_bounds(raw: list[float], p: list[list[float]]) -> list[float]:
    """Return the parameters within the physical bounds that explain the data best.

    raw is what the least squares found without bounds and p how sure it is. A parameter held at a
    bound moves the others along with it, the way the data ties them together: simply cutting each
    one off left a set that fitted nothing, and the next steps drove it further away.
    """
    if all(low <= value <= high for value, (low, high) in zip(raw, BOUNDS)):
        return list(raw)
    size = len(raw)
    best: list[float] | None = None
    best_cost = 0.0
    for case in range(1, 3**size):  # every way to hold some parameters at their lower or upper bound
        held = {}
        for i in range(size):
            choice = case // 3**i % 3
            if choice:
                held[i] = BOUNDS[i][choice - 1]
        index = list(held)
        shift = [held[i] - raw[i] for i in index]
        weight = _solve([[p[i][j] for j in index] for i in index], shift)
        if weight is None:
            continue
        cost = sum(s * w for s, w in zip(shift, weight))
        if cost < 0.0 or (best is not None and cost >= best_cost):
            continue
        theta = [held[i] if i in held else raw[i] + sum(p[i][j] * w for j, w in zip(index, weight)) for i in range(size)]
        if all(low - 1e-9 <= value <= high + 1e-9 for value, (low, high) in zip(theta, BOUNDS)):
            best, best_cost = theta, cost
    if best is None:  # the certainty is useless: cut off, better than nothing
        best = raw
    return [_clamp(value, low, high) for value, (low, high) in zip(best, BOUNDS)]


class Estimator:
    """Recursive least squares over a, b and c for one radiator delay.

    The least squares run free (raw), the parameters in use (theta) are the best ones within the
    physical bounds. Cutting the running estimate itself off at the bounds trapped it: replayed on a
    week of four rooms, every room ended with at least three of four delays predicting 20 K/h and
    more beside the room, and clean data did not bring them back.
    """

    def __init__(self, tau_min: float, data: dict[str, Any] | None = None, curve: tuple[float, float] = CURVES[0]) -> None:
        self.tau_min = tau_min
        self.curve = curve
        self.heat = 0.0
        self.restart()
        if data:
            self.heat = _number(data.get("heat"), 0.0)
            self._restore(data)

    def restart(self) -> None:
        """Forget what was learned, the warmth of the radiators stays."""
        self.theta = list(START)
        self.raw = list(START)
        self.p = [[P_START if i == j else 0.0 for j in range(3)] for i in range(3)]
        self.mse: float | None = None
        self.seen = 0  # samples learned since the start

    def _restore(self, data: dict[str, Any]) -> None:
        """Take over what was stored, as far as it can be trusted."""
        try:
            theta = [float(v) for v in data["theta"]]
            p = [[float(v) for v in row] for row in data["p"]]
            raw = [float(v) for v in data["raw"]] if "raw" in data else None
            mse = None if data.get("mse") is None else float(data["mse"])
            seen = None if data.get("seen") is None else int(data["seen"])
        except (KeyError, TypeError, ValueError):
            return
        if len(theta) != 3 or len(p) != 3 or any(len(row) != 3 for row in p) or (raw is not None and len(raw) != 3):
            return
        if not all(isfinite(v) for v in [*theta, *(raw or []), *(v for row in p for v in row), mse or 0.0]):
            return
        if any(p[i][i] <= 0.0 for i in range(3)):
            return
        if raw is None:
            # Stored by a version that cut the running estimate off at the bounds. One that sits at a
            # bound or predicts badly is trapped and starts again, the others carry on as they are.
            at_bound = any(value <= low or value >= high for value, (low, high) in zip(theta, BOUNDS))
            if at_bound or mse is None or sqrt(mse) > KEEP_RMSE:
                return
            raw = list(theta)
        self.theta, self.raw, self.p, self.mse = theta, raw, p, mse
        self.seen = READY_SAMPLES if seen is None else seen

    def advance(self, heat: float, seconds: float) -> None:
        """Let the radiators warm up or cool down for some seconds."""
        k = 1.0 - exp(-seconds / 60.0 / self.tau_min)
        self.heat += (heat - self.heat) * k

    def predict(self, x: list[float]) -> float:
        return sum(t * v for t, v in zip(self.theta, x))

    def learn(self, x: list[float], y: float) -> None:
        """One step of recursive least squares, the parameters in use stay within physical bounds."""
        error = y - self.predict(x)
        px = [sum(self.p[i][j] * x[j] for j in range(3)) for i in range(3)]
        denom = FORGET + sum(x[i] * px[i] for i in range(3))
        if not isfinite(denom) or denom <= 0.0:
            self.restart()  # the certainty broke down: nothing built on it can be trusted
            return
        self.mse = error * error if self.mse is None else (1 - ERROR_SMOOTH) * self.mse + ERROR_SMOOTH * error * error
        gain = [v / denom for v in px]
        raw_error = y - sum(t * v for t, v in zip(self.raw, x))
        self.raw = [self.raw[i] + gain[i] * raw_error for i in range(3)]
        p = [[(self.p[i][j] - gain[i] * px[j]) / FORGET for j in range(3)] for i in range(3)]
        self.p = [[(p[i][j] + p[j][i]) / 2.0 for j in range(3)] for i in range(3)]  # rounding must not skew it
        trace = sum(self.p[i][i] for i in range(3))
        if trace > P_MAX:  # nothing new to learn for a long time: do not let it run away
            self.p = [[v * P_MAX / trace for v in row] for row in self.p]
        if not all(isfinite(v) and abs(v) < RAW_MAX for v in self.raw) or any(self.p[i][i] <= 0.0 for i in range(3)):
            self.restart()
            return
        self.theta = _within_bounds(self.raw, self.p)
        self.seen += 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "curve": list(self.curve),
            "theta": [round(v, 5) for v in self.theta],
            "raw": [round(v, 5) for v in self.raw],
            "p": [[round(v, 6) for v in row] for row in self.p],
            "heat": round(self.heat, 4),
            "mse": None if self.mse is None else round(self.mse, 5),
            "seen": self.seen,
        }


@dataclass
class _Sample:
    time: float
    room: float
    outdoor: float
    heats: list[float]


def _mse(estimator: Estimator) -> float:
    """Return how far off an estimator is, one that knows nothing counts as the worst."""
    return estimator.mse if estimator.mse is not None else inf


class RoomModel:
    """Learns the room from what the valves did and how the temperature answered."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        data = data if isinstance(data, dict) else {}
        stored: dict[tuple[float, tuple[float, float]], dict[str, Any]] = {}
        for kept in data.get("estimators") or []:  # a damaged entry starts again, it must not stop the thermostat
            if isinstance(kept, dict) and (tau := _number(kept.get("tau_min"), 0.0)):
                stored[(tau, _curve(kept.get("curve")))] = kept  # stored before the curves: the straight line
        self.estimators = [Estimator(tau, stored.get((tau, curve)), curve) for curve in CURVES for tau in TAUS_MIN]
        self.samples = int(_number(data.get("samples"), 0.0))
        self.heating_samples = int(_number(data.get("heating_samples"), 0.0))
        self.cooling_samples = int(_number(data.get("cooling_samples"), 0.0))
        self.flow_mean = None if data.get("flow_mean") is None else _number(data.get("flow_mean"), FLOW_DEFAULT)
        # What the PI regulator found the room needs, kept across restarts and airing: started
        # afresh from the outdoor temperature every time, a strong radiator in a small room
        # opened far too wide and overshot after each restart
        self.pi_integral: float | None = None if data.get("pi_integral") is None else _clamp(_number(data.get("pi_integral"), 0.0), -PI_I_MAX, PI_I_MAX)
        self.trim = _clamp(_number(data.get("trim"), 0.0), -TRIM_MAX, TRIM_MAX)  # the correction of the planned opening, kept as well
        self.bias = 0.0  # K/h the model was off lately, corrects the plan until the fit catches up
        chosen = data.get("chosen")
        # the delay and valve curve in use; a delay alone was stored before the curves
        self._chosen: tuple[float, tuple[float, float]] | None = (
            (_number(chosen[0], 0.0), _curve(chosen[1])) if isinstance(chosen, list) and len(chosen) == 2
            else (_number(chosen, 0.0), CURVES[0]) if chosen else None
        )
        self._window: deque[_Sample] = deque()
        self._last: float | None = None

    @property
    def best(self) -> Estimator:
        """Return the delay that predicts the room best so far."""
        scored = [e for e in self.estimators if e.mse is not None]
        # One that only just started again knows nothing yet, a lucky first sample must not make it the best
        seasoned = [e for e in scored if e.seen >= READY_SAMPLES]
        scored = seasoned or scored
        if not scored:
            return self.estimators[1]
        leader = min(scored, key=_mse)
        # Where the valve never opened far, a bent and a straighter curve fit the same and only differ where
        # nothing was measured. Then the straighter one is taken: the living room fitted (10, 60) and (10, 100)
        # equally well, and planned with the steeper one it got warmer and colder at once.
        tied = [e for e in scored if _mse(e) <= TIE_RMSE**2 * _mse(leader)]
        leader = min(tied, key=lambda e: (CURVES.index(e.curve), _mse(e)))
        # A bent valve curve has to earn its place: it predicts better almost always a little, also where
        # the valve is a straight line, and planned with the wrong bend the living room got warmer and colder
        # at once. Only a clearly better fit (the bedroom: 0.28 against 0.32 K) is taken.
        straight = [e for e in scored if e.curve == CURVES[0]]
        if straight and leader.curve != CURVES[0]:
            plain = min(straight, key=_mse)
            if _mse(leader) > CURVE_RMSE**2 * _mse(plain):
                leader = plain
        held = next((e for e in scored if (e.tau_min, e.curve) == self._chosen), None)
        if held is not None and _mse(leader) > SWITCH_RMSE**2 * _mse(held):
            return held
        self._chosen = (leader.tau_min, leader.curve)
        return leader

    @property
    def ready(self) -> bool:
        """Only a model that has seen the radiators warm and cold and predicts well may plan."""
        return self.fits(READY_RMSE)

    def fits(self, rmse: float) -> bool:
        """Tell whether the model has seen enough and predicts within rmse K/h."""
        best = self.best
        return (
            self.samples >= READY_SAMPLES
            and best.seen >= READY_SAMPLES
            and self.heating_samples >= READY_HEATING
            and self.cooling_samples >= READY_COOLING
            and best.mse is not None
            and sqrt(best.mse) <= rmse
            and best.theta[0] > BOUNDS[0][0]
        )

    def interrupt(self) -> None:
        """An open window or a dead sensor: what follows must not be mixed with what was before."""
        self._window.clear()
        self._last = None

    def observe(self, now: float, room: float, outdoor: float, valve: float, flow: float | None, largest: float = 100.0) -> bool:
        """Feed one measurement. Returns True when the model learned from it.

        largest is the widest the valve control opens: a valve kept below a third of its range
        must still be able to count as clearly warm, or the model never gets ready.
        """
        if self._last is not None and now - self._last < MIN_STEP_SEC:
            return False
        if self._last is not None and now - self._last > MAX_GAP_SEC:
            self.interrupt()
        seconds = 0.0 if self._last is None else now - self._last
        self._last = now
        for estimator in self.estimators:
            estimator.advance(heat_input(valve, room, flow, estimator.curve), seconds)
        if flow is not None:
            self.flow_mean = flow if self.flow_mean is None else round(0.99 * self.flow_mean + 0.01 * flow, 2)
        self._window.append(_Sample(now, room, outdoor, [e.heat for e in self.estimators]))
        while now - self._window[0].time > WINDOW_SEC * 1.5:
            self._window.popleft()
        first = self._window[0]
        span = now - first.time
        if span < WINDOW_SEC:
            return False
        slope = (room - first.room) / (span / 3600.0)
        if abs(slope) > MAX_SLOPE:
            self.interrupt()
            return False
        count = len(self._window)
        mean_room = sum(s.room for s in self._window) / count
        mean_out = sum(s.outdoor for s in self._window) / count
        best = self.best
        for i, estimator in enumerate(self.estimators):
            mean_heat = sum(s.heats[i] for s in self._window) / count
            x = [mean_heat, -(mean_room - mean_out), 1.0]
            if estimator is best:
                self.bias += BIAS_SMOOTH * (slope - estimator.predict(x) - self.bias)
            estimator.learn(x, slope)
        self.samples += 1
        best_heat = self.best.heat
        if best_heat > HEATING_HEAT * _clamp(largest, VALVE_STEP, 100.0) / 100.0:
            self.heating_samples += 1
        elif best_heat < COOLING_HEAT:
            self.cooling_samples += 1
        # Every sample overlaps with the next ones: keep only the second half of the window
        while self._window and now - self._window[0].time > WINDOW_SEC / 2:
            self._window.popleft()
        return True

    def simulate(self, room: float, outdoor: float, flow: float | None, valve: float, minutes: float, heat: float | None = None) -> list[float]:
        """Return the room temperature every plan step for a valve held constant."""
        return self.simulate_schedule(room, outdoor, flow, [valve] * int(minutes // PLAN_STEP_MIN), heat)

    def simulate_schedule(self, room: float, outdoor: float, flow: float | None, valves: list[float], heat: float | None = None) -> list[float]:
        """Return the room temperature every plan step for a valve opening per plan step."""
        best = self.best
        a, b, c = best.theta
        c += self.bias
        heat = best.heat if heat is None else heat
        step_h = PLAN_STEP_MIN / 60.0
        k = 1.0 - exp(-PLAN_STEP_MIN / best.tau_min)
        temps = []
        for valve in valves:
            heat += (heat_input(valve, room, flow, best.curve) - heat) * k
            room += step_h * (a * heat - b * (room - outdoor) + c)
            temps.append(room)
        return temps

    def steady_valve(self, target: float, outdoor: float, flow: float | None) -> float | None:
        """Return the opening that holds the target for good, None when it cannot."""
        best = self.best
        a, b, c = best.theta
        unit = flow_factor(target, flow)
        if a <= 0 or unit <= 0:
            return None
        share = (b * (target - outdoor) - c) / (a * unit)
        if share >= 1.0:
            return 100.0
        return round(valve_for_share(share, best.curve), 1)

    def summary(self, target: float, flow: float | None) -> dict[str, Any]:
        """What the model knows, for the card and the history."""
        best = self.best
        a, b, c = best.theta
        flow = flow if flow is not None else self.flow_mean
        return {
            "ready": self.ready,
            "samples": self.samples,
            "delay_min": best.tau_min,
            "valve_curve": list(best.curve),
            "heating_power": round(a, 3),
            "heat_loss": round(b, 4),
            "extra_heat": round(c, 3),
            "fit_k_per_h": None if best.mse is None else round(sqrt(best.mse), 3),
            "curve": {str(int(o)): self.steady_valve(target, o, flow) for o in CURVE_OUTDOOR},
        }

    def reset(self) -> None:
        RoomModel.__init__(self)

    def as_dict(self) -> dict[str, Any]:
        return {
            "estimators": [{"tau_min": e.tau_min, **e.as_dict()} for e in self.estimators],
            "samples": self.samples,
            "heating_samples": self.heating_samples,
            "cooling_samples": self.cooling_samples,
            "flow_mean": self.flow_mean,
            "pi_integral": None if self.pi_integral is None else round(self.pi_integral, 2),
            "trim": round(self.trim, 2),
            "chosen": None if self._chosen is None else [self._chosen[0], list(self._chosen[1])],
        }


class ValvePlanner:
    """Decides the opening of the valves of one room."""

    def __init__(self, model: RoomModel) -> None:
        self.model = model
        self.last_valve: float | None = None
        self.last_time: float | None = None
        self.mode = "pi"
        self.trend: deque[tuple[float, float]] = deque()
        self.forecast: float | None = None  # where the PI regulator expects the room, for the history
        self._open_since: tuple[float, float, float, float] | None = None  # valve wide open for a cold room since, room then, coldest point since, room there
        self.no_heat = False  # wide open for an hour and the room does not rise: the radiator gives no heat
        self.warming = False  # wide open to warm the room up to its target

    @property
    def pi_integral(self) -> float | None:
        return self.model.pi_integral

    @pi_integral.setter
    def pi_integral(self, value: float | None) -> None:
        self.model.pi_integral = value

    @property
    def trim(self) -> float:
        return self.model.trim

    @trim.setter
    def trim(self, value: float) -> None:
        self.model.trim = value

    def learned(self) -> tuple[float, float]:
        """What the planner keeps across restarts, to tell when it is worth saving."""
        return (round(self.pi_integral or 0.0), round(self.trim * 2) / 2)

    def watch(self, now: float, room: float, target: float, largest: float = 100.0) -> bool:
        """Tell whether the radiator gives no heat: wide open for a cold room and the room does not rise."""
        if target - room < TRIM_FAST_ERROR or (self.last_valve or 0.0) < min(NO_HEAT_VALVE, 0.8 * largest):
            self._open_since = None
        elif self._open_since is None:
            self._open_since = (now, room, now, room)
        elif room < self._open_since[3]:
            self._open_since = (*self._open_since[:2], now, room)  # measured from the coldest point
        start = self._open_since
        self.no_heat = start is not None and room - start[3] < NO_HEAT_RISE and (
            now - start[2] >= NO_HEAT_SEC
            # A room that keeps falling sets a new low all the time: open twice as long and still
            # not above where it stood when the valve opened, it gets no heat either
            or (now - start[0] >= 2 * NO_HEAT_SEC and room - start[1] < NO_HEAT_RISE)
        )
        return self.no_heat

    def reset(self) -> None:
        """Start the measurement again. What the room needs stays, only forgetting the model clears it."""
        self._open_since = None
        self.no_heat = False
        self.warming = False
        self.last_time = None
        self.trend.clear()
        self.forecast = None

    def slope(self, now: float, room: float) -> float:
        """Return how fast the room changes, in K per hour, from a straight line through the last minutes."""
        self.trend.append((now, room))
        while self.trend and now - self.trend[0][0] > TREND_SEC:
            self.trend.popleft()
        if len(self.trend) < 3 or now - self.trend[0][0] < TREND_MIN_SEC:
            return 0.0
        n = len(self.trend)
        mean_t = sum(t for t, _ in self.trend) / n
        mean_r = sum(r for _, r in self.trend) / n
        var = sum((t - mean_t) ** 2 for t, _ in self.trend)
        if var <= 0:
            return 0.0
        k_per_s = sum((t - mean_t) * (r - mean_r) for t, r in self.trend) / var
        return _clamp(k_per_s * 3600.0, -MAX_SLOPE, MAX_SLOPE)

    def lead_hours(self) -> float:
        """How far the PI regulator looks ahead, from the radiator delay the model found best."""
        best = self.model.best
        tau = best.tau_min if best.mse is not None else 45.0
        return _clamp(LEAD_OF_DELAY * tau / 60.0, LEAD_MIN_H, LEAD_MAX_H)

    def plan(self, now: float, room: float, target: float, outdoor: float, flow: float | None, largest: float = 100.0) -> float:
        """Return the wanted opening in percent, before rounding. The model plans within the largest opening."""
        hours = 0.0 if self.last_time is None else min((now - self.last_time) / 3600.0, 0.5)
        self.last_time = now
        error = target - room
        slope = self.slope(now, room)
        # Only an opening needs time to show in the room. A plan that shifts the valve by a step, or even
        # closes it, must not start the wait again: a cold room stayed cold for hours that way.
        settled = self._opened_at is not None and now - self._opened_at > min(2 * self.model.best.tau_min * 60.0, TRIM_FAST_WAIT_MAX)
        starved = settled and error > TRIM_FAST_ERROR and slope < TRIM_FAST_SLOPE
        # Far below the target the valve opens fully. It closes down early enough that the heat still
        # coming from the radiator carries the room the rest of the way, then the plan takes over again.
        # Neither the integral nor the correction learn on the way up, it is not the room being off.
        ahead = room + max(slope, 0.0) * self.lead_hours()
        if (error >= WARMUP_START or (self.warming and error > WARMUP_END)) and target - ahead > WARMUP_END:
            self.warming = True
            self.forecast = round(ahead, 2)
            return _clamp(largest, 0.0, 100.0)
        self.warming = False
        if not (self.model.ready or (self.mode == "model" and self.model.fits(KEEP_RMSE))):
            self.mode = "pi"
            need = _clamp(1.5 * (target - outdoor), 5.0, 60.0)
            if self.pi_integral is None:
                self.pi_integral = need
            floor = PI_FLOOR_SHARE * need
            lead = self.lead_hours()
            ahead = room + slope * lead * (1.0 if slope > 0 else LEAD_FALLING)
            self.forecast = round(ahead, 2)
            ahead_error = target - ahead
            if error < 0.0:
                # Too warm: the integral bleeds by the real excess, also while the valve is shut.
                # Frozen, it would open the valve to the old level again at the next small dip
                # and carry the room beyond the target once more.
                # It stops at the floor, and below it, it does not rise while the room is too warm.
                low = min(floor, self.pi_integral)
                self.pi_integral = _clamp(self.pi_integral + PI_KI * error * hours, low, PI_I_MAX)
            elif ahead_error > -0.2:
                # Only the real distance fills the integral, the forecast must not wind it up.
                # A cold room that does not warm gets the fast correction of the model as well, counted in
                # real valve percent: the opening is scaled down to the largest one afterwards, at 30 % the
                # plain gain would add barely one percent an hour and leave the room cold all evening.
                ki = max(PI_KI, TRIM_FAST_GAIN * 100.0 / max(largest, VALVE_STEP)) if starved else PI_KI
                self.pi_integral = _clamp(self.pi_integral + ki * min(error, ahead_error) * hours, floor, PI_I_MAX)
            if ahead_error < -0.2 or error < -PI_REOPEN:
                return 0.0
            return _clamp(PI_KP * ahead_error + self.pi_integral, 0.0, 100.0)
        self.mode = "model"
        self.forecast = None
        model = self.model
        # The correction is kept in percent at a flow FLOW_NORM above the room and turned into percent at the
        # flow now: learned on a 50 degree evening, +3 % gave the bedroom almost twice the heat once the flow
        # rose to 77 degrees, on top of the rest of the plan (8 Dec: 16.5 to 18.0 degrees within 50 minutes).
        ratio = _clamp(flow_factor(room, flow), FLOW_RATIO_MIN, FLOW_RATIO_MAX)
        offset = self.trim / ratio
        # Clearly too warm, the correction must not hold the valve open by itself: it was learned near the
        # target and no longer learns out here, so nothing would ever take it back.
        acting = min(offset, 0.0) if error < -TRIM_BAND else offset
        horizon = int(HORIZON_MIN // PLAN_STEP_MIN)
        # A room that does not warm counts as starved only once the radiator gives what the valve and the flow
        # let through. While its heat is still building up, more is on its way: after the flow rose from 55 to
        # 77 degrees the bedroom stood still for another half hour, was taken for starved, and overshot.
        # Only heat that is enough counts: a small opening that is still warming up does not keep a cold
        # room waiting, that left the bedroom cold all evening before.
        best_estimator = model.best
        feeding = heat_input(self.last_valve or 0.0, room, flow, best_estimator.curve)  # as the model saw the valve
        coming = best_estimator.theta[0] * max(feeding - best_estimator.heat, 0.0) * best_estimator.tau_min / 60.0
        on_its_way = coming >= HEAT_COMING_SHARE * error
        starved = starved and not on_its_way
        gain = TRIM_GAIN if abs(error) <= TRIM_BAND else 0.0
        if starved or (settled and error < -OVERSHOOT_FREE and slope > 0.0):
            # The room plainly does not follow the model. The slow trim needs a day for that, the room is cold now.
            gain = TRIM_FAST_GAIN
        settle = SETTLE_MIN // PLAN_STEP_MIN
        top = int(_clamp(largest, 0.0, 100.0))
        openings = [float(v) for v in range(0, top + 1, int(VALVE_STEP))]

        def cost_of(schedule: list[float]) -> float:
            temps = model.simulate_schedule(room, outdoor, flow, [max(v - acting, 0.0) for v in schedule])
            cost = 0.0
            for temp in temps[settle:]:
                over = temp - target
                weight = OVERSHOOT_WEIGHT if over > OVERSHOOT_FREE else 1.0
                cost += weight * over * over
            cost += 3.0 * (temps[-1] - target) ** 2
            if self.last_valve is not None:
                cost += MOVE_WEIGHT * (schedule[0] - self.last_valve) ** 2
            cost += MOVE_WEIGHT * (schedule[-1] - schedule[0]) ** 2
            return cost

        # Besides an opening held for the whole horizon, a burst that is taken back later: a strong radiator
        # in a small room needs a short wide opening to start and much less once warm. Held for two hours, the
        # one opening the plan could choose was either too small to warm the room or far too much later on.
        # Only a valve that gives the full radiator well before it is fully open needs the burst: with a
        # valve close to a straight line, replayed on a week of the living room and the bath, the bursts
        # kept the rooms warmer than wanted and moved the valves more often for nothing.
        bursts = BURST_MIN if model.best.curve[1] <= BURST_STEEP_FULL else ()
        best, best_cost = 0.0, None
        for first in openings:
            plans = [[first] * horizon]
            for burst in bursts:
                lead = int(burst // PLAN_STEP_MIN)
                plans += [[first] * lead + [then] * (horizon - lead) for then in openings if then < first]
            for schedule in plans:
                cost = cost_of(schedule)
                if best_cost is None or cost < best_cost:
                    best, best_cost = first, cost
        # The correction only acts while the valve can still follow it. A room kept warm by the sun, the
        # afterglow or a lower night target with the valve already shut must not wind it down any further:
        # that would starve the room for hours afterwards, the slow correction needs a day to win it back.
        # The same holds upwards at the largest opening.
        moved = offset + gain * error * hours
        if error < 0.0:
            moved = max(moved, min(offset, -best))
        elif error > 0.0:
            moved = min(moved, max(offset, largest - best))
        self.trim = _clamp(moved * ratio, -TRIM_MAX, TRIM_MAX)
        return _clamp(best, 0.0, largest)

    def command(self, now: float, wanted: float) -> float | None:
        """Return the opening to send now, None when the valve stays where it is."""
        wanted = round_valve(wanted)
        last = self.last_valve
        if last is not None:
            if abs(wanted - last) < VALVE_STEP:
                return None
            since = None if self._sent_at is None else now - self._sent_at
            if wanted != 0.0 and since is not None:
                if since < VALVE_MIN_GAP_SEC:
                    return None
                if abs(wanted - last) < 2 * VALVE_STEP and since < VALVE_SMALL_GAP_SEC:
                    return None  # small corrections wait, every move costs battery
        if last is None or wanted > last:
            self._opened_at = now
        self.last_valve = wanted
        self._sent_at = now
        return wanted

    _sent_at: float | None = None
    _opened_at: float | None = None  # when the valve was last opened further
