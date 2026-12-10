"""Per-user targeted alert subscriptions and cancellation diff detection.

Stores only minimal preference data (Telegram chat_id + filter choices) in
SQLite so users can subscribe to specific appointment categories, rolling
timeframes (e.g. next 7/14/30/60 days), or specific months, and delete their
data immediately with /stop.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from typing import Iterable

DATE_RE = re.compile(r"\b(\d{2})\.(\d{2})\.(\d{4})\b")

TIMEFRAME_OPTIONS: tuple[tuple[int | None, str], ...] = (
    (7, "≤ 7 days"),
    (14, "≤ 14 days"),
    (30, "≤ 30 days"),
    (60, "≤ 60 days"),
    (None, "Any date"),
)

MONTH_NAMES: dict[int, str] = {
    1: "Jan",
    2: "Feb",
    3: "Mar",
    4: "Apr",
    5: "May",
    6: "Jun",
    7: "Jul",
    8: "Aug",
    9: "Sep",
    10: "Oct",
    11: "Nov",
    12: "Dec",
}


def extract_dates(text: str) -> list[tuple[dt.date, str]]:
    """Extract unique (date, display_line) pairs sorted chronologically."""
    found: dict[dt.date, str] = {}
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = DATE_RE.search(line)
        if not match:
            continue
        day, month, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
        try:
            parsed = dt.date(year, month, day)
        except ValueError:
            continue
        found.setdefault(parsed, line)
    return sorted(found.items(), key=lambda pair: pair[0])


@dataclass
class UserSubscription:
    chat_id: int
    categories: list[str] = field(default_factory=list)
    max_days: int | None = 30
    months: list[int] = field(default_factory=list)
    updated_at: float = field(default_factory=time.time)

    def matches_category(self, category_key: str) -> bool:
        return category_key in self.categories

    def filter_dates(
        self,
        dates: Iterable[tuple[dt.date, str]],
        today: dt.date | None = None,
    ) -> list[tuple[dt.date, str]]:
        """Return only dates matching this user's rolling timeframe and month filters."""
        ref_today = today or dt.date.today()
        month_set = set(self.months)
        matched: list[tuple[dt.date, str]] = []
        for parsed, line in dates:
            delta_days = (parsed - ref_today).days
            if delta_days < 0:
                continue
            if self.max_days is not None and delta_days > self.max_days:
                continue
            if month_set and parsed.month not in month_set:
                continue
            matched.append((parsed, line))
        return matched


@dataclass(frozen=True)
class SlotDiff:
    current: list[tuple[dt.date, str]]
    newly_appeared: list[tuple[dt.date, str]]
    earlier_than_before: list[tuple[dt.date, str]]
    has_baseline: bool


class SlotTracker:
    """Tracks seen appointment dates per category to detect newly freed/cancelled slots."""

    def __init__(self):
        self._lock = threading.Lock()
        self._seen: dict[str, set[dt.date]] = {}

    def update(self, category_key: str, current: list[tuple[dt.date, str]]) -> SlotDiff:
        current_dates = {d for d, _ in current}
        with self._lock:
            had_baseline = category_key in self._seen
            previous = self._seen.get(category_key, set())
            prev_earliest = min(previous) if previous else None

            if had_baseline:
                newly_appeared = [(d, line) for d, line in current if d not in previous]
                if prev_earliest is not None:
                    earlier = [(d, line) for d, line in newly_appeared if d < prev_earliest]
                else:
                    earlier = list(newly_appeared)
            else:
                newly_appeared = []
                earlier = []

            self._seen[category_key] = current_dates
            return SlotDiff(
                current=list(current),
                newly_appeared=newly_appeared,
                earlier_than_before=earlier,
                has_baseline=had_baseline,
            )

    def baseline_categories(self) -> list[str]:
        with self._lock:
            return sorted(self._seen.keys())


class SubscriptionStore:
    """Thread-safe SQLite store for user alert preferences (no personal data)."""

    def __init__(self, db_path: str = "data/subscriptions.db"):
        self.db_path = db_path
        self._lock = threading.Lock()
        parent = os.path.dirname(db_path)
        if parent and db_path != ":memory:":
            os.makedirs(parent, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._init_schema()

    def _init_schema(self):
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS subscriptions (
                    chat_id INTEGER PRIMARY KEY,
                    categories TEXT NOT NULL,
                    max_days INTEGER,
                    months TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            self._conn.commit()

    def _row_to_sub(self, row) -> UserSubscription:
        chat_id, categories_json, max_days, months_json, updated_at = row
        return UserSubscription(
            chat_id=int(chat_id),
            categories=list(json.loads(categories_json)),
            max_days=int(max_days) if max_days is not None else None,
            months=[int(m) for m in json.loads(months_json)],
            updated_at=float(updated_at),
        )

    def get(self, chat_id: int) -> UserSubscription | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT chat_id, categories, max_days, months, updated_at "
                "FROM subscriptions WHERE chat_id = ?",
                (int(chat_id),),
            ).fetchone()
        return self._row_to_sub(row) if row else None

    def get_or_default(self, chat_id: int) -> UserSubscription:
        existing = self.get(chat_id)
        if existing is not None:
            return existing
        return UserSubscription(chat_id=int(chat_id), categories=[], max_days=30, months=[])

    def save(self, sub: UserSubscription) -> UserSubscription:
        sub.categories = sorted(set(sub.categories))
        sub.months = sorted({m for m in sub.months if 1 <= int(m) <= 12})
        sub.updated_at = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO subscriptions (chat_id, categories, max_days, months, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    categories = excluded.categories,
                    max_days = excluded.max_days,
                    months = excluded.months,
                    updated_at = excluded.updated_at
                """,
                (
                    int(sub.chat_id),
                    json.dumps(sub.categories),
                    sub.max_days,
                    json.dumps(sub.months),
                    sub.updated_at,
                ),
            )
            self._conn.commit()
        return sub

    def toggle_category(self, chat_id: int, category_key: str) -> UserSubscription:
        sub = self.get_or_default(chat_id)
        if category_key in sub.categories:
            sub.categories.remove(category_key)
        else:
            sub.categories.append(category_key)
        return self.save(sub)

    def set_max_days(self, chat_id: int, max_days: int | None) -> UserSubscription:
        sub = self.get_or_default(chat_id)
        sub.max_days = max_days
        return self.save(sub)

    def toggle_month(self, chat_id: int, month: int) -> UserSubscription:
        sub = self.get_or_default(chat_id)
        if month in sub.months:
            sub.months.remove(month)
        else:
            sub.months.append(month)
        return self.save(sub)

    def clear_months(self, chat_id: int) -> UserSubscription:
        sub = self.get_or_default(chat_id)
        sub.months = []
        return self.save(sub)

    def delete(self, chat_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM subscriptions WHERE chat_id = ?",
                (int(chat_id),),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def list_active(self) -> list[UserSubscription]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT chat_id, categories, max_days, months, updated_at FROM subscriptions"
            ).fetchall()
        subs = [self._row_to_sub(r) for r in rows]
        return [s for s in subs if s.categories]

    def count(self) -> int:
        return len(self.list_active())


def describe_timeframe(max_days: int | None) -> str:
    if max_days is None:
        return "Any date"
    return f"Within {max_days} days"


def describe_months(months: list[int]) -> str:
    if not months:
        return "All months"
    return ", ".join(MONTH_NAMES.get(m, str(m)) for m in sorted(months))
