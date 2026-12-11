"""Ask: a question answered from the scraped pages, with numbered citations.

The question lives in the URL (/ask?q=...&site=...), so the browser's back button, and the
document page's "Back to the answer", return to it. Streamlit re-runs this script after
every click, so answers are kept in st.session_state (by question, site and mode): only
asking something new calls the API, which makes a paid model call. A browser refresh
clears them, and the question in the URL is then asked again.
"""
import streamlit as st

from ui.client import ApiError
from ui.fmt import link
from ui.header import header
from ui.login import run_page
from ui.safe import md

ALL_SITES = "All sites"
MODE = "rag"  # GraphRAG is offered once graph mode exists


def show(api, role):
    header("Ask", back=("Back to the dashboard", "dashboard.py", None))
    params = st.query_params
    q, site = params.get("q", ""), params.get("site")
    sites = [ALL_SITES, *api.sites()]
    # As on the Search page: the boxes have fixed keys, filled from the URL only when it
    # changes, so a rerun doesn't throw away what was just typed.
    state = st.session_state
    if state.get("ask_url") != (q, site) or "ask_question" not in state:
        state.ask_question = q
        state.ask_site = site if site in sites else ALL_SITES
        state.ask_url = (q, site)
    with st.form("ask_form"):
        typed = st.text_area("Question", key="ask_question", height=90, placeholder=(
            "How is the aubergine charred in the Life & Lemons baba ganoush and in "
            "TheMealDB's baba ghanoush?"))
        site_col, mode_col, button_col = st.columns([2, 2, 1], vertical_alignment="bottom")
        chosen = site_col.selectbox("Site", sites, key="ask_site",
                                    help="All sites: sites named in the question are searched")
        mode_col.radio("Mode", ["RAG", "GraphRAG"], horizontal=True, disabled=True,
                       help="GraphRAG (answers from the knowledge graph) comes later")
        submitted = button_col.form_submit_button("Ask", type="primary")
    if submitted and typed.strip():
        new = {"q": " ".join(typed.split())}
        if chosen != ALL_SITES:
            new["site"] = chosen
        st.query_params.from_dict(new)  # a new URL: a new entry in the browser's history
        q, site = new["q"], new.get("site")
        state.ask_url = (q, site)
    # For the document page's "Back to the answer": this question, as its URL says.
    state.last_ask = {k: v for k, v in (("q", q), ("site", site)) if v}
    if not q:
        st.caption("Answers come only from the scraped pages, and every sentence cites the "
                   "words it rests on. If the pages don't say, the answer says so.")
        return

    answers = state.setdefault("answers", {})
    key = (q, site, MODE)
    if key not in answers:
        try:
            with st.spinner("Searching the pages and asking the model..."):
                answers[key] = api.ask(q, site)
        except ApiError as e:
            if e.status != 504:
                raise  # shown by the page's usual error handling
            st.error("No answer within a minute: are the workers running? Ask again to "
                     f"retry. ({e.detail})")
            return
    answer(answers[key])


def answer(result):
    """The answer, then its citations in number order, then the pages searched."""
    if result["refused"]:
        st.info(md(result["answer"]), icon=":material/help:")
    else:
        st.markdown(f"#### {md(result['answer'])}")
    for cite in result["citations"]:
        with st.container(border=True):
            text_col, open_col = st.columns([6, 1], vertical_alignment="center")
            text_col.markdown(f"**[{cite['n']}]** {md(cite['heading_path'])}")
            text_col.markdown(f"> {md(cite['quote'])}")
            text_col.caption(link(cite["url"]))
            open_col.page_link("document.py", label="Open", width="stretch",
                               query_params={"id": str(cite["page_id"]), "from": "ask"})
    with st.expander("Searched pages"):
        for url in result["retrieved_urls"]:
            st.markdown(f"- {link(url)}")


if __name__ == "__main__":  # run as a page of ui/app.py
    run_page(show)
