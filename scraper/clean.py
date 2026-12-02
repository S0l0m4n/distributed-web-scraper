"""Cleaning: turn a page's HTML into its useful content, as a list of blocks in page order.

A block is a small dict, one of:
    {"type": "heading", "level": 2, "text": "Ingredients"}
    {"type": "paragraph", "text": "..."}
    {"type": "list", "ordered": False, "items": ["4 avocados", "..."]}
    {"type": "table", "rows": [["Time", "10 minutes"], ...]}
    {"type": "image", "alt": "...", "src": "https://..."}

Like parsing a raw byte stream into typed packets: clutter between them is dropped.
Pure function: no database, no network.
"""
from urllib.parse import urljoin

from bs4 import BeautifulSoup, NavigableString, Tag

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
    soup = BeautifulSoup(html, "lxml")
    blocks = []
    for root in soup.select(site.get("content", "body")):
        # Clutter is removed inside the content area only: a selector like "header"
        # must not delete a page title that sits in the page's <header>.
        for selector in ALWAYS_REMOVE + site.get("remove", []):
            for el in root.select(selector):
                el.decompose()
        for br in root.find_all("br"):
            br.replace_with(" ")  # a line break separates words
        walk(root, base_url, blocks)
    return blocks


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
        add(blocks, {"type": "table", "rows": table_rows(el)})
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
    """Each row as a list of cell texts. Rows with no text are dropped."""
    rows = []
    for tr in table.find_all("tr"):
        cells = [text_of(cell) for cell in tr.find_all(["th", "td"], recursive=False)]
        if any(cells):
            rows.append(cells)
    return rows
