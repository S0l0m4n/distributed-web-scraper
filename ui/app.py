"""The web UI (Streamlit). Run from the repo root:

    python -m streamlit run ui/app.py

Streamlit runs this script again, top to bottom, after every click or input, and redraws
the page from what it outputs. st.session_state is what survives between runs: the login
token (also kept in a browser cookie, so a refresh doesn't log you out). Which page,
search or document is open lives in the URL (/search?q=lemon, /document?id=7), so the
browser's back and forward buttons work and a link can be shared. The UI only talks to
the API (ui/client.py).
"""
import streamlit as st

from ui import login

st.set_page_config(page_title="Recipe scraper", layout="wide")

# Each page is a view file, run as a script; url_path is its address.
PAGES = [st.Page("dashboard.py", title="Dashboard", url_path="dashboard", default=True),
         st.Page("search.py", title="Search", url_path="search"),
         # Not in the sidebar: a document is opened from Search (its title or Open button).
         st.Page("document.py", title="Document", url_path="document", visibility="hidden")]

if "token" not in st.session_state:
    login.restore()  # after a refresh: the login kept in the browser's cookie
login.cookie_script()
logged_in = "token" in st.session_state
page = st.navigation(PAGES, position="sidebar" if logged_in else "hidden")
if not logged_in:
    login.show()  # the page the URL names opens once logged in
    st.stop()

with st.sidebar:
    st.markdown(f"Logged in as **{st.session_state.user}** ({st.session_state.role})")
    if st.button("Log out"):
        login.log_out()
        st.rerun()
page.run()
