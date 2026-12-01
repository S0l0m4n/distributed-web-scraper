"""Tests for URL normalization (scraper/urls.py). No database needed."""
from scraper.urls import normalize

WB = "https://en.wikibooks.org/wiki/Category:Recipes"


def test_relative_link_is_resolved_against_the_page():
    assert normalize("/wiki/Cookbook:Pancake", WB) == "https://en.wikibooks.org/wiki/Cookbook:Pancake"
    assert normalize("../b/", "https://x.com/a/c/") == "https://x.com/a/b/"


def test_scheme_and_host_are_lower_cased_and_default_port_dropped():
    assert normalize("HTTPS://Life-And-Lemons.COM:443/soup/") == "https://life-and-lemons.com/soup/"
    assert normalize("http://localhost:8000/x") == "http://localhost:8000/x"  # other ports kept


def test_fragment_is_dropped():
    assert normalize("https://x.com/soup/#comments") == "https://x.com/soup/"


def test_tracking_params_are_dropped_and_the_rest_sorted():
    assert (normalize("https://x.com/p?utm_source=fb&b=2&fbclid=abc&a=1")
            == "https://x.com/p?a=1&b=2")


def test_empty_path_becomes_slash_and_trailing_slashes_are_kept():
    assert normalize("https://x.com") == "https://x.com/"
    assert normalize("https://x.com/soup/") == "https://x.com/soup/"
    assert normalize("https://x.com/wiki/Soup") == "https://x.com/wiki/Soup"


def test_links_that_are_not_web_pages_give_none():
    assert normalize("mailto:someone@example.com") is None
    assert normalize("javascript:void(0)") is None
    assert normalize("tel:+441234", WB) is None


def test_wikibooks_next_page_link_is_rewritten_to_the_allowed_form():
    # The real "next page" link on Category:Recipes, as it appears in the HTML.
    href = ("/w/index.php?title=Category:Recipes&pagefrom=Baked+Chicken+with+Onions"
            "%2C+Sumac+and+Allspice+%28Musakhan%29%0ABaked+Chicken#mw-pages")
    assert normalize(href, WB) == (
        "https://en.wikibooks.org/wiki/Category:Recipes?pagefrom=Baked+Chicken+with+Onions"
        "%2C+Sumac+and+Allspice+%28Musakhan%29%0ABaked+Chicken")


def test_other_wikibooks_w_links_are_not_rewritten():
    # Edit and history pages must stay under /w/, so robots.txt keeps blocking them.
    edit = normalize("/w/index.php?title=Cookbook:Pancake&action=edit", WB)
    assert edit == "https://en.wikibooks.org/w/index.php?action=edit&title=Cookbook%3APancake"
