"""The document page: one recipe in our standard layout, the original page as fetched,
its HTML source, and the version history.

Every recipe uses the same card, in the same order: facts (a dash when the page didn't give
one), labels (left out when empty), ingredients, method. The rest of the cleaned page
follows in "Full cleaned page".
"""
import base64

import streamlit as st

from ui.fmt import DASH, link, minutes, when
from ui.login import shows_api_errors
from ui.safe import md, original_page

LIVE_LABEL = "Load styles and images from the live site"
FRAME_HEIGHT = 900  # pixels; the original page scrolls inside its frame


def show(api, role):
    page_id = st.session_state.get("doc_id")
    if page_id is None:
        st.header("Document")
        st.info("Open a document from Search, or by its page id below.")
    with st.expander("Open by page id", expanded=page_id is None):
        with st.form("open_by_id"):
            typed = st.number_input("Page id", min_value=1, step=1, value=page_id or 1)
            if st.form_submit_button("Open"):
                page_id = st.session_state.doc_id = int(typed)
    if page_id is not None:
        document(api, page_id)


@shows_api_errors
def document(api, page_id):
    versions = api.versions(page_id)  # oldest first
    newest = versions[-1]["version"]
    heading = st.container()  # filled once the chosen version is known
    choice_col, live_col = st.columns([1, 2], vertical_alignment="bottom")
    version = choice_col.selectbox(
        "Version", [v["version"] for v in reversed(versions)], key=f"version-{page_id}",
        format_func=lambda n: f"{n} (newest)" if n == newest else str(n))
    live = live_col.toggle(LIVE_LABEL, value=True, key="live",
                           help="Off: only what we fetched, unstyled; nothing is loaded "
                                "from the site. On: today's styles and images from the site.")
    doc = api.document(page_id, version)
    heading.title(md(doc["title"]))

    cleaned, original, source = st.tabs(["Cleaned", "Original page", "HTML source"])
    with cleaned:
        recipe_card(doc, live)
        with st.expander("Full cleaned page"):
            show_blocks(doc["blocks"], live)
    raw = raw_page(api, page_id, doc["scrape_id"])
    with original:
        st.caption(f"Fetched {when(raw['fetched_at'])} in scrape {raw['scrape_id']}, "
                   f"HTTP {raw['status_code']}. Scripts removed.")
        st.iframe(data_url(original_page(raw["html"], raw["url"], live)), height=FRAME_HEIGHT)
    with source:
        st.code(raw["html"], language="html")

    st.subheader("Version history")
    st.dataframe([{"version": v["version"], "scraped": when(v["scraped_at"]),
                   "scrape": v["scrape_id"], "hash": v["content_hash"][:12], "title": v["title"]}
                  for v in reversed(versions)], hide_index=True)


def data_url(page_html):
    """The page as a data: URL. The browser gives a frame loaded from one a sealed-off
    origin: even a script that slipped through couldn't reach the UI page around it."""
    return "data:text/html;charset=utf-8;base64," + base64.b64encode(page_html.encode()).decode()


def raw_page(api, page_id, scrape_id):
    """The fetch a version came from. Kept for the session: it never changes, and a page's
    HTML can be a few hundred KB."""
    cache = st.session_state.setdefault("raw_pages", {})
    if (page_id, scrape_id) not in cache:
        cache[(page_id, scrape_id)] = api.raw_page(page_id, scrape_id)
    return cache[(page_id, scrape_id)]


def recipe_card(doc, live):
    recipe = doc["recipe"]
    st.markdown(f"{md(doc['site'])} · {link(doc['url'])} · version {doc['version']} · "
                f"scraped {when(doc['scraped_at'])}")
    if doc["removed_at"]:
        st.warning(f"The site removed this page ({when(doc['removed_at'])}). "
                   "This is the last version we saw.")

    facts = [("Serves", recipe["servings"] or DASH), ("Prep", minutes(recipe["prep_min"])),
             ("Cook", minutes(recipe["cook_min"])), ("Total", minutes(recipe["total_min"]))]
    for column, (label, value) in zip(st.columns(4), facts):
        column.metric(label, value)

    labels = [(name, value) for name, value in [
        ("Category", recipe["category"]), ("Cuisine", recipe["cuisine"]),
        ("Tags", ", ".join(recipe["tags"])),
        *((name.capitalize(), value) for name, value in recipe["extra"].items())] if value]
    if labels:
        st.markdown(" · ".join(f"**{md(name)}:** {md(value)}" for name, value in labels))

    st.subheader("Ingredients")
    st.markdown("\n".join(f"- {md(item)}" for item in recipe["ingredients"]))
    st.subheader("Method")
    if recipe["steps"]:
        st.markdown("\n".join(f"{n}. {md(step)}" for n, step in enumerate(recipe["steps"], 1)))
    else:
        st.caption("No method found on this page; see Full cleaned page below.")

    if recipe["image_url"]:
        show_image(recipe["image_url"], "Photo", live)


def show_blocks(blocks, live):
    """Every content block, in page order, one element per block type."""
    for b in blocks:
        if b["type"] == "heading":
            st.markdown("#" * min(b["level"] + 2, 6) + " " + md(b["text"]))
        elif b["type"] == "paragraph":
            st.markdown(md(b["text"]))
        elif b["type"] == "list":
            marker = "1." if b["ordered"] else "-"  # Markdown numbers "1." items itself
            st.markdown("\n".join(f"{marker} {md(item)}" for item in b["items"]))
        elif b["type"] == "table":
            st.dataframe(table_rows(b["header"], b["rows"]), hide_index=True)
        elif b["type"] == "image":
            show_image(b["src"], b["alt"], live)


def table_rows(header, rows):
    """A table as a list of {column name: cell}, for st.dataframe. Column names are made
    unique; a table without a header gets "1", "2", ...; short rows are padded."""
    width = max(len(header or []), *(len(r) for r in rows))
    names = []
    for i in range(width):
        name = (header[i] if header and i < len(header) else "") or str(i + 1)
        while name in names:
            name += " "  # same text, different key
        names.append(name)
    return [dict(zip(names, [*row, *[""] * (width - len(row))])) for row in rows]


def show_image(src, alt, live):
    """The image itself with the live site on; otherwise only its address."""
    if live:
        st.image(src, caption=alt or None, width=360)
    else:
        st.markdown(f"Image: {md(alt) if alt else 'no description'} ({link(src, 'address')})")
