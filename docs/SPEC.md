# Aachen Termin Bot - Behavioral Spec

This document is a short, “spec-first” reference for what the bot(s) should do.  
When extending functionality, we add tests first (TDD) and then update this spec.

## Goals
1. Poll Aachen appointment availability for specific appointment flows.
2. Notify the correct Telegram destination(s) immediately when new slots appear.
3. Keep the parsing logic resilient by using stable HTML anchors (e.g. `id="sugg_accordion"`).
4. Keep polling latency low by running checks concurrently.

## Appointment flows

### SuperC Termin (RWTH Studenten / Familienangehörige / Mitarbeitende)
- Source: `termine.staedteregion-aachen.de/auslaenderamt`
- Implementation: `termin.superc_termin(form_pos)`
- Behavior:
  - For `form_pos` in `{0,1,2}` check availability.
  - If availability exists, send message containing the returned slot text plus the shared booking link.

### Arkaden Termin (formerly “HBF” / Aufenthalt)
- Source: `termine.staedteregion-aachen.de/auslaenderamt`
- Implementation: `termin.aachen_hbf_termin(team_name)`
- Behavior:
  - Use team variants `Team 1`, `Team 2`, `Team 3`.
  - The booking request must target the Aachen Arkaden location in the `select_location` payload.

### Infostelle Verlängerung/Erteilung Aufenthaltstitel
- Source: `termine.staedteregion-aachen.de/auslaenderamt`
- Implementation: `termin.infostelle_verlaengerung_termin()`
- Behavior:
  - Monitor `Infostelle -> Antragstellung Verlängerung/ Erteilung Aufenthaltstitel`
  - Send alerts to `VERLAENGERUNG_CHANNEL_ID` (defaults to `HBF_CHANNEL_ID`)

### Fachhochschule Aachen (FH Aachen)
- Source: `termine.staedteregion-aachen.de/auslaenderamt`
- Implementation: `termin.fh_termin()`

### Abholung Aufenthaltserlaubnis
- Source: `termine.staedteregion-aachen.de/auslaenderamt`
- Implementation: `termin.abholung_termin()`

## Parsing invariants
1. Availability is determined by the absence of the substring `Kein freier Termin verfügbar` in the suggest response.
2. If `div#sugg_accordion` exists, slot details come from its contained `h3` elements.
3. If `summary#suggest_details_summary` exists (and `div#sugg_accordion` does not), slot details come from that summary text.

## Test strategy (TDD)
- Unit tests mock HTTP/scraping inputs with HTML fixtures.
- We do not require real network calls for CI/local tests.
- Each new behavior/change must be accompanied by a unit test that documents the expected parsing/message behavior.

## Delivery behavior
- Polling cadence is controlled by `POLL_INTERVAL_SECONDS` (default 20 seconds).
- Duplicate notifications for the same chat/message are suppressed for `DEDUP_TTL_SECONDS` to reduce spam while polling frequently.
- Parallel checks are controlled by `MAX_WORKERS` (default 4) to balance speed and anti-bot/rate-limit safety.

