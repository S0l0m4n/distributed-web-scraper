"""Graph retrieval (scraper/graph_retrieve.py) and graph mode answers, on small graphs built
directly in the tables. Vectors are made up, so each test sets which chunk is nearest."""
import hashlib
import json

import pytest

from scraper import models
from scraper.answer import FACTS_HEADER, graph_context, graph_sources, queue_answer
from scraper.graph_retrieve import HUB, entities, walk
from scraper.queue import claim
from scraper.worker import WORKER_ID, run_job
from tests.test_models import FakeClaude
from tests.test_retrieve import add_version, cache, vec

AGER = "https://en.wikibooks.org/wiki/Cookbook:Ager_Soup"
IRU = "https://en.wikibooks.org/wiki/Cookbook:Iru"
LOCUST = "https://en.wikibooks.org/wiki/Cookbook:Locust_Bean"
QUESTION = "What is the nune in Ager Soup made from?"


def node(conn, type, key, name, url=None):
    props = json.dumps({"url": url} if url else {})
    id = conn.execute("INSERT INTO kg_node (type, key, name, props) VALUES (%s, %s, %s, %s)"
                      " RETURNING id", (type, key, name, props)).fetchone()[0]
    conn.execute("INSERT INTO kg_alias (node_id, alias) VALUES (%s, %s)", (id, name))
    return id


def edge(conn, type, src, dst, chunk_id=None, span="", amount=None):
    props = json.dumps({"amount": amount} if amount else {})
    id = conn.execute("INSERT INTO kg_edge (type, src_id, dst_id, props) VALUES (%s, %s, %s, %s)"
                      " RETURNING id", (type, src, dst, props)).fetchone()[0]
    if chunk_id is not None:
        conn.execute("INSERT INTO kg_evidence (edge_id, document_id, document_version, chunk_id,"
                     " source_url, span) SELECT %s, page_id, document_version, id, source_url,"
                     " %s FROM chunks WHERE id = %s", (id, span, chunk_id))
    return id


def hub(conn, name):
    """An ingredient more than HUB recipes use: a hub."""
    id = node(conn, "Ingredient", name, name)
    for i in range(HUB + 1):
        edge(conn, "USES", node(conn, "Recipe", f"wikibooks:dish {i}", f"Dish {i}"), id)
    return id


def chunk(conn, url, text, vector, setting="large"):
    """A chunk of the page at url: the page's first chunk makes its version; later ones
    join that version, as the chunker cuts one version into both sizes."""
    exists = conn.execute("SELECT 1 FROM chunks WHERE source_url = %s", (url,)).fetchone()
    if not exists:
        add_version(conn, url, [(text, vector)], setting=setting)
    else:
        conn.execute(
            "INSERT INTO chunks (version_id, page_id, document_version, source_url, site,"
            " setting, position, heading_path, text, content_hash, token_count)"
            " SELECT version_id, page_id, document_version, source_url, site, %s,"
            " position + 1, heading_path, %s, %s, 10 FROM chunks WHERE source_url = %s"
            " ORDER BY id DESC LIMIT 1",
            (setting, text, hashlib.sha256(text.encode("utf-8")).hexdigest(), url))
        cache(conn, text, vector, "document")
    return conn.execute("SELECT max(id) FROM chunks WHERE source_url = %s", (url,)).fetchone()[0]


def test_the_longest_name_wins_an_alias_matches_and_a_hub_is_not_an_entity(conn):
    ager = node(conn, "Recipe", "wikibooks:ager soup", "Ager Soup", AGER)
    node(conn, "Ingredient", "soup", "soup")  # inside "ager soup": not matched again
    chili = node(conn, "Ingredient", "chili aji amarillo", "chili, aji amarillo")
    conn.execute("INSERT INTO kg_alias (node_id, alias) VALUES (%s, 'aji amarillo chili')",
                 (chili,))  # a name rule 3 merged into it
    hub(conn, "salt")

    found = entities(conn, "Does Ager Soup use salt or an Aji Amarillo chili?")

    assert [(name, ids, urls) for name, ids, urls in found] == [
        ("aji amarillo chili", [chili], []), ("ager soup", [ager], [AGER])]


def test_the_walk_goes_two_hops_both_ways_and_not_through_a_hub(conn):
    soup = node(conn, "Recipe", "wikibooks:ager soup", "Ager Soup")
    nune = node(conn, "Ingredient", "nune", "nune")
    stew = node(conn, "Recipe", "wikibooks:egusi stew", "Egusi Stew")
    pepper = node(conn, "Ingredient", "pepper", "pepper")
    salt = hub(conn, "salt")
    edge(conn, "USES", soup, nune)
    edge(conn, "USES", stew, nune)  # hop 2, walking the edge backwards
    edge(conn, "USES", stew, pepper)  # hop 3: not reached
    edge(conn, "USES", soup, salt)  # salt is reached, its other recipes aren't

    nodes, edges = walk(conn, {soup})

    assert nodes == {soup: 0, nune: 1, salt: 1, stew: 2}
    assert sorted(edges.values()) == [1, 1, 2]


def test_a_seed_counted_a_hop_out_still_walks_two_hops(conn):
    gelatin = node(conn, "Ingredient", "gelatin", "gelatin")
    agar = node(conn, "Ingredient", "agar", "agar")
    jelly = node(conn, "Recipe", "wikibooks:agar jelly", "Agar Jelly")
    edge(conn, "SUBSTITUTE_FOR", agar, gelatin)
    edge(conn, "USES", jelly, agar)

    nodes, _ = walk(conn, {gelatin: 1})  # a one-word match: "gelatin"

    assert nodes == {gelatin: 1, agar: 2, jelly: 3}


def test_graph_mode_sends_the_best_chunk_of_five_pages_before_second_chunks():
    ranked = [{"source_url": url, "id": i} for i, url in enumerate("aabbccdefgh")]
    assert [c["source_url"] for c in graph_context(ranked)] == list("aabbccde")
    # a, b, c, d and e's best chunks first; then the next by rank: a's, b's and c's
    # second chunks. f, g and h don't fit.


def test_graph_sources_put_a_named_page_first_and_list_only_facts_from_sources_sent(conn):
    ager_chunk = chunk(conn, AGER, "Ager Soup > Ingredients\n2 tsp nune (locust bean cake)",
                       vec(d1=1))  # far from the question, but the question names it
    iru_chunk = chunk(conn, IRU, "Iru > About\nIru is made from locust beans.", vec(d0=1))
    locust_chunk = chunk(conn, LOCUST, "Locust Bean\nThe seeds of the locust tree.", vec(d0=1))
    small = chunk(conn, IRU, "Iru\nNune is iru.", vec(d0=1), setting="small")
    cache(conn, QUESTION, vec(d0=1), "query")
    soup = node(conn, "Recipe", "wikibooks:ager soup", "Ager Soup", AGER)
    iru = node(conn, "Ingredient", "iru", "Iru", IRU)
    locust = node(conn, "Ingredient", "locust bean", "Locust Bean", LOCUST)
    nune = node(conn, "Ingredient", "nune", "nune")
    edge(conn, "REFERS_TO", soup, iru, ager_chunk, "nune (locust bean cake)")
    edge(conn, "MADE_FROM", iru, locust, iru_chunk, "made from locust beans")
    edge(conn, "VARIETY_OF", nune, iru, small, "Nune is iru")  # stated only in a small chunk

    chunks, urls, lines, subgraph = graph_sources(conn, QUESTION)

    # Ager Soup (named) first; then Iru (1 hop) before Locust Bean (2 hops, as near).
    assert [c["id"] for c in chunks][:3] == [ager_chunk, iru_chunk, locust_chunk]
    assert urls[:3] == [AGER, IRU, LOCUST]
    assert lines == ["[1] Ager Soup REFERS_TO Iru", "[2] Iru MADE_FROM Locust Bean"]
    assert {(e["type"], e["source"]) for e in subgraph["edges"]} == {
        ("REFERS_TO", 1), ("MADE_FROM", 2)}
    assert {n["name"] for n in subgraph["nodes"]} == {"Ager Soup", "Iru", "Locust Bean"}


@pytest.fixture
def claude(conn, monkeypatch):
    fake = FakeClaude(text=json.dumps({"refused": False, "claims": [
        {"text": "Iru is made from locust beans.",
         "citations": [{"source": 2, "quote": "made from locust beans"}]}]}))
    monkeypatch.setattr(models, "llm_client", lambda: fake)
    conn.execute("INSERT INTO domain_slots (host, interval_s) VALUES ('anthropic:interactive', 0)")
    return fake


def test_a_graph_mode_answer_job_sends_the_facts_and_returns_the_subgraph(conn, claude):
    ager_chunk = chunk(conn, AGER, "Ager Soup > Ingredients\n2 tsp nune", vec(d1=1))
    iru_chunk = chunk(conn, IRU, "Iru > About\nIru is made from locust beans.", vec(d0=1))
    cache(conn, QUESTION, vec(d0=1), "query")
    soup = node(conn, "Recipe", "wikibooks:ager soup", "Ager Soup", AGER)
    iru = node(conn, "Ingredient", "iru", "Iru", IRU)
    edge(conn, "REFERS_TO", soup, iru, ager_chunk, "nune")
    edge(conn, "MADE_FROM", iru, node(conn, "Ingredient", "locust bean", "locust beans"),
         iru_chunk, "made from locust beans")

    job_id = queue_answer(conn, QUESTION, mode="graph")
    while (job := claim(conn, WORKER_ID)) is not None:
        run_job(conn, job, sites={})

    prompt = claude.sent[0]["messages"][0]["content"]
    assert (f"{FACTS_HEADER}\n[1] Ager Soup REFERS_TO Iru\n[2] Iru MADE_FROM locust beans"
            "\n\nSources:\n\n[1] (" + AGER) in prompt
    result = conn.execute("SELECT result FROM jobs WHERE id = %s", (job_id,)).fetchone()[0]
    assert result["answer"] == "Iru is made from locust beans. [1]"
    assert result["citations"][0]["url"] == IRU
    assert result["retrieved_urls"] == [AGER, IRU]
    assert len(result["subgraph"]["edges"]) == 2
