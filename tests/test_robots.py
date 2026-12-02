"""Tests for robots.txt checks (scraper/robots.py).

No network: the download is replaced by a stand-in (pytest's monkeypatch) that serves
the robots.txt copies saved in docs/compliance/, or a chosen status code.
"""
from pathlib import Path

import pytest

from scraper import robots

COMPLIANCE = Path(__file__).parent.parent / "docs" / "compliance"


def saved(site):
    """Text of the newest saved robots.txt copy of a site."""
    return sorted(COMPLIANCE.glob(f"{site}_robots_*.txt"))[-1].read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def empty_cache():
    """Every test starts with no cached rules."""
    robots._cache.clear()


def serve(monkeypatch, status, text=""):
    """Make robots.txt downloads return (status, text). Returns the list of hosts asked."""
    calls = []

    def fake_fetch(root):
        calls.append(root)
        return status, text

    monkeypatch.setattr(robots, "fetch_robots", fake_fetch)
    return calls


def test_wikibooks_rules(monkeypatch):
    serve(monkeypatch, 200, saved("wikibooks"))
    wb = "https://en.wikibooks.org"
    assert robots.allowed(wb + "/wiki/Cookbook:Pancake")
    # Our rewritten pagination link is allowed; the form Wikibooks links to is not.
    assert robots.allowed(wb + "/wiki/Category:Recipes?pagefrom=Baked+Chicken")
    assert not robots.allowed(wb + "/w/index.php?pagefrom=Baked+Chicken&title=Category%3ARecipes")
    assert not robots.allowed(wb + "/w/index.php?action=edit&title=Cookbook%3APancake")
    assert not robots.allowed(wb + "/wiki/Special:Random")


def test_life_and_lemons_rules(monkeypatch):
    serve(monkeypatch, 200, saved("life-and-lemons"))
    ll = "https://life-and-lemons.com"
    assert robots.allowed(ll + "/roasted-cauliflower-soup/")
    assert not robots.allowed(ll + "/wp-admin/")


def test_rules_are_downloaded_once_an_hour_per_host(monkeypatch):
    calls = serve(monkeypatch, 200, "User-agent: *\nDisallow: /private/\n")
    now = [1000.0]  # a fake clock we can move forward
    monkeypatch.setattr(robots, "clock", lambda: now[0])

    assert robots.allowed("https://x.com/a")
    assert not robots.allowed("https://x.com/private/b")
    assert calls == ["https://x.com"]  # the second check used the cached rules

    now[0] += 3599
    robots.allowed("https://x.com/a")
    assert len(calls) == 1  # still fresh
    now[0] += 1
    robots.allowed("https://x.com/a")
    assert len(calls) == 2  # an hour old: downloaded again

    robots.allowed("https://y.com/a")
    assert calls[-1] == "https://y.com"  # another host has its own rules


def test_no_robots_txt_means_everything_is_allowed(monkeypatch):
    serve(monkeypatch, 404)
    assert robots.allowed("https://x.com/anything")


def test_server_error_means_fetch_nothing_and_ask_again_next_time(monkeypatch):
    calls = serve(monkeypatch, 503)
    with pytest.raises(robots.RobotsUnavailable):
        robots.allowed("https://x.com/a")
    with pytest.raises(robots.RobotsUnavailable):
        robots.allowed("https://x.com/a")
    assert len(calls) == 2  # a failure isn't cached
