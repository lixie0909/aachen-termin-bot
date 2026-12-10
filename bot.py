"""Telegram bot commands and interactive per-user alert configuration.

Commands:
``/start``     welcome message, unofficial disclaimer, and quick actions
``/alerts``    interactive menu to choose categories, timeframe (e.g. <= 30d), and months
``/myalerts``  view current personal alert filters
``/stop``      unsubscribe and immediately delete stored preferences
``/termin``    live check of every monitored appointment type
``/status``    last automatic polling cycle
``/privacy``   privacy, data minimization, and unofficial-project legal notice

Aliases: ``/settings`` and ``/subscribe`` open ``/alerts``.

The polling updater is started from app.py inside the web process, so the free
Render web service can run both the poller and the commands. Do not run this
file separately while the web service is running: Telegram allows only one
getUpdates consumer per bot token.
"""

import logging
import os
import socket
from concurrent.futures import ThreadPoolExecutor

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import CallbackQueryHandler, CommandHandler, Updater

from subscriptions import (
    MONTH_NAMES,
    TIMEFRAME_OPTIONS,
    UserSubscription,
    describe_months,
    describe_timeframe,
)
from termin import (
    aachen_hbf_termin,
    abholung_termin,
    fh_termin,
    infostelle_verlaengerung_termin,
    superc_termin,
)

BOT_DISPLAY_NAME = os.getenv("BOT_DISPLAY_NAME", "Aachen Termin Bot")
CHANNEL_ID = os.getenv("CHANNEL_ID", "@nTerminAlerts")

CATEGORY_OPTIONS: list[tuple[str, str]] = [
    ("superc_students", "SuperC – RWTH Students"),
    ("superc_family", "SuperC – RWTH Family"),
    ("superc_staff", "SuperC – RWTH Staff"),
    ("verlaengerung", "Infostelle – Verlängerung/Erteilung"),
    ("fh", "FH Aachen"),
    ("abholung", "Abholung Aufenthaltserlaubnis"),
    ("arkaden_einladung_vor_ort", "Arkaden – Einladung/Visa (vor Ort)"),
    ("arkaden_einladung_video", "Arkaden – Einladung/Visa (Video)"),
]
CATEGORY_LABEL_MAP = dict(CATEGORY_OPTIONS)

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


def _get_store():
    import app  # local import avoids circular imports at module load time

    return app.SUBSCRIPTION_STORE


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
    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(_run_one, MANUAL_CHECKS))
    results.append(_run_one(("Anmeldung (qtermin.de)", _qtermin_probe, ())))
    return results


def _format_subscription_summary(sub: UserSubscription) -> str:
    if sub.categories:
        cat_lines = "\n".join(
            f"  • {CATEGORY_LABEL_MAP.get(k, k)}" for k in sub.categories
        )
    else:
        cat_lines = "  (none selected yet — tap a category below)"
    return (
        f"{BOT_DISPLAY_NAME} – Personal Alert Settings\n\n"
        f"Selected categories:\n{cat_lines}\n\n"
        f"Timeframe: {describe_timeframe(sub.max_days)}\n"
        f"Months: {describe_months(sub.months)}\n\n"
        "You will only receive DMs when a slot matches your filters — "
        "including instant alerts when someone cancels and an earlier date opens."
    )


def _build_alerts_keyboard(sub: UserSubscription) -> InlineKeyboardMarkup:
    rows = []
    for key, label in CATEGORY_OPTIONS:
        mark = "✅" if key in sub.categories else "⬜"
        rows.append([InlineKeyboardButton(f"{mark} {label}", callback_data=f"cat:{key}")])

    tf_row = []
    for days, label in TIMEFRAME_OPTIONS:
        active = sub.max_days == days
        prefix = "✅ " if active else ""
        val = "any" if days is None else str(days)
        tf_row.append(InlineKeyboardButton(f"{prefix}{label}", callback_data=f"tf:{val}"))
    rows.append(tf_row[:3])
    rows.append(tf_row[3:])

    rows.append(
        [
            InlineKeyboardButton("📅 Filter by specific months", callback_data="menu:months"),
            InlineKeyboardButton("🗑️ Stop & delete", callback_data="action:stop"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def _build_months_keyboard(sub: UserSubscription) -> InlineKeyboardMarkup:
    rows = []
    current_row = []
    for month_num in range(1, 13):
        mark = "✅ " if month_num in sub.months else ""
        current_row.append(
            InlineKeyboardButton(
                f"{mark}{MONTH_NAMES[month_num]}", callback_data=f"month:{month_num}"
            )
        )
        if len(current_row) == 4:
            rows.append(current_row)
            current_row = []
    if current_row:
        rows.append(current_row)

    rows.append(
        [
            InlineKeyboardButton("All months (clear)", callback_data="month:clear"),
            InlineKeyboardButton("⬅️ Back to alerts", callback_data="menu:alerts"),
        ]
    )
    return InlineKeyboardMarkup(rows)


def _privacy_text() -> str:
    return (
        f"{BOT_DISPLAY_NAME} – Privacy & Legal Notice\n\n"
        "• Unofficial, non-commercial community helper. Not affiliated with "
        "StädteRegion Aachen or the Ausländeramt.\n"
        "• Read-only availability check: this bot never books appointments, "
        "never bypasses logins or CAPTCHAs, and never asks for passport, permit, "
        "or personal identity details.\n"
        "• Respectful rate limiting: checks run at a low polite frequency with "
        "automatic exponential backoff if the portal is busy.\n"
        "• Data minimization (GDPR/DSGVO): if you configure personal alerts via "
        "/alerts, only your Telegram chat ID and chosen alert filters are stored. "
        "Send /stop at any time to erase them immediately.\n"
        "• No guarantee of accuracy or availability; always verify and book "
        "directly on the official municipal portal."
    )


def start_command(update, context):
    keyboard = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("⚙️ Configure My Alerts", callback_data="menu:alerts")],
            [
                InlineKeyboardButton("🔎 Check All Now", callback_data="action:termin"),
                InlineKeyboardButton("🛡️ Privacy & Legal", callback_data="action:privacy"),
            ],
        ]
    )
    update.message.reply_text(
        f"Hello! Welcome to {BOT_DISPLAY_NAME}.\n\n"
        "Instead of noisy alerts for appointments months away, tap "
        "'Configure My Alerts' (or /alerts) to pick ONLY your category and "
        "timeframe (for example, within 14 or 30 days) so you hear immediately "
        "when someone cancels and a near-term slot opens.\n\n"
        f"Public broadcast channel: {CHANNEL_ID}\n\n"
        "Commands:\n"
        "/alerts – set personal categories, timeframe & months\n"
        "/myalerts – view your active alert filters\n"
        "/stop – unsubscribe and delete your settings\n"
        "/termin – check every appointment type now\n"
        "/status – show the last automatic check\n"
        "/privacy – privacy & unofficial-project disclaimer\n\n"
        "Note: Unofficial, non-commercial community project (read-only; no auto-booking).",
        reply_markup=keyboard,
    )


def alerts_command(update, context):
    store = _get_store()
    sub = store.get_or_default(update.effective_chat.id)
    update.message.reply_text(
        _format_subscription_summary(sub),
        reply_markup=_build_alerts_keyboard(sub),
    )


def myalerts_command(update, context):
    store = _get_store()
    sub = store.get(update.effective_chat.id)
    if not sub or not sub.categories:
        update.message.reply_text(
            "You do not have any personal alerts active yet.\n"
            "Send /alerts to choose your category and timeframe."
        )
        return
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("⚙️ Edit My Alerts", callback_data="menu:alerts"),
                InlineKeyboardButton("🗑️ Stop & delete", callback_data="action:stop"),
            ]
        ]
    )
    update.message.reply_text(_format_subscription_summary(sub), reply_markup=keyboard)


def stop_command(update, context):
    store = _get_store()
    deleted = store.delete(update.effective_chat.id)
    if deleted:
        update.message.reply_text(
            "Unsubscribed. Your chat ID and alert preferences have been deleted. "
            "You can set them up again anytime with /alerts."
        )
    else:
        update.message.reply_text(
            "No stored alert preferences were found for your chat."
        )


def privacy_command(update, context):
    update.message.reply_text(_privacy_text())


def _run_termin_reply(reply_fn):
    reply_fn("Checking the city portal now. This can take a few seconds…")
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
    reply_fn(reply)


def termin_command(update, context):
    _run_termin_reply(update.message.reply_text)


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
        earliest = entry.get("earliest_date")
        suffix = f" (earliest: {earliest})" if earliest else ""
        lines.append(f"{status} – {CATEGORY_LABEL_MAP.get(key, key)}{suffix}")
    lines.append("")
    lines.append(
        f"Polling every ~{app.POLL_INTERVAL_SECONDS}s · "
        f"Active personal alert subscribers: {app.SUBSCRIPTION_STORE.count()}"
    )
    if summary.get("send_errors"):
        lines.append(f"Channel send errors: {len(summary['send_errors'])}")
    update.message.reply_text("\n".join(lines))


def callback_handler(update, context):
    query = update.callback_query
    if not query:
        return
    data = query.data or ""
    chat_id = query.message.chat_id
    store = _get_store()

    if data == "menu:alerts":
        query.answer()
        sub = store.get_or_default(chat_id)
        query.edit_message_text(
            _format_subscription_summary(sub),
            reply_markup=_build_alerts_keyboard(sub),
        )
        return

    if data == "menu:months":
        query.answer()
        sub = store.get_or_default(chat_id)
        query.edit_message_text(
            f"{BOT_DISPLAY_NAME} – Month Filter\n\n"
            f"Currently selected: {describe_months(sub.months)}\n"
            "Tap months to toggle (leave all unselected to allow every month within your timeframe).",
            reply_markup=_build_months_keyboard(sub),
        )
        return

    if data.startswith("cat:"):
        key = data.split(":", 1)[1]
        if key in CATEGORY_LABEL_MAP:
            sub = store.toggle_category(chat_id, key)
            state = "enabled" if key in sub.categories else "disabled"
            query.answer(f"{CATEGORY_LABEL_MAP[key]}: {state}")
            query.edit_message_text(
                _format_subscription_summary(sub),
                reply_markup=_build_alerts_keyboard(sub),
            )
            return

    if data.startswith("tf:"):
        raw = data.split(":", 1)[1]
        days = None if raw == "any" else int(raw)
        sub = store.set_max_days(chat_id, days)
        query.answer(f"Timeframe: {describe_timeframe(days)}")
        query.edit_message_text(
            _format_subscription_summary(sub),
            reply_markup=_build_alerts_keyboard(sub),
        )
        return

    if data.startswith("month:"):
        raw = data.split(":", 1)[1]
        if raw == "clear":
            sub = store.clear_months(chat_id)
            query.answer("Month filter cleared (all months)")
        else:
            month_num = int(raw)
            sub = store.toggle_month(chat_id, month_num)
            query.answer(f"Months: {describe_months(sub.months)}")
        query.edit_message_text(
            f"{BOT_DISPLAY_NAME} – Month Filter\n\n"
            f"Currently selected: {describe_months(sub.months)}\n"
            "Tap months to toggle (leave all unselected to allow every month within your timeframe).",
            reply_markup=_build_months_keyboard(sub),
        )
        return

    if data == "action:stop":
        store.delete(chat_id)
        query.answer("Deleted your preferences")
        query.edit_message_text(
            "Unsubscribed. Your chat ID and alert preferences have been deleted. "
            "Send /alerts anytime to configure new alerts."
        )
        return

    if data == "action:privacy":
        query.answer()
        query.message.reply_text(_privacy_text())
        return

    if data == "action:termin":
        query.answer("Running live check…")
        _run_termin_reply(query.message.reply_text)
        return

    query.answer()


def build_updater(token: str) -> Updater:
    updater = Updater(token, use_context=True)
    dispatcher = updater.dispatcher
    dispatcher.add_handler(CommandHandler("start", start_command))
    dispatcher.add_handler(CommandHandler("alerts", alerts_command))
    dispatcher.add_handler(CommandHandler("settings", alerts_command))
    dispatcher.add_handler(CommandHandler("subscribe", alerts_command))
    dispatcher.add_handler(CommandHandler("myalerts", myalerts_command))
    dispatcher.add_handler(CommandHandler("stop", stop_command))
    dispatcher.add_handler(CommandHandler("privacy", privacy_command))
    dispatcher.add_handler(CommandHandler("termin", termin_command))
    dispatcher.add_handler(CommandHandler("status", status_command))
    dispatcher.add_handler(CallbackQueryHandler(callback_handler))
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
