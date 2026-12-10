"""Tests for embedding chunks (scraper/embed.py and the embed job), with a fake Voyage:
no network, no key."""
from types import SimpleNamespace

import pytest

from scraper import models
from scraper.chunk import store_chunks
from scraper.embed import batches, queue_missing, queue_version_embeds
from scraper.queue import claim
from scraper.worker import WORKER_ID, run_job
from tests.test_chunk import save_bread


@pytest.fixture
def voyage(conn, monkeypatch):
    """A fake Voyage: records each request's texts, answers with 1,024-number vectors."""
    monkeypatch.delenv("VOYAGE_MODEL", raising=False)
    sent = []

    def fake_post(body):
        sent.append(body["input"])
        data = [{"index": i, "embedding": [0.5] * 1024} for i in range(len(body["input"]))]
        return SimpleNamespace(status_code=200, headers={}, text="",
                               json=lambda: {"data": data, "usage": {"total_tokens": 10}})

    monkeypatch.setattr(models, "voyage_post", fake_post)
    for host in ("local", "voyage:bulk"):
        conn.execute("INSERT INTO domain_slots (host, interval_s) VALUES (%s, 0)", (host,))
    return sent


def chunked_bread(conn):
    """The banana bread page saved and chunked, its chunk job out of the way."""
    version_id = save_bread(conn)
    store_chunks(conn, version_id)
    conn.execute("DELETE FROM jobs")
    return version_id


def run_all(conn):
    while (job := claim(conn, WORKER_ID)) is not None:
        run_job(conn, job, sites={})


def count(conn, sql):
    return conn.execute(sql).fetchone()[0]


def test_batches_stop_at_128_texts_or_the_token_cap():
    assert [len(b) for b in batches([(i, 10) for i in range(300)])] == [128, 128, 44]
    assert batches([(1, 60_000), (2, 60_000), (3, 10)]) == [[1], [2, 3]]


def test_an_embed_job_sends_each_distinct_text_once_and_caches_it(conn, voyage):
    version_id = chunked_bread(conn)
    distinct = count(conn, "SELECT count(DISTINCT content_hash) FROM chunks")
    assert count(conn, "SELECT count(*) FROM chunks") > distinct  # sizes share some texts

    assert queue_version_embeds(conn, version_id) == 1
    run_all(conn)
    [texts] = voyage
    assert len(texts) == len(set(texts)) == distinct
    assert count(conn, "SELECT count(*) FROM embedding_cache"
                       " WHERE model = 'voyage-4' AND input_type = 'document'") == distinct
    assert count(conn, "SELECT count(*) FROM model_calls WHERE kind = 'embed'") == 1
    assert conn.execute("SELECT DISTINCT status FROM jobs").fetchall() == [("done",)]


def test_cached_texts_are_never_sent_again(conn, voyage):
    version_id = chunked_bread(conn)
    queue_version_embeds(conn, version_id)
    run_all(conn)
    assert queue_version_embeds(conn, version_id) == 0  # nothing left to embed: no job

    # A job for chunks cached meanwhile (e.g. queued twice) makes no call.
    ids = [r[0] for r in conn.execute("SELECT id FROM chunks").fetchall()]
    conn.execute("INSERT INTO jobs (kind, host, payload) VALUES ('embed', 'voyage:bulk', %s)",
                 (f'{{"chunk_ids": {ids}}}',))
    run_all(conn)
    assert len(voyage) == 1
    assert count(conn, "SELECT count(*) FROM model_calls") == 1


def test_catching_up_queues_only_current_chunks_never_embedded(conn, voyage):
    chunked_bread(conn)
    assert queue_missing(conn) == 1
    assert queue_missing(conn) == 0  # listed by the waiting job
    run_all(conn)
    conn.execute("DELETE FROM model_calls")  # they point at their jobs
    conn.execute("DELETE FROM jobs")
    assert queue_missing(conn) == 0  # cached


def test_a_trial_run_queues_only_the_first_n_jobs_and_the_next_run_the_rest(conn, voyage):
    chunked_bread(conn)
    conn.execute("UPDATE chunks SET token_count = 60000")  # one text per job
    distinct = count(conn, "SELECT count(DISTINCT content_hash) FROM chunks")
    assert queue_missing(conn, limit=2) == 2
    assert queue_missing(conn) == distinct - 2

