"""robots.txt: may we fetch this URL?

Each site publishes its rules for bots at /robots.txt (e.g. Wikibooks: "Disallow: /w/").
We download that file ourselves with requests, so the request carries our User-Agent
and a timeout, and use Python's built-in urllib.robotparser only to interpret it.

Each worker keeps every host's rules in memory for an hour (CACHE_SECONDS), then
downloads them again. A killed worker loses only this cache, so workers stay stateless.
"""
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests

from scraper.config import USER_AGENT

CACHE_SECONDS = 3600
clock = time.monotonic  # seconds that only count up; tests replace this to fake time passing
_cache = {}  # "https://host" -> (parser, time fetched)


class RobotsUnavailable(Exception):
    """robots.txt couldn't be read (server error or network error): don't fetch, retry later."""


def allowed(url):
    """True if the site's robots.txt lets our User-Agent fetch this URL.

    Raises RobotsUnavailable if the rules can't be read right now.
    """
    parts = urlsplit(url)
    root = f"{parts.scheme}://{parts.netloc}"
    cached = _cache.get(root)
    if cached is None or clock() - cached[1] >= CACHE_SECONDS:
        status, text = fetch_robots(root)
        cached = (rules_from(status, text), clock())
        _cache[root] = cached
    return cached[0].can_fetch(USER_AGENT, url)


def fetch_robots(root):
    """Download root/robots.txt. Returns (status code, text)."""
    try:
        resp = requests.get(root + "/robots.txt", headers={"User-Agent": USER_AGENT}, timeout=10)
    except requests.RequestException as e:
        raise RobotsUnavailable(f"robots.txt: {e}") from e
    return resp.status_code, resp.text


def rules_from(status, text):
    """Build the rules from the robots.txt response, as the standard (RFC 9309) says:
    200 = these rules; 4xx = the site has no rules, everything is allowed;
    5xx = unknown, so fetch nothing for now.
    """
    rules = RobotFileParser()
    if status == 200:
        rules.parse(text.splitlines())
    elif 400 <= status < 500:
        rules.allow_all = True
    else:
        raise RobotsUnavailable(f"robots.txt returned {status}")
    return rules
