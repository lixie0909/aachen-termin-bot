import datetime as dt

import app
from notification_utils import DedupCache
from subscriptions import (
    SlotTracker,
    SubscriptionStore,
    UserSubscription,
    extract_dates,
)


class FakeBot:
    def __init__(self):
        self.sent = []

    def send_message(self, chat_id, text, parse_mode):
        self.sent.append({"chat_id": chat_id, "text": text, "parse_mode": parse_mode})


def test_extract_dates_parses_and_sorts_german_lines():
    raw = (
        "New appointments are available now\n"
        "Dienstag, 06.04.2027\n"
        "Montag, 05.04.2027\n"
        "Montag, 05.04.2027\n"
    )
    parsed = extract_dates(raw)
    assert [d for d, _ in parsed] == [dt.date(2027, 4, 5), dt.date(2027, 4, 6)]


def test_subscription_filters_out_far_future_dates_and_catches_near_term():
    today = dt.date(2026, 12, 10)
    dates = [
        (dt.date(2026, 12, 18), "Freitag, 18.12.2026"),
        (dt.date(2027, 1, 5), "Dienstag, 05.01.2027"),
        (dt.date(2027, 4, 5), "Montag, 05.04.2027"),
    ]
    sub = UserSubscription(chat_id=101, categories=["verlaengerung"], max_days=30, months=[])

    matched = sub.filter_dates(dates, today=today)
    assert [d for d, _ in matched] == [dt.date(2026, 12, 18), dt.date(2027, 1, 5)]


def test_subscription_month_filter_combines_with_timeframe():
    today = dt.date(2026, 12, 10)
    dates = [
        (dt.date(2026, 12, 18), "Freitag, 18.12.2026"),
        (dt.date(2027, 1, 5), "Dienstag, 05.01.2027"),
    ]
    sub = UserSubscription(chat_id=102, categories=["fh"], max_days=60, months=[1])

    matched = sub.filter_dates(dates, today=today)
    assert [d for d, _ in matched] == [dt.date(2027, 1, 5)]


def test_slot_tracker_detects_cancelled_earlier_slot():
    tracker = SlotTracker()
    # Baseline: only April 2027 is open
    diff1 = tracker.update(
        "verlaengerung",
        [(dt.date(2027, 4, 5), "Montag, 05.04.2027")],
    )
    assert diff1.has_baseline is False
    assert diff1.newly_appeared == []
    assert diff1.earlier_than_before == []

    # Someone cancels a December slot -> appears earlier than April!
    diff2 = tracker.update(
        "verlaengerung",
        [
            (dt.date(2026, 12, 18), "Freitag, 18.12.2026"),
            (dt.date(2027, 4, 5), "Montag, 05.04.2027"),
        ],
    )
    assert diff2.has_baseline is True
    assert [d for d, _ in diff2.newly_appeared] == [dt.date(2026, 12, 18)]
    assert [d for d, _ in diff2.earlier_than_before] == [dt.date(2026, 12, 18)]


def test_subscription_store_crud_and_instant_erasure():
    store = SubscriptionStore(":memory:")
    sub = store.toggle_category(999, "superc_students")
    assert sub.categories == ["superc_students"]
    assert sub.max_days == 30

    sub = store.set_max_days(999, 14)
    assert sub.max_days == 14

    sub = store.toggle_month(999, 1)
    assert sub.months == [1]
    assert store.count() == 1

    assert store.delete(999) is True
    assert store.get(999) is None
    assert store.count() == 0


def test_notify_subscribers_only_dms_matching_user_and_highlights_cancellation(monkeypatch):
    store = SubscriptionStore(":memory:")
    # User 1 wants verlaengerung within 30 days (ignores April 2027!)
    store.toggle_category(1, "verlaengerung")
    store.set_max_days(1, 30)
    # User 2 wants fh only
    store.toggle_category(2, "fh")
    store.set_max_days(2, None)

    monkeypatch.setattr(app, "SUBSCRIPTION_STORE", store)
    monkeypatch.setattr(app, "USER_NOTIFY_CACHE", DedupCache(3600))

    tracker = SlotTracker()
    today = dt.date(2026, 12, 10)
    bot = FakeBot()

    # Cycle 1: only April 2027 available -> User 1 should NOT be disturbed!
    diff1 = tracker.update(
        "verlaengerung",
        [(dt.date(2027, 4, 5), "Montag, 05.04.2027")],
    )
    app._notify_subscribers(bot, "verlaengerung", diff1, today=today)
    assert bot.sent == []

    # Cycle 2: someone cancels a slot for Dec 18 -> User 1 gets instant cancellation alert!
    diff2 = tracker.update(
        "verlaengerung",
        [
            (dt.date(2026, 12, 18), "Freitag, 18.12.2026"),
            (dt.date(2027, 4, 5), "Montag, 05.04.2027"),
        ],
    )
    app._notify_subscribers(bot, "verlaengerung", diff2, today=today)
    assert len(bot.sent) == 1
    assert bot.sent[0]["chat_id"] == 1
    assert "Newly cancelled" in bot.sent[0]["text"]
    assert r"18\.12\.2026" in bot.sent[0]["text"]
    assert r"05\.04\.2027" not in bot.sent[0]["text"]

    # Cycle 3: same dates still open -> dedup suppresses repeat spam
    diff3 = tracker.update(
        "verlaengerung",
        [
            (dt.date(2026, 12, 18), "Freitag, 18.12.2026"),
            (dt.date(2027, 4, 5), "Montag, 05.04.2027"),
        ],
    )
    app._notify_subscribers(bot, "verlaengerung", diff3, today=today)
    assert len(bot.sent) == 1
