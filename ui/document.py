"""The document page: one recipe in our standard layout, the full cleaned page, the
original page as fetched, its HTML source, and the version history.

Which document and version is open lives in the URL (/document?id=7&version=1), so the
browser's back button returns to the previous one.

Every recipe uses the same summary, in the same order: facts (a dash when the page didn't
give one), labels (left out when empty), ingredients, method. A reference page (an
ingredient or technique) has no recipe fields: its summary is the source line only.
"""
import streamlit as st

from ui.fmt import DASH, link, minutes, when
from ui.header import header
from ui.login import run_page
from ui.safe import md, original_page

LIVE_LABEL = "Load styles and images from the live site"
IMAGE_WIDTH = 360  # pixels


def show(api, role):
    page_id = number(st.query_params.get("id"))
    if page_id is None:  # a hand-typed /document URL
        header("Document", back=back())
        st.info("Open a document from Search: with no words, it lists every document.")
        return
    document(api, page_id)


def back():
    """Where this document was opened from, as its URL says (from=ask: a citation on the
    Ask page); otherwise the search (all documents if none yet). The URL, not a note in
    the session: the browser's back button and a new tab keep it right."""
    if st.query_params.get("from") == "ask":
        return ("Back to the answer", "ask.py", st.session_state.get("last_ask", {}))
    return ("Back to the search", "search.py", st.session_state.get("last_search", {}))


def number(text):
    return int(text) if text and text.isdigit() else None


def document(api, page_id):
    versions = api.versions(page_id)  # oldest first
    numbers = [v["version"] for v in reversed(versions)]  # newest first
    asked = number(st.query_params.get("version"))
    version = asked if asked in numbers else numbers[0]
    doc = api.document(page_id, version)
    header(md(doc["title"]), back=back(), big=True)

    choice_col, live_col = st.columns([1, 2], vertical_alignment="bottom")
    key = f"version-{page_id}"
    st.session_state[key] = version  # the URL decides; the box only shows it
    choice_col.selectbox("Version", numbers, key=key, on_change=choose_version, args=(key,),
                         format_func=lambda n: f"{n} (newest)" if n == numbers[0] else str(n))
    live = live_col.toggle(LIVE_LABEL, value=True, key="live",
                           help="Off: only what we fetched, unstyled; nothing is loaded "
                                "from the site. On: today's styles and images from the site.")

    # Only the open tab is drawn (and its images downloaded); clicking a tab re-runs the page.
    summary, full, original, source = st.tabs(
        ["Summary", "Full cleaned page", "Original page", "HTML source"],
        key="tab", on_change="rerun")
    if summary.open:
        with summary:
            recipe_summary(doc, live)
    if full.open:
        with full:
            show_blocks(doc["blocks"], live)
    if original.open:
        raw = raw_page(api, page_id, doc["scrape_id"])
        with original:
            st.caption(f"Fetched {when(raw['fetched_at'])} in scrape {raw['scrape_id']}, "
                       f"HTTP {raw['status_code']}. Scripts removed.")
            # As tall as the page itself: the whole UI scrolls as one, header out of the way.
            st.iframe(original_page(raw["html"], raw["url"], live), height="content")
    if source.open:
        with source:
            st.code(raw_page(api, page_id, doc["scrape_id"])["html"], language="html")

    st.subheader("Version history")
    st.dataframe([{"version": v["version"], "scraped": when(v["scraped_at"]),
                   "scrape": v["scrape_id"], "hash": v["content_hash"][:12], "title": v["title"]}
                  for v in reversed(versions)], hide_index=True)


def choose_version(key):
    """A version picked in the box goes into the URL (a new entry in the history)."""
    st.query_params["version"] = str(st.session_state[key])


def raw_page(api, page_id, scrape_id):
    """The fetch a version came from. Kept for the session: it never changes, and a page's
    HTML can be a few hundred KB."""
    cache = st.session_state.setdefault("raw_pages", {})
    if (page_id, scrape_id) not in cache:
        cache[(page_id, scrape_id)] = api.raw_page(page_id, scrape_id)
    return cache[(page_id, scrape_id)]


def recipe_summary(doc, live):
    recipe = doc["recipe"]
    st.markdown(f"{md(doc['site'])} · {link(doc['url'])} · {doc['doc_type']} · "
                f"version {doc['version']} · scraped {when(doc['scraped_at'])}")
    if doc["removed_at"]:
        st.warning(f"The site removed this page ({when(doc['removed_at'])}). "
                   "This is the last version we saw.")
    if recipe is None:  # a reference page: an ingredient or technique, no recipe fields
        st.caption("A reference page, not a recipe: see the Full cleaned page tab.")
        return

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
    if recipe.get("steps"):
        st.markdown("\n".join(f"{n}. {md(step)}" for n, step in enumerate(recipe["steps"], 1)))
    else:
        st.caption("No method found on this page; see the Full cleaned page tab.")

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
        st.image(src, caption=alt or None, width=IMAGE_WIDTH)
    else:
        st.markdown(f"Image: {md(alt) if alt else 'no description'} ({link(src, 'address')})")


if __name__ == "__main__":  # run as a page of ui/app.py
    run_page(show)
