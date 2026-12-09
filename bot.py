"""Manual Telegram commands for the Aachen Termin Bot.

``/start``   short introduction
``/termin``  live check of every monitored appointment type
``/status``  last automatic polling cycle

The polling updater is started from app.py inside the web process, so the free
Render web service can run both the scheduler and the commands.  Do not run
this file separately while the web service is running: Telegram allows only
one getUpdates consumer per bot token.
"""

import logging
import os
import socket
from concurrent.futures import ThreadPoolExecutor

from telegram.ext import CommandHandler, Updater

from termin import (
    aachen_hbf_termin,
    abholung_termin,
    fh_termin,
    infostelle_verlaengerung_termin,
    superc_termin,
)

BOT_DISPLAY_NAME = os.getenv("BOT_DISPLAY_NAME", "Aachen Termin Bot")
CHANNEL_ID = os.getenv("CHANNEL_ID", "@aachen_termin")

MANUAL_CHECKS = [
    ("SuperC – RWTH students", superc_termin, (0,)),
    ("SuperC – RWTH family", superc_termin, (1,)),
    ("SuperC – RWTH staff", superc_termin, (2,)),
    ("Infostelle – Verlängerung/Erteilung", infostelle_verlaengerung_termin, ()),
    ("FH Aachen", fh_termin, ()),
    ("Abholung Aufenthaltserlaubnis", abholung_termin, ()),
    ("Arkaden – Einladung/Visa (vor Ort)", aachen_hbf_termin, ("einladung_vor_ort",)),
    ("Arkaden – Einladung/Visa (Videotermin)", aachen_hbf_termin, ("einladung_video",)),
]

MAX_RESULT_CHARS = 450


def _qtermin_probe() -> tuple[bool, str]:
    """Fast reachability probe for the Anmeldung source (no full API call)."""
    try:
        socket.create_connection(("qtermin.de", 443), timeout=3).close()
        return False, "qtermin.de is reachable, but the Anmeldung flow is not monitored yet."
    except OSError as ex:
        return False, f"Anmeldung source qtermin.de is unreachable ({ex})."


def _run_one(item):
    label, check_fn, args = item
    try:
        ok, message = check_fn(*args)
        return label, bool(ok), str(message)
    except Exception as ex:  # noqa: BLE001 - one broken flow must not kill /termin
        logging.exception("Manual check failed for %s", label)
        return label, False, f"Check failed: {type(ex).__name__}: {ex}"


def collect_manual_results():
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(_run_one, MANUAL_CHECKS))
    results.append(_run_one(("Anmeldung (qtermin.de)", _qtermin_probe, ())))
    return results


def start_command(update, context):
    update.message.reply_text(
        f"Hello! Welcome to {BOT_DISPLAY_NAME}!\n\n"
        f"Join {CHANNEL_ID} to get automatic notifications when an appointment is available.\n\n"
        "Commands:\n"
        "/termin – check every appointment type now\n"
        "/status – show the last automatic check"
    )


def termin_command(update, context):
    update.message.reply_text("Checking the city portal now. This can take a few seconds…")
    lines = [f"{BOT_DISPLAY_NAME} – live check", ""]
    for label, ok, message in collect_manual_results():
        status = "AVAILABLE" if ok else "no slot"
        text = message.strip().replace("\n", " | ")
        if len(text) > MAX_RESULT_CHARS:
            text = text[: MAX_RESULT_CHARS - 1] + "…"
        lines.append(f"{status} – {label}")
        if text:
            lines.append(f"  {text}")
        lines.append("")
    reply = "\n".join(lines).strip()
    if len(reply) > 4000:
        reply = reply[:3990] + "\n…"
    update.message.reply_text(reply)


def status_command(update, context):
    import app  # local import avoids a circular import at module load time

    summary = app.LAST_RUN_SUMMARY
    categories = summary.get("categories") or {}
    if not categories:
        update.message.reply_text("No automatic check has finished yet.")
        return

    lines = [f"{BOT_DISPLAY_NAME} – last automatic check", ""]
    for key, entry in categories.items():
        status = "AVAILABLE" if entry.get("available") else "no slot"
        lines.append(f"{status} – {key}")
    if summary.get("send_errors"):
        lines.append("")
        lines.append(f"Telegram send errors: {len(summary['send_errors'])}")
    update.message.reply_text("\n".join(lines))


def build_updater(token: str) -> Updater:
    updater = Updater(token, use_context=True)
    dispatcher = updater.dispatcher
    dispatcher.add_handler(CommandHandler("start", start_command))
    dispatcher.add_handler(CommandHandler("termin", termin_command))
    dispatcher.add_handler(CommandHandler("status", status_command))
    return updater


def start_bot_thread(token: str) -> Updater:
    """Start long polling in the current process and return the updater."""
    updater = build_updater(token)
    updater.start_polling()
    logging.info("Telegram command bot polling started")
    return updater


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    token = os.getenv("TOKEN")
    if not token:
        raise SystemExit("TOKEN is not set")
    updater = build_updater(token)
    updater.start_polling()
    logging.info("Telegram command bot running (standalone mode)")
    updater.idle()
