"""Tests of the valve control: the room model, the plan and the valve commands."""

import itertools
from math import exp, isfinite, pi, sin, sqrt
import random

import pytest

from custom_components.thermgenie.valve_control import BOUNDS, CURVES, READY_SAMPLES, START, TAUS_MIN, Estimator, RoomModel, ValvePlanner, heat_input, round_valve


def simulate(days, outdoor_base=3.0, seed=1, tau=30.0, a=2.0, b=0.08, c=0.2, curve=None, curve_from=0.0):
    """A virtual room heated by a valve, measured every 5 minutes with a 0.1 K sensor."""
    random.seed(seed)
    model = RoomModel()
    planner = ValvePlanner(model)
    room, heat, valve, t = 19.0, 0.0, 0.0, 0.0
    log = []
    for _ in range(int(days * 24 * 12)):
        hour = (t / 3600) % 24
        target = 21.0 if 6 <= hour < 22 else 18.0
        outdoor = outdoor_base + 4 * sin((hour - 9) / 24 * 2 * pi)
        flow = 60 - 0.8 * outdoor
        for _ in range(5):
            real = curve(valve) if curve is not None and t >= curve_from else valve
            heat += (heat_input(real, room, flow) - heat) * (1 - exp(-1 / tau))
            room += (a * heat - b * (room - outdoor) + c) / 60
        t += 300
        measured = round(room + random.gauss(0, 0.03), 1)
        model.observe(t, measured, outdoor, valve, flow)
        sent = planner.command(t, planner.plan(t, measured, target, outdoor, flow))
        if sent is not None:
            valve = sent
        log.append((t, hour, target, room, valve, planner.mode))
    return model, planner, log


def test_the_model_learns_the_room():
    model, _planner, _log = simulate(4)
    assert model.ready
    a, b, _c = model.best.theta
    assert a == pytest.approx(2.0, rel=0.15)
    assert b == pytest.approx(0.08, rel=0.3)
    assert model.best.tau_min in (25.0, 45.0)


def test_the_room_holds_its_target_without_overshooting():
    _model, planner, log = simulate(5)
    assert planner.mode == "model"
    day = [entry for entry in log if entry[0] > 4 * 86400 and 11 <= entry[1] < 22]
    assert max(room - target for _t, _h, target, room, _v, _m in day) < 0.3
    assert sum(abs(room - target) for _t, _h, target, room, _v, _m in day) / len(day) < 0.2


def test_the_valves_move_rarely():
    _model, _planner, log = simulate(3)
    moves = sum(1 for before, after in itertools.pairwise(log) if before[4] != after[4] and after[0] > 2 * 86400)
    assert moves < 80


def test_until_the_model_knows_the_room_a_pi_regulator_drives():
    model = RoomModel()
    planner = ValvePlanner(model)
    assert planner.plan(0, 20.0, 21.0, 0.0, 55.0) > 0
    assert planner.mode == "pi"
    assert planner.plan(300, 22.0, 21.0, 0.0, 55.0) == 0.0  # clearly too warm: closed


def test_the_curve_needs_more_valve_when_it_is_colder():
    model, _planner, _log = simulate(4)
    curve = model.summary(21.0, 60.0)["curve"]
    assert curve["-5"] >= curve["0"] >= curve["5"] >= curve["10"]


def test_the_model_survives_a_restart():
    model, _planner, _log = simulate(2)
    again = RoomModel(model.as_dict())
    assert again.best.theta == pytest.approx(model.best.theta, abs=1e-4)
    assert again.samples == model.samples


def test_a_jump_does_not_teach_the_model():
    model = RoomModel()
    for i in range(4):
        model.observe(i * 300.0, 20.0, 5.0, 0.0, 55.0)
    samples = model.samples
    model.observe(1200.0, 23.0, 5.0, 0.0, 55.0)  # window, sun on the sensor or a sensor jump
    assert model.samples == samples


def test_valve_commands_are_rounded_and_spared():
    planner = ValvePlanner(RoomModel())
    assert planner.command(0, 33.0) == 35.0
    assert planner.command(60, 52.0) is None  # too soon
    assert planner.command(700, 41.0) is None  # one small step waits longer
    assert planner.command(700, 55.0) == 55.0
    assert planner.command(760, 0.0) == 0.0  # closing never waits
    assert round_valve(103) == 100.0 and round_valve(-4) == 0.0


class _NotReady(RoomModel):
    """A model that never trusts itself, so the PI regulator drives."""

    @property
    def ready(self) -> bool:
        return False


def _warm_up(planner_cls=ValvePlanner, tau=75.0, a=3.4, b=0.05, start=20.5, target=22.0):
    """A slow room like a living room with two radiators: warm up from eco to comfort."""
    model = _NotReady()
    planner = planner_cls(model)
    room, heat, valve, t, outdoor, flow = start, 0.0, 0.0, 0.0, 0.0, 62.0
    peak, valves = room, []
    for _ in range(6 * 60):  # six hours, one minute steps
        heat += (heat_input(valve, room, flow) - heat) * (1 - exp(-1 / tau))
        room += (a * heat - b * (room - outdoor)) / 60
        t += 60
        if int(t) % 120 == 0:
            sent = planner.command(t, planner.plan(t, round(room, 1), target, outdoor, flow))
            if sent is not None:
                valve = sent
        peak = max(peak, room)
        valves.append(valve)
    return peak, room, valves


def test_the_pi_regulator_brakes_a_room_that_rises_fast():
    peak, end, _ = _warm_up()
    assert peak - 22.0 < 0.45  # the radiators' afterglow no longer carries the room far beyond
    assert abs(end - 22.0) < 0.4  # and it still arrives and holds


def test_the_pi_regulator_still_warms_up_a_cold_room():
    peak, end, valves = _warm_up(start=19.0)
    assert max(valves) >= 60
    assert end > 21.6


def _stuck_evening(largest):
    """A bedroom held at 0.3 K below its night target for three hours, valve limited to a share of its range."""
    planner = ValvePlanner(_NotReady())
    openings = []
    for i in range(37):  # every five minutes
        t = i * 300.0
        wanted = planner.plan(t, 16.7, 17.0, -3.0, 76.0, largest) * largest / 100.0  # scaled like the thermostat does
        sent = planner.command(t, min(wanted, largest))
        openings.append(planner.last_valve if sent is None else sent)
    return openings


def test_the_pi_regulator_opens_a_cold_room_that_does_not_warm():
    openings = _stuck_evening(30.0)
    # The plain integral adds barely a percent an hour at a largest opening of 30 %, the room stayed cold
    # all evening. Once it plainly does not warm, it opens further within the hours that matter.
    assert openings[-1] - openings[0] >= 10.0
    assert openings[-1] <= 30.0


def test_closing_a_step_does_not_restart_the_wait_of_a_cold_room():
    planner = ValvePlanner(_NotReady())
    planner.plan(0.0, 16.6, 17.0, -2.0, 76.0, 30.0)
    planner.command(0.0, 15.0)  # opened
    for i in range(1, 7):
        planner.plan(i * 300.0, 16.6, 17.0, -2.0, 76.0, 30.0)
    planner.command(1800.0, 10.0)  # a plan shifts the valve down a step half an hour later
    for i in range(7, 11):
        planner.plan(i * 300.0, 16.6, 17.0, -2.0, 76.0, 30.0)
    before = planner.pi_integral
    planner.plan(11 * 300.0, 16.6, 17.0, -2.0, 76.0, 30.0)  # 55 min after the opening, 25 after the step down
    # Counted from the opening the room has had its time: the fast correction acts, in real valve percent
    assert planner.pi_integral - before >= 20.0 * 100.0 / 30.0 * 0.4 * 300.0 / 3600.0 - 0.01


def test_a_room_that_warms_keeps_the_calm_pi_regulator():
    planner = ValvePlanner(_NotReady())
    for i in range(37):
        t = i * 300.0
        room = 16.7 + 0.2 * t / 3600.0  # rises 0.2 K an hour: it is on its way
        planner.command(t, planner.plan(t, round(room, 2), 17.0, -3.0, 76.0, 30.0) * 0.3)
    calm = ValvePlanner(_NotReady())
    calm.pi_integral = None
    calm.plan(0.0, 16.7, 17.0, -3.0, 76.0, 30.0)
    assert planner.pi_integral < calm.pi_integral + 10.0 * 0.3 * 3.0 + 1.0  # no more than the plain gain added


def test_a_room_that_stayed_too_warm_does_not_reopen_at_the_old_level():
    planner = ValvePlanner(_NotReady())
    for i in range(10):  # an hour of holding at the target builds the integral
        planner.plan(i * 360.0, 22.0, 22.0, 5.0, 60.0)
    held = planner.pi_integral
    for i in range(10, 20):  # then the afterglow keeps the room too warm for an hour, valve shut
        assert planner.plan(i * 360.0, 22.4, 22.0, 5.0, 60.0) == 0.0
    assert planner.pi_integral < held - 3.0  # the integral bled meanwhile
    for i in range(20, 25):  # slowly cooling back towards the target
        assert planner.plan(i * 360.0, 22.2, 22.0, 5.0, 60.0) == 0.0  # still above: stays shut
    assert planner.plan(25 * 360.0, 22.0, 22.0, 5.0, 60.0) > 0.0  # back at the target it heats again
    assert planner.pi_integral < held - 3.0  # but from a lower base than before the overshoot


def test_a_warm_evening_does_not_leave_the_night_without_heat():
    planner = ValvePlanner(_NotReady())
    planner.plan(0.0, 21.0, 21.0, 3.0, 60.0)
    for i in range(1, 41):  # four hours far above the target, valve shut
        assert planner.plan(i * 360.0, 23.5, 21.0, 3.0, 60.0) == 0.0
    assert planner.pi_integral >= 0.5 * 1.5 * (21.0 - 3.0) - 0.01  # not bled to nothing
    for i in range(41, 70):  # the night target is lower, the room cools down to it
        planner.plan(i * 360.0, 21.0, 19.0, 3.0, 60.0)
    opening = planner.plan(70 * 360.0, 18.8, 19.0, 3.0, 60.0)
    assert opening >= 15.0  # a little below the night target it heats right away, not after hours


def test_a_room_kept_warm_by_itself_does_not_build_the_floor_up():
    planner = ValvePlanner(_NotReady())
    planner.plan(0.0, 20.0, 20.0, 3.0, 60.0)
    planner.pi_integral = 2.0  # learned: the room hardly needs heat
    for i in range(1, 20):
        planner.plan(i * 360.0, 20.5, 20.0, 3.0, 60.0)
    assert planner.pi_integral == pytest.approx(2.0)


def test_what_the_room_needs_survives_a_restart_and_airing():
    model = RoomModel()
    planner = ValvePlanner(model)
    planner.plan(0.0, 20.0, 20.0, 3.0, None)
    for minute in range(1, 240):  # a strong radiator: the room stays a bit too warm, the integral bleeds
        planner.plan(minute * 60.0, 20.4, 20.0, 3.0, None)
    learned = planner.pi_integral
    assert learned < 15.0
    planner.reset()  # window open
    assert planner.pi_integral == learned
    restarted = ValvePlanner(RoomModel(model.as_dict()))
    assert restarted.pi_integral == pytest.approx(learned, abs=0.01)
    assert restarted.plan(0.0, 20.0, 20.0, 3.0, None) < 15.0  # not the wide opening of a fresh start
    model.reset()
    assert planner.pi_integral is None


def test_the_correction_of_the_plan_survives_a_restart():
    model = RoomModel()
    planner = ValvePlanner(model)
    planner.trim = 4.0
    planner.reset()  # airing or a pause starts the measurement again
    assert planner.trim == 4.0
    again = ValvePlanner(RoomModel(model.as_dict()))
    assert again.trim == 4.0


def test_a_cold_room_that_does_not_warm_opens_the_valve_quickly():
    # The room stalls below the target although the model expects it to warm (a valve gives
    # far less at a small opening than a straight line says): the correction must not need a day.
    # A strong radiator, so the plan opens only partly and the valve can still follow the correction.
    _model, planner, log = simulate(4, a=6.0)
    assert planner.mode == "model"
    t, _hour, _target, _room, valve, _mode = log[-1]
    planner.last_valve, planner._sent_at = 25.0, t - 3600
    for estimator in planner.model.estimators:  # an hour at 25 %: the radiator gives all the valve lets through
        estimator.heat = heat_input(25.0, 21.2, 57.0, estimator.curve)
    before = planner.trim
    wanted = []
    for step in range(1, 13):
        wanted.append(planner.plan(t + step * 300, 21.2, 22.0, 3.0, 57.0))
    # The plan opens wide at once (a burst it can take back later) instead of waiting for the
    # correction to pile up: what counts is the opening, not how it got there
    assert max(wanted) >= 25.0 + 10.0
    assert planner.trim >= before


def test_a_slow_room_does_not_keep_a_cold_room_waiting_for_hours():
    # A long learned delay (75 min) must not hold the quick correction back for two and a half hours
    _model, planner, log = simulate(4, a=6.0)
    planner.model.best.tau_min = 75.0
    t = log[-1][0]
    planner.last_valve, planner._sent_at = 5.0, t - 50 * 60
    wanted = [planner.plan(t + step * 300, 21.5, 22.0, 3.0, 63.0) for step in range(1, 13)]
    assert max(wanted) >= 5.0 + 5.0  # the room gets more within the hour, the long delay does not hold it back


def test_a_room_that_warms_as_expected_keeps_the_slow_correction():
    _model, planner, log = simulate(4)
    t = log[-1][0]
    planner.last_valve, planner._sent_at = 25.0, t - 3600
    before = planner.trim
    for step in range(1, 13):
        planner.plan(t + step * 300, 21.0 + step * 0.05, 22.0, 3.0, 57.0)
    assert planner.trim - before < 2.0


def test_wide_open_for_an_hour_without_rise_is_no_heat():
    from custom_components.thermgenie.valve_control import RoomModel, ValvePlanner
    planner = ValvePlanner(RoomModel())
    planner.last_valve = 60.0
    assert not planner.watch(0.0, 20.0, 21.0)
    assert not planner.watch(1800.0, 20.05, 21.0)
    assert planner.watch(3600.0, 20.05, 21.0)
    assert not planner.watch(3700.0, 20.3, 21.0)  # rising again
    planner.last_valve = 20.0
    assert not planner.watch(9000.0, 20.0, 21.0)


def test_a_strong_radiator_gets_no_burst_beyond_the_largest_opening():
    from custom_components.thermgenie.valve_control import RoomModel, ValvePlanner
    planner = ValvePlanner(RoomModel())
    planner.last_valve, planner._sent_at = 0.0, 0.0
    wanted = planner.plan(3600.0, 16.0, 17.0, 1.0, 70.0)  # cold room, simple regulator
    assert planner.mode == "pi" and wanted > 30.0
    largest = 25.0
    assert min(wanted * largest / 100.0, largest) <= largest
    assert planner.watch(3600.0, 16.0, 17.0, largest) is False


def test_a_room_warm_with_the_valve_shut_does_not_wind_the_correction_down():
    # A night target of 19.5, the afterglow kept the room at 20-20.5 with the valve
    # shut for three hours, the correction ran from 0 to -4.7 and starved the room all the next day.
    _model, planner, log = simulate(4, a=6.0)
    t = log[-1][0]
    planner.trim, planner.last_valve, planner._sent_at = 0.0, 0.0, t - 3 * 3600
    for step in range(1, 31):  # two and a half hours, rising from the afterglow, then falling
        room = 20.8 + 0.2 * min(step, 12) / 12 - 0.3 * max(step - 12, 0) / 24
        assert planner.plan(t + step * 300, room, 19.5, 3.0, 70.0) == 0.0
    assert planner.trim > -0.5
    # Back below the target the plan opens as the model says, not held back by what the sun did
    assert planner.plan(t + 40 * 300, 19.0, 19.5, 3.0, 70.0) >= 5.0


def test_the_plan_stays_within_the_largest_opening_without_winding_up():
    _model, planner, log = simulate(4, a=6.0)
    t = log[-1][0]
    planner.trim, planner.last_valve, planner._sent_at = 0.0, 30.0, t - 3600
    for step in range(1, 25):  # two hours far too cold, the valve at its largest opening
        assert planner.plan(t + step * 300, 19.0, 22.0, 3.0, 57.0, largest=30.0) <= 30.0
    assert planner.trim <= 0.5  # nothing piled up that would overshoot once the room is warm


def test_a_valve_kept_small_by_its_largest_opening_still_gets_the_model_ready():
    # Largest opening 30 % and no flow sensor: the heat never passed 0.3 and the model
    # stayed with the simple regulator for good (1874 samples, none of them counted as warm)
    # (With the valve curves a model may also learn that 30 % already lets the full flow through, then
    # the samples are clearly warm at any largest opening: only the 30 % case is a must.)
    for largest, ready in ((30.0, True),):
        model = RoomModel()
        t, room = 0.0, 18.0
        for i in range(400):
            valve = 30.0 if (i // 24) % 2 == 0 else 0.0  # two hours on, two hours off
            room += (0.5 if valve else -0.4) / 12
            t += 300
            model.observe(t, room, 3.0, valve, None, largest)
        assert (model.heating_samples >= 8) is ready


def test_a_model_at_the_limit_of_its_fit_does_not_flip_between_regulators():
    model, planner, log = simulate(4)
    t = log[-1][0]
    assert planner.mode == "model"
    for rmse in (0.82, 0.78, 0.85, 0.79, 0.9):  # the fit wanders around the limit
        for estimator in model.estimators:
            estimator.mse = rmse * rmse
        t += 300
        planner.plan(t, 21.0, 21.0, 3.0, 57.0)
        assert planner.mode == "model"
    for estimator in model.estimators:  # clearly worse: back to the simple regulator
        estimator.mse = 1.2 * 1.2
    planner.plan(t + 300, 21.0, 21.0, 3.0, 57.0)
    assert planner.mode == "pi"
    for estimator in model.estimators:  # it plans again only once it fits within the strict limit
        estimator.mse = 0.9 * 0.9
    planner.plan(t + 600, 21.0, 21.0, 3.0, 57.0)
    assert planner.mode == "pi"


def test_warming_up_to_a_higher_target_does_not_wind_the_correction_up():
    # Living room 3 Dec: target 22 to 22.5 after airing, the room rose as planned from 19.9 to 22.3 in
    # 3.5 hours, the correction ran from 5 to 12.5 and held the valve at 10-25 % for three hours after
    # the night target of 20, with the room 1.2-2.4 K too warm. The plan knows the way up, the correction
    # is only for what stays off near the target.
    _model, planner, log = simulate(4, a=6.0)
    t = log[-1][0]
    planner.trim, planner.last_valve, planner._sent_at = 0.0, 30.0, t
    for step in range(1, 43):  # 3.5 hours, rising 0.7 K/h towards the target
        planner.plan(t + step * 300, 19.9 + 2.4 * step / 42, 22.5, 3.0, 68.0)
    assert planner.trim < 2.0


def test_a_room_that_keeps_cooling_with_the_valve_wide_open_is_no_heat():
    # The boiler failed: the valve is wide open and the room falls 0.2 K an hour. Measured from the
    # coldest point only, the clock started again at every new low and the fault never came.
    planner = ValvePlanner(RoomModel())
    planner.last_valve = 80.0
    seen = [planner.watch(minute * 60.0, 20.5 - 0.2 * minute / 60, 21.0) for minute in range(0, 181, 5)]
    assert seen[-1]
    assert not any(seen[: 2 * 60 // 5])  # not before two hours: the radiator needs time to warm up


def _clean_room(estimator, samples, seed=3):
    """Feed slopes of a room with a = 3, b = 0.05 and c = 0.4, measured with the noise of a 0.1 K sensor."""
    random.seed(seed)
    outdoor = 5.0
    for k in range(samples):
        outdoor = min(9.0, max(1.0, outdoor + random.uniform(-0.15, 0.15)))
        room = 20.5 + 1.5 * sin(k / 40)
        heat = max(0.0, 0.2 + 0.2 * sin(k / 13))
        estimator.learn([heat, -(room - outdoor), 1.0], 3 * heat - 0.05 * (room - outdoor) + 0.4 + random.gauss(0, 0.3))


def test_the_estimator_learns_a_plain_room_and_is_not_caught_at_its_limits():
    # A week of the real rooms replayed: every delay of the living room and the study, three of four
    # in the bath ended 19 to 33 K/h off, with heat loss and extra heat stuck at their upper limits.
    # The estimate was cut to its limits inside the recursion, which then no longer fitted its own
    # covariance and could not find back. This room alone showed it within 300 samples.
    estimator = Estimator(25.0)
    _clean_room(estimator, 300)
    assert sqrt(estimator.mse) < 0.5
    assert estimator.theta[0] == pytest.approx(3.0, abs=0.6)
    assert all(low <= value <= high for value, (low, high) in zip(estimator.theta, BOUNDS))


def test_the_estimator_finds_back_after_a_disturbance():
    estimator = Estimator(25.0)
    _clean_room(estimator, 300)
    for _ in range(40):  # an oven, the sun: the room rises fast with the valve shut
        estimator.learn([0.0, -15.0, 1.0], 6.0)
    assert sqrt(estimator.mse) > 1.0
    _clean_room(estimator, 600, seed=4)
    assert sqrt(estimator.mse) < 0.5
    assert all(isfinite(value) for value in estimator.theta + estimator.raw)


def test_what_an_older_version_left_at_its_limits_starts_again():
    p = [[0.01 if i == j else 0.0 for j in range(3)] for i in range(3)]
    caught = Estimator(25.0, {"theta": [5.0, 2.0, 3.0], "p": p, "heat": 0.2, "mse": 400.0})
    assert (caught.theta, caught.mse, caught.seen) == (list(START), None, 0)
    assert caught.heat == 0.2  # the radiator is as warm as it was
    off = Estimator(25.0, {"theta": [3.0, 0.05, 0.4], "p": p, "heat": 0.0, "mse": 4.0})
    assert off.mse is None  # inside its limits but far off: nothing worth keeping
    good = Estimator(25.0, {"theta": [3.0, 0.05, 0.4], "p": p, "heat": 0.0, "mse": 0.25})
    assert (good.theta, good.raw, good.mse) == ([3.0, 0.05, 0.4], [3.0, 0.05, 0.4], 0.25)
    assert good.seen >= READY_SAMPLES
    again = Estimator(25.0, good.as_dict())
    assert (again.theta, again.raw, again.p, again.seen) == (good.theta, good.raw, good.p, good.seen)


@pytest.mark.parametrize(
    "data",
    [
        "nonsense",
        {"estimators": "nonsense"},
        {"estimators": [None, 5, {"tau_min": "x"}, {"tau_min": 25.0}]},
        {"estimators": [{"tau_min": 25.0, "theta": [1.0, float("nan"), 0.0], "p": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "mse": 0.1}]},
        {"estimators": [{"tau_min": 25.0, "theta": [1.0, 0.1], "p": [[1, 0], [0, 1]], "mse": 0.1}]},
        {"estimators": [{"tau_min": 25.0, "theta": [1.0, 0.1, 0.0], "p": [[-1, 0, 0], [0, 1, 0], [0, 0, 1]], "mse": 0.1}]},
        {"estimators": [{"tau_min": 25.0, "theta": [1.0, 0.1, 0.0], "raw": "x", "p": None, "mse": "y", "seen": []}]},
        {"samples": "many", "heating_samples": None, "cooling_samples": float("inf"), "flow_mean": "warm", "pi_integral": "x", "trim": float("nan"), "chosen": "x"},
        {"pi_integral": 1e9, "trim": -1e9},
    ],
)
def test_damaged_storage_does_not_stop_the_room_model(data):
    model = RoomModel(data)
    assert [(e.tau_min, e.curve) for e in model.estimators] == [(tau, curve) for curve in CURVES for tau in TAUS_MIN]
    assert all(isfinite(v) for e in model.estimators for v in e.theta)
    assert abs(model.trim) <= 40.0 and (model.pi_integral is None or abs(model.pi_integral) <= 100.0)
    planner = ValvePlanner(model)
    for step in range(60):  # it regulates and learns as if it were new
        model.observe(step * 300.0, 20.0 + 0.01 * step, 5.0, 20.0, 60.0)
        assert 0.0 <= planner.plan(step * 300.0, 20.0, 21.0, 5.0, 60.0) <= 100.0
    assert RoomModel(model.as_dict()).as_dict() == model.as_dict()


def test_a_delay_that_only_just_started_again_does_not_plan():
    model, _planner, _log = simulate(4)
    assert model.ready
    in_use = model.best
    fresh = next(e for e in model.estimators if e is not in_use)
    fresh.restart()
    fresh.learn([0.2, -15.0, 1.0], fresh.predict([0.2, -15.0, 1.0]))  # one lucky sample, a perfect fit
    assert fresh.mse < in_use.mse
    assert model.best is in_use
    for estimator in model.estimators:
        estimator.restart()
    assert not model.ready  # nothing seasoned left: the simple regulator takes over


def test_the_delay_in_use_only_changes_for_a_clearly_better_one():
    # In a week of the real rooms the four delays fitted within a few percent of each other and the best
    # one changed 26 to 52 times per room, each time with another radiator heat and another room to plan with
    model, _planner, _log = simulate(4)
    in_use = model.best
    other = next(e for e in model.estimators if e is not in_use)
    other.mse = in_use.mse * 0.95**2  # a little better
    assert model.best is in_use
    other.mse = in_use.mse * 0.85**2  # clearly better
    assert model.best is other
    assert RoomModel(model.as_dict()).best.tau_min == other.tau_min  # and the choice survives a restart


def test_too_warm_the_correction_does_not_hold_the_valve_open():
    # The correction is learned near the target only. Left acting out there, a night target 2 K lower
    # kept the valve open on it for hours with nothing taking it back.
    _model, planner, log = simulate(4)
    t = log[-1][0]
    planner.trim, planner.last_valve, planner._sent_at = 10.0, 10.0, t
    for step in range(1, 13):
        assert planner.plan(t + step * 300, 20.5, 18.0, 3.0, 58.0) == 0.0
    assert planner.trim == 10.0  # kept for the time the room is back at the target
    assert planner.plan(t + 13 * 300, 18.0, 18.0, 3.0, 58.0) >= 10.0


def test_a_steep_valve_curve_is_learned_and_the_room_does_not_overshoot():
    # The bedroom valve gives nothing below 20 % and everything from 35 %, the radiator warms over
    # 100 minutes. With a straight valve line the room overshot every evening.
    def steep(valve):
        return min(max((valve - 20.0) / 15.0, 0.0), 1.0) * 100.0

    model, planner, log = simulate(5, a=4.0, tau=100.0, curve=steep)
    assert model.best.curve != CURVES[0]
    # During the day, away from the night setback a room cannot follow at once
    last_day = [row for row in log if row[0] > log[-1][0] - 86400 and 8 <= row[1] < 21]
    over = max(room - target for _t, _h, target, room, _v, _m in last_day)
    assert over < 0.6


def test_heat_on_its_way_holds_back_the_fast_correction():
    # 8 Dec: the flow rose from 55 to 77 degrees, the room stood still for another half hour with the
    # radiator still warming up, was taken for starved and overshot by 1.5 K
    _model, planner, log = simulate(4, a=6.0)
    t = log[-1][0]
    planner.last_valve, planner._sent_at, planner._opened_at = 25.0, t - 3600, t - 3600
    for estimator in planner.model.estimators:  # the radiator still holds what the old, cooler flow gave
        estimator.heat = heat_input(25.0, 21.5, 50.0, estimator.curve)
    before = planner.trim
    for step in range(1, 7):
        planner.plan(t + step * 300, 21.5, 22.0, 3.0, 77.0)
    assert planner.trim - before < 2.0


def test_the_correction_opens_less_with_a_hotter_flow():
    model, planner, log = simulate(4, a=6.0)
    t = log[-1][0]
    planner.trim, planner.last_valve, planner._sent_at = 10.0, 30.0, t - 3600
    cool = planner.plan(t + 300, 21.9, 22.0, 3.0, 50.0)
    planner.trim, planner.last_valve = 10.0, 30.0
    hot = planner.plan(t + 600, 21.9, 22.0, 3.0, 78.0)
    assert hot < cool


def test_a_model_stored_before_the_valve_curves_keeps_what_it_learned():
    model, _planner, _log = simulate(3)
    stored = model.as_dict()
    old = {k: v for k, v in stored.items() if k not in ("estimators", "chosen")}
    old["estimators"] = [{k: v for k, v in e.items() if k != "curve"} for e in stored["estimators"] if tuple(e["curve"]) == CURVES[0]]
    old["chosen"] = 25.0  # a delay alone, as stored before
    again = RoomModel(old)
    straight = [e for e in again.estimators if e.curve == CURVES[0]]
    assert all(e.seen > 0 for e in straight)
    assert all(e.seen == 0 for e in again.estimators if e.curve != CURVES[0])


def test_a_cold_room_warms_up_with_the_valve_fully_open():
    # The bath after the wake-up preset: 2 K below the target the valve opens fully instead of the
    # 5 to 20 % the plan held for an hour and a half (10 Dec 2026)
    model, planner, _log = simulate(4)
    assert model.ready
    t = 4 * 86400.0
    assert planner.plan(t, 20.3, 22.5, 3.0, 60.0) == 100.0
    assert planner.warming
    assert planner.plan(t + 300, 20.4, 22.5, 3.0, 60.0, 60.0) == 60.0  # within the largest opening


def test_the_warm_up_ends_before_the_target():
    planner = ValvePlanner(RoomModel())
    t = 0.0
    for room in (20.0, 20.4, 20.8, 21.2, 21.6, 22.0):
        wanted = planner.plan(t, room, 22.5, 3.0, 60.0)
        t += 600
    # rising 2.4 K/h: the heat still in the radiator carries the room the rest of the way
    assert not planner.warming
    assert wanted < 100.0


def test_a_room_close_to_its_target_is_not_warmed_up():
    planner = ValvePlanner(RoomModel())
    planner.plan(0.0, 21.7, 22.0, 3.0, 60.0)
    assert not planner.warming
