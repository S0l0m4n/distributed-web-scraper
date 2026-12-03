"""The login screen: pick the user, type the password. Also logging out, and what happens
when the API refuses the token (it expired) or can't be reached.

The token is also kept in a browser cookie, so refreshing the tab (a new Streamlit
session, with empty session state) doesn't log you out. Streamlit can read cookies but not
set them, so a one-line script sets it; it expires with the token, and Log out deletes it.
"""
import functools
import time

import streamlit as st

from ui import client

USERS = ["viewer", "admin"]
COOKIE = "recipe_token"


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
        remember(token)
        st.rerun()


def remember(token):
    claims = client.token_claims(token)
    st.session_state.token = token
    st.session_state.user = claims["sub"]
    st.session_state.role = claims["role"]


def saved_token():
    """The token an earlier login kept in this browser's cookie, or None. Read once, when
    the session starts (the tab is opened or refreshed)."""
    return st.context.cookies.get(COOKIE)


def restore():
    """Log in from the cookie, unless the user logged out in this session (the cookie read
    at the session's start would still hold the old token) or the token has expired."""
    token = saved_token()
    if not isinstance(token, str) or st.session_state.get("logged_out"):
        return
    try:
        claims = client.token_claims(token)
    except (ValueError, IndexError):  # not a token (the cookie can hold anything): log in by hand
        return
    if claims.get("exp", float("inf")) > time.time():
        remember(token)  # if it's forged, the API refuses it: back to the login screen


def cookie_script():
    """Set the cookie while logged in (until the token expires); delete it after Log out.
    SameSite=Strict: the browser sends it only to this UI, never with another site's
    request."""
    if "token" in st.session_state:
        exp = client.token_claims(st.session_state.token).get("exp", time.time() + 3600)
        value = f"{st.session_state.token}; max-age={int(exp - time.time())}"
    elif st.session_state.get("logged_out"):
        value = "; max-age=0"
    else:
        return
    # In the sidebar while logged in: an element, even an empty one, adds a gap on the page.
    where = st.sidebar if "token" in st.session_state else st
    where.html(f"<script>document.cookie = '{COOKIE}={value}; path=/; SameSite=Strict';"
               "</script>", unsafe_allow_javascript=True)


def log_out(message=None):
    """Forget the login (and everything else in this session)."""
    for key in list(st.session_state):
        del st.session_state[key]
    st.session_state.logged_out = True  # don't log in again from the cookie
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
