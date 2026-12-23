from app.intelligence.analytics import pace


def test_part_month_is_compared_with_the_same_day_of_last_month():
    p = pace([100.0, 150.0], [40.0, 90.0, 900.0], complete=False)
    assert p["previous_same_point"] == 90.0 and p["through_day"] == 2
    assert p["days"][2] == {"day": 3, "current": None, "previous": 900.0}


def test_finished_month_is_compared_with_the_whole_of_a_longer_one():
    assert pace([1.0] * 30, [5.0] * 30 + [70.0], complete=True)["previous_same_point"] == 70.0


def test_longer_month_in_progress_and_no_history():
    assert pace([1.0] * 30, [2.0] * 28, complete=False)["previous_same_point"] == 2.0
    assert pace([1.0], [], complete=False)["previous_same_point"] == 0.0
