import datetime

from utils import is_date_within_n_days


def _date_string_for(d: datetime.date) -> str:
    # utils.py expects: "... , dd.mm.yyyy" (split on ", ")
    weekday = d.strftime("%a")
    return f"{weekday}, {d.strftime('%d.%m.%Y')}"


def test_is_date_within_n_days_today_true():
    today = datetime.date.today()
    assert is_date_within_n_days(_date_string_for(today), 1) is True


def test_is_date_within_n_days_tomorrow_false_when_days_is_one():
    tomorrow = datetime.date.today() + datetime.timedelta(days=1)
    # diff == 1; function uses "date_difference < days"
    assert is_date_within_n_days(_date_string_for(tomorrow), 1) is False


def test_is_date_within_n_days_tomorrow_true_when_days_is_two():
    tomorrow = datetime.date.today() + datetime.timedelta(days=1)
    assert is_date_within_n_days(_date_string_for(tomorrow), 2) is True

