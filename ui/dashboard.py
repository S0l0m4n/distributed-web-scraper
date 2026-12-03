"""The dashboard: everyone sees scrape progress, the queue, active workers and errors,
updating every few seconds. Admins can also start scrapes and retry dead jobs."""
import streamlit as st

from ui.fmt import DASH, when
from ui.login import shows_api_errors

REFRESH = 5  # seconds between updates of the live parts (polling the API)


def show(api, role):
    st.header("Dashboard")
    live_status(api)
    if role == "admin":
        st.divider()
        start_form(api)
        dead_letter_queue(api)


@st.fragment(run_every=REFRESH)  # only this part re-runs every REFRESH seconds
@shows_api_errors
def live_status(api):
    health = api.health()
    for column, (label, value) in zip(st.columns(4), [
            ("Queue", health["queue_length"]), ("Running", health["running"]),
            ("Dead", health["dead"]), ("Active workers", health["active_workers"])]):
        column.metric(label, value)

    st.subheader("Recent scrapes")
    scrapes = api.scrapes()
    if not scrapes:
        st.caption("No scrapes yet.")
        return
    st.dataframe([scrape_row(s) for s in scrapes], hide_index=True, column_config={
        "progress": st.column_config.ProgressColumn("progress", min_value=0, max_value=1)})

    chosen = st.selectbox("Errors and rejected documents of scrape", [s["id"] for s in scrapes],
                          key="scrape_id")
    detail = api.scrape(chosen)
    if detail["errors"]:
        st.markdown("**Job errors** (most recent 20)")
        st.dataframe([{"url": e["url"], "status": e["status"], "attempts": e["attempts"],
                       "error": e["error"], "when": when(e["finished_at"])}
                      for e in detail["errors"]], hide_index=True)
    if detail["rejections"]:
        st.markdown("**Rejected documents** (fetched, but not a valid recipe)")
        st.dataframe([{"url": r["url"], "reason": r["reason"], "fetched": when(r["fetched_at"])}
                      for r in detail["rejections"]], hide_index=True)
    if not detail["errors"] and not detail["rejections"]:
        st.caption(f"Scrape {chosen}: no errors, no rejected documents.")

    with st.expander("Workers"):
        st.dataframe([{"worker": w["worker_id"], "active": "yes" if w["active"] else "no",
                       "started": when(w["started_at"]), "last seen": when(w["last_seen"]),
                       "jobs done": w["jobs_done"]} for w in api.workers()], hide_index=True)


def scrape_row(s):
    jobs = s["jobs"]
    total = sum(jobs.values())
    handled = total - jobs["queued"] - jobs["running"]
    return {"id": s["id"], "site": s["site"], "kind": s["kind"], "started": when(s["started_at"]),
            "progress": handled / total if total else 0, "jobs": f"{handled}/{total}",
            "dead": jobs["dead"], "finished": when(s["finished_at"]) if s["finished"] else DASH}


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
        url_col.text(f"{job['id']}: {job['url']}")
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
