"""What to do with a fetch result, and how long to wait before trying again.

Pure functions: no database, no network. The worker calls them; queue.retry()
stores the wait on the job as its run_after time.
"""
import random
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

BASE_DELAY = 5  # seconds before the first retry; doubles with each failed attempt
MAX_DELAY = 300  # our own backoff never waits longer than this
JITTER = 1.0  # up to this many random seconds added, so retries don't all fire together


def outcome(status_code):
    """What a fetch with this HTTP status code means for its job:

    'done'    2xx: keep the page
    'removed' 404 or 410: the page is gone
    'retry'   429 (too many requests) or 5xx (server trouble): try again later
    'dead'    anything else (403, 401, ...): retrying won't help
    """
    if 200 <= status_code < 300:
        return "done"
    if status_code in (404, 410):
        return "removed"
    if status_code == 429 or 500 <= status_code < 600:
        return "retry"
    return "dead"


def retry_delay(attempt, retry_after=None):
    """Seconds to wait before trying again, after `attempt` tries have failed.

    retry_after: the response's Retry-After header, if any. If it can be read, it wins:
    the site told us how long to wait. Otherwise back off: 5, 10, 20, 40 s ... up to
    MAX_DELAY, plus jitter.
    """
    told = parse_retry_after(retry_after)
    if told is not None:
        return told
    return min(MAX_DELAY, BASE_DELAY * 2 ** (attempt - 1)) + random.uniform(0, JITTER)


def parse_retry_after(value, now=None):
    """Seconds to wait from a Retry-After header, or None if missing or unreadable.

    The header is either a number of seconds ("120") or a date
    ("Wed, 02 Dec 2026 14:00:30 GMT"). A date in the past means 0.
    now: the current time (tests pass a fixed one).
    """
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:  # a date without a zone is taken as UTC, as HTTP dates are
        when = when.replace(tzinfo=timezone.utc)
    now = now or datetime.now(timezone.utc)
    return max(0.0, (when - now).total_seconds())
