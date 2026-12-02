"""Tests for fetch outcomes and retry waits (scraper/retries.py). No database, no network."""
from datetime import datetime, timezone

from scraper.retries import outcome, parse_retry_after, retry_delay


def test_status_codes_decide_what_happens_to_the_job():
    assert [outcome(c) for c in (200, 404, 410, 429, 500, 503, 403, 401)] == [
        "done", "removed", "removed", "retry", "retry", "retry", "dead", "dead"]


def test_backoff_doubles_with_each_attempt_up_to_a_cap():
    # 5, 10, 20, 40 s ... capped at 300 s, each plus 0-1 s of jitter.
    for attempt, base in [(1, 5), (2, 10), (3, 20), (4, 40), (20, 300)]:
        assert base <= retry_delay(attempt) <= base + 1


def test_retry_after_in_seconds_wins_over_backoff():
    assert retry_delay(1, "120") == 120


def test_retry_after_as_a_date():
    now = datetime(2026, 12, 2, 14, 0, 0, tzinfo=timezone.utc)
    assert parse_retry_after("Wed, 02 Dec 2026 14:00:30 GMT", now) == 30
    assert parse_retry_after("Wed, 02 Dec 2026 13:59:00 GMT", now) == 0  # already past


def test_an_unreadable_retry_after_falls_back_to_backoff():
    for header in (None, "", "soon"):
        assert 5 <= retry_delay(1, header) <= 6
