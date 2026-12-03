"""Search: keywords, an optional site filter, snippets with the matches highlighted."""
import streamlit as st

from ui.fmt import when
from ui.safe import md, md_snippet

PAGE_SIZE = 10
ALL_SITES = "All sites"


def show(api, role):
    st.header("Search")
    last = st.session_state.get("search")
    with st.form("search_form"):  # not "search": that key holds the last search
        words_col, site_col, button_col = st.columns([4, 2, 1], vertical_alignment="bottom")
        q = words_col.text_input("Words", value=last["q"] if last else "",
                                 placeholder='lemon pasta, "red cabbage", soup -tomato')
        site = site_col.selectbox("Site", [ALL_SITES, *api.sites()])
        submitted = button_col.form_submit_button("Search")
    if submitted:
        st.session_state.search = last = {"q": q.strip(), "page": 0,
                                          "site": None if site == ALL_SITES else site}
    if not last or not last["q"]:
        return

    found = api.search(last["q"], last["site"], PAGE_SIZE, last["page"] * PAGE_SIZE)
    total = found["total"]
    st.caption(f"{total} result{'s' if total != 1 else ''}"
               + (f" on {last['site']}" if last["site"] else ""))
    for hit in found["results"]:
        with st.container(border=True):
            text_col, open_col = st.columns([8, 1], vertical_alignment="center")
            removed = f" · removed {when(hit['removed_at'])}" if hit["removed_at"] else ""
            text_col.markdown(f"**{md(hit['title'])}** · {md(hit['site'])}{removed}")
            text_col.caption(md(hit["url"]))
            text_col.markdown(md_snippet(hit["snippet"]), unsafe_allow_html=True)
            open_col.button("Open", key=f"open-{hit['id']}", on_click=open_document,
                            args=(hit["id"],))

    pages = max(1, -(-total // PAGE_SIZE))  # rounded up
    back_col, page_col, next_col = st.columns([1, 2, 1])
    back_col.button("< Previous", disabled=last["page"] == 0, on_click=turn, args=(-1,))
    page_col.caption(f"page {last['page'] + 1} of {pages}")
    next_col.button("Next >", disabled=last["page"] + 1 >= pages, on_click=turn, args=(1,))


def turn(step):
    st.session_state.search["page"] += step


def open_document(page_id):
    """Runs before the next run of the page, so the sidebar shows Document straight away."""
    st.session_state.doc_id = page_id
    st.session_state.view = "Document"
