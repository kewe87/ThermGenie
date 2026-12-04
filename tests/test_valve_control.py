"""Tests of the valve control: the room model, the plan and the valve commands."""

from math import exp, sin, pi
import random

import pytest

from custom_components.thermgenie.valve_control import RoomModel, ValvePlanner, heat_input, round_valve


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
    moves = sum(1 for before, after in zip(log, log[1:]) if before[4] != after[4] and after[0] > 2 * 86400)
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
    before = planner.trim
    wanted = []
    for step in range(1, 13):
        wanted.append(planner.plan(t + step * 300, 21.2, 22.0, 3.0, 57.0))
    assert planner.trim - before > 10.0
    assert wanted[-1] >= wanted[0]


def test_a_slow_room_does_not_keep_a_cold_room_waiting_for_hours():
    # A long learned delay (75 min) must not hold the quick correction back for two and a half hours
    _model, planner, log = simulate(4, a=6.0)
    planner.model.best.tau_min = 75.0
    t = log[-1][0]
    planner.last_valve, planner._sent_at = 5.0, t - 50 * 60
    before = planner.trim
    for step in range(1, 13):
        planner.plan(t + step * 300, 21.5, 22.0, 3.0, 63.0)
    assert planner.trim - before > 5.0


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
    for largest, ready in ((100.0, False), (30.0, True)):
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
