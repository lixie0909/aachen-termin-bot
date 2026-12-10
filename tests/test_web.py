import werkzeug

import app as app_module
import bot as bot_module
from subscriptions import UserSubscription

if not hasattr(werkzeug, "__version__"):
    werkzeug.__version__ = "3"


def test_root_serves_live_dashboard_html(monkeypatch):
    monkeypatch.setattr(app_module, "_ensure_background_started", lambda: None)
    client = app_module.app.test_client()
    resp = client.get("/")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "text/html" in resp.content_type
    assert "Aachen Termin Bot" in body
    assert "/api/live" in body
    assert "Privacy, Rate Limiting &amp; Legal Notice" in body


def test_status_returns_ok():
    client = app_module.app.test_client()
    resp = client.get("/status")
    assert resp.status_code == 200
    assert resp.get_data(as_text=True) == "OK"


def test_api_live_returns_all_8_categories(monkeypatch):
    monkeypatch.setattr(app_module, "_ensure_background_started", lambda: None)
    monkeypatch.setitem(
        app_module.LAST_RUN_SUMMARY,
        "categories",
        {
            "abholung": {
                "available": True,
                "earliest_date": "2026-12-10",
                "dates": [{"iso": "2026-12-10", "label": "Donnerstag, 10.12.2026"}],
                "newly_appeared": 1,
                "earlier_than_before": 0,
                "checked_at": 1700000000.0,
            }
        },
    )
    client = app_module.app.test_client()
    resp = client.get("/api/live")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "ok"
    assert len(data["categories"]) == 8
    abholung = next(c for c in data["categories"] if c["key"] == "abholung")
    assert abholung["available"] is True
    assert abholung["earliest_date"] == "2026-12-10"
    assert abholung["dates"][0]["iso"] == "2026-12-10"


def test_format_cached_matches_for_sub_reports_matching_and_filtered_out(monkeypatch):
    monkeypatch.setitem(
        app_module.LAST_RUN_SUMMARY,
        "categories",
        {
            "abholung": {
                "available": True,
                "earliest_date": "2026-12-12",
                "dates": [{"iso": "2026-12-12", "label": "Samstag, 12.12.2026"}],
            },
            "verlaengerung": {
                "available": True,
                "earliest_date": "2027-04-05",
                "dates": [{"iso": "2027-04-05", "label": "Montag, 05.04.2027"}],
            },
            "superc_students": {
                "available": False,
                "earliest_date": None,
                "dates": [],
            },
        },
    )
    sub = UserSubscription(
        chat_id=123,
        categories=("abholung", "verlaengerung", "superc_students"),
        max_days=30,
        months=(),
    )
    summary = bot_module._format_cached_matches_for_sub(sub)
    assert "AVAILABLE matching your filter" in summary
    assert "open from 2027-04-05, but none match" in summary
    assert "no slots right now" in summary


def test_collect_manual_results_respects_category_subset(monkeypatch):
    called = []

    def fake_run(item):
        called.append(item[0])
        return item[0], item[1], False, "No slots"

    monkeypatch.setattr(bot_module, "_run_one", fake_run)
    results = bot_module.collect_manual_results(["superc_students", "verlaengerung"])
    assert called == ["superc_students", "verlaengerung"]
    assert len(results) == 2
