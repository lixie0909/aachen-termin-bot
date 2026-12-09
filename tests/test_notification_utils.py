from notification_utils import (
    DedupCache,
    escape_markdown_v2,
    parse_month_set,
    filter_message_by_months,
)


def test_escape_markdown_v2_escapes_reserved_chars():
    raw = "Team 1 (RWTH) [slot]."
    escaped = escape_markdown_v2(raw)
    assert escaped == r"Team 1 \(RWTH\) \[slot\]\."


def test_escape_markdown_v2_escapes_backslash_first():
    assert escape_markdown_v2("a\\b") == "a\\\\b"


def test_dedup_cache_blocks_duplicate_within_reminder_window():
    cache = DedupCache(reminder_seconds=60)
    assert cache.should_send("chat-a", "superc", "hello", now_ts=100.0) is True
    cache.mark_sent("chat-a", "superc", "hello", now_ts=100.0)
    assert cache.should_send("chat-a", "superc", "hello", now_ts=120.0) is False


def test_dedup_cache_allows_repeat_after_reminder_window():
    cache = DedupCache(reminder_seconds=60)
    assert cache.should_send("chat-a", "superc", "hello", now_ts=100.0) is True
    cache.mark_sent("chat-a", "superc", "hello", now_ts=100.0)
    assert cache.should_send("chat-a", "superc", "hello", now_ts=161.0) is True


def test_dedup_cache_sends_immediately_when_content_changes():
    cache = DedupCache(reminder_seconds=3600)
    cache.mark_sent("chat-a", "superc", "Mon, 01.12.2026", now_ts=100.0)
    assert cache.should_send("chat-a", "superc", "Mon, 01.12.2026", now_ts=120.0) is False
    assert cache.should_send("chat-a", "superc", "Tue, 02.12.2026", now_ts=120.0) is True


def test_dedup_cache_keeps_categories_independent():
    cache = DedupCache(reminder_seconds=3600)
    cache.mark_sent("chat-a", "superc", "hello", now_ts=100.0)
    assert cache.should_send("chat-a", "fh", "hello", now_ts=120.0) is True
    assert cache.should_send("chat-b", "superc", "hello", now_ts=120.0) is True


def test_parse_month_set_normalizes_month_numbers():
    assert parse_month_set("11,12, 1,13,0,foo") == {"01", "11", "12"}


def test_filter_message_by_months_blocks_specific_month():
    text = "New appointments are available now\nMontag, 30.11.2026\nDienstag, 02.12.2026"
    ok, filtered = filter_message_by_months(text, blocked_months={"12"})
    assert ok is True
    assert "30.11.2026" in filtered
    assert "02.12.2026" not in filtered


def test_filter_message_by_months_returns_false_if_all_dates_removed():
    text = "New appointments are available now\nDienstag, 02.12.2026"
    ok, _ = filter_message_by_months(text, blocked_months={"12"})
    assert ok is False
