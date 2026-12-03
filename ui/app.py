"""The web UI (Streamlit). Run from the repo root:

    python -m streamlit run ui/app.py

Streamlit runs this whole script again, top to bottom, after every click or input, and
redraws the page from what it outputs. st.session_state is what survives between runs:
the login token and which view is open. The UI only talks to the API (ui/client.py).
"""
import streamlit as st

from ui import client, dashboard, document, login, search

VIEWS = {"Dashboard": dashboard.show, "Search": search.show, "Document": document.show}

st.set_page_config(page_title="Recipe scraper", layout="wide")

if "token" not in st.session_state:
    login.show()
    st.stop()  # nothing else until logged in

api = client.Api(st.session_state.token)
role = st.session_state.role
with st.sidebar:
    st.markdown(f"Logged in as **{st.session_state.user}** ({role})")
    st.radio("View", list(VIEWS), key="view")
    if st.button("Log out"):
        login.log_out()
        st.rerun()

login.shows_api_errors(VIEWS[st.session_state.view])(api, role)
