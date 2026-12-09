import hashlib
import re
import time


def escape_markdown_v2(text: str) -> str:
    """Escape Telegram MarkdownV2 reserved characters."""
    reserved_chars = r"_*[]()~`>#+-=|{}.!"
    # A literal backslash must be escaped before adding new backslashes.
    escaped = text.replace("\\", "\\\\")
    for ch in reserved_chars:
        escaped = escaped.replace(ch, f"\\{ch}")
    return escaped


class DedupCache:
    """Content-based dedup cache.

    A notification is sent when the message content for a (chat, category)
    pair changes.  The identical message is repeated at most once per
    ``reminder_seconds`` instead of every TTL window (the old behaviour
    spammed channels every three minutes).
    """

    def __init__(self, reminder_seconds: int, max_entries: int = 2000):
        self.reminder_seconds = reminder_seconds
        self.max_entries = max_entries
        self._last = {}  # (chat_id, category) -> (digest, timestamp)

    @staticmethod
    def _digest(message: str) -> str:
        return hashlib.sha256(message.encode("utf-8")).hexdigest()

    def should_send(
        self,
        chat_id: str,
        category: str,
        message: str,
        now_ts: float | None = None,
    ) -> bool:
        now = now_ts if now_ts is not None else time.time()
        key = (str(chat_id), str(category))
        last = self._last.get(key)
        if last is None:
            return True
        digest, last_ts = last
        if digest != self._digest(message):
            return True
        return now - last_ts >= self.reminder_seconds

    def mark_sent(
        self,
        chat_id: str,
        category: str,
        message: str,
        now_ts: float | None = None,
    ) -> None:
        now = now_ts if now_ts is not None else time.time()
        self._last[(str(chat_id), str(category))] = (self._digest(message), now)
        if len(self._last) > self.max_entries:
            oldest = sorted(self._last.items(), key=lambda item: item[1][1])
            for key, _ in oldest[: len(self._last) - self.max_entries]:
                del self._last[key]


def parse_month_set(raw_value: str | None) -> set[str]:
    """
    Parse comma-separated months into a normalized two-digit month set.
    Example: "11,12, 1" -> {"01", "11", "12"}
    """
    if not raw_value:
        return set()

    months = set()
    for part in raw_value.split(","):
        token = part.strip()
        if not token:
            continue
        if token.isdigit():
            month_num = int(token)
            if 1 <= month_num <= 12:
                months.add(f"{month_num:02d}")
    return months


def filter_message_by_months(
    message: str,
    allowed_months: set[str] | None = None,
    blocked_months: set[str] | None = None,
) -> tuple[bool, str]:
    """
    Filter date lines in a message using dd.mm.yyyy month values.

    - If no date line is found, message is returned unchanged.
    - If date lines exist but all are filtered out, returns (False, original_message).
    """
    allowed = allowed_months or set()
    blocked = blocked_months or set()
    date_regex = re.compile(r"\b\d{2}\.(\d{2})\.\d{4}\b")

    lines = message.splitlines()
    kept_lines = []
    date_line_found = False
    kept_date_line_count = 0

    for line in lines:
        match = date_regex.search(line)
        if not match:
            kept_lines.append(line)
            continue

        date_line_found = True
        month = match.group(1)
        if allowed and month not in allowed:
            continue
        if blocked and month in blocked:
            continue

        kept_lines.append(line)
        kept_date_line_count += 1

    if not date_line_found:
        return True, message

    if kept_date_line_count == 0:
        return False, message

    return True, "\n".join(kept_lines)

