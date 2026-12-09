"""End-to-end live verification of every flow using Chrome-impersonated HTTP.

The city site currently answers plain `requests` with 504 but accepts
`curl_cffi` with `impersonate="chrome"`.  We patch termin.requests with
curl_cffi and cache the big select2 page once, then run each real checker
function end-to-end (location page -> POST -> suggest page).

"""

import os as _review_os
import sys as _review_sys
_review_sys.path.insert(0, _review_os.path.dirname(_review_os.path.dirname(_review_os.path.abspath(__file__))))  # REVIEW_PARENT_PATH


import logging
import socket
import sys
import threading
import time
import traceback


from curl_cffi import requests as cffi_requests

import termin

logging.disable(logging.CRITICAL)
socket.setdefaulttimeout(60)

SELECT2_URL = "https://termine.staedteregion-aachen.de/auslaenderamt/select2?md=1"
SELECT2_HTML = None

RESULTS = []


_GLOBAL_SESSION = None


class CachingSession(cffi_requests.Session):
    """One shared session: first select2 GET is real (sets cookies), later ones cached."""

    def __new__(cls, *args, **kwargs):
        global _GLOBAL_SESSION
        if _GLOBAL_SESSION is None:
            _GLOBAL_SESSION = super().__new__(cls)
        return _GLOBAL_SESSION

    def __init__(self, *args, **kwargs):
        if getattr(self, "_initialized", False):
            return
        super().__init__(*args, **kwargs)
        self.headers = {}
        self._initialized = True

    def get(self, url, **kwargs):
        global SELECT2_HTML
        if url == SELECT2_URL:
            if SELECT2_HTML is not None:
                return CachedResponse(SELECT2_HTML)
            res = super().get(url, timeout=120, **kwargs)
            if res.status_code == 200 and "<h3" in res.text:
                SELECT2_HTML = res.text
            return res
        last_exc = None
        for attempt in range(3):
            try:
                res = super().get(url, timeout=90, **kwargs)
                if res.status_code == 200:
                    return res
                last_exc = RuntimeError(f"HTTP {res.status_code} for {url}")
            except Exception as ex:  # noqa: BLE001
                last_exc = ex
            time.sleep(3)
        raise last_exc

    def post(self, url, data=None, **kwargs):
        for attempt in range(3):
            try:
                res = super().post(url, data=data, timeout=90, **kwargs)
                if res.status_code == 200:
                    return res
            except Exception:  # noqa: BLE001
                pass
            time.sleep(3)
        raise RuntimeError(f"POST failed for {url}")


class CachedResponse:
    def __init__(self, text):
        self.text = text
        self.content = text.encode("utf-8")
        self.status_code = 200


def run(name, fn, *args):
    started = time.time()
    entry = {"name": name, "args": [str(a) for a in args]}
    box = {}

    def target():
        try:
            box["result"] = fn(*args)
        except Exception as ex:  # noqa: BLE001
            box["error"] = ex
            box["traceback"] = traceback.format_exc()

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(timeout=300)
    if worker.is_alive():
        entry.update(ok=None, error="HARD TIMEOUT 300s", seconds=round(time.time() - started, 1))
    elif "error" in box:
        entry.update(ok=None, error=f"{type(box['error']).__name__}: {box['error']}",
                     traceback=box["traceback"], seconds=round(time.time() - started, 1))
    else:
        ok, msg = box["result"]
        entry.update(ok=bool(ok), msg=str(msg), seconds=round(time.time() - started, 1))
    RESULTS.append(entry)
    status = "OK " if entry.get("ok") else ("ERR" if entry.get("error") else "no ")
    print(f"[{status}] {name}{tuple(entry['args'])} ({entry['seconds']}s)", flush=True)
    print("      ->", (entry.get("error") or entry.get("msg", "")).replace("\n", " | ")[:300], flush=True)


def main():
    global SELECT2_HTML
    print("Starting (first flow primes the shared session)...", flush=True)

    # Patch the HTTP layer used by termin.py.
    termin.requests = cffi_requests
    cffi_requests.Session = CachingSession

    run("superc_termin", termin.superc_termin, 0)
    if SELECT2_HTML:
        import bs4

        soup = bs4.BeautifulSoup(SELECT2_HTML, "html.parser")
        print("Headings:", [h.get_text(" ", strip=True) for h in soup.find_all("h3")[:8]], flush=True)
    run("superc_termin", termin.superc_termin, 1)
    run("superc_termin", termin.superc_termin, 2)
    run("aachen_hbf_termin", termin.aachen_hbf_termin, "Team 1")
    run("aachen_hbf_termin", termin.aachen_hbf_termin, "Team 2")
    run("aachen_hbf_termin", termin.aachen_hbf_termin, "Team 3")
    run("infostelle_verlaengerung_termin", termin.infostelle_verlaengerung_termin)
    run("fh_termin", termin.fh_termin)
    run("abholung_termin", termin.abholung_termin)

    print("\n=== Anmeldung (qtermin) with Chrome impersonation ===", flush=True)
    from utils import Location

    for loc in (Location.Bahnhofplatz, Location.Katschhof):
        for month in ("12", "01"):
            year = "2026" if month == "12" else "2027"
            run(f"aachen_an[{loc.value}]", termin.aachen_an, loc, year, month)

    print("\n=== Summary ===", flush=True)
    for r in RESULTS:
        state = "OK" if r.get("ok") else ("ERROR" if r.get("error") else "no slots")
        print(f"{r['name']}{tuple(r['args'])}: {state} ({r['seconds']}s)", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
