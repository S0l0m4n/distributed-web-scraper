"""The dashboard: everyone sees scrape progress, the queue, active workers and errors,
updating every few seconds. Admins can also start scrapes and retry dead jobs."""
import streamlit as st

from ui.fmt import when
from ui.header import header
from ui.login import log_out, run_page, shows_api_errors

REFRESH = 5  # seconds between updates of the live parts (polling the API)

# Covers the whole window while the dashboard first loads, so it appears all at once.
# position: fixed, above everything (Streamlit's own header and sidebar included).
LOADING = """
<div style="position: fixed; inset: 0; z-index: 1000000; display: flex; align-items: center;
            justify-content: center; background: BACKGROUND;">
  <div style="width: 48px; height: 48px; border-radius: 50%;
              border: 5px solid rgba(128, 128, 128, 0.25); border-top-color: #ff4b4b;
              animation: dashboard-spin 0.8s linear infinite;"></div>
</div>
<style>@keyframes dashboard-spin { to { transform: rotate(360deg); } }</style>
"""


def show(api, role):
    cover = st.empty()
    dark = getattr(st.context.theme, "type", None) == "dark"
    cover.markdown(LOADING.replace("BACKGROUND", "#0e1117" if dark else "#ffffff"),
                   unsafe_allow_html=True)
    try:
        header("Dashboard")
        numbers(api)
        if role == "admin":
            start_form(api)
        scrapes(api)
        if role == "admin":
            dead_letter_queue(api)
    finally:
        cover.empty()  # everything is fetched and drawn (or failed): uncover it
    st.divider()
    # Only here, at the bottom of the dashboard: Log out in the middle, who's logged in beside it.
    _, button_col, user_col = st.columns([5, 1, 5], vertical_alignment="center")
    user_col.caption(f"Logged in as **{st.session_state.user}** ({role})")
    if button_col.button("Log out", width="stretch"):
        log_out()
        st.rerun()


@st.fragment(run_every=REFRESH)  # only this part re-runs every REFRESH seconds
@shows_api_errors
def numbers(api):
    health = api.health()
    for column, (label, value) in zip(st.columns(4), [
            ("Queue", health["queue_length"]), ("Running", health["running"]),
            ("Dead", health["dead"]), ("Active workers", health["active_workers"])]):
        column.metric(label, value)


@shows_api_errors
def start_form(api):
    st.subheader("Start a scrape")
    with st.form("start"):
        site_col, kind_col, pages_col = st.columns(3)
        site = site_col.selectbox("Site", api.sites())
        kind = kind_col.radio("Kind", ["full", "incremental"], horizontal=True,
                              help="full: follow links from the start pages; "
                                   "incremental: re-check every page we already know")
        max_pages = pages_col.number_input("Max pages (0: the site's own limit)", min_value=0,
                                           value=0, step=10)
        submitted = st.form_submit_button("Start")
    if submitted:
        scrape = api.start_scrape(site, kind, max_pages or None)
        st.success(f"Scrape {scrape['id']} started: {site}, {kind}, "
                   f"up to {scrape['max_pages']} pages.")


@st.fragment(run_every=REFRESH)
@shows_api_errors
def scrapes(api):
    st.subheader("Recent scrapes")
    recent = api.scrapes()
    if not recent:
        st.caption("No scrapes yet.")
    else:
        st.dataframe([scrape_row(s) for s in recent], hide_index=True, column_config={
            "progress": st.column_config.ProgressColumn("progress", min_value=0, max_value=1)})
        errors(api, recent)

    st.subheader("Workers")
    st.dataframe([{"worker": w["worker_id"], "active": "yes" if w["active"] else "no",
                   "started": when(w["started_at"]), "last seen": when(w["last_seen"]),
                   "jobs done": w["jobs_done"]} for w in api.workers()], hide_index=True)


def scrape_row(s):
    jobs = s["jobs"]
    total = sum(jobs.values())
    handled = total - jobs["queued"] - jobs["running"]
    return {"id": s["id"], "site": s["site"], "kind": s["kind"], "started": when(s["started_at"]),
            "progress": handled / total if total else 0, "jobs": f"{handled}/{total}",
            "errors": s["error_count"], "rejected": s["rejection_count"], "dead": jobs["dead"],
            "finished": when(s["finished_at"]) if s["finished"] else "🔵"}  # 🔵 = still running


def errors(api, recent):
    """Errors and rejected documents of one scrape, chosen among those that have any."""
    st.subheader("Errors and rejected documents")
    with_errors = {s["id"]: s for s in recent if s["error_count"] or s["rejection_count"]}
    if not with_errors:
        st.caption("No errors and no rejected documents in the recent scrapes.")
        return
    chosen = st.columns([1, 3])[0].selectbox(
        "Scrape", list(with_errors), key="scrape_id",
        format_func=lambda i: f"{i} · {with_errors[i]['site']}")
    detail = api.scrape(chosen)
    if detail["errors"]:
        st.markdown(f"**Job errors** ({detail['error_count']}; the most recent 20)")
        st.dataframe([{"url": e["url"], "status": e["status"], "attempts": e["attempts"],
                       "error": e["error"], "when": when(e["finished_at"])}
                      for e in detail["errors"]], hide_index=True)
    if detail["rejections"]:
        st.markdown(f"**Rejected documents** ({detail['rejection_count']}; fetched, but not a "
                    "valid recipe)")
        st.dataframe([{"url": r["url"], "reason": r["reason"], "fetched": when(r["fetched_at"])}
                      for r in detail["rejections"]], hide_index=True)


@st.fragment(run_every=REFRESH)
@shows_api_errors
def dead_letter_queue(api):
    st.subheader("Dead-letter queue")
    ok, message = st.session_state.pop("retry_message", (True, None))
    if message:
        (st.success if ok else st.error)(message)
    dead = api.dead_jobs()
    if not dead["jobs"]:
        st.caption("No dead jobs.")
        return
    for job in dead["jobs"]:
        url_col, error_col, retry_col = st.columns([4, 5, 1], vertical_alignment="center")
        url_col.text(f"{job['id']}: {job['url'] or job['kind']}")  # a model job has no URL
        error_col.caption(f"{job['attempts']} attempts, {when(job['finished_at'])}: "
                          f"{job['last_error']}")
        retry_col.button("Retry", key=f"retry-{job['id']}", on_click=retry, args=(api, job["id"]))


def retry(api, job_id):
    """Runs before the page re-runs, so the list is fetched after the retry."""
    try:
        api.retry(job_id)
        st.session_state.retry_message = (
            True, f"Job {job_id} is queued again (attempts reset to 0).")
    except Exception as e:  # shown on the next run; the list then shows the real state
        st.session_state.retry_message = (False, f"Job {job_id} could not be retried: {e}")


if __name__ == "__main__":  # run as a page of ui/app.py
    run_page(show)
