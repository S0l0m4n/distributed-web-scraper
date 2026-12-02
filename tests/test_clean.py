"""Tests for cleaning HTML into content blocks (scraper/clean.py). No database needed."""
from pathlib import Path

from scraper.clean import clean
from scraper.config import load_sites

FIXTURES = Path(__file__).parent / "fixtures"
RECIPE_URL = "https://en.wikibooks.org/wiki/Cookbook:Guacamole_I"


def recipe_blocks():
    # An unmodified copy of RECIPE_URL, cleaned with the Wikibooks settings in sites.yaml.
    html = (FIXTURES / "wikibooks_recipe.html").read_text(encoding="utf-8")
    return clean(html, RECIPE_URL, load_sites()["wikibooks"])


def block_after(blocks, heading):
    """The block that follows the heading with this text."""
    i = next(i for i, b in enumerate(blocks) if b["type"] == "heading" and b["text"] == heading)
    return blocks[i + 1]


def test_wikibooks_recipe_gives_its_title_then_its_sections_in_order():
    blocks = recipe_blocks()
    headings = [(b["level"], b["text"]) for b in blocks if b["type"] == "heading"]
    assert headings == [(1, "Cookbook:Guacamole I"), (2, "Ingredients"), (2, "Procedure"),
                        (2, "Notes, tips, and variations")]
    assert blocks[0]["type"] == "heading"  # the title comes first


def test_wikibooks_clutter_is_removed():
    text = str(recipe_blocks())
    assert "edit source" not in text               # section edit links
    assert "Equipment | Techniques" not in text    # the Cookbook navigation line
    assert ".mw-parser-output" not in text         # inline CSS
    assert "Privacy policy" not in text            # page footer
    assert "Main Page" not in text                 # side menu


def test_ingredients_and_steps_come_out_as_lists_in_page_order():
    blocks = recipe_blocks()
    ingredients = block_after(blocks, "Ingredients")
    assert (ingredients["type"], ingredients["ordered"]) == ("list", False)
    assert ingredients["items"][:3] == ["4 avocados", "2 tablespoons pico de gallo",
                                        "Juice of ½ lime"]
    steps = block_after(blocks, "Procedure")
    assert (steps["type"], steps["ordered"]) == ("list", True)
    assert steps["items"][0] == "Halve and pit the avocados."


def test_info_box_becomes_a_table_and_images_keep_alt_text_and_full_url():
    blocks = recipe_blocks()
    tables = [b["rows"] for b in blocks if b["type"] == "table"]
    # The difficulty is a picture: its alt text stands in for the missing cell text.
    assert tables == [[["Guacamole I"], ["Time", "10 minutes"], ["Difficulty", "Easy"]]]

    images = [b for b in blocks if b["type"] == "image"]
    assert [b["alt"] for b in images] == ["", "Easy"]  # the photo has no alt text
    # The page writes "//thumb.wikimedia.org/...": made absolute with the page's scheme.
    assert all(b["src"].startswith("https://thumb.wikimedia.org/") for b in images)


def test_small_page_nested_lists_empty_blocks_and_relative_images():
    html = """<html><body>
      <nav><ul><li>Home</li></ul></nav>
      <h2>Sauce</h2>
      <p>   </p>
      <p>Stir<br>gently <!-- not shown --></p>
      <ul><li>For the base:<ul><li>1 onion</li><li>2 tomatoes</li></ul></li><li>Salt</li></ul>
      <img src="/img/sauce.jpg" alt="The sauce">
      <script>track()</script>
    </body></html>"""
    assert clean(html, "https://example.com/recipes/sauce", {}) == [  # no settings: whole body
        {"type": "heading", "level": 2, "text": "Sauce"},
        {"type": "paragraph", "text": "Stir gently"},  # <br> separates, comment ignored
        {"type": "list", "ordered": False,
         "items": ["For the base:", "1 onion", "2 tomatoes", "Salt"]},  # nesting flattened
        {"type": "image", "alt": "The sauce", "src": "https://example.com/img/sauce.jpg"},
    ]


def test_page_without_the_content_area_gives_no_blocks():
    html = "<html><body><p>Something else</p></body></html>"
    assert clean(html, "https://example.com/", {"content": ".mw-parser-output"}) == []
