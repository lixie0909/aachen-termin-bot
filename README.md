# Aachen Termin Bot

Watches the Aachen foreigner's office appointment portal and posts to Telegram as
soon as a slot appears. The service runs for free on Render and keeps itself
awake with a GitHub Actions ping.

## Live deployment

- **Telegram bot (manual checks):** [@AachenTerminLiveBot](https://t.me/AachenTerminLiveBot) (`/start`, `/termin`, `/status`)
- **Telegram channel (automatic alerts):** [@nTerminAlerts](https://t.me/nTerminAlerts)
- **Web service (Render free tier, Frankfurt):** <https://aachen-termin-live.onrender.com>
- **Health & diagnostics:** <https://aachen-termin-live.onrender.com/status> · <https://aachen-termin-live.onrender.com/diag>

## What is monitored

| Service | Telegram target | Interval |
| --- | --- | --- |
| SuperC – RWTH students / family / staff | `CHANNEL_ID` | 20 s |
| Infostelle – Verlängerung/Erteilung Aufenthaltstitel | `VERLAENGERUNG_CHANNEL_ID` | 20 s |
| FH Aachen | `FH_AACHEN_CHANNEL_ID` | 20 s |
| Abholung Aufenthaltserlaubnis | `ABHOLUNG_CHANNEL_ID` | 20 s |
| Arkaden – Einladung/Visa (Antragstellung vor Ort) | `HBF_CHANNEL_ID` | 20 s |
| Arkaden – Einladung/Visa (Videotermin) | `HBF_CHANNEL_ID` | 20 s |

The old "Aufenthalt Team 1/2/3" services no longer exist on the portal. They were
replaced by the two explicit "Einladung/Visa" services above; the bot never falls
back to an unrelated service. If a service label disappears, the check reports
`Source changed` in `/diag` and sends nothing.

**Anmeldung (Bürgerservice):** not monitored. `qtermin.de` has been unreachable
since 2026-12 (TCP 443 timeout), so there is no working source to poll. The
manual `/termin` command reports the source as unreachable instead of pretending
there are no slots.

## How notifications work

- Each category is checked politely every `POLL_INTERVAL_SECONDS` (default 45 s
  with small random jitter and `MAX_WORKERS=2`), with automatic exponential
  backoff up to 5 minutes if the portal returns errors.
- **Personal targeted alerts (`/alerts`):** users pick only the appointment
  category/categories they need, a rolling timeframe (`≤ 7`, `≤ 14`, `≤ 30`,
  `≤ 60` days, or any date), and/or specific months. Dates outside their window
  (for example April slots when they need a near-term slot) are ignored.
- **Cancellation detection:** the bot compares each cycle's available dates
  against the previous cycle and immediately highlights newly freed or earlier
  dates (`⚡ Newly cancelled / earlier slot!`).
- Identical open dates are repeated at most every `NOTIFY_REMINDER_SECONDS`
  (default 6 hours) so permanently open calendars never spam.
- Optional channel filters: `CHANNEL_MAX_DAYS`, `NOTIFY_ALLOWED_MONTHS`, and
  `NOTIFY_BLOCKED_MONTHS`.

## Telegram commands

Set `ENABLE_BOT_COMMANDS=1` (and keep Gunicorn at one worker) to run the command
bot inside the web service:

- `/start` – introduction, disclaimer, and quick action buttons
- `/alerts` (also `/settings`, `/subscribe`) – interactive menu for personal categories, rolling timeframe, and months
- `/myalerts` – view your active personal alert filters
- `/stop` – unsubscribe and immediately erase your stored preferences
- `/termin` – live check of every appointment type right now
- `/status` – result of the last automatic cycle
- `/privacy` – data-minimization and unofficial-project legal notice

Telegram allows only one `getUpdates` consumer per bot token, so do not run
`python bot.py` separately while the web service is running.

## Deploy for free

1. Push this repository to GitHub.
2. Create a Render Blueprint from `render.yaml` (or a Python web service with the
   start command from that file). Python is pinned to 3.11 because
   `python-telegram-bot==13.7` does not support 3.13.
3. Set the environment variables from `.env.example`, at minimum `TOKEN` and
   `URL`. Make the bot an administrator of every target channel.
4. The workflow in `.github/workflows/actions.yml` pings `/status` every 10
   minutes (defaulting to `https://aachen-termin-live.onrender.com`, overridable
   via the repository variable `URL_TERMIN_BOT`) so the free instance does not
   spin down.
5. Open `/status` (expects `OK`) and `/diag` (per-category results).

## Run locally

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
copy .env.example .env          # fill in TOKEN and channel IDs
python app.py
```

`python app.py` starts Flask and the scheduler. Add `ENABLE_BOT_COMMANDS=1` to
answer Telegram commands from the same process.

## Tests

```bash
python -m pytest tests -q
```

The suite covers URL resolution, MarkdownV2 escaping (including the `Book Now!`
CTA), content-based dedup, month filters and send-failure isolation. The scripts
in `review/` run the real portal checks; they need network access.

## Credits and license

This project is a remix of <https://github.com/noworneverev/aachen-termin-bot>.
The upstream repository has no `LICENSE` file, so all rights are reserved by its
authors. Do not redistribute a rebranded version without permission; a
clean-room rewrite with an explicit open-source license is the safe path for a
public community release.
