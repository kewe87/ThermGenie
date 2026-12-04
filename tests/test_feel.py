"""Tests of Thermal Wellbeing: learning what feels right."""

from custom_components.thermgenie.feel import FeelLearner, Moment, tendency

DAY = 86400.0


def moment(day=0, hour=8.0, outdoor=0.0, preset="heat_comfort", base=21.0, weekend=False):
    return Moment(day * DAY + hour * 3600, hour, weekend, outdoor, preset, base)


def test_without_answers_the_preset_counts():
    assert FeelLearner().target(moment()) == 21.0


def test_cold_mornings_learn_a_warmer_morning_but_leave_the_evening():
    feel = FeelLearner()
    for day in range(10):
        m = moment(day, 7.5)
        feel.feel("cool", 21.0, 21.0, m)
    morning = feel.target(moment(10, 7.5))
    evening = feel.target(moment(10, 20.0))
    assert morning >= 21.5
    assert evening == 21.0


def test_the_form_of_the_day_counts_at_once_and_fades():
    feel = FeelLearner()
    now = moment(0, 14.0)
    assert feel.feel("cold", 21.0, 21.0, now) == 22.0
    later = moment(0, 22.0)
    assert feel.target(later) < 22.0


def test_old_answers_fade_back_to_the_preset():
    feel = FeelLearner()
    for day in range(5):
        feel.feel("warm", 21.0, 21.0, moment(day, 18.0))
    assert feel.target(moment(5, 18.0)) <= 20.5
    assert feel.target(moment(400, 18.0)) == 21.0


def test_presets_learn_on_their_own():
    feel = FeelLearner()
    for day in range(10):
        feel.feel("cool", 18.0, 18.0, moment(day, 23.0, preset="heat_sleep", base=18.0))
    assert feel.target(moment(10, 23.0, preset="heat_sleep", base=18.0)) >= 18.5
    # The comfort preset hears only a little of it
    assert feel.target(moment(10, 23.0)) <= 21.5


def test_asks_once_the_room_got_there_and_stops_when_settled():
    feel = FeelLearner()
    m = moment(0, 8.0)
    feel.feel("cool", 21.0, 21.0, m)
    assert not feel.due(m.now + 1800, None)
    assert not feel.due(m.now + 3600, m.now + 3000)
    assert feel.due(m.now + 7200, m.now + 3000)
    feel.asked()
    for day in range(1, 4):
        feel.feel("good", 21.5, 21.5, moment(day, 8.0))
    assert feel.ask_at is None


def test_a_hand_set_point_counts_less_than_a_feeling():
    soft, real = FeelLearner(), FeelLearner()
    soft.hand_set(23.0, moment(0, 9.0))
    real.feel("cold", 22.0, 22.0, moment(0, 9.0))
    real.day_form = 0.0
    assert soft.learned_diff(moment(1, 9.0)) < real.learned_diff(moment(1, 9.0))


def test_it_survives_a_restart():
    feel = FeelLearner()
    feel.feel("cool", 21.0, 21.0, moment(0, 8.0))
    again = FeelLearner(feel.as_dict())
    assert again.target(moment(0, 9.0)) == feel.target(moment(0, 9.0))
    assert again.last_feeling == "cool"


def test_tendency():
    assert tendency(20.0, 21.0, True) == "warming"
    assert tendency(21.9, 21.0, True) == "cooling"
    assert tendency(21.1, 21.0, True) == "holding"
    assert tendency(18.0, 21.0, False) == "holding"
    # A sensor flickering by 0.1 K around a small gap does not flip it
    assert tendency(21.3, 21.0, True) == "holding"
    assert tendency(21.5, 21.0, True) == "cooling"
    assert tendency(21.2, 21.0, True, "cooling") == "cooling"
    assert tendency(21.1, 21.0, True, "cooling") == "holding"


def test_second_tap_corrects_the_first():
    learner = FeelLearner()
    m = Moment(now=1000.0, hour=18.0, weekend=False, outdoor=8.0, preset="heat_comfort", base=22.0)
    learner.feel("warm", 22.0, 22.0, m)
    m2 = Moment(now=1003.0, hour=18.0, weekend=False, outdoor=8.0, preset="heat_comfort", base=22.0)
    target = learner.feel("cool", 22.0, 22.0, m2)
    assert len(learner.answers) == 1
    assert learner.answers[0].diff == 0.5
    assert target == 22.5
    m3 = Moment(now=1003.0 + 600, hour=18.2, weekend=False, outdoor=8.0, preset="heat_comfort", base=22.0)
    learner.feel("good", 22.5, 22.5, m3)
    assert len(learner.answers) == 2


def test_face_goes_back_to_neutral_once_the_room_got_there():
    learner = FeelLearner()
    m = Moment(now=1000.0, hour=18.0, weekend=False, outdoor=8.0, preset="heat_comfort", base=22.0)
    learner.feel("cool", 22.0, 22.0, m)
    assert learner.status(m)["showing"] == "cool"
    assert not learner.arrived(1000.0 + 60)  # too soon, the face stays
    assert learner.arrived(1000.0 + 20 * 60)
    assert learner.status(m)["showing"] is None
    assert learner.last_feeling == "cool"
    restored = FeelLearner(learner.as_dict())
    assert restored.showing() is None


def test_the_outlook_tells_the_times_of_the_day_in_words():
    learner = FeelLearner()
    # Evenings it was wanted warmer, three times
    for day in range(3):
        m = Moment(1_800_000_000 + day * 86400, 19.0, False, 5.0, "heat_comfort", 21.0)
        learner.feel("cold", 21.0, 21.0, m)
    now = Moment(1_800_000_000 + 3 * 86400 + 3600, 19.2, False, 5.0, "heat_comfort", 21.0)
    outlook = learner.outlook(now)
    slots = {s["slot"]: s for s in outlook["slots"]}
    assert slots["evening"]["lean"].startswith("warmer")
    assert slots["evening"]["confidence"] in ("medium", "high")
    assert slots["evening"]["now"] is True
    assert slots["morning"]["lean"] == "open"  # nothing said about the morning
    assert all(isinstance(v, (str, bool)) for s in outlook["slots"] for v in s.values())  # words, never temperatures


def _settled_evening(learner):
    for day in range(4):
        learner.feel("good", 21.0, 21.0, Moment(1_800_000_000 + day * 86400, 19.0, False, 5.0, "heat_comfort", 21.0))


def test_an_unusual_answer_asks_for_a_reason_and_sport_does_not_count():
    learner = FeelLearner()
    _settled_evening(learner)
    m = Moment(1_800_000_000 + 4 * 86400, 19.0, False, 5.0, "heat_comfort", 21.0)
    before = learner.learned_diff(m)
    learner.feel("hot", 21.0, 21.0, m)  # far too warm where it usually fits: sport
    assert learner.status(m)["checking"] is True
    assert learner.explain("sport", Moment(m.now + 60, 19.0, False, 5.0, "heat_comfort", 21.0))
    assert learner.learned_diff(m) == before
    assert learner.form(m.now) == 0.0
    assert learner.exceptions()[0]["reason"] == "sport"
    assert learner.status(m)["checking"] is False


def test_a_usual_answer_and_normal_keep_learning():
    learner = FeelLearner()
    _settled_evening(learner)
    m = Moment(1_800_000_000 + 4 * 86400, 19.0, False, 5.0, "heat_comfort", 21.0)
    learner.feel("good", 21.0, 21.0, m)
    assert learner.checking is None
    learner.feel("cold", 21.0, 21.0, Moment(m.now + 600, 19.2, False, 5.0, "heat_comfort", 21.0))
    assert learner.checking is not None
    assert learner.explain("normal", Moment(m.now + 700, 19.2, False, 5.0, "heat_comfort", 21.0))
    assert learner.answers[-1].weight == 1.0


def test_an_answer_with_the_window_open_is_kept_but_not_learned():
    learner = FeelLearner()
    m = Moment(1_800_000_000, 19.0, False, 5.0, "heat_comfort", 21.0)
    learner.feel("good", 17.0, 21.0, m, special="window")
    assert learner.learned_diff(m) == 0.0
    assert learner.exceptions()[0]["reason"] == "window"
    assert learner.status(m)["answers"] == 0


def test_no_further_word_means_it_fits_the_face_goes_neutral_after_two_hours():
    learner = FeelLearner()
    m = Moment(now=1000.0, hour=12.0, weekend=False, outdoor=8.0, preset="heat_comfort", base=21.0)
    learner.feel("warm", 22.4, 21.0, m)  # a heating-only room that cannot get cooler on its own
    assert not learner.arrived(1000.0 + 3600, done=False)
    assert learner.status(m)["showing"] == "warm"
    assert learner.arrived(1000.0 + 2 * 3600 + 60, done=False)
    assert learner.status(m)["showing"] is None


def test_the_face_goes_neutral_once_the_devices_do_all_they_can():
    learner = FeelLearner()
    m = Moment(now=1000.0, hour=12.0, weekend=False, outdoor=8.0, preset="heat_comfort", base=21.0)
    learner.feel("warm", 22.4, 21.0, m)
    assert learner.arrived(1000.0 + 20 * 60, done=True)


def test_guests_count_for_today_but_not_for_later():
    learner = FeelLearner()
    _settled_evening(learner)
    m = Moment(1_800_000_000 + 4 * 86400, 19.0, False, 5.0, "heat_comfort", 21.0)
    before = learner.learned_diff(m)
    learner.feel("cold", 21.0, 21.0, m)
    assert learner.explain("guests", Moment(m.now + 60, 19.0, False, 5.0, "heat_comfort", 21.0))
    assert learner.learned_diff(m) == before
    assert learner.form(m.now + 60) > 0  # warmer for the rest of the visit


def test_a_visit_lasts_until_the_next_morning():
    learner = FeelLearner()
    _settled_evening(learner)
    m = Moment(1_800_000_000 + 4 * 86400, 19.0, False, 5.0, "heat_comfort", 21.0)
    before = learner.learned_diff(Moment(m.now, 23.0, False, 5.0, "heat_comfort", 21.0))
    learner.feel("cold", 21.0, 21.0, m)
    assert learner.explain("guests", Moment(m.now + 60, 19.0, False, 5.0, "heat_comfort", 21.0))
    later = Moment(m.now + 4 * 3600, 23.0, False, 5.0, "heat_comfort", 21.0)
    target = learner.feel("cool", 21.5, 21.5, later)  # still the visit
    assert target > 21.0
    assert learner.answers[-1].reason == "guests"
    assert learner.learned_diff(later) == before
    assert learner.status(later)["special"] == "guests"
    next_day = Moment(m.now + 18 * 3600, 13.0, False, 5.0, "heat_comfort", 21.0)  # 13 o'clock the next day
    assert learner.status(next_day)["special"] is None
    learner.feel("good", 21.0, 21.0, next_day)
    assert learner.answers[-1].reason is None


def test_far_too_warm_is_doubted_sooner_than_a_bit_warm():
    learner = FeelLearner()
    _settled_evening(learner)
    m = Moment(1_800_000_000 + 4 * 86400, 19.0, False, 5.0, "heat_comfort", 21.0)
    learner.feel("warm", 21.4, 21.0, m)  # a bit warm, a little off: nothing to ask
    assert learner.checking is None
    learner = FeelLearner()
    _settled_evening(learner)
    learner.feel("hot", 20.9, 21.0, m)  # far too warm, as far off: a heat source nobody knows of?
    assert learner.checking is not None


def test_far_too_warm_out_of_the_blue_is_doubted():
    learner = FeelLearner()  # nothing learned for this moment yet
    m = Moment(1_800_000_000, 14.0, False, 2.0, "heat_comfort", 21.0)
    learner.feel("good", 21.0, 21.0, m)
    assert learner.checking is None
    learner.feel("hot", 21.0, 21.0, Moment(m.now + 3600, 15.0, False, 2.0, "heat_comfort", 21.0))
    assert learner.checking is not None


def test_a_quick_correction_is_not_doubted_as_a_jump():
    learner = FeelLearner()
    m = Moment(1_800_000_000, 14.0, False, 2.0, "heat_comfort", 21.0)
    learner.feel("cold", 21.0, 21.0, m)
    learner.feel("hot", 21.0, 21.0, Moment(m.now + 30, 14.0, False, 2.0, "heat_comfort", 21.0))
    assert learner.checking is None


def test_an_answer_while_the_sensor_is_silent_acts_today_but_is_not_learned():
    learner = FeelLearner()
    m = Moment(1_800_000_000, 16.0, True, 2.0, "heat_comfort", 22.0)
    target = learner.feel("cold", None, 22.0, m, special="sensor")
    assert target > 22.0  # today it gets warmer
    assert learner.learned_diff(m) == 0.0
    assert learner.exceptions()[0]["reason"] == "sensor"
    later = Moment(m.now + 2 * DAY, 16.0, True, 2.0, "heat_comfort", 22.0)
    assert learner.target(later) == 22.0


def test_a_bump_by_accident_is_undone_as_if_it_never_happened():
    learner = FeelLearner()
    _settled_evening(learner)
    m = Moment(1_800_000_000 + 4 * 86400, 19.0, False, 5.0, "heat_comfort", 21.0)
    target, answers = learner.target(m), len(learner.answers)
    learner.feel("hot", 21.0, 21.0, m)  # a knob turned while putting a cover on
    assert learner.checking is not None and learner.target(m) != target
    assert learner.explain("mistake", Moment(m.now + 60, 19.0, False, 5.0, "heat_comfort", 21.0))
    assert learner.target(m) == target
    assert len(learner.answers) == answers
    assert learner.exceptions() == []
    assert learner.pending is False and learner.checking is None


def test_a_bump_right_after_an_answer_brings_that_answer_back():
    learner = FeelLearner()
    _settled_evening(learner)
    m = Moment(1_800_000_000 + 4 * 86400, 19.0, False, 5.0, "heat_comfort", 21.0)
    learner.feel("cold", 21.0, 21.0, m)
    kept = [a.as_dict() for a in learner.answers]
    after = Moment(m.now + 30, 19.0, False, 5.0, "heat_comfort", 21.0)
    learner.feel("hot", 21.0, 21.0, after)
    if learner.checking is not None:
        learner.explain("mistake", Moment(m.now + 90, 19.0, False, 5.0, "heat_comfort", 21.0))
        assert [a.as_dict() for a in learner.answers] == kept


def test_the_reason_for_an_unusual_answer_still_counts_after_a_restart():
    import json

    learner = FeelLearner()
    for day in range(4):
        learner.feel("good", 21.0, 21.0, Moment(1_800_000_000 + day * 86400, 19.0, False, 5.0, "heat_comfort", 21.0))
    # The clock does not tick in whole seconds, the answers are kept in whole seconds
    m = Moment(1_800_000_000 + 4 * 86400 + 0.643, 19.0, False, 5.0, "heat_comfort", 21.0)
    learner.feel("cold", 21.0, 21.0, m)
    assert learner.checking is not None
    again = FeelLearner(json.loads(json.dumps(learner.as_dict())))
    assert again.explain("sport", Moment(m.now + 60, 19.0, False, 5.0, "heat_comfort", 21.0))
    assert again.answers[-1].weight == 0.0 and again.answers[-1].reason == "sport"


def test_setpoints_changed_by_hand_without_a_preset_are_not_kept_any_more():
    # Until 0.8.12 each of them was measured from the value set before it, not from anything fixed
    kept = {"answers": [
        {"t": 1, "h": 9.0, "we": False, "o": 0.0, "p": "heat_none", "d": -0.5, "w": 0.4},
        {"t": 2, "h": 9.0, "we": False, "o": 0.0, "p": "heat_comfort", "d": -0.5, "w": 0.4},
        {"t": 3, "h": 9.0, "we": False, "o": 0.0, "p": "heat_none", "d": 1.0, "w": 1.0},
    ]}
    assert [(a.preset, a.weight) for a in FeelLearner(kept).answers] == [("heat_comfort", 0.4), ("heat_none", 1.0)]


def test_a_bit_cool_always_moves_the_target_past_the_room():
    for room in (21.0, 21.1, 21.2, 21.3, 21.4):
        learner = FeelLearner()
        m = Moment(1_800_000_000, 20.5, False, 4.0, "heat_none", 21.0)
        target = learner.feel("cool", room, 21.5, m)
        assert target - room >= 0.5, room  # enough for the radiators to start and the card to say so
        assert tendency(room, target, True) == "warming"
        learner = FeelLearner()
        target = learner.feel("warm", room, 21.0, m)
        assert room - target >= 0.5, room
        assert tendency(room, target, True) == "cooling"


def test_fits_leaves_the_target_at_the_room():
    learner = FeelLearner()
    m = Moment(1_800_000_000, 20.5, False, 4.0, "heat_none", 21.0)
    assert learner.feel("good", 21.2, 21.5, m) == 21.0


def test_an_answer_while_unwell_moves_the_room_as_far_as_one_that_is_learned():
    """Today's answers are not learned, but they were taken off as if they were: the target stayed where it was."""
    for feeling, expected in (("cool", 21.5), ("cold", 22.0), ("warm", 20.5), ("hot", 20.0)):
        learner = FeelLearner()
        m = Moment(1_800_000_000, 20.5, False, 4.0, "heat_none", 21.0)
        learner.special, learner.special_until = "unwell", m.now + 6 * 3600  # said so in the afternoon
        assert learner.feel(feeling, 21.0, 21.0, m) == expected, feeling
        assert learner.answers[-1].reason == "unwell"
        assert learner.learned_diff(m) == 0.0


def test_the_reason_unwell_keeps_the_target_where_it_was_asked():
    learner = FeelLearner()
    m = Moment(1_800_000_000, 14.0, False, 2.0, "heat_comfort", 21.0)
    learner.feel("good", 21.0, 21.0, m)
    later = Moment(m.now + 3600, 15.0, False, 2.0, "heat_comfort", 21.0)
    asked = learner.feel("cold", 21.0, 21.0, later)
    assert asked == 22.0
    assert learner.checking is not None
    soon = Moment(later.now + 60, 15.0, False, 2.0, "heat_comfort", 21.0)
    assert learner.explain("unwell", soon)
    assert learner.target(soon) == asked  # saying why does not take the warmth back


def test_an_answer_with_a_silent_sensor_moves_the_room_all_the_way():
    learner = FeelLearner()
    m = Moment(1_800_000_000, 19.0, False, 5.0, "heat_comfort", 21.0)
    assert learner.feel("cool", None, 21.0, m, special="sensor") == 21.5
    assert learner.learned_diff(m) == 0.0
