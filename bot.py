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
import datetime as dt
from concurrent.futures import ThreadPoolExecutor

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import CallbackQueryHandler, CommandHandler, Updater

from subscriptions import (
    MONTH_NAMES,
    TIMEFRAME_OPTIONS,
    UserSubscription,
    describe_months,
    describe_timeframe,
    extract_dates,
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
BUERGERSERVICE_LINK = (
    "https://stadt-aachen.saas.smartcjm.com/m/buergerservice/extern/calendar/"
    "?uid=15940648-b483-46d9-819e-285707f1fc34"
)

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
    ("superc_students", "SuperC – RWTH students", superc_termin, (0,)),
    ("superc_family", "SuperC – RWTH family", superc_termin, (1,)),
    ("superc_staff", "SuperC – RWTH staff", superc_termin, (2,)),
    ("verlaengerung", "Infostelle – Verlängerung/Erteilung", infostelle_verlaengerung_termin, ()),
    ("fh", "FH Aachen", fh_termin, ()),
    ("abholung", "Abholung Aufenthaltserlaubnis", abholung_termin, ()),
    ("arkaden_einladung_vor_ort", "Arkaden – Einladung/Visa (vor Ort)", aachen_hbf_termin, ("einladung_vor_ort",)),
    ("arkaden_einladung_video", "Arkaden – Einladung/Visa (Videotermin)", aachen_hbf_termin, ("einladung_video",)),
]
MANUAL_CHECKS_BY_KEY = {item[0]: item for item in MANUAL_CHECKS}

MAX_RESULT_CHARS = 450


def _get_store():
    import app  # local import avoids circular imports at module load time

    return app.SUBSCRIPTION_STORE


def _run_one(item):
    key, label, check_fn, args = item
    try:
        ok, message = check_fn(*args)
        return key, label, bool(ok), str(message)
    except Exception as ex:  # noqa: BLE001 - one broken flow must not kill /termin
        logging.exception("Manual check failed for %s", label)
        return key, label, False, f"Check failed: {type(ex).__name__}: {ex}"


def collect_manual_results(category_keys=None):
    if category_keys:
        selected = [
            MANUAL_CHECKS_BY_KEY[k]
            for k in category_keys
            if k in MANUAL_CHECKS_BY_KEY
        ]
    else:
        selected = list(MANUAL_CHECKS)
    with ThreadPoolExecutor(max_workers=2) as executor:
        return list(executor.map(_run_one, selected))


def _format_cached_matches_for_sub(sub: UserSubscription) -> str:
    """Summarize the latest automatic poll for the user's chosen categories."""
    import app  # local import avoids circular import at module load time

    categories_map = app.LAST_RUN_SUMMARY.get("categories") or {}
    if not categories_map:
        return "Latest automatic check: still running first cycle…"

    today = dt.date.today()
    lines = ["Latest availability for your chosen categories:"]
    for key in sub.categories:
        label = CATEGORY_LABEL_MAP.get(key, key)
        entry = categories_map.get(key) or {}
        if not entry.get("available"):
            lines.append(f"  • {label}: no slots right now")
            continue
        raw_dates = entry.get("dates") or []
        parsed = []
        for item in raw_dates:
            try:
                parsed.append((dt.date.fromisoformat(item["iso"]), item.get("label") or item["iso"]))
            except Exception:  # noqa: BLE001
                continue
        matched = sub.filter_dates(parsed, today=today)
        earliest = entry.get("earliest_date") or "unknown"
        if matched:
            preview = ", ".join(lbl for _, lbl in matched[:4])
            extra = f" (+{len(matched) - 4} more)" if len(matched) > 4 else ""
            lines.append(f"  • {label}: AVAILABLE matching your filter -> {preview}{extra}")
        else:
            lines.append(
                f"  • {label}: open from {earliest}, but none match your "
                f"({describe_timeframe(sub.max_days)} / {describe_months(sub.months)}) filter"
            )
    return "\n".join(lines)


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
    if sub.categories:
        rows.append(
            [InlineKeyboardButton("🔎 Check my selected categories now", callback_data="action:termin_mine")]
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
                InlineKeyboardButton("🔎 Check My Categories Live", callback_data="action:termin_mine"),
                InlineKeyboardButton("🌐 Check All 8", callback_data="action:termin_all"),
            ],
            [
                InlineKeyboardButton("⚙️ Edit My Alerts", callback_data="menu:alerts"),
                InlineKeyboardButton("🗑️ Stop & delete", callback_data="action:stop"),
            ],
        ]
    )
    text = (
        _format_subscription_summary(sub)
        + "\n\n"
        + _format_cached_matches_for_sub(sub)
    )
    update.message.reply_text(text, reply_markup=keyboard)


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


def _run_termin_reply(reply_fn, sub: UserSubscription | None = None, check_all: bool = False):
    use_subset = bool(sub and sub.categories and not check_all)
    target_keys = sub.categories if use_subset else None
    scope_note = (
        "your selected alert categories"
        if use_subset
        else "all 8 Ausländeramt categories"
    )
    reply_fn(f"Checking {scope_note} on the city portal now. This can take a few seconds…")
    title = (
        f"{BOT_DISPLAY_NAME} – live check (your alert categories)"
        if use_subset
        else f"{BOT_DISPLAY_NAME} – live check (all categories)"
    )
    lines = [title, ""]
    today = dt.date.today()
    for key, label, ok, message in collect_manual_results(target_keys):
        status = "AVAILABLE" if ok else "no slot"
        text = message.strip().replace("\n", " | ")
        if len(text) > MAX_RESULT_CHARS:
            text = text[: MAX_RESULT_CHARS - 1] + "…"
        lines.append(f"{status} – {label}")
        if text:
            lines.append(f"  {text}")
        if ok and sub and sub.categories and key in sub.categories:
            matched = sub.filter_dates(extract_dates(message), today=today)
            if matched:
                lines.append(f"  -> Matches your filter: {len(matched)} date(s), earliest {matched[0][1]}")
            else:
                lines.append(
                    f"  -> 0 dates match your ({describe_timeframe(sub.max_days)} / "
                    f"{describe_months(sub.months)}) filter"
                )
        lines.append("")
    lines.append(
        "Tip: City registration (Anmeldung) moved off qtermin.de to Stadt Aachen's "
        f"Bürgerservice portal (same-day slots release ~07:45 AM): {BUERGERSERVICE_LINK}"
    )
    reply = "\n".join(lines).strip()
    if len(reply) > 4000:
        reply = reply[:3990] + "\n…"
    markup = None
    if use_subset:
        markup = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🌐 Check All 8 Categories", callback_data="action:termin_all"),
                    InlineKeyboardButton("⚙️ Edit Alerts", callback_data="menu:alerts"),
                ]
            ]
        )
    reply_fn(reply, reply_markup=markup)


def termin_command(update, context):
    args = [a.lower() for a in (getattr(context, "args", None) or [])]
    check_all = "all" in args
    sub = _get_store().get(update.effective_chat.id)
    _run_termin_reply(update.message.reply_text, sub=sub, check_all=check_all)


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

    if data in ("action:termin", "action:termin_all"):
        query.answer("Running live check…")
        sub = store.get(chat_id)
        _run_termin_reply(query.message.reply_text, sub=sub, check_all=True)
        return

    if data == "action:termin_mine":
        query.answer("Checking your selected categories…")
        sub = store.get(chat_id)
        _run_termin_reply(query.message.reply_text, sub=sub, check_all=False)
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
