"""Tests for recipe fields and the checked document (scraper/extract.py, scraper/schema.py).
No database needed."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from scraper.config import load_sites
from scraper.extract import make_document

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc)
WIKIBOOKS_URL = "https://en.wikibooks.org/wiki/Cookbook:Guacamole_I"


def wikibooks_doc():
    html = (FIXTURES / "wikibooks_guacamole.html").read_text(encoding="utf-8")
    return make_document(html, WIKIBOOKS_URL, "wikibooks", load_sites()["wikibooks"], NOW)


def page(body, jsonld=None):
    """A small hand-written page, optionally with a JSON-LD script."""
    script = ""
    if jsonld is not None:
        script = f'<script type="application/ld+json">{json.dumps(jsonld)}</script>'
    return f"<html><head>{script}</head><body>{body}</body></html>"


def make(html):
    return make_document(html, "https://example.com/r", "demo", {}, NOW)


def test_wikibooks_recipe_fields_come_from_its_blocks():
    doc = wikibooks_doc()
    assert doc.title == "Guacamole I"  # the heading says "Cookbook:Guacamole I"
    assert len(doc.recipe.ingredients) == 9
    assert doc.recipe.ingredients[:2] == ["4 avocados", "2 tablespoons pico de gallo"]
    assert doc.recipe.total_min == 10
    assert doc.recipe.extra == {"time": "10 minutes", "difficulty": "Easy"}
    assert doc.recipe.servings is None  # the page doesn't say: left empty, not guessed


def test_ingredients_in_a_table_one_line_per_row():
    html = page("""<h1>Bread</h1><h2>Ingredients</h2>
      <table><tr><th>Ingredient</th><th>Count</th><th>Weight</th></tr>
             <tr><td>Flour</td><td></td><td>250 g</td></tr>
             <tr><td>Eggs</td><td>2</td><td>100 g</td></tr></table>
      <h2>Procedure</h2><ol><li>Mix.</li></ol>""")
    assert make(html).recipe.ingredients == ["Flour, 250 g", "Eggs, 2, 100 g"]


def test_wikibooks_recipe_with_an_ingredient_table():
    # An unmodified copy of https://en.wikibooks.org/wiki/Cookbook:Banana_Bread_I
    html = (FIXTURES / "wikibooks_banana_bread.html").read_text(encoding="utf-8")
    url = "https://en.wikibooks.org/wiki/Cookbook:Banana_Bread_I"
    doc = make_document(html, url, "wikibooks", load_sites()["wikibooks"], NOW)
    assert doc.recipe.ingredients[:3] == [
        "White sugar, 1 cup, 200 g, 80%",  # the column-names row is left out
        "Butter, softened, ½ cup, 113 g, 45.4%",
        "Bananas (the riper the better), mashed, 3 ea., 243–456 g, 97.2-182.4%",
    ]
    assert doc.recipe.total_min == 60  # "1 hour"


def test_ingredients_under_sub_headings_stop_at_the_next_section():
    html = page("""<h1>Pie</h1><h2>Ingredients</h2>
      <h3>Pastry</h3><ul><li>Flour</li></ul><h3>Filling</h3><ul><li>Apples</li></ul>
      <h2>Procedure</h2><ul><li>Bake.</li></ul>""")
    assert make(html).recipe.ingredients == ["Flour", "Apples"]


def test_embedded_recipe_data_wins_over_the_blocks():
    # Shaped like a WordPress recipe page: the Recipe sits in an "@graph" list.
    jsonld = {"@context": "https://schema.org", "@graph": [
        {"@type": "WebPage", "name": "Not this"},
        {"@type": "Recipe", "name": "Lemon Pasta",
         "recipeIngredient": ["200 g spaghetti", "1 lemon &amp; its zest"],
         "recipeYield": ["4", "4 servings"],
         "prepTime": "PT10M", "cookTime": "PT1H20M", "totalTime": "PT1H30M",
         "recipeCategory": ["Main Course"], "recipeCuisine": "Italian",
         "keywords": "pasta, lemon, quick",
         "image": [{"@type": "ImageObject", "url": "https://example.com/pasta.jpg"}]},
    ]}
    html = page("<h1>Page heading</h1><h2>Ingredients</h2><ul><li>Not this</li></ul>", jsonld)
    doc = make(html)
    assert doc.title == "Lemon Pasta"
    assert doc.recipe.model_dump() == {
        "ingredients": ["200 g spaghetti", "1 lemon & its zest"],  # &amp; decoded
        "steps": [],  # no recipeInstructions in this page
        "servings": "4", "prep_min": 10, "cook_min": 80, "total_min": 90,
        "category": "Main Course", "cuisine": "Italian", "tags": ["pasta", "lemon", "quick"],
        "image_url": "https://example.com/pasta.jpg", "extra": {},
    }


def test_steps_from_embedded_data_plain_steps_and_sections():
    jsonld = {"@type": "Recipe", "name": "Pudding", "recipeIngredient": ["Chia seeds"],
              "recipeInstructions": [
                  {"@type": "HowToSection", "name": "For the pudding", "itemListElement": [
                      {"@type": "HowToStep", "text": "Stir the chia seeds &amp; milk."},
                      {"@type": "HowToStep", "name": "Chill overnight."}]},  # no "text"
                  {"@type": "HowToStep", "text": " Top with  fruit. "},
                  "Serve."]}
    assert make(page("<h1>Pudding</h1>", jsonld)).recipe.steps == [
        "Stir the chia seeds & milk.", "Chill overnight.", "Top with fruit.", "Serve."]


def test_escapes_missing_their_backslash_are_repaired():
    # As on Life & Lemons: the site wrote \u0022 (a ") without the backslash.
    jsonld = {"@type": "Recipe", "name": "Creamy Vegan u0022Chickenu0022 Fricassee",
              "recipeIngredient": ["Tofu u0026 mushrooms"]}
    doc = make(page("<h1>Fricassee</h1>", jsonld))
    assert doc.title == 'Creamy Vegan "Chicken" Fricassee'
    assert doc.recipe.ingredients == ["Tofu & mushrooms"]


def test_a_title_prefix_is_removed_only_where_the_site_sets_one():
    html = page("<h1>Cookbook:Pancakes</h1><h2>Ingredients</h2><ul><li>Flour</li></ul>")
    assert make(html).title == "Cookbook:Pancakes"  # no title_prefix
    site = {"title_prefix": "Cookbook:"}
    assert make_document(html, "https://example.com/r", "demo", site, NOW).title == "Pancakes"


def test_wikibooks_steps_come_from_the_procedure_section():
    steps = wikibooks_doc().recipe.steps
    assert len(steps) == 7
    assert steps[:2] == [
        "Halve and pit the avocados.",
        "Score the avocado flesh in a criss-cross pattern without cutting through the skin.",
    ]
    assert steps[-1] == "Garnish with a sprig of cilantro."  # stops before "Notes, tips, ..."
    html = (FIXTURES / "wikibooks_banana_bread.html").read_text(encoding="utf-8")
    url = "https://en.wikibooks.org/wiki/Cookbook:Banana_Bread_I"
    steps = make_document(html, url, "wikibooks", load_sites()["wikibooks"], NOW).recipe.steps
    assert (len(steps), steps[0]) == (5, "Preheat oven to 350°F (175°C).")


def test_steps_under_sub_headings_paragraphs_too_and_none_without_a_method_heading():
    html = page("""<h1>Pie</h1><h2>Ingredients</h2><ul><li>Flour</li></ul>
      <h2>Method</h2><p>Heat the oven.</p>
      <h3>Pastry</h3><ol><li>Rub in the butter.</li></ol>
      <h3>Filling</h3><ol><li>Slice the apples.</li></ol>
      <h2>Notes</h2><ul><li>Not a step.</li></ul>""")
    assert make(html).recipe.steps == ["Heat the oven.", "Rub in the butter.", "Slice the apples."]

    html = page("<h1>Toast</h1><h2>Ingredients</h2><ul><li>Bread</li></ul><p>Toast it.</p>")
    assert make(html).recipe.steps == []


def test_a_time_that_does_not_read_as_minutes_is_left_empty_and_kept_as_text():
    html = page("""<h1>Stew</h1><table><tr><th>Time</th><td>1½ hours</td></tr></table>
      <h2>Ingredients</h2><ul><li>Beef</li></ul>""")
    recipe = make(html).recipe
    assert recipe.total_min is None
    assert recipe.extra == {"time": "1½ hours"}


def test_a_page_without_ingredients_is_rejected_with_the_reason():
    html = page("<h1>Pancake</h1><p>Pancakes are flat cakes.</p>")  # an overview page
    with pytest.raises(ValidationError) as e:
        make(html)
    assert [err["loc"] for err in e.value.errors()] == [("recipe", "ingredients")]


# --- document type: recipe or reference (Wikibooks: by the Category:Recipes link) ---

def test_a_wikibooks_recipe_is_typed_recipe_and_keeps_its_recipe_fields():
    doc = wikibooks_doc()
    assert doc.doc_type == "recipe"
    assert doc.recipe.ingredients[0] == "4 avocados"


def test_a_wikibooks_ingredient_page_is_a_reference_and_passes_without_ingredients():
    # An unmodified copy of https://en.wikibooks.org/wiki/Cookbook:Flour
    html = (FIXTURES / "wikibooks_flour.html").read_text(encoding="utf-8")
    url = "https://en.wikibooks.org/wiki/Cookbook:Flour"
    doc = make_document(html, url, "wikibooks", load_sites()["wikibooks"], NOW)
    assert (doc.doc_type, doc.title, doc.recipe) == ("reference", "Flour", None)
    assert doc.blocks  # the page's content is kept


def test_a_wikibooks_recipe_without_ingredients_is_still_rejected():
    html = (FIXTURES / "wikibooks_guacamole.html").read_text(encoding="utf-8")
    html = html.replace('<h2 id="Ingredients">Ingredients', '<h2 id="Ingredients">Shopping')
    with pytest.raises(ValidationError) as e:
        make_document(html, WIKIBOOKS_URL, "wikibooks", load_sites()["wikibooks"], NOW)
    assert [err["loc"] for err in e.value.errors()] == [("recipe", "ingredients")]


def test_the_content_hash_changes_with_the_content_only():
    doc = wikibooks_doc()
    again = doc.model_copy(update={"scraped_at": datetime(2027, 1, 1, tzinfo=timezone.utc),
                                   "url": "https://en.wikibooks.org/wiki/Other"})
    assert again.content_hash == doc.content_hash  # same content: same hash

    recipe = doc.recipe.model_copy(update={"ingredients": ["5 avocados"]})
    edited = doc.model_copy(update={"recipe": recipe})
    assert edited.content_hash != doc.content_hash

    moved = doc.links[0].model_copy(update={"url": "https://en.wikibooks.org/wiki/Elsewhere"})
    relinked = doc.model_copy(update={"links": [moved, *doc.links[1:]]})
    assert relinked.content_hash != doc.content_hash  # a link pointing elsewhere is a change
