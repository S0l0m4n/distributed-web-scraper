"""Tests for finding and classifying links (scraper/links.py). No database needed."""
from pathlib import Path

from scraper.config import load_sites
from scraper.links import canonical_url, extract_links, is_document, link_kind

FIXTURES = Path(__file__).parent / "fixtures"

DEMO = {
    "start_urls": ["https://example.com/list"],
    "follow": [r"^https://example\.com/recipe/"],
    "pagination": [r"^https://example\.com/list\?page="],
    "exclude": [r"/print/$"],
}


def test_extract_links_resolves_normalizes_and_drops_repeats():
    html = """
      <a href="/recipe/soup/">Soup</a>
      <a href="https://EXAMPLE.com/recipe/soup/#method">Soup again</a>
      <a href="?page=2">Next</a>
      <a href="mailto:me@example.com">Mail</a>
      <a>No href</a>
    """
    assert extract_links(html, "https://example.com/list") == [
        "https://example.com/recipe/soup/",
        "https://example.com/list?page=2",
    ]


def test_link_kind_applies_domain_patterns_and_exclude():
    assert link_kind("https://example.com/recipe/soup/", DEMO) == "content"
    assert link_kind("https://example.com/list?page=2", DEMO) == "pagination"
    assert link_kind("https://example.com/about/", DEMO) is None        # matches no pattern
    assert link_kind("https://example.com/recipe/soup/print/", DEMO) is None  # excluded
    assert link_kind("https://other.com/recipe/soup/", DEMO) is None    # other domain


def test_real_wikibooks_category_page_yields_recipes_and_one_next_page():
    # A copy of https://en.wikibooks.org/wiki/Category:Recipes saved on 1 Dec 2026.
    html = (FIXTURES / "wikibooks_category_recipes.html").read_text(encoding="utf-8")
    links = extract_links(html, "https://en.wikibooks.org/wiki/Category:Recipes")
    wikibooks = load_sites()["wikibooks"]
    kinds = {u: link_kind(u, wikibooks) for u in links}

    pagination = [u for u, k in kinds.items() if k == "pagination"]
    content = [u for u, k in kinds.items() if k == "content"]

    # The "next page" link, rewritten from /w/index.php to the form robots.txt allows.
    assert pagination == [
        "https://en.wikibooks.org/wiki/Category:Recipes?pagefrom=Baked+Chicken+with+Onions"
        "%2C+Sumac+and+Allspice+%28Musakhan%29%0ABaked+Chicken+with+Onions%2C+Sumac+and"
        "+Allspice+%28Musakhan%29"
    ]
    # The recipes, and nothing else: navigation pages like Table_of_Contents are excluded.
    assert len(content) == 195
    assert all(u.startswith("https://en.wikibooks.org/wiki/Cookbook:") for u in content)
    assert "https://en.wikibooks.org/wiki/Cookbook:1-2-3-4_Cake" in content
    assert "https://en.wikibooks.org/wiki/Cookbook:Table_of_Contents" not in content


def test_only_recipe_pages_are_documents():
    wikibooks = load_sites()["wikibooks"]
    assert is_document("https://en.wikibooks.org/wiki/Cookbook:Guacamole_I", wikibooks)
    assert not is_document("https://en.wikibooks.org/wiki/Category:Recipes", wikibooks)
    assert not is_document(
        "https://en.wikibooks.org/wiki/Category:Recipes?pagefrom=Baked", wikibooks)
    assert not is_document("https://example.com/recipe/soup/", DEMO)  # no documents key


def test_life_and_lemons_posts_list_pages_and_site_pages():
    site = load_sites()["life-and-lemons"]
    post = "https://life-and-lemons.com/watermelon-feta-salad/"
    assert link_kind(post, site) == "content" and is_document(post, site)
    page = "https://life-and-lemons.com/category/recipes/page/2/"
    assert link_kind(page, site) == "pagination" and not is_document(page, site)
    for url in ["https://life-and-lemons.com/category/recipes/page/1/",  # the start URL again
                "https://life-and-lemons.com/category/recipes/breakfast/",
                "https://life-and-lemons.com/",
                "https://life-and-lemons.com/about/",
                "https://www.instagram.com/life_and_lemons_foodblog/"]:
        assert link_kind(url, site) is None, url


def test_canonical_url_is_normalized_and_none_without_one():
    html = '<head><link rel="canonical" href="https://en.wikibooks.org/wiki/Cookbook:Sugar#Source">'
    base = "https://en.wikibooks.org/wiki/Cookbook:Palm_Sugar"
    assert canonical_url(html, base) == "https://en.wikibooks.org/wiki/Cookbook:Sugar"
    assert canonical_url("<head><title>No link</title></head>", base) is None
