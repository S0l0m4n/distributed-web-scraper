"""Small formatting helpers shared by the views."""
from datetime import datetime
from urllib.parse import quote

from ui.safe import md

DASH = "—"  # a field the page didn't give


def when(iso):
    """An API time ("2026-12-03T12:02:11.5+00:00") as local time: "3 Dec 14:02".
    The ui container shares the laptop's /etc/localtime, so this is the laptop's clock."""
    if not iso:
        return DASH
    t = datetime.fromisoformat(iso).astimezone()
    return f"{t.day} {t:%b %H:%M}"


def minutes(value):
    return DASH if value is None else f"{value} min"


def link(url, text=None):
    """A Markdown link to a scraped URL. The address is percent-encoded so brackets and
    spaces in it can't break the link; the text is shown as plain text."""
    return f"[{md(text or url)}]({quote(url, safe=':/?&=#%+,;@~!$*')})"
