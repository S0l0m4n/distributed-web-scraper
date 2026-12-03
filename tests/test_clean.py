"""Tests for cleaning HTML into content blocks (scraper/clean.py). No database needed."""
from pathlib import Path

from scraper.clean import clean, content_links
from scraper.config import load_sites

FIXTURES = Path(__file__).parent / "fixtures"
RECIPE_URL = "https://en.wikibooks.org/wiki/Cookbook:Guacamole_I"


def recipe_blocks():
    # An unmodified copy of RECIPE_URL, cleaned with the Wikibooks settings in sites.yaml.
    html = (FIXTURES / "wikibooks_guacamole.html").read_text(encoding="utf-8")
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
    tables = [(b["header"], b["rows"]) for b in blocks if b["type"] == "table"]
    # The title across the top is a caption, not column names: no header.
    # The difficulty is a picture: its alt text stands in for the missing cell text.
    assert tables == [(None, [["Guacamole I"], ["Time", "10 minutes"], ["Difficulty", "Easy"]])]

    images = [b for b in blocks if b["type"] == "image"]
    assert [b["alt"] for b in images] == ["", "Easy"]  # the photo has no alt text
    # The page writes "//thumb.wikimedia.org/...": made absolute with the page's scheme.
    assert all(b["src"].startswith("https://thumb.wikimedia.org/") for b in images)


def test_a_first_row_of_header_cells_becomes_the_column_names():
    # An unmodified copy of https://en.wikibooks.org/wiki/Cookbook:Banana_Bread_I
    html = (FIXTURES / "wikibooks_banana_bread.html").read_text(encoding="utf-8")
    url = "https://en.wikibooks.org/wiki/Cookbook:Banana_Bread_I"
    info_box, ingredients = [b for b in clean(html, url, load_sites()["wikibooks"])
                             if b["type"] == "table"]
    assert info_box["header"] is None  # its title row is a caption, not column names
    assert ingredients["header"] == ["Ingredient", "Count", "Volume", "Weight",
                                     "Baker's % (optional)"]
    assert ingredients["rows"][0] == ["White sugar", "", "1 cup", "200 g", "80%"]

    # A table with no header cells at all keeps every row as data.
    plain = "<table><tr><td>Flour</td><td>250 g</td></tr><tr><td>Eggs</td><td>2</td></tr></table>"
    assert clean(plain, "https://example.com/", {}) == [
        {"type": "table", "header": None, "rows": [["Flour", "250 g"], ["Eggs", "2"]]}]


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


def test_wikibooks_recipe_links_in_page_order_with_their_text():
    html = (FIXTURES / "wikibooks_guacamole.html").read_text(encoding="utf-8")
    links = content_links(html, RECIPE_URL, load_sites()["wikibooks"])
    wiki = "https://en.wikibooks.org/wiki/"
    avocado = links.index((wiki + "Cookbook:Avocado", "avocados"))
    pico = links.index((wiki + "Cookbook:Pico_de_Gallo", "pico de gallo"))
    assert avocado < pico  # the order of the ingredients list
    # Linked twice, in the intro and in the ingredients: both kept.
    assert links.count((wiki + "Cookbook:Garlic", "garlic")) == 2
    urls = [url for url, _ in links]
    assert wiki + "Cookbook:Equipment" not in urls       # the navigation line
    assert not any("section=" in url for url in urls)   # the section edit links
    assert len(links) == 29


def test_links_skip_jumps_within_the_page_and_unusable_targets():
    html = """<body>
      <nav><a href="/">Home</a></nav>
      <p><a href="#method">Skip to method</a> <a href="mailto:me@example.com">Mail</a>
         <a href="/recipes/salsa">salsa</a> and more <a href="/recipes/salsa">Salsa</a></p>
    </body>"""
    assert content_links(html, "https://example.com/recipes/nachos", {}) == [
        ("https://example.com/recipes/salsa", "salsa"),
        ("https://example.com/recipes/salsa", "Salsa"),
    ]


def test_life_and_lemons_settings_keep_the_post_and_drop_the_recipe_card_clutter():
    # Hand-written in the shape of a Life & Lemons post: their pages may not be copied
    # into this repo (docs/compliance/terms.md).
    html = """<html><body>
      <nav><ul><li>Recipes</li></ul></nav>
      <article><section class="entry-body">
        <h1 class="entry-title">Lemon Pasta</h1>
        <div class="entry-content">
          <p>A quick weeknight pasta.</p>
          <div class="recipe-card-image"><figure><img src="/img/lemon-pasta.jpg" alt="Lemon Pasta">
            <figcaption><div><a class="btn-pinit-link no-print">Pin</a></div>
              <div><a class="btn-print-link no-print">Print</a></div></figcaption></figure></div>
          <div class="recipe-card-details"><div class="detail-item">
            <span class="detail-item-label">Servings</span><p class="detail-item-value">4</p>
          </div></div>
          <h3>Ingredients</h3><ul><li>200 g spaghetti</li><li>1 lemon</li></ul>
        </div>
      </section></article>
      <aside><p>Subscribe!</p></aside>
    </body></html>"""
    url = "https://life-and-lemons.com/lemon-pasta/"
    assert clean(html, url, load_sites()["life-and-lemons"]) == [
        {"type": "heading", "level": 1, "text": "Lemon Pasta"},
        {"type": "paragraph", "text": "A quick weeknight pasta."},
        {"type": "image", "alt": "Lemon Pasta",
         "src": "https://life-and-lemons.com/img/lemon-pasta.jpg"},  # its "Pin Print" caption: gone
        {"type": "heading", "level": 3, "text": "Ingredients"},
        {"type": "list", "ordered": False, "items": ["200 g spaghetti", "1 lemon"]},
    ]
