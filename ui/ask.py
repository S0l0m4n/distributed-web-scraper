"""Ask: a question answered from the scraped pages, with numbered citations.

The question lives in the URL (/ask?q=...&site=...&mode=graph), so the browser's back
button, and the document page's Back, return to it. Streamlit re-runs this script after
every click, so answers are kept in st.session_state (by question, site and mode): only
asking something new calls the API, which makes a paid model call. A browser refresh
clears them, and the question in the URL is then asked again.

With no question in the URL, the box holds the last question asked, or an example ready
to run.
"""
import re

import streamlit as st

from ui.client import ApiError
from ui.fmt import link
from ui.header import header
from ui.login import run_page
from ui.safe import md
from ui.search import ACCENT

ALL_SITES = "All sites"
MODES = {"RAG": "rag", "GraphRAG": "graph"}  # the switch's labels -> the API's modes
EXAMPLE = ("How is the aubergine charred in the Life & Lemons baba ganoush and in "
           "TheMealDB's baba ghanoush, and for how long?")
ANSWER_SIZE = "1.5rem"  # the answer's text: the page's normal size, not a heading
# Ask is red like Search's Open buttons, but taller, so it stands out; the citations' Open
# buttons are Search's exactly. The answer's citation numbers are small grey superscripts,
# as on Wikipedia. Site's help icon sits right after its label, as Mode's does (a select
# box otherwise pushes it to the far right). The ? icons' tooltips are slightly see-through
# (90% opaque, as tooltips usually are); !important, or the fade-in animation's end value
# would win.
STYLE = """<style>
.st-key-ask-button button { background: ACCENT; border-color: ACCENT; border-radius: 0.5rem;
                            min-height: 3.6rem; }
.st-key-ask-button button p { color: white; font-size: 1.25rem; font-weight: 600; }
.st-key-ask_site [data-testid="stWidgetLabel"] { justify-content: flex-start; }
.st-key-ask_site [data-testid="stWidgetLabel"] > * { flex: none; }
.st-key-ask_site [data-testid="stTooltipIcon"] { margin-left: 0.25rem !important;
                                                 position: static !important; }
.st-key-citations [class*="st-key-open-"] a { background: ACCENT; border-radius: 0.5rem;
                                              justify-content: center; }
.st-key-citations [class*="st-key-open-"] p { color: white; font-size: 1rem; }
.st-key-answer p { font-size: ANSWER_SIZE; font-weight: 400; }
.st-key-answer sup { color: grey; font-size: 0.7em; margin-left: 0.1em; }
div:has(> [data-testid="stTooltipContent"]) { opacity: 0.9 !important; }
</style>""".replace("ACCENT", ACCENT).replace("ANSWER_SIZE", ANSWER_SIZE)

# A citation number in the answer after md(): " \[2\]" (Markdown-escaped).
CITATION = re.compile(r" ?\\\[(\d+)\\\]")


def show(api, role):
    header("Ask", back=("Back to the dashboard", "dashboard.py", None))
    st.markdown(STYLE, unsafe_allow_html=True)
    params = st.query_params
    q, site = params.get("q", ""), params.get("site")
    mode = params.get("mode") if params.get("mode") in MODES.values() else "rag"
    sites = [ALL_SITES, *api.sites()]
    # As on the Search page: the boxes have fixed keys, filled from the URL only when it
    # changes, so a rerun doesn't throw away what was just typed.
    state = st.session_state
    last = state.get("last_ask", {})
    if state.get("ask_url") != (q, site, mode) or "ask_question" not in state:
        state.ask_question = q or last.get("q") or EXAMPLE
        shown_site = site if q else last.get("site")
        state.ask_site = shown_site if shown_site in sites else ALL_SITES
        shown_mode = mode if q else last.get("mode", "rag")
        state.ask_mode = next(k for k, v in MODES.items() if v == shown_mode)
        state.ask_url = (q, site, mode)
    with st.form("ask_form"):
        typed = st.text_area("Question", key="ask_question", height=90)
        site_col, mode_col, button_col = st.columns([3, 3, 1], vertical_alignment="bottom")
        chosen = site_col.selectbox("Site", sites, key="ask_site",
                                    help="All sites: sites named in the question are searched")
        chosen_mode = mode_col.radio(
            "Mode", list(MODES), horizontal=True, key="ask_mode",
            help="**RAG:** the passages most like the question.  \n"  # "  \n": a line break
                 "**GraphRAG:** the pages connected to what the question names, through the "
                 "knowledge graph.")
        with button_col.container(key="ask-button"):
            submitted = st.form_submit_button("Ask", type="primary", width="stretch")
    if submitted and typed.strip():
        new = {"q": " ".join(typed.split())}
        if chosen != ALL_SITES:
            new["site"] = chosen
        if MODES[chosen_mode] != "rag":
            new["mode"] = MODES[chosen_mode]
        st.query_params.from_dict(new)  # a new URL: a new entry in the browser's history
        q, site, mode = new["q"], new.get("site"), new.get("mode", "rag")
        state.ask_url = (q, site, mode)
    if not q:
        st.caption("Answers come only from the scraped pages, and every sentence cites the "
                   "words it rests on. If the pages don't say, the answer says so.")
        return
    # For the document page's Back, and the box next time: this question.
    state.last_ask = {k: v for k, v in (("q", q), ("site", site),
                                        ("mode", mode if mode != "rag" else None)) if v}

    answers = state.setdefault("answers", {})
    key = (q, site, mode)
    if key not in answers:
        try:
            with st.spinner("Searching the pages and asking the model..."):
                answers[key] = api.ask(q, site, mode)
        except ApiError as e:
            if e.status != 504:
                raise  # shown by the page's usual error handling
            st.error("No answer within a minute: are the workers running? Ask again to "
                     f"retry. ({e.detail})")
            return
    answer(answers[key])


def with_superscripts(text):
    """The answer as Markdown, its [n] citation numbers as small superscripts. md() has
    escaped the text (HTML and Markdown) first, so the only HTML in it is ours."""
    return CITATION.sub(r"<sup>[\1]</sup>", md(text))


def answer(result):
    """The answer, then its citations in number order, then the pages searched."""
    if result["refused"] and not result["citations"]:
        st.info(md(result["answer"]), icon=":material/help:")
    else:
        if result["refused"]:  # a refusal that says what the pages do state
            st.info(md("The scraped pages don't answer this directly. What they do say:"),
                    icon=":material/help:")
        with st.container(key="answer"):
            st.markdown(with_superscripts(result["answer"]), unsafe_allow_html=True)
    with st.container(key="citations"):
        for cite in result["citations"]:
            with st.container(border=True):
                text_col, open_col = st.columns([6, 1], vertical_alignment="center")
                text_col.markdown(f"**[{cite['n']}]** {md(cite['heading_path'])}")
                text_col.markdown(f"> {md(cite['quote'])}")
                text_col.caption(link(cite["url"]))
                with open_col.container(key=f"open-{cite['n']}"):
                    st.page_link("document.py", label="Open", width="stretch",
                                 query_params={"id": str(cite["page_id"]), "from": "ask"})
    with st.expander("Searched pages"):
        for url in result["retrieved_urls"]:
            st.markdown(f"- {link(url)}")


if __name__ == "__main__":  # run as a page of ui/app.py
    run_page(show)
