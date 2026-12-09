# Deploy Free (Render + GitHub Actions)

This project runs for free on Render's web service. Follow this checklist once.

## 1) Push code

```bash
git add .
git commit -m "fix: make every appointment flow work end-to-end"
git push origin main
```

## 2) Create the Render web service

- Provider: GitHub repo (this fork)
- Branch: `main`
- Runtime: Python
- Plan: Free
- Build command: `pip install -r requirements.txt`
- Start command:
  `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 8 --timeout 120`

Use **one worker**. The command bot uses Telegram long polling; two workers
would poll with the same token and conflict. `--threads 8` keeps HTTP requests
responsive while the scheduler checks run.

Or use the one-click button in the README, which reads `render.yaml`.

## 3) Render environment variables

| Variable | Value |
| --- | --- |
| `PYTHON_VERSION` | `3.11.9` (required; 3.13 breaks python-telegram-bot 13.7) |
| `TOKEN` | bot token from @BotFather |
| `CHANNEL_ID` | SuperC channel, e.g. `@my_superc_channel` |
| `HBF_CHANNEL_ID` | Arkaden (Einladung/Visa) channel |
| `VERLAENGERUNG_CHANNEL_ID` | Infostelle channel |
| `ABHOLUNG_CHANNEL_ID` | Abholung channel/group id |
| `FH_AACHEN_CHANNEL_ID` | FH Aachen channel/group id |
| `URL` | your Render URL |
| `APPOINTMENT_LINK` | `https://termine.staedteregion-aachen.de/auslaenderamt/select2?md=1` |
| `POLL_INTERVAL_SECONDS` | `20` |
| `NOTIFY_REMINDER_SECONDS` | `21600` (repeat the same message at most every 6 h) |
| `MAX_WORKERS` | `4` |
| `ENABLE_BOT_COMMANDS` | `1` to enable `/start`, `/termin`, `/status` |

The bot must be an **administrator** of every channel, otherwise Telegram
returns `403 Forbidden` and the error appears under `send_errors` in `/diag`.

## 4) Health check

- `<your-render-url>/status` → `OK`
- `<your-render-url>/diag` → per-category results, last run times, send errors

A healthy `/diag` shows all 8 categories with a recent `checked_at`. Categories
that exist but are not monitored (Anmeldung) are listed explicitly.

## 5) Keep the free instance awake

Render free spins down after 15 minutes without traffic. The workflow
`.github/workflows/actions.yml` pings `/status` every 10 minutes using the
repository variable `URL_TERMIN_BOT` (defaulting to
`https://aachen-termin-live.onrender.com` if unset). No secrets are needed.

## 6) Verify the first cycle

In Render logs, look for:

- `Polling cycle started`
- `Resolved 'Einladung/Visa' / 'Verpflichtungserklärung/ Einladung ...'`
- `No appointment is available ...` or `Appointment available now ...`
- `Telegram command bot polling started` (when `ENABLE_BOT_COMMANDS=1`)

Then send `/termin` and `/status` to the bot in Telegram.
