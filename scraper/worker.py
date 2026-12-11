"""Worker: take jobs from the jobs table one at a time, forever. Stop with Ctrl+C.

Run from the repo root: python -m scraper.worker
"""
import os
import signal
import socket
import time
import traceback
from datetime import datetime, timezone

import requests
from pydantic import ValidationError

from scraper.answer import answer
from scraper.browser import BrowserError, fetch_rendered
from scraper.chunk import store_chunks
from scraper.config import USER_AGENT, load_sites
from scraper.db import connect, create_tables
from scraper.embed import queue_version_embeds, save_vectors, uncached
from scraper.extract import make_document, rejection_reason
from scraper.kg_extract import (
    drop_old_evidence,
    extract,
    queue_version_extracts,
    replaced,
    save_reply,
    store_graph,
)
from scraper.links import canonical_url, extract_links, is_document, link_kind
from scraper.models import Permanent, RateLimited, Temporary, embed, llm_client
from scraper.queue import (
    LostJob,
    claim,
    finish,
    queue_links,
    queue_redirect,
    retry,
    seconds_until_free,
)
from scraper.retries import outcome, retry_delay
from scraper.retrieve import is_cached, question_hash
from scraper.robots import RobotsUnavailable, allowed
from scraper.store import reject, save_fetch, save_version
from scraper.urls import normalize

# A name for this worker, e.g. "stickerbrush-12345" (computer name + process id).
WORKER_ID = f"{socket.gethostname()}-{os.getpid()}"
IDLE_SLEEP = 2  # longest wait when no job is claimable, before asking again
MIN_SLEEP = 0.05  # shortest wait, so a worker never asks the database in a tight loop
HEARTBEAT_EVERY = 5  # seconds between "still alive" updates in the workers table
# Test only: pause this many seconds after fetching, so a worker can be killed mid-job.
DEBUG_JOB_DELAY = float(os.environ.get("DEBUG_JOB_DELAY", "0"))


def links_to_queue(resp, site):
    """The (url, kind) pairs worth queueing from this response, or [] if none."""
    if site is None or resp.status_code != 200 or "html" not in resp.headers.get(
        "Content-Type", ""
    ):
        return []
    found = extract_links(resp.text, resp.url)  # resp.url: after redirects
    return [(u, kind) for u in found if (kind := link_kind(u, site))]


def document_or_reason(resp, url, site_name, site, fetched_at):
    """(Document, None) if the page is a valid document; (None, reason) if it is a
    document URL that failed validation; (None, None) if it isn't a document."""
    if site is None or not is_document(url, site) or "html" not in resp.headers.get(
        "Content-Type", ""
    ):
        return None, None
    try:
        return make_document(resp.text, url, site_name, site, fetched_at), None
    except ValidationError as e:
        return None, rejection_reason(e)


def alias_of(resp, url, site):
    """The real page's URL if this document URL is another name for it, else None.

    The real URL is the page's canonical link, else where an HTTP redirect ended. Only
    document URLs are checked (a category's page 2 names page 1 as canonical), and only a
    real URL that is itself a document of the site counts: a canonical link to another
    host or a list page never discards a document."""
    if site is None or not is_document(url, site) or "html" not in resp.headers.get(
        "Content-Type", ""
    ):
        return None
    real = canonical_url(resp.text, resp.url) or normalize(resp.url)
    if real and real != url and is_document(real, site):
        return real
    return None


def stop_on_sigterm():
    """Make SIGTERM (what `docker stop` sends) a request: finish the current job, then exit.

    Without this Python dies at once, and the job waits out its lease and loses an
    attempt. Returns a function that tells whether the signal has come, like a flag set in
    an interrupt handler and checked in the main loop.
    """
    received = []
    signal.signal(signal.SIGTERM, lambda signum, frame: received.append(signum))
    return lambda: bool(received)


# Create this worker's row, or update its last_seen time.
HEARTBEAT = """
INSERT INTO workers (worker_id) VALUES (%s)
ON CONFLICT (worker_id) DO UPDATE SET last_seen = now();
"""


def heartbeat(conn, worker_id, last_sent=0.0):
    """Tell the database this worker is alive, at most every HEARTBEAT_EVERY seconds.

    last_sent: time.monotonic() of the previous heartbeat. Returns the new value.
    """
    now = time.monotonic()
    if now - last_sent < HEARTBEAT_EVERY:
        return last_sent
    conn.execute(HEARTBEAT, (worker_id,))
    return now


def idle_wait(conn):
    """Seconds to wait when nothing is claimable: until a busy host with work is free
    again, within MIN_SLEEP..IDLE_SLEEP. IDLE_SLEEP if there's no work at all."""
    wait = seconds_until_free(conn)
    if wait is None:
        return IDLE_SLEEP
    return min(IDLE_SLEEP, max(MIN_SLEEP, wait))


def retry_later(conn, job, error, retry_after=None, pause_host=False):
    """This attempt failed: put the job back with a wait, or dead if it was the last."""
    delay = retry_delay(job.attempts, retry_after)
    if retry(conn, job, WORKER_ID, error, delay, pause_host) == "dead":
        print(f"[{WORKER_ID}] job {job.id}: {error}; dead after {job.attempts} attempts")
    else:
        print(f"[{WORKER_ID}] job {job.id}: {error}; retry in {delay:.0f} s")


def run_fetch(conn, job, sites):
    """A fetch job: check robots.txt, download the page, save it, queue its links."""
    url = job.url
    try:
        if not allowed(url):  # robots.txt says no: never request the page
            finish(conn, job.id, WORKER_ID, "skipped", "blocked by robots.txt")
            print(f"[{WORKER_ID}] job {job.id}: skipped, blocked by robots.txt")
            return
        if sites.get(job.site, {}).get("render") == "browser":
            resp = fetch_rendered(url)  # pages drawn by JavaScript
        else:
            resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=10)
    except (requests.RequestException, BrowserError, RobotsUnavailable) as e:
        # Timeout, connection error, robots.txt unreadable: temporary.
        retry_later(conn, job, str(e))
        return

    if DEBUG_JOB_DELAY:
        print(f"[{WORKER_ID}] job {job.id}: debug pause {DEBUG_JOB_DELAY:g} s")
        time.sleep(DEBUG_JOB_DELAY)

    result = outcome(resp.status_code)
    if result == "retry":
        # 429 and 503 mean "slow down": the whole host waits, not just this job.
        retry_later(conn, job, f"HTTP {resp.status_code}",
                    retry_after=resp.headers.get("Retry-After"),
                    pause_host=resp.status_code in (429, 503))
        return
    if result == "removed":  # 404/410: the page is gone
        # Keep the fetch and mark the page removed (its versions stay),
        # together with finishing the job.
        with conn.transaction():
            save_fetch(conn, url, job.site, job.scrape_id, resp.status_code,
                       datetime.now(timezone.utc), resp.text)
            finish(conn, job.id, WORKER_ID, "removed", f"HTTP {resp.status_code}")
        print(f"[{WORKER_ID}] job {job.id}: HTTP {resp.status_code}, page removed")
        return
    if result == "dead":  # another 4xx: retrying won't help
        finish(conn, job.id, WORKER_ID, "dead", f"HTTP {resp.status_code}")
        print(f"[{WORKER_ID}] job {job.id}: HTTP {resp.status_code}, dead")
        return

    site = sites.get(job.site)
    real = alias_of(resp, url, site)
    if real is not None:
        # Another name for a page (a MediaWiki redirect): keep the fetch as a
        # record, make no document, and fetch the real page under its own URL.
        with conn.transaction():
            save_fetch(conn, url, job.site, job.scrape_id, resp.status_code,
                       datetime.now(timezone.utc), resp.text)
            added = queue_redirect(conn, job, real) if link_kind(real, site) else 0
            finish(conn, job.id, WORKER_ID, "skipped", f"alias of {real}")
        print(f"[{WORKER_ID}] job {job.id}: alias of {real}, "
              f"{'queued' if added else 'not queued'}")
        return

    links = links_to_queue(resp, site)
    fetched_at = datetime.now(timezone.utc)
    # Clean and check before the transaction: no locks held while parsing.
    doc, reason = document_or_reason(resp, url, job.site, site, fetched_at)

    # Save the raw page and the document, queue the links and mark the job
    # done together: all or nothing. If finish() raises LostJob, all of it
    # rolls back.
    with conn.transaction():
        page_id, fetch_id = save_fetch(conn, url, job.site, job.scrape_id,
                                       resp.status_code, fetched_at, resp.text)
        if doc is not None:
            version = save_version(conn, page_id, fetch_id, doc)
            result = f"version {version}" if version else "unchanged"
        elif reason is not None:
            reject(conn, fetch_id, reason)
            result = f"rejected: {reason}"
        else:
            result = "not a document"
        added = queue_links(conn, job, links)
        finish(conn, job.id, WORKER_ID, "done")
    print(f"[{WORKER_ID}] job {job.id}: {resp.status_code}, saved, {result}, "
          f"{added} new jobs from {len(links)} links")


def run_chunk(conn, job, sites):
    """A chunk job: cut one document version into chunks, in both sizes, store them, and
    queue embed jobs for the ones whose text isn't embedded yet, and an extract job for
    each large chunk (graph extraction). The graph rows of the page's older versions go
    first: the new chunks' extract jobs store the page's graph again."""
    version_id = job.payload["version_id"]
    with conn.transaction():  # the chunks, the cleanup, their jobs and the job's end, or none
        added = store_chunks(conn, version_id)
        _, edges, nodes = drop_old_evidence(conn, version_id)
        queued = queue_version_embeds(conn, version_id)
        extracts = queue_version_extracts(conn, version_id)
        finish(conn, job.id, WORKER_ID, "done")
    print(f"[{WORKER_ID}] job {job.id}: {added} chunks stored, {edges} edges and {nodes} nodes"
          f" of older versions deleted, {queued} embed jobs and {extracts} extract jobs queued")


def run_embed(conn, job, sites):
    """An embed job: embed the listed chunks' texts that aren't cached yet, and cache them.

    The provider is called outside a transaction (no locks held while waiting on the
    network); the vectors and the job's end are saved together."""
    missing = uncached(conn, job.payload["chunk_ids"])
    hashes = [text_hash for _, _, text_hash, _ in missing]
    texts = [text for _, _, _, text in missing]
    vectors = embed(conn, texts, "document", job.id) if texts else []
    with conn.transaction():
        save_vectors(conn, hashes, vectors)
        finish(conn, job.id, WORKER_ID, "done")
    print(f"[{WORKER_ID}] job {job.id}: {len(vectors)} texts embedded")


def run_embed_query(conn, job, sites):
    """An embed_query job: embed a question for retrieval, and cache its vector. A
    question asked twice before the first job ran is embedded once."""
    text = job.payload["text"]
    text_hash = question_hash(text)
    vectors = [] if is_cached(conn, text_hash) else embed(conn, [text], "query", job.id)
    with conn.transaction():
        save_vectors(conn, [text_hash], vectors, "query")
        finish(conn, job.id, WORKER_ID, "done")
    print(f"[{WORKER_ID}] job {job.id}: question embedded" if vectors
          else f"[{WORKER_ID}] job {job.id}: question already cached")


def run_answer(conn, job, sites):
    """An answer job: retrieve, ask the LLM, check the citations (scraper/answer.py). The
    result is stored on the job, for the API polling it."""
    p = job.payload
    result = answer(conn, p["question"], p.get("site"), p.get("setting", "small"), job.id,
                    p.get("mode", "rag"))
    finish(conn, job.id, WORKER_ID, "done", result=result)
    print(f"[{WORKER_ID}] job {job.id}: answered with {len(result['citations'])} citations"
          if not result["refused"] else f"[{WORKER_ID}] job {job.id}: refused")


def run_extract(conn, job, sites):
    """An extract job: one chunk's nodes and edges for the knowledge graph
    (scraper/kg_extract.py). The model is asked outside a transaction (or not at all, if
    the text's reply is cached); the reply, the graph rows and the job's end are saved
    together. A chunk of a page version already replaced stores nothing: its page's
    newer version has deleted that version's graph rows."""
    chunk_id = job.payload["chunk_id"]
    chunk = reply = from_cache = None
    if not replaced(conn, chunk_id):  # no model call for a version already replaced
        chunk, reply, from_cache = extract(conn, chunk_id, job.id)
    with conn.transaction():
        if reply is not None and not from_cache:
            save_reply(conn, chunk, reply)  # paid for: kept even if the version was replaced
        # Asked again with the page locked: a new version may have come while the model worked.
        if reply is None or replaced(conn, chunk_id, lock=True):
            finish(conn, job.id, WORKER_ID, "skipped", "old version")
            print(f"[{WORKER_ID}] job {job.id}: skipped, the page has a newer version")
            return
        stored, rejected = store_graph(conn, chunk, reply, job.id)
        finish(conn, job.id, WORKER_ID, "done")
    print(f"[{WORKER_ID}] job {job.id}: {stored} edges stored, {rejected} rejected"
          + (" (cached reply)" if from_cache else ""))


# Job kind -> the function that does it.
HANDLERS = {"fetch": run_fetch, "chunk": run_chunk, "embed": run_embed,
            "embed_query": run_embed_query, "answer": run_answer, "extract": run_extract}


def run_job(conn, job, sites):
    """Do one claimed job with the handler for its kind, and record how it went.

    A job of a kind no handler knows is dead at once: retrying can't help. An exception
    from the handler is a failed attempt (see failed()).
    """
    if job.kind == "fetch":
        print(f"[{WORKER_ID}] job {job.id} (attempt {job.attempts}, depth {job.depth}): {job.url}")
    else:
        print(f"[{WORKER_ID}] job {job.id} (attempt {job.attempts}): {job.kind}")
    try:
        handler = HANDLERS.get(job.kind)
        if handler is None:
            finish(conn, job.id, WORKER_ID, "dead", f"no handler for kind {job.kind}")
            print(f"[{WORKER_ID}] job {job.id}: no handler for kind {job.kind}, dead")
            return
        handler(conn, job, sites)
    except LostJob:
        print(f"[{WORKER_ID}] job {job.id}: lease expired and job taken over, "
              "result discarded")
    except Exception as e:
        try:
            failed(conn, job, e)
        except LostJob:
            pass  # another worker has it now


def failed(conn, job, error):
    """Record a failed attempt by what went wrong. (If the database itself is gone, this
    fails too and the worker exits; Docker restarts it.)"""
    if isinstance(error, RateLimited):  # the provider asked every worker to slow down
        retry_later(conn, job, str(error), retry_after=error.retry_after, pause_host=True)
    elif isinstance(error, Temporary):
        retry_later(conn, job, str(error))
    elif isinstance(error, Permanent):
        finish(conn, job.id, WORKER_ID, "dead", str(error))
        print(f"[{WORKER_ID}] job {job.id}: {error}, dead")
    else:
        # A bug in our code on an odd page or model answer: count it as a failed attempt,
        # so the job ends dead after MAX_ATTEMPTS instead of crashing workers forever.
        traceback.print_exc()
        retry_later(conn, job, f"{type(error).__name__}: {error}")


def warm_up():
    """Load the LLM client now (seconds: the Anthropic SDK is big), so the first question
    a worker answers doesn't wait for it. Commands that never call the LLM skip this."""
    try:
        llm_client()
    except Exception as e:  # no key, say: answer jobs will fail with the real error
        print(f"[{WORKER_ID}] LLM client not loaded: {e}")


def main():
    print(f"[{WORKER_ID}] started")
    asked_to_stop = stop_on_sigterm()
    sites = load_sites()
    warm_up()
    with connect() as conn:
        create_tables(conn)
        last_heartbeat = 0.0
        while not asked_to_stop():
            last_heartbeat = heartbeat(conn, WORKER_ID, last_heartbeat)
            job = claim(conn, WORKER_ID)
            if job is None:
                time.sleep(idle_wait(conn))  # nothing claimable now: wait, then ask again
                continue
            run_job(conn, job, sites)
            # No pause here: claim() only hands out a job whose host is free (domain_slots).
    print(f"[{WORKER_ID}] stopped")


if __name__ == "__main__":
    main()
