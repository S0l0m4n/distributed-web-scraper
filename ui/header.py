"""The top of every page: the title, with one large blue button level with it on the right.
On the dashboard it's a magnifying glass (to Search); elsewhere a back arrow."""
import streamlit as st

from ui import login

BLUE = "#1c83e1"  # Streamlit's own blue
STYLE = """<style>
.st-key-corner { align-items: flex-end; }
.st-key-corner [data-testid="stIconMaterial"] { font-size: 3rem; color: BLUE; }
.st-key-corner [data-testid="stPageLink"] p { display: none; }
</style>""".replace("BLUE", BLUE)


def header(title, back=None, big=False):
    """back: (label, page file, query params) for the back arrow; None: the search button.
    big: the title as st.title (a recipe's name) rather than st.header."""
    st.markdown(STYLE, unsafe_allow_html=True)
    title_col, corner_col = st.columns([12, 1], vertical_alignment="center")
    (title_col.title if big else title_col.header)(title)
    with corner_col:
        login.cookie_script()  # keeps the login in the browser (see ui/login.py)
        with st.container(key="corner"):
            if back:
                label, page, params = back
                st.page_link(page, label=label, icon=":material/arrow_back:",
                             query_params=params, help=label)
            else:
                st.page_link("search.py", label="Search", icon=":material/search:",
                             help="Search")
