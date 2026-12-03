"""The login screen: pick the user, type the password. Also logging out, and what happens
when the API refuses the token (it expired) or can't be reached."""
import functools

import streamlit as st

from ui import client

USERS = ["viewer", "admin"]


def show():
    st.title("Recipe scraper")
    message = st.session_state.pop("login_message", None)
    if message:
        st.info(message)
    with st.form("login"):
        name = st.selectbox("User", USERS)
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Log in")
    if submitted:
        try:
            token = client.login(name, password)
        except client.ApiError as e:
            st.error(e.detail)
            return
        st.session_state.token = token
        st.session_state.user = name
        st.session_state.role = client.token_role(token)
        st.rerun()


def log_out(message=None):
    """Forget the login (and everything else in this session)."""
    for key in list(st.session_state):
        del st.session_state[key]
    if message:
        st.session_state.login_message = message


def shows_api_errors(view):
    """Wraps a view (or part of one): an expired token sends the user back to the login
    screen; any other API error is shown in place of the view, instead of a crash."""
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        try:
            return view(*args, **kwargs)
        except client.SessionExpired:
            log_out("Your session expired: log in again.")
            st.rerun()  # the whole page, from the top: back to the login screen
        except client.ApiError as e:
            st.error(f"The API answered: {e.detail}")
    return wrapper


def run_page(view):
    """Run a view as the logged-in user (each view file ends with this, as a page of
    ui/app.py)."""
    shows_api_errors(view)(client.Api(st.session_state.token), st.session_state.role)
