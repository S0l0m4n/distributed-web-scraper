"""Cleaning: turn a page's HTML into its useful content, as a list of blocks in page order.

A block is a small dict, one of:
    {"type": "heading", "level": 2, "text": "Ingredients"}
    {"type": "paragraph", "text": "..."}
    {"type": "list", "ordered": False, "items": ["4 avocados", "..."]}
    {"type": "table", "header": ["Ingredient", "Weight"], "rows": [["Flour", "250 g"], ...]}
        (header: the column names, or None if the table has none)
    {"type": "image", "alt": "...", "src": "https://..."}

Like parsing a raw byte stream into typed packets: clutter between them is dropped.
Pure function: no database, no network.
"""
from urllib.parse import urljoin

from bs4 import BeautifulSoup, NavigableString, Tag

from scraper.urls import normalize

# Never content, on any site. Per-site additions come from `remove` in sites.yaml.
ALWAYS_REMOVE = [
    "script", "style", "noscript", "template", "link", "meta", "iframe", "svg",
    "nav", "header", "footer", "aside", "form", "button",
]
HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
PARAGRAPHS = {"p", "pre", "dt", "dd", "figcaption"}
LISTS = ("ul", "ol")


def clean(html, base_url, site):
    """Return the blocks of the page's main content area, in page order.

    base_url: the URL the page was fetched from, to make image URLs absolute.
    site: the site's settings from sites.yaml. Uses
        content: CSS selector for the main content area (default "body"). A comma
                 list ("#title, .text") takes every match, in page order.
        remove:  CSS selectors for clutter inside it, removed before reading.
    Returns [] if the page has no content area.
    """
    blocks = []
    for root in content_area(html, site):
        walk(root, base_url, blocks)
    return blocks


def content_links(html, base_url, site):
    """Every link in the content area, as (url, text) pairs in page order.

    Repeats are kept: a page may link to the same target twice, with different text.
    URLs are normalized (scraper/urls.py); unusable ones (mailto:, javascript:) and
    jumps within the page ("#Ingredients") are left out. Menu and sidebar links are
    left out the same way clean() leaves them out of the blocks.
    """
    links = []
    for root in content_area(html, site):
        for a in root.find_all("a", href=True):
            if a["href"].startswith("#"):
                continue
            url = normalize(a["href"], base_url)
            if url:
                links.append((url, text_of(a)))
    return links


def content_area(html, site):
    """The elements matching the site's `content` selector, in page order, with
    clutter removed from inside them."""
    soup = BeautifulSoup(html, "lxml")
    roots = soup.select(site.get("content", "body"))
    for root in roots:
        # Clutter is removed inside the content area only: a selector like "header"
        # must not delete a page title that sits in the page's <header>.
        for selector in ALWAYS_REMOVE + site.get("remove", []):
            for el in root.select(selector):
                el.decompose()
        for br in root.find_all("br"):
            br.replace_with(" ")  # a line break separates words
    return roots


def walk(el, base_url, blocks):
    """Append the blocks for el: one block if it's a heading, paragraph, list, table
    or image; otherwise (div, section, figure ...) the blocks of each element inside."""
    name = el.name
    if name in HEADINGS:
        add(blocks, {"type": "heading", "level": HEADINGS[name], "text": text_of(el)})
    elif name in PARAGRAPHS:
        add(blocks, {"type": "paragraph", "text": text_of(el)})
        add_images(el, base_url, blocks)
    elif name in LISTS:
        add(blocks, {"type": "list", "ordered": name == "ol", "items": list_items(el)})
        add_images(el, base_url, blocks)
    elif name == "table":
        header, rows = table_rows(el)
        add(blocks, {"type": "table", "header": header, "rows": rows})
        add_images(el, base_url, blocks)
    elif name == "img":
        add_images(el, base_url, blocks)
    else:
        for child in el.children:
            if isinstance(child, Tag):  # bare text between blocks (whitespace) is skipped
                walk(child, base_url, blocks)


def add(blocks, block):
    """Append the block unless it has nothing in it."""
    content = block.get("text") or block.get("items") or block.get("rows")
    if content:
        blocks.append(block)


def add_images(el, base_url, blocks):
    """One image block per <img> in el (or el itself). Alt text and URL only."""
    images = [el] if el.name == "img" else el.find_all("img")
    for img in images:
        if img.get("src"):
            blocks.append({"type": "image", "alt": img.get("alt", "").strip(),
                           "src": urljoin(base_url, img["src"])})


def text_of(el, skip=()):
    """el's visible text with whitespace collapsed, leaving out child tags named in skip.

    If el has no text but holds images, their alt text is used instead, so a cell
    holding only a "difficulty: easy" picture reads "Easy".
    """
    parts, alts = [], []

    def visit(node):
        for child in node.children:
            if type(child) is NavigableString:  # plain text (not a comment or CDATA)
                parts.append(str(child))
            elif isinstance(child, Tag) and child.name not in skip:
                if child.name == "img":
                    alts.append(child.get("alt", ""))
                else:
                    visit(child)

    visit(el)
    return " ".join("".join(parts).split()) or " ".join(" ".join(alts).split())


def list_items(lst):
    """The list's items in order. A nested list's items follow their parent item
    (the nesting is flattened)."""
    items = []
    for li in lst.find_all("li", recursive=False):
        items.append(text_of(li, skip=LISTS))
        for sub in li.find_all(LISTS, recursive=False):
            items.extend(list_items(sub))
    return [item for item in items if item]


def table_rows(table):
    """(header, rows): the column names, or None, and each data row as a list of cell
    texts. Rows with no text are dropped.

    The first row is the header if all its cells are <th> (header cells) and it is as
    wide as the widest data row. A narrower all-<th> first row, like the recipe title
    across the top of a Wikibooks info box, is a caption and stays a row.
    """
    rows, all_th = [], []
    for tr in table.find_all("tr"):
        cells = tr.find_all(["th", "td"], recursive=False)
        texts = [text_of(cell) for cell in cells]
        if any(texts):
            rows.append(texts)
            all_th.append(all(cell.name == "th" for cell in cells))
    if len(rows) > 1 and all_th[0] and len(rows[0]) == max(len(r) for r in rows[1:]):
        return rows[0], rows[1:]
    return None, rows
