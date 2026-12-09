from typing import Final
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
import telegram
from dotenv import load_dotenv
import os
import logging
import time
from flask import Flask, jsonify
from flask_apscheduler import APScheduler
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

class Config:
    SCHEDULER_API_ENABLED = True

app = Flask(__name__)
app.config.from_object(Config())

scheduler = APScheduler()
scheduler.init_app(app)
scheduler.start()

load_dotenv()
logging.basicConfig(format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO)

TOKEN = os.getenv("TOKEN")
# BOT_USERNAME: Final = '@aachen_termin_bot'
CHANNEL_ID: Final = os.getenv("CHANNEL_ID", "@aachen_termin")
HBF_CHANNEL_ID: Final = os.getenv("HBF_CHANNEL_ID", "@hbf_termin")
URL: Final = os.getenv("URL", "https://aachen-termin-bot.onrender.com")

ABHOLUNG_CHANNEL_ID: Final = os.getenv("ABHOLUNG_CHANNEL_ID", "-1002267097890")
FH_AACHEN_CHANNEL_ID: Final = os.getenv("FH_AACHEN_CHANNEL_ID", "-1002483658914")
VERLAENGERUNG_CHANNEL_ID: Final = os.getenv("VERLAENGERUNG_CHANNEL_ID", HBF_CHANNEL_ID)

APPOINTMENT_LINK: Final = os.getenv(
    "APPOINTMENT_LINK",
    "https://termine.staedteregion-aachen.de/auslaenderamt/select2?md=1",
)
POLL_INTERVAL_SECONDS: Final = max(8, int(os.getenv("POLL_INTERVAL_SECONDS", "20")))
DEDUP_TTL_SECONDS: Final = int(os.getenv("DEDUP_TTL_SECONDS", "180"))
# Repeat the same message at most once per reminder window.  A slot message is
# only sent again earlier if its content (the available dates) changes.
NOTIFY_REMINDER_SECONDS: Final = int(
    os.getenv("NOTIFY_REMINDER_SECONDS", "21600")
)
MAX_WORKERS: Final = max(1, int(os.getenv("MAX_WORKERS", "4")))
HBF_TEAMS_RAW: Final = os.getenv("HBF_TEAMS", "Team 1,Team 2")
HBF_TEAMS: Final = [team.strip() for team in HBF_TEAMS_RAW.split(",") if team.strip()]
NOTIFY_ALLOWED_MONTHS = parse_month_set(os.getenv("NOTIFY_ALLOWED_MONTHS", ""))
NOTIFY_BLOCKED_MONTHS = parse_month_set(os.getenv("NOTIFY_BLOCKED_MONTHS", ""))
NOTIFY_CACHE = DedupCache(NOTIFY_REMINDER_SECONDS)
LAST_RUN_SUMMARY = {
    "last_started_at": 0.0,
    "last_finished_at": 0.0,
    "last_error": "",
    "send_errors": [],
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

@app.route('/')
def hello_world():    
    return 'Hello, World!'

@app.route('/diag')
def diag():
    return jsonify(
        {
            "status": "ok",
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


def _format_notification_text(result_text: str, cta: str) -> str:
    # The CTA is part of the link text and therefore needs MarkdownV2 escaping
    # too ("Book Now!" contains a reserved '!').
    return (
        f"{escape_markdown_v2(result_text)}\n"
        f"[🔥 {escape_markdown_v2(cta)}]({APPOINTMENT_LINK})"
    )


def _send_if_fresh(
    bot: telegram.Bot,
    chat_id: str,
    result_text: str,
    cta: str,
    category_key: str,
):
    should_send, filtered_text = filter_message_by_months(
        result_text,
        allowed_months=NOTIFY_ALLOWED_MONTHS,
        blocked_months=NOTIFY_BLOCKED_MONTHS,
    )
    if not should_send:
        logging.info("Suppressed message due to month filter for chat_id=%s", chat_id)
        return

    text = _format_notification_text(filtered_text, cta)
    if not NOTIFY_CACHE.should_send(chat_id, category_key, text):
        return
    try:
        bot.send_message(chat_id=chat_id, text=text, parse_mode='MarkdownV2')
        NOTIFY_CACHE.mark_sent(chat_id, category_key, text)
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


@scheduler.task('interval', id='do_job_1', seconds=POLL_INTERVAL_SECONDS, misfire_grace_time=900)
def job1():
    if not TOKEN:
        LAST_RUN_SUMMARY["last_error"] = "TOKEN is not configured"
        logging.error("TOKEN is not configured; skipping polling cycle")
        return

    LAST_RUN_SUMMARY["last_started_at"] = time.time()
    LAST_RUN_SUMMARY["last_error"] = ""
    LAST_RUN_SUMMARY["send_errors"] = []
    LAST_RUN_SUMMARY["categories"] = {}

    bot = telegram.Bot(token=TOKEN)
    logging.info("Polling cycle started (interval=%ss workers=%s)", POLL_INTERVAL_SECONDS, MAX_WORKERS)

    checks = _build_category_checks()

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
                LAST_RUN_SUMMARY["categories"][key] = {
                    "available": bool(is_available),
                    "sample": str(res)[:180],
                    "checked_at": time.time(),
                }
                if is_available:
                    _send_if_fresh(bot, chat_id, res, cta, key)
    except Exception as ex:  # noqa: BLE001 - keep the scheduler alive
        LAST_RUN_SUMMARY["last_error"] = f"{type(ex).__name__}: {ex}"
        logging.exception("Polling cycle failed")
    finally:
        LAST_RUN_SUMMARY["last_finished_at"] = time.time()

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




@scheduler.task('interval', id='do_job_2', seconds=300, misfire_grace_time=900)
def job2():
    try:
        r = requests.get(f'{URL}/status', timeout=20)
        logging.info("Self ping status code: %s", r.status_code)
    except Exception as ex:
        LAST_RUN_SUMMARY["last_error"] = str(ex)
        logging.warning("Self ping failed: %s", ex)


_COMMAND_BOT = None


def _start_command_bot():
    """Run /start, /termin and /status inside this web process.

    Render's free plan has no separate worker, so the command bot lives here.
    Keep gunicorn at one worker (see render.yaml) to avoid two pollers.
    """
    global _COMMAND_BOT
    if not TOKEN:
        logging.info("Command bot not started: TOKEN is not configured")
        return
    if os.getenv("ENABLE_BOT_COMMANDS", "0") != "1":
        logging.info("Command bot disabled by ENABLE_BOT_COMMANDS")
        return
    try:
        import bot as command_bot

        _COMMAND_BOT = command_bot.start_bot_thread(TOKEN)
    except Exception:  # noqa: BLE001 - commands must not prevent web startup
        logging.exception("Telegram command bot failed to start")


_start_command_bot()
