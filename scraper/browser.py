"""Fetch a page with headless Chromium, for sites whose pages are drawn by JavaScript
(render: browser in sites.yaml).

A plain HTTP request gets such a page before its script has run: an empty shell with no
recipe and no links. Here a real browser loads the page, runs its scripts, waits until it
stops making requests, and we take the finished HTML.

One browser per worker process, started the first time it's needed and reused; each page
gets its own tab. Requests to other hosts (images, trackers) are blocked: we only want the
page and its own data, and never to call a host the scrape didn't choose.
"""
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright
from requests.structures import CaseInsensitiveDict

from scraper.config import USER_AGENT

TIMEOUT_S = 10  # the same as a plain request's timeout

_browser = None


class BrowserError(Exception):
    """The page couldn't be loaded (timeout, connection refused, browser crash): temporary."""


class Rendered:
    """The parts of a `requests` response the worker reads, for a page drawn by a browser."""

    def __init__(self, status_code, headers, text, url):
        self.status_code = status_code
        self.headers = CaseInsensitiveDict(headers)  # as with requests: any letter case
        self.text = text
        self.url = url


def browser():
    global _browser
    if _browser is None:
        _browser = sync_playwright().start().chromium.launch()
    return _browser


def fetch_rendered(url):
    """Load `url` in a browser tab and return a Rendered page. Raises BrowserError."""
    global _browser
    host = urlsplit(url).netloc
    try:
        page = browser().new_page(user_agent=USER_AGENT)
    except PlaywrightError as e:
        _browser = None  # the browser is gone: start a new one next time
        raise BrowserError(str(e)) from e
    try:
        page.route("**/*", lambda route: route.continue_()
                   if urlsplit(route.request.url).netloc == host else route.abort())
        resp = page.goto(url, wait_until="networkidle", timeout=TIMEOUT_S * 1000)
        if resp is None:
            raise BrowserError("no response")
        return Rendered(resp.status, resp.headers, page.content(), page.url)
    except PlaywrightError as e:
        raise BrowserError(str(e)) from e
    finally:
        page.close()
