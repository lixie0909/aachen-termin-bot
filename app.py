from typing import Final
from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime as dt
import logging
import os
import random
import threading
import time
import requests
import telegram
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template
from termin import (
    superc_termin,
    aachen_hbf_termin,
    abholung_termin,
    fh_termin,
    infostelle_verlaengerung_termin,
    ARKADEN_SERVICES,
)
from notification_utils import (
    escape_markdown_v2,
    DedupCache,
    parse_month_set,
    filter_message_by_months,
)
from subscriptions import (
    SlotDiff,
    SlotTracker,
    SubscriptionStore,
    UserSubscription,
    describe_months,
    describe_timeframe,
    extract_dates,
)

app = Flask(__name__)

load_dotenv()
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)

TOKEN = os.getenv("TOKEN")
DEFAULT_CHANNEL: Final = "@nTerminAlerts"
CHANNEL_ID: Final = os.getenv("CHANNEL_ID", DEFAULT_CHANNEL)
HBF_CHANNEL_ID: Final = os.getenv("HBF_CHANNEL_ID", DEFAULT_CHANNEL)
URL: Final = os.getenv("URL", "https://aachen-termin-live.onrender.com")
BOT_DISPLAY_NAME: Final = os.getenv("BOT_DISPLAY_NAME", "Aachen Termin Bot").strip() or "Aachen Termin Bot"
BOT_USERNAME: Final = os.getenv("BOT_USERNAME", "AachenTerminLiveBot").strip().lstrip("@") or "AachenTerminLiveBot"

ABHOLUNG_CHANNEL_ID: Final = os.getenv("ABHOLUNG_CHANNEL_ID", DEFAULT_CHANNEL)
FH_AACHEN_CHANNEL_ID: Final = os.getenv("FH_AACHEN_CHANNEL_ID", DEFAULT_CHANNEL)
VERLAENGERUNG_CHANNEL_ID: Final = os.getenv("VERLAENGERUNG_CHANNEL_ID", HBF_CHANNEL_ID)

APPOINTMENT_LINK: Final = os.getenv(
    "APPOINTMENT_LINK",
    "https://termine.staedteregion-aachen.de/auslaenderamt/select2?md=1",
)
POLL_INTERVAL_SECONDS: Final = max(8, int(os.getenv("POLL_INTERVAL_SECONDS", "45")))
DEDUP_TTL_SECONDS: Final = int(os.getenv("DEDUP_TTL_SECONDS", "180"))
# Repeat the same message at most once per reminder window.  A slot message is
# only sent again earlier if its content (the available dates) changes.
NOTIFY_REMINDER_SECONDS: Final = int(
    os.getenv("NOTIFY_REMINDER_SECONDS", "21600")
)
MAX_WORKERS: Final = max(1, int(os.getenv("MAX_WORKERS", "2")))
HBF_TEAMS_RAW: Final = os.getenv("HBF_TEAMS", "Team 1,Team 2")
HBF_TEAMS: Final = [team.strip() for team in HBF_TEAMS_RAW.split(",") if team.strip()]
NOTIFY_ALLOWED_MONTHS = parse_month_set(os.getenv("NOTIFY_ALLOWED_MONTHS", ""))
NOTIFY_BLOCKED_MONTHS = parse_month_set(os.getenv("NOTIFY_BLOCKED_MONTHS", ""))
CHANNEL_MAX_DAYS_RAW: Final = os.getenv("CHANNEL_MAX_DAYS", "").strip()
CHANNEL_MAX_DAYS: Final = int(CHANNEL_MAX_DAYS_RAW) if CHANNEL_MAX_DAYS_RAW.isdigit() else None
SUBSCRIPTIONS_DB_PATH: Final = os.getenv("SUBSCRIPTIONS_DB_PATH", "data/subscriptions.db")
NOTIFY_CACHE = DedupCache(NOTIFY_REMINDER_SECONDS)
USER_NOTIFY_CACHE = DedupCache(NOTIFY_REMINDER_SECONDS)
SLOT_TRACKER = SlotTracker()
SUBSCRIPTION_STORE = SubscriptionStore(SUBSCRIPTIONS_DB_PATH)
APP_STARTED_AT = time.time()
_CONSECUTIVE_ERROR_CYCLES = 0
_CURRENT_BACKOFF_SECONDS = 0
LAST_RUN_SUMMARY = {
    "last_started_at": 0.0,
    "last_finished_at": 0.0,
    "cycle_count": 0,
    "last_error": "",
    "send_errors": [],
    "user_send_errors_count": 0,
    "categories": {},
}

# HBF_URL = {
#     'Team 1': 'https://termine.staedteregion-aachen.de/auslaenderamt/location?mdt=89&select_cnc=1&cnc-299=0&cnc-300=0&cnc-293=1&cnc-296=0&cnc-297=0&cnc-301=0&cnc-284=0&cnc-298=0&cnc-291=0&cnc-285=0&cnc-282=0&cnc-283=0&cnc-303=0&cnc-281=0&cnc-287=0&cnc-286=0&cnc-289=0&cnc-292=0&cnc-288=0&cnc-279=0&cnc-280=0&cnc-290=0&cnc-295=0&cnc-294=0',
#     'Team 2': 'https://termine.staedteregion-aachen.de/auslaenderamt/location?mdt=89&select_cnc=1&cnc-299=0&cnc-300=0&cnc-293=0&cnc-296=1&cnc-297=0&cnc-301=0&cnc-284=0&cnc-298=0&cnc-291=0&cnc-285=0&cnc-282=0&cnc-283=0&cnc-303=0&cnc-281=0&cnc-287=0&cnc-286=0&cnc-289=0&cnc-292=0&cnc-288=0&cnc-279=0&cnc-280=0&cnc-290=0&cnc-295=0&cnc-294=0',
#     'Team 3': 'https://termine.staedteregion-aachen.de/auslaenderamt/location?mdt=89&select_cnc=1&cnc-299=0&cnc-300=0&cnc-293=0&cnc-296=0&cnc-297=1&cnc-301=0&cnc-284=0&cnc-298=0&cnc-291=0&cnc-285=0&cnc-282=0&cnc-283=0&cnc-303=0&cnc-281=0&cnc-287=0&cnc-286=0&cnc-289=0&cnc-292=0&cnc-288=0&cnc-279=0&cnc-280=0&cnc-290=0&cnc-295=0&cnc-294=0'
# }

@app.route('/status')
def status():    
    return 'OK'

CATEGORY_GROUPS: Final = {
    "verlaengerung": "Infostelle",
    "superc_students": "RWTH SuperC",
    "superc_family": "RWTH SuperC",
    "superc_staff": "RWTH SuperC",
    "fh": "FH Aachen",
    "abholung": "Abholung",
    "arkaden_einladung_vor_ort": "Aachen Arkaden",
    "arkaden_einladung_video": "Aachen Arkaden",
}


def _channel_link(handle: str) -> str:
    cleaned = (handle or "").strip()
    if cleaned.startswith("@") and len(cleaned) > 1:
        return f"https://t.me/{cleaned[1:]}"
    return ""


@app.route('/')
def home():
    _ensure_background_started()
    return render_template(
        "index.html",
        display_name=BOT_DISPLAY_NAME,
        bot_username=BOT_USERNAME,
        bot_url=f"https://t.me/{BOT_USERNAME}",
        channel_handle=CHANNEL_ID,
        channel_url=_channel_link(CHANNEL_ID),
        appointment_link=APPOINTMENT_LINK,
        poll_interval_seconds=POLL_INTERVAL_SECONDS,
    )


@app.route('/api/live')
def api_live():
    _ensure_background_started()
    categories_map = LAST_RUN_SUMMARY.get("categories") or {}
    ordered_categories = []
    for key, label in CATEGORY_LABELS.items():
        info = categories_map.get(key) or {}
        ordered_categories.append(
            {
                "key": key,
                "label": label,
                "group": CATEGORY_GROUPS.get(key, "Ausländeramt"),
                "available": bool(info.get("available")),
                "earliest_date": info.get("earliest_date"),
                "dates": info.get("dates") or [],
                "newly_appeared": int(info.get("newly_appeared") or 0),
                "earlier_than_before": int(info.get("earlier_than_before") or 0),
                "checked_at": info.get("checked_at") or 0,
            }
        )
    return jsonify(
        {
            "status": "ok",
            "display_name": BOT_DISPLAY_NAME,
            "bot_username": BOT_USERNAME,
            "bot_url": f"https://t.me/{BOT_USERNAME}",
            "channel_handle": CHANNEL_ID,
            "channel_url": _channel_link(CHANNEL_ID),
            "appointment_link": APPOINTMENT_LINK,
            "poll_interval_seconds": POLL_INTERVAL_SECONDS,
            "backoff_seconds": _CURRENT_BACKOFF_SECONDS,
            "poller_alive": bool(_POLLER_THREAD and _POLLER_THREAD.is_alive()),
            "cycle_count": LAST_RUN_SUMMARY.get("cycle_count", 0),
            "last_finished_at": LAST_RUN_SUMMARY.get("last_finished_at", 0.0),
            "subscriber_count": SUBSCRIPTION_STORE.count(),
            "categories": ordered_categories,
        }
    )

@app.route('/diag')
def diag():
    _ensure_background_started()
    return jsonify(
        {
            "status": "ok",
            "pid": os.getpid(),
            "started_at": APP_STARTED_AT,
            "uptime_seconds": round(time.time() - APP_STARTED_AT, 1),
            "token_configured": bool(TOKEN),
            "channels": {
                "superc": CHANNEL_ID,
                "hbf": HBF_CHANNEL_ID,
                "verlaengerung": VERLAENGERUNG_CHANNEL_ID,
                "abholung": ABHOLUNG_CHANNEL_ID,
                "fh": FH_AACHEN_CHANNEL_ID,
            },
            "poller_thread_alive": bool(_POLLER_THREAD and _POLLER_THREAD.is_alive()),
            "ping_thread_alive": bool(_PING_THREAD and _PING_THREAD.is_alive()),
            "enable_bot_commands": os.getenv("ENABLE_BOT_COMMANDS", "0") == "1",
            "command_bot_running": bool(
                _COMMAND_BOT and getattr(_COMMAND_BOT, "running", False)
            ),
            "command_bot_error": _COMMAND_BOT_ERROR,
            "subscriber_count": SUBSCRIPTION_STORE.count(),
            "backoff_seconds": _CURRENT_BACKOFF_SECONDS,
            "channel_max_days": CHANNEL_MAX_DAYS,
            "slot_baseline_categories": SLOT_TRACKER.baseline_categories(),
            "poll_interval_seconds": POLL_INTERVAL_SECONDS,
            "max_workers": MAX_WORKERS,
            "dedup_ttl_seconds": DEDUP_TTL_SECONDS,
            "notify_reminder_seconds": NOTIFY_REMINDER_SECONDS,
            "arkaden_services": list(ARKADEN_SERVICES),
            "anmeldung": "not monitored (qtermin.de unreachable as of 2026-12)",
            "notify_allowed_months": sorted(NOTIFY_ALLOWED_MONTHS),
            "notify_blocked_months": sorted(NOTIFY_BLOCKED_MONTHS),
            "last_run": LAST_RUN_SUMMARY,
        }
    )


CATEGORY_LABELS: Final = {
    "verlaengerung": "Infostelle – Verlängerung/Erteilung Aufenthaltstitel",
    "superc_students": "SuperC – RWTH Studenten",
    "superc_family": "SuperC – RWTH Familienangehörige",
    "superc_staff": "SuperC – RWTH Mitarbeitende & Forschende",
    "fh": "FH Aachen",
    "abholung": "Abholung Aufenthaltserlaubnis",
    "arkaden_einladung_vor_ort": "Aachen Arkaden – Einladung/Visa (vor Ort)",
    "arkaden_einladung_video": "Aachen Arkaden – Einladung/Visa (Videotermin)",
}


def _format_notification_text(
    result_text: str, cta: str, category_label: str = ""
) -> str:
    # The CTA is part of the link text and therefore needs MarkdownV2 escaping
    # too ("Book Now!" contains a reserved '!').
    header = f"*{escape_markdown_v2(category_label)}*\n" if category_label else ""
    return (
        f"{header}"
        f"{escape_markdown_v2(result_text)}\n"
        f"[🔥 {escape_markdown_v2(cta)}]({APPOINTMENT_LINK})"
    )


def _format_user_alert_text(
    category_key: str,
    matched_dates: list[tuple[dt.date, str]],
    newly_appeared: list[tuple[dt.date, str]],
    earlier_than_before: list[tuple[dt.date, str]],
    sub: UserSubscription,
) -> str:
    label = CATEGORY_LABELS.get(category_key, category_key)
    if earlier_than_before:
        headline = "⚡ Newly cancelled / earlier slot!"
        highlight_dates = {d for d, _ in earlier_than_before}
    elif newly_appeared:
        headline = "✨ Newly opened slot!"
        highlight_dates = {d for d, _ in newly_appeared}
    else:
        headline = "Appointment available"
        highlight_dates = set()

    date_lines = []
    for parsed, line in matched_dates[:15]:
        prefix = "• ⚡ " if parsed in highlight_dates else "• "
        date_lines.append(f"{prefix}{line}")
    if len(matched_dates) > 15:
        date_lines.append(f"… and {len(matched_dates) - 15} more dates")

    filter_note = f"Filter: {describe_timeframe(sub.max_days)} · {describe_months(sub.months)}"
    body = "\n".join([headline, *date_lines, "", filter_note])
    return (
        f"*{escape_markdown_v2(label)}*\n"
        f"{escape_markdown_v2(body)}\n"
        f"[🔥 {escape_markdown_v2('Book Now!')}]({APPOINTMENT_LINK})\n"
        f"_{escape_markdown_v2('Adjust with /alerts · Unsubscribe with /stop')}_"
    )


def _notify_subscribers(
    bot: telegram.Bot,
    category_key: str,
    diff: SlotDiff,
    today: dt.date | None = None,
):
    if not diff.current:
        return
    subscribers = SUBSCRIPTION_STORE.list_active()
    for sub in subscribers:
        if not sub.matches_category(category_key):
            continue
        matched_all = sub.filter_dates(diff.current, today=today)
        if not matched_all:
            continue
        matched_new = sub.filter_dates(diff.newly_appeared, today=today)
        matched_earlier = sub.filter_dates(diff.earlier_than_before, today=today)

        # Dedup payload uses the sorted matched dates + whether a cancellation
        # appeared, so existing unchanged dates wait for the reminder window
        # while any newly freed/cancelled date inside the filter fires instantly.
        dedup_signature = ",".join(d.isoformat() for d, _ in matched_all)
        text = _format_user_alert_text(
            category_key=category_key,
            matched_dates=matched_all,
            newly_appeared=matched_new,
            earlier_than_before=matched_earlier,
            sub=sub,
        )
        chat_key = str(sub.chat_id)
        if not USER_NOTIFY_CACHE.should_send(chat_key, category_key, dedup_signature):
            continue
        try:
            bot.send_message(chat_id=sub.chat_id, text=text, parse_mode='MarkdownV2')
            USER_NOTIFY_CACHE.mark_sent(chat_key, category_key, dedup_signature)
        except telegram.error.Unauthorized:
            logging.info("Subscriber blocked bot; removing subscription")
            SUBSCRIPTION_STORE.delete(sub.chat_id)
        except Exception as ex:  # noqa: BLE001 - isolate individual subscriber failures
            logging.warning("Direct subscriber send failed for %s: %s", category_key, ex)
            LAST_RUN_SUMMARY["user_send_errors_count"] = (
                LAST_RUN_SUMMARY.get("user_send_errors_count", 0) + 1
            )


def _send_if_fresh(
    bot: telegram.Bot,
    chat_id: str,
    result_text: str,
    cta: str,
    category_key: str,
    diff: SlotDiff | None = None,
):
    filtered_input = result_text
    if CHANNEL_MAX_DAYS is not None and diff is not None:
        today = dt.date.today()
        near_lines = [
            line
            for parsed, line in diff.current
            if 0 <= (parsed - today).days <= CHANNEL_MAX_DAYS
        ]
        if not near_lines:
            logging.info(
                "Suppressed channel message for %s: no slots within %s days",
                category_key,
                CHANNEL_MAX_DAYS,
            )
            return
        filtered_input = "New appointments are available now\n" + "\n".join(near_lines)

    should_send, filtered_text = filter_message_by_months(
        filtered_input,
        allowed_months=NOTIFY_ALLOWED_MONTHS,
        blocked_months=NOTIFY_BLOCKED_MONTHS,
    )
    if not should_send:
        logging.info("Suppressed message due to month filter for chat_id=%s", chat_id)
        return

    dedup_signature = _format_notification_text(
        filtered_text, cta, category_label=CATEGORY_LABELS.get(category_key, "")
    )
    if diff is not None and diff.earlier_than_before:
        filtered_text = "⚡ Newly cancelled / earlier slot!\n" + filtered_text

    text = _format_notification_text(
        filtered_text, cta, category_label=CATEGORY_LABELS.get(category_key, "")
    )
    if not NOTIFY_CACHE.should_send(chat_id, category_key, dedup_signature):
        return
    try:
        bot.send_message(chat_id=chat_id, text=text, parse_mode='MarkdownV2')
        NOTIFY_CACHE.mark_sent(chat_id, category_key, dedup_signature)
    except Exception as ex:  # noqa: BLE001 - one bad send must not stop the cycle
        logging.exception("Telegram send failed for %s (%s): %s", category_key, chat_id, ex)
        LAST_RUN_SUMMARY["send_errors"].append(
            {"category": category_key, "chat_id": str(chat_id), "error": str(ex)[:200]}
        )


def _run_check(check_fn, *args):
    try:
        return check_fn(*args)
    except Exception as ex:
        logging.exception("Check failed for %s with args=%s: %s", check_fn.__name__, args, ex)
        return False, f"Check failed: {type(ex).__name__}: {ex}"

def _build_category_checks():
    checks = [
        ("verlaengerung", VERLAENGERUNG_CHANNEL_ID, "Book Now!", infostelle_verlaengerung_termin, tuple()),
        ("superc_students", CHANNEL_ID, "Book Now!", superc_termin, (0,)),
        ("superc_family", CHANNEL_ID, "Book Now!", superc_termin, (1,)),
        ("superc_staff", CHANNEL_ID, "Book Now!", superc_termin, (2,)),
        ("fh", FH_AACHEN_CHANNEL_ID, "Check now", fh_termin, tuple()),
        ("abholung", ABHOLUNG_CHANNEL_ID, "Book Now!", abholung_termin, tuple()),
        # The old "Aufenthalt Team 1/2/3" services no longer exist on the
        # portal.  Monitor the two current Arkaden "Einladung/Visa" services
        # explicitly; never fall back to an unrelated service.
        (
            "arkaden_einladung_vor_ort",
            HBF_CHANNEL_ID,
            "Book Now!",
            aachen_hbf_termin,
            ("einladung_vor_ort",),
        ),
        (
            "arkaden_einladung_video",
            HBF_CHANNEL_ID,
            "Book Now!",
            aachen_hbf_termin,
            ("einladung_video",),
        ),
    ]
    return checks


def job1():
    global _CONSECUTIVE_ERROR_CYCLES, _CURRENT_BACKOFF_SECONDS
    if not TOKEN:
        LAST_RUN_SUMMARY["last_error"] = "TOKEN is not configured"
        logging.error("TOKEN is not configured; skipping polling cycle")
        return

    LAST_RUN_SUMMARY["last_started_at"] = time.time()
    LAST_RUN_SUMMARY["last_error"] = ""
    LAST_RUN_SUMMARY["send_errors"] = []
    LAST_RUN_SUMMARY["user_send_errors_count"] = 0

    bot = telegram.Bot(token=TOKEN)
    logging.info("Polling cycle started (interval=%ss workers=%s)", POLL_INTERVAL_SECONDS, MAX_WORKERS)

    checks = _build_category_checks()
    cycle_categories = {}
    failed_checks = 0

    try:
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            future_map = {
                executor.submit(_run_check, check_fn, *args): (key, chat_id, cta)
                for key, chat_id, cta, check_fn, args in checks
            }

            for future in as_completed(future_map):
                key, chat_id, cta = future_map[future]
                try:
                    is_available, res = future.result()
                except Exception as ex:  # noqa: BLE001 - never abort the whole cycle
                    logging.exception("Unhandled check failure for %s", key)
                    is_available, res = False, f"Check failed: {type(ex).__name__}: {ex}"
                if str(res).startswith("Check failed:"):
                    failed_checks += 1
                parsed_dates = extract_dates(res) if is_available else []
                diff = SLOT_TRACKER.update(key, parsed_dates)
                entry = {
                    "available": bool(is_available),
                    "sample": str(res)[:180],
                    "checked_at": time.time(),
                    "earliest_date": parsed_dates[0][0].isoformat() if parsed_dates else None,
                    "dates": [
                        {"iso": d.isoformat(), "label": label}
                        for d, label in parsed_dates[:25]
                    ],
                    "newly_appeared": len(diff.newly_appeared),
                    "earlier_than_before": len(diff.earlier_than_before),
                }
                cycle_categories[key] = entry
                LAST_RUN_SUMMARY["categories"][key] = entry
                if is_available:
                    _send_if_fresh(bot, chat_id, res, cta, key, diff=diff)
                    _notify_subscribers(bot, key, diff)
    except Exception as ex:  # noqa: BLE001 - keep the scheduler alive
        LAST_RUN_SUMMARY["last_error"] = f"{type(ex).__name__}: {ex}"
        logging.exception("Polling cycle failed")
        failed_checks = len(checks)
    finally:
        if cycle_categories:
            LAST_RUN_SUMMARY["categories"] = cycle_categories
        if failed_checks >= max(1, len(checks) // 2):
            _CONSECUTIVE_ERROR_CYCLES += 1
            _CURRENT_BACKOFF_SECONDS = min(
                300, POLL_INTERVAL_SECONDS * (2 ** min(_CONSECUTIVE_ERROR_CYCLES, 3))
            )
        else:
            _CONSECUTIVE_ERROR_CYCLES = 0
            _CURRENT_BACKOFF_SECONDS = 0
        LAST_RUN_SUMMARY["last_finished_at"] = time.time()
        LAST_RUN_SUMMARY["cycle_count"] = LAST_RUN_SUMMARY.get("cycle_count", 0) + 1

#  The site for Aachen Anmeldung is changed and the old method is not working
# def notify_aachen_anmeldung(bot: telegram.Bot):
#     next_months, next_years = get_next_months(4)
#     for month, year in zip(next_months, next_years):
#         notify_anmeldung_by_month_and_location(bot, year, month, Location.Katschhof)
#         notify_anmeldung_by_month_and_location(bot, year, month, Location.Bahnhofplatz)

# def notify_anmeldung_by_month_and_location(bot: telegram.Bot, year: str, month: str, loc: Location):
#     is_available, res = aachen_an(loc, year, month)
#     if is_available:
#         bot.send_message(chat_id=get_channel_id(loc, month), text=res)




def job2():
    try:
        r = requests.get(f'{URL}/status', timeout=20)
        logging.info("Self ping status code: %s", r.status_code)
    except Exception as ex:
        logging.warning("Self ping failed: %s", ex)


_BG_LOCK = threading.Lock()
_STARTED_PID = None
_POLLER_THREAD = None
_PING_THREAD = None
_COMMAND_BOT = None
_COMMAND_BOT_ERROR = ""


def _poller_loop():
    # Brief pause so gunicorn finishes binding the port before the first scrape.
    time.sleep(2)
    while True:
        try:
            job1()
        except Exception as ex:  # noqa: BLE001 - never let the poller thread die
            LAST_RUN_SUMMARY["last_error"] = f"{type(ex).__name__}: {ex}"
            logging.exception("Unhandled error in poller loop")
        base_sleep = _CURRENT_BACKOFF_SECONDS if _CURRENT_BACKOFF_SECONDS > 0 else POLL_INTERVAL_SECONDS
        jitter = random.uniform(0.0, 5.0)
        time.sleep(base_sleep + jitter)


def _ping_loop():
    while True:
        time.sleep(300)
        try:
            job2()
        except Exception:  # noqa: BLE001 - never let the ping thread die
            logging.exception("Unhandled error in self-ping loop")


def _start_command_bot():
    """Run /start, /termin and /status inside this web process.

    Render's free plan has no separate worker, so the command bot lives here.
    Keep gunicorn at one worker (see render.yaml) to avoid two pollers.
    """
    global _COMMAND_BOT, _COMMAND_BOT_ERROR
    if not TOKEN:
        logging.info("Command bot not started: TOKEN is not configured")
        return
    if os.getenv("ENABLE_BOT_COMMANDS", "0") != "1":
        logging.info("Command bot disabled by ENABLE_BOT_COMMANDS")
        return
    try:
        import bot as command_bot

        _COMMAND_BOT = command_bot.start_bot_thread(TOKEN)
        _COMMAND_BOT_ERROR = ""
    except Exception as ex:  # noqa: BLE001 - commands must not prevent web startup
        _COMMAND_BOT_ERROR = f"{type(ex).__name__}: {ex}"
        logging.exception("Telegram command bot failed to start")


def _ensure_background_started():
    """Start background threads once per OS process (fork-safe under gunicorn)."""
    global _STARTED_PID, _POLLER_THREAD, _PING_THREAD
    if os.getenv("PYTEST_CURRENT_TEST") or os.getenv("DISABLE_BACKGROUND_POLLER") == "1":
        return
    pid = os.getpid()
    with _BG_LOCK:
        if _STARTED_PID == pid:
            return
        _STARTED_PID = pid
        if not TOKEN:
            LAST_RUN_SUMMARY["last_error"] = "TOKEN is not configured"
            logging.warning("Background poller not started: TOKEN is not configured")
            return
        _POLLER_THREAD = threading.Thread(
            target=_poller_loop, name="termin-poller", daemon=True
        )
        _POLLER_THREAD.start()
        _PING_THREAD = threading.Thread(
            target=_ping_loop, name="self-ping", daemon=True
        )
        _PING_THREAD.start()
        logging.info("Background poller and self-ping threads started (pid=%s)", pid)
        _start_command_bot()


@app.before_request
def _before_request_start_bg():
    _ensure_background_started()


_ensure_background_started()
