"""Links on a page: find them in the HTML, and decide which ones to queue.

HTML is parsed with BeautifulSoup on top of lxml (a fast HTML parser): it turns
the page text into a tree of elements we can search. Never regex on HTML.
"""
import re
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from scraper.urls import normalize


def extract_links(html, base_url):
    """Return the normalized URLs of every <a href> on the page, in page order, no repeats.

    base_url: the URL the page was fetched from, to resolve relative links.
    """
    soup = BeautifulSoup(html, "lxml")
    seen = {}  # a dict keeps insertion order, so this de-duplicates without reordering
    for a in soup.find_all("a", href=True):
        url = normalize(a["href"], base_url)
        if url:
            seen[url] = None
    return list(seen)


def canonical_url(html, base_url):
    """The page's own name for itself, from <link rel="canonical" href="...">, normalized
    (so a "#Section" is dropped), or None if the page doesn't give one.

    A MediaWiki redirect (Cookbook:Agar_jelly) answers HTTP 200 at its own URL with the
    target page's content; only this link names the real page (Cookbook:Agar_Jelly)."""
    tag = BeautifulSoup(html, "lxml").find("link", rel="canonical", href=True)
    return normalize(tag["href"], base_url) if tag else None


def link_kind(url, site):
    """Classify a link using the site's settings from sites.yaml.

    Returns "pagination" (keeps the parent's depth), "content" (depth + 1),
    or None (don't queue it).
    """
    allowed_hosts = {urlsplit(u).netloc for u in site["start_urls"]}
    if urlsplit(url).netloc not in allowed_hosts:
        return None  # the domain limit: never leave the site
    if matches(url, site.get("exclude")):
        return None
    if matches(url, site.get("pagination")):
        return "pagination"
    if matches(url, site.get("follow")):
        return "content"
    return None


def is_document(url, site):
    """Is this URL a document (cleaned, versioned, searchable)? Per the site's
    `documents` patterns in sites.yaml. List pages, and sites without the key, aren't."""
    return matches(url, site.get("documents"))


def matches(url, patterns):
    return any(re.search(p, url) for p in patterns or [])
