"""The top of every page: the title, with blue buttons level with it on the right. On the
dashboard they're Search and Ask; elsewhere a back arrow."""
import streamlit as st

from ui import login

BLUE = "#1c83e1"  # Streamlit's own blue
STYLE = """<style>
.st-key-corner { align-items: flex-end; }
.st-key-corner [data-testid="stIconMaterial"] { font-size: 3rem; color: BLUE; }
.st-key-corner [data-testid="stPageLink"] p { display: none; }
.st-key-nav [data-testid="stPageLink"] a { background: BLUE; border-radius: 0.5rem;
                                           padding: 0.3rem 1.2rem; }
.st-key-nav [data-testid="stPageLink"] p { color: white; font-size: 1.1rem; font-weight: 600; }
</style>""".replace("BLUE", BLUE)


def header(title, back=None, big=False):
    """back: (label, page file, query params) for the back arrow; None: the Search and Ask
    buttons. big: the title as st.title (a recipe's name) rather than st.header."""
    st.markdown(STYLE, unsafe_allow_html=True)
    title_col, corner_col = st.columns([12, 1] if back else [9, 3], vertical_alignment="center")
    (title_col.title if big else title_col.header)(title)
    with corner_col:
        login.cookie_script()  # keeps the login in the browser (see ui/login.py)
        if back:
            with st.container(key="corner"):
                label, page, params = back
                st.page_link(page, label=label, icon=":material/arrow_back:",
                             query_params=params, help=label)
        else:
            with st.container(key="nav", horizontal=True, horizontal_alignment="right"):
                st.page_link("search.py", label="Search", help="Find pages by their words")
                st.page_link("ask.py", label="Ask", help="Ask a question, answered with "
                                                         "citations")
