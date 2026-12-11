"""Search: keywords, an optional site filter, snippets with the matches highlighted.
With no words, every document is listed (by title, then site), so there is always
something to open.

The search lives in the URL (/search?q=lemon&site=wikibooks&page=2), so the browser's
back button returns to the same results.
"""
import streamlit as st

from ui.fmt import link, when
from ui.header import header
from ui.login import run_page
from ui.safe import md, md_snippet

PAGE_SIZE = 10
PAGER_WINDOW = 10  # page buttons around the current page, besides the first and last
ALL_SITES = "All sites"
# Result titles larger and in the accent colour; the Open link drawn as a button in the same
# colour. Scoped to the results (st.container key "results"). The current page's button
# (key "page-current") gets a thick border and bold text in the same colour: Streamlit draws
# a disabled button greyed out, which hid it. ACCENT is Streamlit's own red.
ACCENT = "rgb(197, 57, 72)"
STYLE = """<style>
.st-key-results [data-testid="stPageLink"] p { font-size: 1.25rem; font-weight: 600;
                                               color: ACCENT; }
.st-key-results [class*="st-key-open-"] a { background: ACCENT; border-radius: 0.5rem;
                                            justify-content: center; }
.st-key-results [class*="st-key-open-"] p { color: white; font-size: 1rem; }
.st-key-page-current button:disabled,
.st-key-page-current button:disabled:hover { border: 3px solid ACCENT; color: ACCENT;
                                             background: transparent; opacity: 1; }
.st-key-page-current button p { font-weight: 700; }
</style>""".replace("ACCENT", ACCENT)


def show(api, role):
    header("Search", back=("Back to the dashboard", "dashboard.py", None))
    params = st.query_params
    q, site = params.get("q", ""), params.get("site")
    page = int(params.get("page", "1")) if params.get("page", "1").isdigit() else 1
    sites = [ALL_SITES, *api.sites()]
    # The boxes have fixed keys and are filled from the URL only when it changes (Back, a
    # link) or Streamlit has dropped them (after another page). Passing value=q instead
    # would make a new widget whenever q changed, which threw away what was just typed.
    state = st.session_state
    if state.get("search_url") != (q, site) or "search_words" not in state:
        state.search_words = q
        state.search_site = site if site in sites else ALL_SITES
        state.search_url = (q, site)
    with st.form("search_form"):
        words_col, site_col, button_col = st.columns([4, 2, 1], vertical_alignment="bottom")
        typed = words_col.text_input("Words", key="search_words",
                                     placeholder='lemon pasta, "red cabbage", soup -tomato')
        chosen = site_col.selectbox("Site", sites, key="search_site")
        submitted = button_col.form_submit_button("Search", type="primary", width="stretch")
    if submitted:
        new = {}  # no words: list every document (of the chosen site)
        if typed.strip():
            new["q"] = typed.strip()
        if chosen != ALL_SITES:
            new["site"] = chosen
        st.query_params.from_dict(new)  # a new URL: a new entry in the browser's history
        q, site, page = new.get("q", ""), new.get("site"), 1
        state.search_url = (q, site)
    # For the document page's back button: this search, as its URL says.
    st.session_state.last_search = {k: v for k, v in (("q", q), ("site", site)) if v}
    if page > 1:
        st.session_state.last_search["page"] = str(page)

    if q:
        found = api.search(q, site, PAGE_SIZE, (page - 1) * PAGE_SIZE)
        total, cards = found["total"], found["results"]
        st.caption(f"{total} result{'s' if total != 1 else ''}" + (f" on {site}" if site else ""))
    else:
        found = api.documents(site, page, PAGE_SIZE)
        total, cards = found["total"], found["documents"]
        st.caption(f"All {total} document{'s' if total != 1 else ''}"
                   + (f" on {site}" if site else "") + ", by title")

    st.markdown(STYLE, unsafe_allow_html=True)
    with st.container(key="results"):
        for card in cards:
            result(card)

    pager(page, max(1, -(-total // PAGE_SIZE)))  # pages rounded up


def pager(page, pages):
    """< Previous  1 … 6 7 8 9 [10] 11 12 13 14 15 … 20  Next >: the first and last pages,
    and a window of PAGER_WINDOW pages around the current one. The window slides rather than
    shrinks near either end, and "…" marks a gap. Each button puts its page in the URL."""
    first = min(max(1, page - (PAGER_WINDOW - 1) // 2), max(1, pages - PAGER_WINDOW + 1))
    shown = range(first, min(pages, first + PAGER_WINDOW - 1) + 1)
    numbers = [*([1, None] if first > 2 else [1] if first == 2 else []), *shown]
    if shown[-1] < pages:
        numbers += [None, pages] if shown[-1] < pages - 1 else [pages]
    with st.container(horizontal=True, horizontal_alignment="center",
                      vertical_alignment="center"):
        st.button("< Previous", disabled=page <= 1, on_click=turn, args=(page - 1,))
        for n in numbers:
            if n is None:
                st.markdown("…", width="content")
            else:
                st.button(str(n), key="page-current" if n == page else f"page-{n}",
                          disabled=n == page, on_click=turn, args=(n,))
        st.button("Next >", disabled=page >= pages, on_click=turn, args=(page + 1,))


def result(hit):
    """One card: a search result (with its snippet) or a listed document (with its version
    and date). The title and the Open button both open the document in the UI; the address
    opens the site itself.

    Open is a link styled as a button, not st.button + st.switch_page: switch_page leaves a
    stray /search?id=... entry in the browser history, so Back showed an empty search."""
    document = {"id": str(hit["id"])}
    with st.container(border=True):
        text_col, open_col = st.columns([6, 1], vertical_alignment="center")
        text_col.page_link("document.py", label=md(hit["title"]), query_params=document)
        removed = f" · removed {when(hit['removed_at'])}" if hit["removed_at"] else ""
        text_col.caption(f"{md(hit['site'])} · {link(hit['url'])}{removed}")
        if "snippet" in hit:
            text_col.markdown(md_snippet(hit["snippet"]), unsafe_allow_html=True)
        else:
            text_col.caption(f"version {hit['version']} · scraped {when(hit['scraped_at'])}")
        with open_col.container(key=f"open-{hit['id']}"):
            st.page_link("document.py", label="Open", query_params=document, width="stretch")


def turn(page):
    st.query_params["page"] = str(page)


if __name__ == "__main__":  # run as a page of ui/app.py
    run_page(show)
