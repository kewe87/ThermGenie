"""Tests of how long the room needs to heat up for the alarm."""

from custom_components.thermgenie.warmup import LONGEST_MIN, MARGIN_MIN, WarmupLearner


def test_nothing_learned_leaves_the_setting():
    learner = WarmupLearner()
    assert learner.rate_at(0.0) is None
    assert learner.minutes(20.0, 22.0, 0.0) is None


def test_a_morning_teaches_the_rise():
    learner = WarmupLearner()
    learner.start(0.0, 20.0, -4.0, 3600.0)
    assert learner.active
    assert not learner.observe(1800.0, 20.8, 22.5)  # still on its way
    assert learner.observe(3600.0, 21.5, 22.5)  # the alarm passed, the room still short: the rise so far counts
    assert learner.points == [(-4.0, 1.5)]
    assert not learner.active


def test_reaching_the_target_ends_the_watch_early():
    learner = WarmupLearner()
    learner.start(0.0, 20.0, 0.0, 7200.0)
    assert learner.observe(2400.0, 21.95, 22.0)
    assert learner.points[0][1] == round(1.95 / (2400 / 3600), 3)


def test_a_tiny_rise_says_nothing():
    learner = WarmupLearner()
    learner.start(0.0, 21.8, 0.0, 3600.0)
    assert not learner.observe(600.0, 21.95, 22.0)
    assert learner.points == []


def test_colder_mornings_start_earlier():
    learner = WarmupLearner({"points": [[5.0, 2.0], [0.0, 1.5], [-5.0, 1.0]]})
    assert abs(learner.rate_at(-5.0) - 1.0) < 0.01
    assert abs(learner.rate_at(5.0) - 2.0) < 0.01
    assert learner.minutes(20.5, 22.5, -5.0) > learner.minutes(20.5, 22.5, 5.0)
    assert abs(learner.minutes(20.5, 22.5, -5.0) - (120.0 + MARGIN_MIN)) < 1.0


def test_colder_than_ever_seen_is_a_little_slower():
    learner = WarmupLearner({"points": [[5.0, 2.0]]})
    assert learner.rate_at(5.0) == 2.0
    assert learner.rate_at(-5.0) < 2.0


def test_a_warm_room_needs_no_lead_and_a_cold_one_has_a_limit():
    learner = WarmupLearner({"points": [[0.0, 0.3]]})
    assert learner.minutes(22.45, 22.5, 0.0) == 0.0
    assert learner.minutes(15.0, 22.5, 0.0) == LONGEST_MIN


def test_what_was_learned_survives_a_restart():
    learner = WarmupLearner()
    learner.start(0.0, 20.0, -4.0, 3600.0)
    kept = WarmupLearner(learner.as_dict())
    assert kept.active
    assert kept.observe(3600.0, 21.5, 22.5)
    assert WarmupLearner(kept.as_dict()).points == [(-4.0, 1.5)]
    assert WarmupLearner({"watch": {"start": "x"}}).watch is None
