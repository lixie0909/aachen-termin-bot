"""Live diagnostic for every appointment flow in termin.py.

Runs each checker against the real site, prints timing, result and any
exception, and dumps the structure of the select2 page when a flow fails so
we can see whether the site changed.

"""

import os as _review_os
import sys as _review_sys
_review_sys.path.insert(0, _review_os.path.dirname(_review_os.path.dirname(_review_os.path.abspath(__file__))))  # REVIEW_PARENT_PATH

import json

import logging
import socket
import sys
import threading
import time
import traceback

import bs4
import requests

import termin

logging.disable(logging.CRITICAL)
socket.setdefaulttimeout(20)

RESULTS = []


def run(name, fn, *args):
    started = time.time()
    entry = {"name": name, "args": [str(arg) for arg in args]}
    box = {}

    def target():
        try:
            box["result"] = fn(*args)
        except Exception as ex:  # noqa: BLE001 - diagnostics want every failure
            box["error"] = ex
            box["traceback"] = traceback.format_exc()

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(timeout=120)

    try:
        if worker.is_alive():
            entry.update(
                ok=None,
                error="HARD TIMEOUT: flow did not finish within 120s (likely a hung HTTP request)",
                seconds=round(time.time() - started, 2),
            )
        elif "error" in box:
            entry.update(
                ok=None,
                error=f"{type(box['error']).__name__}: {box['error']}",
                traceback=box["traceback"],
                seconds=round(time.time() - started, 2),
            )
        else:
            ok, msg = box["result"]
            entry.update(ok=bool(ok), msg=str(msg), seconds=round(time.time() - started, 2))
    except Exception as ex:  # noqa: BLE001
        entry.update(
            ok=None,
            error=f"{type(ex).__name__}: {ex}",
            traceback=traceback.format_exc(),
            seconds=round(time.time() - started, 2),
        )
    RESULTS.append(entry)
    status = "OK " if entry.get("ok") else ("ERR" if entry.get("error") else "no ")
    print(f"[{status}] {name}{args} ({entry['seconds']}s)", flush=True)
    if entry.get("error"):
        print("      ERROR:", entry["error"], flush=True)
    else:
        print("      ->", entry["msg"].replace("\n", " | ")[:220], flush=True)
    return entry


def dump_select2_structure():
    """Print the headings and list items the parsers depend on."""
    try:
        res = requests.get(
            "https://termine.staedteregion-aachen.de/auslaenderamt/select2?md=1",
            headers={"User-Agent": termin.USER_AGENT_STRING},
            timeout=30,
        )
        print(f"\nselect2 HTTP {res.status_code}, {len(res.content)} bytes")
        soup = bs4.BeautifulSoup(res.content, "html.parser")
        for h3 in soup.find_all("h3"):
            text = h3.get_text(" ", strip=True)
            sibling = h3.find_next_sibling()
            items = []
            if sibling:
                for li in sibling.find_all("li"):
                    items.append({"id": li.get("id"), "text": li.get_text(" ", strip=True)[:90]})
            print(f"  H3: {text!r}")
            for item in items:
                print(f"      li id={item['id']!r} text={item['text']!r}")
    except Exception as ex:
        print("select2 dump failed:", ex)


def main():
    print("Starting live checks at", time.strftime("%H:%M:%S"), flush=True)
    # --- Ausländeramt flows (auto job1 categories) ---
    run("superc_termin", termin.superc_termin, 0)
    run("superc_termin", termin.superc_termin, 1)
    run("superc_termin", termin.superc_termin, 2)
    run("aachen_hbf_termin", termin.aachen_hbf_termin, "einladung_vor_ort")
    run("aachen_hbf_termin", termin.aachen_hbf_termin, "einladung_video")
    run("infostelle_verlaengerung_termin", termin.infostelle_verlaengerung_termin)
    run("fh_termin", termin.fh_termin)
    run("abholung_termin", termin.abholung_termin)

    # --- Anmeldung (qtermin) flows ---
    from utils import Location

    for loc in (Location.Bahnhofplatz, Location.Katschhof):
        for month in ("12", "01", "02", "03"):
            year = "2026" if month == "12" else "2027"
            run(f"aachen_an[{loc.value}]", termin.aachen_an, loc, year, month)

    failures = [r for r in RESULTS if r.get("error") or r.get("ok") is None]
    if failures:
        print("\n=== select2 page structure (for failure diagnosis) ===", flush=True)
        dump_select2_structure()

    with open("review_live_results.json", "w", encoding="utf-8") as fh:
        json.dump(RESULTS, fh, ensure_ascii=False, indent=2)
    print("\nSaved review_live_results.json", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
