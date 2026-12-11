"""Tests for cited answers (scraper/answer.py and the answer job), with a fake Claude."""
import json

import pytest

from scraper import models
from scraper.answer import (
    REFUSAL,
    Reply,
    checked,
    interleave,
    named_sites,
    normalise,
    queue_answer,
    sources,
)
from scraper.queue import claim
from scraper.worker import WORKER_ID, run_job
from tests.test_models import FakeClaude
from tests.test_retrieve import add_version, cache, vec

CHUNKS = [
    {"source_url": "https://x.org/toast", "page_id": 1, "heading_path": "Toast > Details",
     "text": "Toast > Details\nTotal Time: 25 min\nServes 2"},
    {"source_url": "https://x.org/cake", "page_id": 2, "heading_path": "Cake > Method",
     "text": "Cake > Method\nBake for 45 minutes, until golden."},
]


def reply(*claims, refused=False):
    """A Reply from (text, [(source, quote), ...]) pairs."""
    return Reply.model_validate({"refused": refused, "claims": [
        {"text": text, "citations": [{"source": s, "quote": q} for s, q in cites]}
        for text, cites in claims]})


def test_quotes_match_whatever_the_case_spacing_quote_marks_and_dashes():
    assert normalise("“Bake  for 45\nMINUTES” – golden") == '"bake for 45 minutes" - golden'


def test_citations_of_sources_not_sent_or_quotes_not_in_their_source_are_dropped():
    result = checked(reply(
        ("Total time is 25 minutes.", [(1, "total time:  25 MIN")]),  # kept: same words
        ("It bakes for 15 minutes.", [(2, "Bake for 15 minutes")]),  # dropped: wrong number
        ("It serves 4.", [(3, "Serves 4")]),  # dropped: there is no source 3
        ("Bake until golden.", [(2, "until golden"), (9, "golden")]),  # one of two kept
    ), CHUNKS)
    assert result["answer"] == "Total time is 25 minutes. [1] Bake until golden. [2]"
    assert [(c["n"], c["url"], c["quote"]) for c in result["citations"]] == [
        (1, "https://x.org/toast", "total time:  25 MIN"),
        (2, "https://x.org/cake", "until golden")]
    assert result["refused"] is False


def test_citations_are_numbered_in_order_of_first_use_and_reused():
    result = checked(reply(("Bake it.", [(2, "Bake for 45 minutes")]),
                           ("Serve it.", [(1, "Serves 2"), (2, "Bake for 45 minutes")])),
                     CHUNKS)
    assert result["answer"] == "Bake it. [1] Serve it. [2][1]"
    assert [c["page_id"] for c in result["citations"]] == [2, 1]


def test_no_checked_claim_left_or_a_refusal_from_the_model_is_a_refusal():
    unsupported = checked(reply(("It is gluten-free.", [(1, "gluten-free")])), CHUNKS)
    bare = checked(reply(refused=True), CHUNKS)
    for result in (unsupported, bare):
        assert result == {"answer": REFUSAL, "refused": True, "citations": []}


def test_a_refusal_keeps_its_checked_claims_as_the_explanation():
    result = checked(reply(("The sources don't say.", [(1, "Serves 2")]),
                           ("It is gluten-free.", [(1, "gluten-free")]),  # dropped: unsupported
                           refused=True), CHUNKS)
    assert result["refused"] is True
    assert result["answer"] == "The sources don't say. [1]"
    assert [c["quote"] for c in result["citations"]] == ["Serves 2"]


@pytest.fixture
def claude(conn, monkeypatch):
    """A fake Claude whose reply cites source 1 of whatever it's sent."""
    fake = FakeClaude(text=json.dumps({"refused": False, "claims": [
        {"text": "The stew uses lamb.", "citations": [{"source": 1, "quote": "500 g lamb"}]}]}))
    monkeypatch.setattr(models, "llm_client", lambda: fake)
    conn.execute("INSERT INTO domain_slots (host, interval_s) VALUES ('anthropic:interactive', 0)")
    return fake


def run_all(conn):
    while (job := claim(conn, WORKER_ID)) is not None:
        run_job(conn, job, sites={})


def test_an_answer_job_sends_the_numbered_chunks_and_stores_the_checked_answer(conn, claude):
    add_version(conn, "https://x.org/stew", [("Stew > Ingredients\n500 g lamb", vec(d0=1))])
    add_version(conn, "https://x.org/soup", [("Soup > Ingredients\n1 l water", vec(d1=1))])
    cache(conn, "What meat is in the stew?", vec(d0=1), "query")
    job_id = queue_answer(conn, "What meat is in the stew?")
    run_all(conn)

    [request] = claude.sent
    prompt = request["messages"][0]["content"]
    assert "Question: What meat is in the stew?" in prompt
    assert "[1] (https://x.org/stew)\nStew > Ingredients\n500 g lamb" in prompt
    assert "[2] (https://x.org/soup)" in prompt
    assert request["output_config"]["format"]["schema"]["required"] == ["refused", "claims"]

    kind, host, priority, status, result = conn.execute(
        "SELECT kind, host, priority, status, result FROM jobs WHERE id = %s",
        (job_id,)).fetchone()
    assert (kind, host, priority, status) == ("answer", "anthropic:interactive", 10, "done")
    assert result["answer"] == "The stew uses lamb. [1]"
    assert result["citations"][0]["url"] == "https://x.org/stew"
    assert result["retrieved_urls"] == ["https://x.org/stew", "https://x.org/soup"]
    assert conn.execute("SELECT kind FROM model_calls").fetchall() == [("answer",)]


def test_an_answer_job_for_a_question_not_embedded_is_dead_without_waiting(conn, claude):
    job_id = queue_answer(conn, "Never embedded?")
    run_all(conn)
    status, error = conn.execute("SELECT status, last_error FROM jobs WHERE id = %s",
                                 (job_id,)).fetchone()
    assert status == "dead" and "isn't embedded" in error
    assert claude.sent == []
    assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 1  # no job queued


def test_the_sites_a_question_names_are_found_in_the_order_it_names_them():
    assert named_sites("How is the aubergine charred in the Life & Lemons baba ganoush and"
                       " in TheMealDB's baba ghanoush?") == ["life-and-lemons", "mealdb"]
    assert named_sites("Does the Wikibooks soup differ from Life and Lemons'?") == [
        "wikibooks", "life-and-lemons"]
    assert named_sites("What is the total time for French toast?") == []


def test_interleave_takes_one_from_each_list_in_turn():
    assert interleave([[1, 2, 3], ["a"], [True, False]]) == [1, "a", True, 2, False, 3]
    assert interleave([]) == []


def add_site_chunks(conn):
    """Life & Lemons has five chunks nearer the question than TheMealDB's one; Wikibooks
    has the nearest of all."""
    for i in range(5):
        add_version(conn, f"https://life-and-lemons.com/dip-{i}",
                    [(f"Dip {i} > Method\nChar the aubergine", vec(d0=1, d1=i / 10))],
                    site="life-and-lemons")
    add_version(conn, "http://spa:8080/spa/recipe/1",
                [("Dip > Method\nGrill the aubergine", vec(d0=1, d1=2))], site="mealdb")
    add_version(conn, "https://en.wikibooks.org/wiki/Dip",
                [("Dip > Method\nRoast the aubergine", vec(d0=1))])


def test_two_named_sites_each_get_an_equal_share_of_the_sources(conn):
    add_site_chunks(conn)
    question = "How do Life & Lemons and TheMealDB char the aubergine?"
    cache(conn, question, vec(d0=1), "query")
    chunks, urls = sources(conn, question)
    assert [c["site"] for c in chunks[:2]] == ["life-and-lemons", "mealdb"]
    assert {c["site"] for c in chunks} == {"life-and-lemons", "mealdb"}  # Wikibooks: not named
    assert urls[:2] == ["https://life-and-lemons.com/dip-0", "http://spa:8080/spa/recipe/1"]


def test_one_named_site_is_searched_alone_and_a_site_filter_overrides_names(conn):
    add_site_chunks(conn)
    question = "How does TheMealDB char the aubergine?"
    cache(conn, question, vec(d0=1), "query")
    assert sources(conn, question)[1] == ["http://spa:8080/spa/recipe/1"]
    assert sources(conn, question, site="wikibooks")[1] == ["https://en.wikibooks.org/wiki/Dip"]
    unnamed = "How do you char the aubergine?"
    cache(conn, unnamed, vec(d0=1), "query")
    assert {c["site"] for c in sources(conn, unnamed)[0]} == {
        "life-and-lemons", "mealdb", "wikibooks"}  # no site named: every site


def test_the_last_2_of_8_sources_go_to_pages_not_already_sent(conn):
    # Page 0 has the 8 nearest chunks; pages 1 and 2 are further away.
    for page, count in enumerate([8, 2, 1]):
        add_version(conn, f"https://x.org/{page}",
                    [(f"Page {page} part {i}", vec(d0=1, d1=page + i / 10)) for i in range(count)])
    cache(conn, "Which page?", vec(d0=1), "query")
    assert [c["text"] for c in sources(conn, "Which page?")[0]] == [
        *(f"Page 0 part {i}" for i in range(6)), "Page 1 part 0", "Page 2 part 0"]


def test_with_one_page_all_8_sources_come_from_it(conn):
    add_version(conn, "https://x.org/0",
                [(f"Page 0 part {i}", vec(d0=1, d1=i / 10)) for i in range(10)])
    cache(conn, "Which page?", vec(d0=1), "query")
    assert [c["text"] for c in sources(conn, "Which page?")[0]] == [
        f"Page 0 part {i}" for i in range(8)]


def test_with_nothing_retrieved_the_answer_is_a_refusal_without_asking_the_llm(conn, claude):
    cache(conn, "What meat is in the stew?", vec(d0=1), "query")  # and no pages at all
    job_id = queue_answer(conn, "What meat is in the stew?")
    run_all(conn)
    result = conn.execute("SELECT result FROM jobs WHERE id = %s", (job_id,)).fetchone()[0]
    assert result == {"answer": REFUSAL, "refused": True, "citations": [], "retrieved_urls": []}
    assert claude.sent == []

