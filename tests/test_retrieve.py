"""Tests for hybrid retrieval (scraper/retrieve.py) and the embed_query job. Vectors are
made up and stored directly, so each test sets exactly which chunk is nearest."""
import hashlib
from datetime import datetime, timezone

import pytest

from scraper.embed import vector_text
from scraper.queue import claim
from scraper.retrieve import (
    QueryNotEmbedded,
    hybrid,
    question_hash,
    queue_question,
    wait_for,
)
from scraper.store import save_fetch
from scraper.worker import WORKER_ID, run_job


def vec(**dims):
    """A 1,024-number vector, zero except the named dimensions: vec(d0=1, d1=0.5)."""
    v = [0.0] * 1024
    for name, value in dims.items():
        v[int(name[1:])] = value
    return v


def cache(conn, text, vector, input_type):
    text_hash = (question_hash(text) if input_type == "query"
                 else hashlib.sha256(text.encode("utf-8")).hexdigest())
    conn.execute("INSERT INTO embedding_cache (text_hash, model, input_type, embedding)"
                 " VALUES (%s, 'voyage-4', %s, %s::vector) ON CONFLICT DO NOTHING",
                 (text_hash, input_type, vector_text(vector)))


def ask(conn, question, vector, **kwargs):
    """hybrid() for a question whose vector is already cached (no worker needed)."""
    cache(conn, question, vector, "query")
    return hybrid(conn, question, **kwargs)


def add_version(conn, url, chunks, site="wikibooks", setting="small"):
    """Save a new version of the page at url, with chunks: (text, vector or None) pairs.
    A vector is cached as the chunk's embedding; None leaves the chunk without one."""
    scrape_id = conn.execute("INSERT INTO scrapes (site, max_pages, max_depth)"
                             " VALUES (%s, 10, 1) RETURNING id", (site,)).fetchone()[0]
    page_id, fetch_id = save_fetch(conn, url, site, scrape_id, 200, datetime.now(timezone.utc),
                                   "<html></html>")
    version = conn.execute("SELECT count(*) + 1 FROM document_versions WHERE page_id = %s",
                           (page_id,)).fetchone()[0]
    version_id = conn.execute(
        "INSERT INTO document_versions (page_id, version, content_hash, title, blocks, fetch_id)"
        " VALUES (%s, %s, %s, 'A page', '[]', %s) RETURNING id",
        (page_id, version, f"{url} v{version}", fetch_id)).fetchone()[0]
    for position, (text, vector) in enumerate(chunks):
        conn.execute(
            "INSERT INTO chunks (version_id, page_id, document_version, source_url, site,"
            " setting, position, heading_path, text, content_hash, token_count)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s, 'A page', %s, %s, 10)",
            (version_id, page_id, version, url, site, setting, position, text,
             hashlib.sha256(text.encode("utf-8")).hexdigest()))
        if vector is not None:
            cache(conn, text, vector, "document")
    return page_id


def by_text(chunks):
    return {c["text"]: c for c in chunks}


def test_a_chunk_found_by_both_sides_outranks_ones_found_first_by_only_one(conn):
    add_version(conn, "https://x.org/a", [("hard crack sugar syrup", None)])  # keyword only
    add_version(conn, "https://x.org/b", [("sugar", vec(d0=1, d1=1))])  # both, 2nd in each
    add_version(conn, "https://x.org/c", [("an unrelated page", vec(d0=1))])  # vector only
    chunks, urls = ask(conn, "hard crack sugar", vec(d0=1))
    found = by_text(chunks)
    assert (found["hard crack sugar syrup"]["keyword_rank"],
            found["hard crack sugar syrup"]["vector_rank"]) == (1, None)
    assert (found["sugar"]["keyword_rank"], found["sugar"]["vector_rank"]) == (2, 2)
    assert (found["an unrelated page"]["keyword_rank"],
            found["an unrelated page"]["vector_rank"]) == (None, 1)
    # 1/62 + 1/62 beats 1/61.
    assert urls == ["https://x.org/b", "https://x.org/a", "https://x.org/c"]


def test_the_keyword_side_matches_any_of_the_words_and_ranks_more_of_them_higher(conn):
    add_version(conn, "https://x.org/a", [("French toast with cinnamon", None),
                                          ("Cook the pasta", None),
                                          ("Banana bread", None)])
    chunks, _ = ask(conn, "How long do I cook French toast?", vec(d0=1))
    assert [(c["text"], c["keyword_rank"]) for c in chunks] == [
        ("French toast with cinnamon", 1), ("Cook the pasta", 2)]


def test_only_current_versions_of_pages_not_removed_are_searched(conn):
    stew = "https://x.org/stew"
    add_version(conn, stew, [("beef stew", vec(d0=1))])
    add_version(conn, stew, [("lamb stew", vec(d0=1))])  # version 2 replaces it
    gone = add_version(conn, "https://x.org/gone", [("beef jerky", vec(d0=1))])
    conn.execute("UPDATE pages SET removed_at = now() WHERE id = %s", (gone,))
    chunks, urls = ask(conn, "beef", vec(d0=1))
    assert [(c["text"], c["document_version"], c["keyword_rank"]) for c in chunks] == [
        ("lamb stew", 2, None)]  # found by its vector only: no "beef" in it
    assert urls == [stew]


def test_testfaults_is_searched_only_when_the_site_filter_names_it(conn):
    add_version(conn, "https://x.org/stew", [("beef stew", vec(d0=1))])
    add_version(conn, "http://testserver:8080/stew", [("beef stew", vec(d0=1))],
                site="testfaults")
    assert ask(conn, "beef", vec(d0=1))[1] == ["https://x.org/stew"]
    assert ask(conn, "beef", vec(d0=1), site="testfaults")[1] == ["http://testserver:8080/stew"]
    assert ask(conn, "beef", vec(d0=1), site="wikibooks")[1] == ["https://x.org/stew"]


def test_one_chunk_size_is_searched_at_a_time(conn):
    add_version(conn, "https://x.org/small", [("beef stew", vec(d0=1))])
    add_version(conn, "https://x.org/large", [("beef stew with onions", vec(d0=1))],
                setting="large")
    assert ask(conn, "beef", vec(d0=1))[1] == ["https://x.org/small"]
    assert ask(conn, "beef", vec(d0=1), setting="large")[1] == ["https://x.org/large"]


def test_the_urls_are_the_first_k_distinct_ones_in_rank_order(conn):
    add_version(conn, "https://x.org/a", [("one", vec(d0=1)), ("two", vec(d0=1, d1=0.1))])
    add_version(conn, "https://x.org/b", [("three", vec(d0=1, d1=0.5))])
    add_version(conn, "https://x.org/c", [("four", vec(d0=1, d1=2))])
    chunks, urls = ask(conn, "zebra", vec(d0=1), k=2)
    assert [c["text"] for c in chunks] == ["one", "two", "three", "four"]
    assert urls == ["https://x.org/a", "https://x.org/b"]


def run_all(conn):
    while (job := claim(conn, WORKER_ID)) is not None:
        run_job(conn, job, sites={})


def test_a_question_is_embedded_once_by_an_embed_query_job_then_comes_from_the_cache(
        conn, voyage):
    first = queue_question(conn, "How do I make toffee?")
    second = queue_question(conn, "How do I make  toffee? ")  # same question, other spacing
    assert first is not None and second is not None  # neither cached yet
    run_all(conn)
    assert voyage == [["How do I make toffee?"]]  # the second job found it cached
    assert conn.execute("SELECT kind, host, priority, status FROM jobs ORDER BY id").fetchall() == [
        ("embed_query", "voyage:interactive", 10, "done")] * 2
    assert conn.execute("SELECT count(*) FROM embedding_cache"
                        " WHERE input_type = 'query'").fetchone()[0] == 1
    assert queue_question(conn, "How do I make toffee?") is None  # cached: no job


def test_waiting_for_a_question_stops_when_its_job_is_dead_or_too_slow(conn):
    dead = queue_question(conn, "dead")
    conn.execute("UPDATE jobs SET status = 'dead', last_error = 'HTTP 400' WHERE id = %s",
                 (dead,))
    with pytest.raises(QueryNotEmbedded, match="HTTP 400"):
        wait_for(conn, dead)
    with pytest.raises(QueryNotEmbedded, match="not done after"):
        wait_for(conn, queue_question(conn, "slow"), timeout=0.2)
