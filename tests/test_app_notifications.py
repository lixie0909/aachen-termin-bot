import app
from notification_utils import DedupCache


class FakeBot:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.sent = []

    def send_message(self, chat_id, text, parse_mode):
        if self.fail:
            raise RuntimeError("Telegram rejected the message")
        self.sent.append({"chat_id": chat_id, "text": text, "parse_mode": parse_mode})


def test_format_notification_text_escapes_cta():
    text = app._format_notification_text("Aachen (SuperC)", "Book Now!")
    assert r"Aachen \(SuperC\)" in text
    assert r"[🔥 Book Now\!](" in text


def test_format_notification_text_includes_escaped_category_header():
    text = app._format_notification_text(
        "New appointments are available now",
        "Book Now!",
        category_label="Aachen Arkaden – Einladung/Visa (vor Ort)",
    )
    assert text.startswith(r"*Aachen Arkaden – Einladung/Visa \(vor Ort\)*" + "\n")


def test_send_if_fresh_isolates_send_failure(monkeypatch):
    monkeypatch.setattr(app, "NOTIFY_CACHE", DedupCache(3600))
    app.LAST_RUN_SUMMARY["send_errors"] = []
    bot = FakeBot(fail=True)

    app._send_if_fresh(bot, "chat", "Mon, 01.12.2026", "Book Now!", "superc")

    assert len(app.LAST_RUN_SUMMARY["send_errors"]) == 1
    assert app.LAST_RUN_SUMMARY["send_errors"][0]["category"] == "superc"


def test_send_if_fresh_marks_only_after_successful_send(monkeypatch):
    monkeypatch.setattr(app, "NOTIFY_CACHE", DedupCache(3600))
    bot = FakeBot()

    app._send_if_fresh(bot, "chat", "Mon, 01.12.2026", "Book Now!", "superc")
    app._send_if_fresh(bot, "chat", "Mon, 01.12.2026", "Book Now!", "superc")

    assert len(bot.sent) == 1
    assert bot.sent[0]["parse_mode"] == "MarkdownV2"


def test_send_if_fresh_sends_new_content_immediately(monkeypatch):
    monkeypatch.setattr(app, "NOTIFY_CACHE", DedupCache(3600))
    bot = FakeBot()

    app._send_if_fresh(bot, "chat", "Mon, 01.12.2026", "Book Now!", "superc")
    app._send_if_fresh(bot, "chat", "Mon, 01.12.2026\nTue, 02.12.2026", "Book Now!", "superc")

    assert len(bot.sent) == 2
