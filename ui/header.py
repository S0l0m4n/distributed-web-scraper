"""The top of every page: the title, with blue buttons level with it on the right. On the
dashboard they're Ask, Graph and Search; elsewhere Back. Also the styles every page shares."""
import streamlit as st

from ui import login

BLUE = "#1c83e1"  # Streamlit's own blue
# The nav buttons stay on one line, level with the title at the right edge, however narrow the
# window: their column takes the width they need (less on a small screen), the title's the rest.
# A field's ? icon sits right after its label (a text or select box otherwise pushes it to the
# far right), and tooltips are slightly see-through (90% opaque); !important, or the fade-in
# animation's end value would win.
STYLE = """<style>
.st-key-nav { flex-wrap: nowrap !important; }
[data-testid="stHorizontalBlock"]:has(> [data-testid="stColumn"] .st-key-nav) {
    flex-wrap: nowrap; }
[data-testid="stColumn"]:has(+ [data-testid="stColumn"] .st-key-nav) { flex: 1 1 0; min-width: 0; }
[data-testid="stColumn"]:has(.st-key-nav) { flex: 0 0 auto; width: auto; min-width: max-content; }
[data-testid="stWidgetLabel"] { justify-content: flex-start; }
[data-testid="stWidgetLabel"] > * { flex: none; }
[data-testid="stWidgetLabel"] [data-testid="stTooltipIcon"] { margin-left: 0.25rem !important;
                                                              position: static !important; }
div:has(> [data-testid="stTooltipContent"]) { opacity: 0.9 !important; }
.st-key-nav [data-testid="stPageLink"] a { background: BLUE; border-radius: 0.5rem;
                                           padding: 0.3rem 1.2rem; }
.st-key-nav [data-testid="stPageLink"] p { color: white; font-size: 1.1rem; font-weight: 600; }
@media (max-width: 640px) {
    .st-key-nav { gap: 0.4rem !important; }
    .st-key-nav [data-testid="stPageLink"] a { padding: 0.3rem 0.6rem; }
    .st-key-nav [data-testid="stPageLink"] p { font-size: 1rem; } }
</style>""".replace("BLUE", BLUE)


def header(title, back=None, big=False):
    """back: (where to, page file, query params) for the Back button; None: the Ask,
    Graph and Search buttons. big: the title as st.title (a recipe's name) rather than st.header."""
    st.markdown(STYLE, unsafe_allow_html=True)
    title_col, corner_col = st.columns([9, 3], vertical_alignment="center")
    (title_col.title if big else title_col.header)(title)
    with corner_col:
        login.cookie_script()  # keeps the login in the browser (see ui/login.py)
        with st.container(key="nav", horizontal=True, horizontal_alignment="right"):
            if back:
                where, page, params = back
                st.page_link(page, label="Back", query_params=params, help=where)
            else:
                st.page_link("ask.py", label="Ask", help="Ask a question, answered with "
                                                         "citations")
                st.page_link("graph.py", label="Graph", help="See how recipes and "
                                                             "ingredients connect")
                st.page_link("search.py", label="Search", help="Find pages by their words")
