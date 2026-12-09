"""Recipe fields from a page, and the checked document (scraper/schema.py) built from it.

Two sources, tried in order:
1. Embedded recipe data (JSON-LD): a <script type="application/ld+json"> holding a
   schema.org Recipe, written by the site for search engines. Plain JSON parsing.
2. Otherwise the page's content blocks (scraper/clean.py): the list after an
   "Ingredients" heading, the steps after a "Procedure" (or "Method" ...) heading, and
   label/value table rows such as "Time | 10 minutes".
Missing data stays empty, never guessed.
"""
import html as html_lib
import json
import re

from bs4 import BeautifulSoup

from scraper.clean import clean, content_links
from scraper.schema import Document

# Label/value table rows we understand, by lower-case label.
SERVINGS_LABELS = {"servings", "serves", "yield"}
TIME_LABELS = {"time", "total time"}
EXTRA_LABELS = {"difficulty"}
# Headings that start the method section, by lower-case start ("Procedure (brief)").
STEPS_HEADINGS = ("procedure", "method", "directions", "instructions", "preparation", "steps")
# Some sites write \u0022 in their JSON without the backslash, so a title reads
# 'Creamy Vegan u0022Chickenu0022 Fricassee'. Only the characters such sites escape.
STRAY_ESCAPE = re.compile(r"u00(22|26|27|3[cC]|3[eE])")


def make_document(html, url, site_name, site, scraped_at):
    """Clean the page, find its recipe fields and links, and check the result.

    site_name: the site's name in sites.yaml; site: its settings.
    Returns a Document. Raises pydantic.ValidationError, naming each failing field,
    if the page doesn't fit (no title, no content, no ingredients ...).
    """
    blocks = clean(html, url, site)
    doc_type = page_type(html, site)
    data = jsonld_recipe(html)
    if doc_type == "reference":
        recipe, title = None, None  # no recipe fields to look for
    elif data is not None:
        recipe, title = recipe_from_jsonld(data), text(data.get("name"))
    else:
        recipe, title = recipe_from_blocks(blocks), None
    if not title:  # the page's first top-level heading
        title = next((b["text"] for b in blocks
                      if b["type"] == "heading" and b["level"] == 1), "")
    title = title.removeprefix(site.get("title_prefix", "")).strip()
    links = [{"url": u, "text": t} for u, t in content_links(html, url, site)]
    return Document(url=url, site=site_name, title=title, doc_type=doc_type, blocks=blocks,
                    recipe=recipe, links=links, scraped_at=scraped_at)


def page_type(html, site):
    """"recipe" or "reference". A site with a recipe_marker (a CSS selector, sites.yaml)
    has recipes only where the marker matches the whole page; every other page of it is a
    reference. A site without one has recipes only."""
    marker = site.get("recipe_marker")
    if marker is None or BeautifulSoup(html, "lxml").select_one(marker) is not None:
        return "recipe"
    return "reference"


def rejection_reason(error):
    """A pydantic.ValidationError as one line, e.g.
    "recipe.ingredients: List should have at least 1 item after validation, not 0"."""
    return "; ".join(f"{'.'.join(str(part) for part in e['loc'])}: {e['msg']}"
                     for e in error.errors())


# --- 1. embedded recipe data (JSON-LD) ---

def jsonld_recipe(html):
    """The first schema.org Recipe object in the page's JSON-LD scripts, or None."""
    soup = BeautifulSoup(html, "lxml")
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except ValueError:
            continue  # broken JSON in one script: try the next
        found = find_recipe(data)
        if found is not None:
            return found
    return None


def find_recipe(data):
    """Search a JSON-LD value for an object whose @type is (or includes) Recipe.
    Sites often wrap it in a list, or in an "@graph" list of objects."""
    if isinstance(data, list):
        return next((r for r in map(find_recipe, data) if r is not None), None)
    if not isinstance(data, dict):
        return None
    if "Recipe" in as_list(data.get("@type")):
        return data
    return find_recipe(data.get("@graph", []))


def recipe_from_jsonld(data):
    """Our recipe fields from a schema.org Recipe object."""
    servings = [text(y) for y in as_list(data.get("recipeYield")) if text(y)]
    return {
        "ingredients": texts(data.get("recipeIngredient")),
        "steps": jsonld_steps(data.get("recipeInstructions")),
        "servings": servings[0] if servings else None,  # ["4", "4 servings"]: the first
        "prep_min": iso_minutes(data.get("prepTime")),
        "cook_min": iso_minutes(data.get("cookTime")),
        "total_min": iso_minutes(data.get("totalTime")),
        "category": ", ".join(texts(data.get("recipeCategory"))) or None,
        "cuisine": ", ".join(texts(data.get("recipeCuisine"))) or None,
        "tags": keywords(data.get("keywords")),
        "image_url": image_url(data.get("image")),
    }


def iso_minutes(value):
    """Minutes from an ISO 8601 duration such as "PT1H30M" (90), or None."""
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:\d+(?:\.\d+)?S)?)?",
                     text(value))
    if not m or not any(m.groups()):
        return None
    days, hours, minutes = (int(g or 0) for g in m.groups())
    return days * 24 * 60 + hours * 60 + minutes


def jsonld_steps(value):
    """Step texts from recipeInstructions: plain strings, HowToStep objects, or
    HowToSection objects ("For the sauce") holding steps; sections are flattened."""
    steps = []
    for item in as_list(value):
        if not isinstance(item, dict):
            steps += texts(item)
        elif "HowToSection" in as_list(item.get("@type")):
            steps += jsonld_steps(item.get("itemListElement"))
        else:
            steps += texts(item.get("text") or item.get("name"))
    return steps


def keywords(value):
    """Tags from "a, b, c" or ["a", "b"]."""
    return [t for k in texts(value) for t in (s.strip() for s in k.split(",")) if t]


def image_url(value):
    """The first image URL: the value may be a URL, a list, or {"url": ...} objects."""
    for item in as_list(value):
        url = text(item.get("url") if isinstance(item, dict) else item)
        if url:
            return url
    return None


# --- 2. content blocks ---

def recipe_from_blocks(blocks):
    """Our recipe fields from the content blocks."""
    recipe = {"ingredients": ingredients_from_blocks(blocks),
              "steps": steps_from_blocks(blocks), "extra": {}}
    for row in (r for b in blocks if b["type"] == "table" for r in b["rows"]):
        if len(row) != 2:
            continue  # label/value rows only
        label, value = row[0].lower(), row[1]
        if label in TIME_LABELS:
            recipe["total_min"] = text_minutes(value)
            recipe["extra"]["time"] = value  # kept as written, even if it reads as minutes
        elif label in SERVINGS_LABELS:
            recipe["servings"] = value
        elif label in EXTRA_LABELS:
            recipe["extra"][label] = value
    return recipe


def section(blocks, starts):
    """The blocks under the first heading whose lower-case text starts with one of
    `starts`, up to the next heading of the same or a higher level. Sub-headings
    ("For the sauce") are passed over."""
    found, level = [], None
    for b in blocks:
        if b["type"] == "heading":
            if level is not None and b["level"] <= level:
                break  # the next section: done
            if level is None and b["text"].lower().startswith(starts):
                level = b["level"]
        elif level is not None:
            found.append(b)
    return found


def ingredients_from_blocks(blocks):
    """Every list item (or table row) in the "Ingredients" section."""
    lines = []
    for b in section(blocks, ("ingredient",)):
        if b["type"] == "list":
            lines.extend(b["items"])
        elif b["type"] == "table":
            for row in b["rows"]:  # data rows only: the column names are in b["header"]
                line = ", ".join(cell for cell in row if cell)
                if line:
                    lines.append(line)
    return lines


def steps_from_blocks(blocks):
    """Every list item and paragraph in the method section ("Procedure", "Method" ...),
    in page order."""
    steps = []
    for b in section(blocks, STEPS_HEADINGS):
        if b["type"] == "list":
            steps.extend(b["items"])
        elif b["type"] == "paragraph":
            steps.append(b["text"])
    return steps


def text_minutes(value):
    """Minutes from plain text such as "10 minutes", "1 hour" or "1 hr 30 mins".
    None for anything else ("1½ hours", "30-40 minutes", "overnight")."""
    m = re.fullmatch(r"\s*(?:(\d+)\s*(?:hours?|hrs?)\b)?\s*(?:(\d+)\s*(?:minutes?|mins?)\b)?\s*",
                     value.lower())
    if not m or not any(m.groups()):
        return None
    hours, minutes = (int(g or 0) for g in m.groups())
    return hours * 60 + minutes


# --- small helpers ---

def as_list(value):
    """value as a list: [] for None, [value] for a single value."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def text(value):
    """A JSON value as clean text: HTML entities decoded ("&amp;" to "&"), stray escapes
    repaired ("u0022" to '"'), whitespace collapsed. "" for None, a dict or a list."""
    if value is None or isinstance(value, (dict, list)):
        return ""
    value = STRAY_ESCAPE.sub(lambda m: chr(int(m[1], 16)), str(value))
    return " ".join(html_lib.unescape(value).split())


def texts(value):
    """Every non-empty text in a value that may be one string or a list."""
    return [t for t in map(text, as_list(value)) if t]
