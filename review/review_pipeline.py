"""Exercise the notification pipeline and Telegram command handlers with fakes.

Covers:
  * app.job1() auto-polling loop (all categories, send path, dedup, filters)
  * bot.py manual commands (/start, /termin) and bot.py's repeating cron
  * MarkdownV2 validity of the produced notification text

"""

import os as _review_os
import sys as _review_sys
_review_sys.path.insert(0, _review_os.path.dirname(_review_os.path.dirname(_review_os.path.abspath(__file__))))  # REVIEW_PARENT_PATH


import os
import re
import sys
import types

import telegram

import app as app_module

RESERVED = set("_*[]()~`>#+-=|{}.!")


def validate_markdown_v2(text: str) -> list[str]:
    """Return a list of unescaped reserved characters outside code entities.

    This mirrors Telegram's MarkdownV2 rule: every reserved character outside
    a code span/block and outside an entity's URL part must be backslash-escaped.
    Entities: *bold*, _italic_, __underline__, ~strike~, ||spoiler||, [text](url)
    """
    problems = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "`":
            # skip code span
            j = text.find("`", i + 1)
            i = n if j == -1 else j + 1
            continue
        if ch == "[":
            # find matching ] then (
            close = text.find("](", i + 1)
            if close == -1:
                problems.append(f"unclosed '[' at {i}")
                i += 1
                continue
            link_text = text[i + 1:close]
            # validate link text recursively (entities allowed inside)
            problems.extend(validate_markdown_v2(link_text))
            url_end = text.find(")", close + 2)
            if url_end == -1:
                problems.append(f"unclosed link url at {close}")
                i = close + 2
                continue
            url = text[close + 2:url_end]
            # only ) and \ need escaping inside the URL part
            for k, c in enumerate(url):
                if c == ")" and (k == 0 or url[k - 1] != "\\"):
                    problems.append(f"unescaped ')' in URL at {k}")
            i = url_end + 1
            continue
        if ch in RESERVED:
            problems.append(f"unescaped {ch!r} at index {i}")
        i += 1
    return problems


class FakeBot:
    def __init__(self):
        self.sent = []

    def send_message(self, chat_id=None, text=None, **kwargs):
        self.sent.append({"chat_id": chat_id, "text": text, "kwargs": kwargs})


class FakeMessage:
    def __init__(self):
        self.replies = []

    def reply_text(self, text, **kwargs):
        self.replies.append({"text": text, "kwargs": kwargs})


class FakeUpdate:
    def __init__(self):
        self.message = FakeMessage()


def fake_check_available(*args):
    return True, "New appointments are available now\nMon, 01.12.2026\nTue, 02.12.2026"


def fake_check_unavailable(*args):
    return False, "No appointment is available."


def main():
    try:
        app_module.scheduler.shutdown(wait=False)
        print("(scheduler stopped for testing)")
    except Exception as ex:  # noqa: BLE001
        print("(scheduler shutdown skipped:", ex, ")")

    print("=== 1. Auto job1: all categories available ===")
    app_module._build_category_checks = lambda: [
        ("superc_students", "@chan", "Book Now!", fake_check_available, ()),
        ("abholung", "-100123", "Book Now!", fake_check_available, ()),
        ("fh", "-100456", "Check now", fake_check_available, ()),
    ]
    bot = FakeBot()
    app_module.telegram = types.SimpleNamespace(Bot=lambda token=None: bot)
    app_module.TOKEN = "fake"
    app_module.NOTIFY_CACHE = app_module.DedupCache(180)
    app_module.job1()
    print(f"sent={len(bot.sent)}")
    for msg in bot.sent:
        print("  chat:", msg["chat_id"], "| parse_mode:", msg["kwargs"].get("parse_mode"))
        print("  text:", repr(msg["text"]))
        problems = validate_markdown_v2(msg["text"])
        print("  markdown_v2 problems:", problems or "NONE")

    print("\n=== 2. Auto job1: second cycle (unchanged content suppressed) ===")
    bot2 = FakeBot()
    app_module.telegram = types.SimpleNamespace(Bot=lambda token=None: bot2)
    app_module.job1()
    print(f"sent on unchanged repeat: {len(bot2.sent)} (expected 0)")

    print("\n=== 3. Auto job1: one category raises ===")
    def exploding_check():
        raise RuntimeError("site down")

    app_module._build_category_checks = lambda: [
        ("superc_students", "@chan", "Book Now!", fake_check_available, ()),
        ("broken", "@chan", "Book Now!", exploding_check, ()),
    ]
    bot3 = FakeBot()
    app_module.telegram = types.SimpleNamespace(Bot=lambda token=None: bot3)
    app_module.NOTIFY_CACHE = app_module.DedupCache(180)
    app_module.job1()
    print(f"sent despite one failing check: {len(bot3.sent)} (expected 1)")
    print("last_run categories:", sorted(app_module.LAST_RUN_SUMMARY["categories"]))

    print("\n=== 4. Auto job1: Telegram send error on first category ===")
    class ErrorBot(FakeBot):
        def send_message(self, chat_id=None, text=None, **kwargs):
            raise RuntimeError("Bad Request: can't parse entities")

    app_module._build_category_checks = lambda: [
        ("superc_students", "@chan", "Book Now!", fake_check_available, ()),
        ("abholung", "-100123", "Book Now!", fake_check_available, ()),
    ]
    app_module.telegram = types.SimpleNamespace(Bot=lambda token=None: ErrorBot())
    app_module.NOTIFY_CACHE = app_module.DedupCache(180)
    try:
        app_module.job1()
        print("job1 finished normally")
    except Exception as ex:
        print(f"job1 ABORTED with: {type(ex).__name__}: {ex}")
    print("last_finished_at set:", bool(app_module.LAST_RUN_SUMMARY["last_finished_at"]))

    print("\n=== 5. Manual bot.py handlers ===")
    sys.path.insert(0, os.getcwd())
    import bot as bot_module

    bot_module.CHANNEL_ID = "@chan"
    bot_module.BOT_DISPLAY_NAME = "Aachen Termin Bot"
    bot_module.MANUAL_CHECKS = [
        ("SuperC – RWTH students", fake_check_available, ()),
        ("FH Aachen", fake_check_unavailable, ()),
    ]
    bot_module._qtermin_probe = lambda: (False, "qtermin.de is unreachable (test).")
    update = FakeUpdate()
    bot_module.termin_command(update, None)
    print("/termin reply:", repr(update.message.replies[-1]["text"]))
    print("/termin kwargs:", update.message.replies[-1]["kwargs"])

    update2 = FakeUpdate()
    bot_module.start_command(update2, None)
    print("/start reply:", repr(update2.message.replies[-1]["text"]))

    print("\n=== 6. /status handler ===")
    app_module.LAST_RUN_SUMMARY["categories"] = {
        "superc_students": {"available": True},
        "fh": {"available": False},
    }
    update3 = FakeUpdate()
    bot_module.status_command(update3, None)
    print("/status reply:", repr(update3.message.replies[-1]["text"]))


if __name__ == "__main__":
    main()
