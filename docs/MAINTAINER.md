# Maintainer Guide

This project is a community-maintained appointment notifier.  
Treat it as production infrastructure: monitor health, change conservatively, and keep tests passing.

## Runtime model

- Scheduler loop: `app.py` (`job1`) runs checks every `POLL_INTERVAL_SECONDS`.
- Category registry: `_build_category_checks()` in `app.py` defines what is monitored.
- Parsing logic: `termin.py`.
- Dedup + month filters: `notification_utils.py`.
- Health endpoint: `GET /diag`.

## Add or modify a monitored category

1. Implement or update the checker function in `termin.py` (returns `(is_available: bool, message: str)`).
2. Register it in `app.py` inside `_build_category_checks()` using:
   - stable key
   - channel id env var
   - CTA text
   - function + args
3. Add/adjust tests in `tests/`.
4. Run `python -m pytest -q`.
5. Deploy only after tests pass.

## Required environment variables

Core:
- `TOKEN`
- `URL`

Channels:
- `CHANNEL_ID`
- `HBF_CHANNEL_ID`
- `VERLAENGERUNG_CHANNEL_ID`
- `FH_AACHEN_CHANNEL_ID`
- `ABHOLUNG_CHANNEL_ID`

Tuning:
- `POLL_INTERVAL_SECONDS`
- `MAX_WORKERS`
- `DEDUP_TTL_SECONDS`
- `HBF_TEAMS`
- `NOTIFY_ALLOWED_MONTHS`
- `NOTIFY_BLOCKED_MONTHS`

## Operational checks

- `GET /status` should return `OK`.
- `GET /diag` should include:
  - `last_run.last_started_at`
  - per-category results in `last_run.categories`
  - no recurring `last_run.last_error`

## Incident handling

If a category suddenly fails:

1. Inspect Render logs for parser errors.
2. Hit `/diag` to identify affected category key(s).
3. Manually inspect page headings/options in live HTML.
4. Add parser fallback in `termin.py`.
5. Add regression test fixture before redeploy.

