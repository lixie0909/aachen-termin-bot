"""Inspect real messages produced by the live checkers."""

import os as _review_os
import sys as _review_sys
_review_sys.path.insert(0, _review_os.path.dirname(_review_os.path.dirname(_review_os.path.abspath(__file__))))  # REVIEW_PARENT_PATH


import logging
import sys


from curl_cffi import requests as cffi_requests

import termin

logging.disable(logging.CRITICAL)

_GLOBAL = None


class OneSession(cffi_requests.Session):
    def __new__(cls, *args, **kwargs):
        global _GLOBAL
        if _GLOBAL is None:
            _GLOBAL = super().__new__(cls)
        return _GLOBAL

    def __init__(self, *args, **kwargs):
        if getattr(self, "_initialized", False):
            return
        super().__init__(*args, **kwargs)
        self.headers = {}
        self._initialized = True


def show(name, fn, *args):
    try:
        ok, msg = fn(*args)
    except Exception as ex:  # noqa: BLE001
        print(f"{name}: ERROR {type(ex).__name__}: {ex}", flush=True)
        return
    lines = str(msg).splitlines()
    print(f"{name}: ok={ok} chars={len(str(msg))} lines={len(lines)}", flush=True)
    print("  first:", lines[0][:120] if lines else "", flush=True)
    print("  last :", lines[-1][:120] if lines else "", flush=True)
    if len(str(msg)) > 4000:
        print("  !! exceeds Telegram's 4096-char limit", flush=True)


def main():
    termin.requests = cffi_requests
    cffi_requests.Session = OneSession

    # Capture which URL the Arkaden flow selects.
    original_get_service_url = termin.get_service_url

    def traced_get_service_url(res_1, heading, label_contains):
        url = original_get_service_url(res_1, heading, label_contains)
        print(f"  [arkaden {heading} / {label_contains}] selected url: {url}", flush=True)
        return url

    termin.get_service_url = traced_get_service_url

    show("arkaden vor Ort", termin.aachen_hbf_termin, "einladung_vor_ort")
    show("arkaden Video", termin.aachen_hbf_termin, "einladung_video")
    show("infostelle", termin.infostelle_verlaengerung_termin)
    show("fh", termin.fh_termin)
    show("abholung", termin.abholung_termin)
    show("superc students", termin.superc_termin, 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
