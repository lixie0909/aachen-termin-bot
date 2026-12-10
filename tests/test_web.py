import werkzeug

import app as app_module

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
