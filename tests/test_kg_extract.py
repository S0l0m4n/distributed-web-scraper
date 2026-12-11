"""Graph extraction (scraper/kg_extract.py) with a fake Claude: no test calls a provider."""
import json
from datetime import datetime, timezone

import pytest

from scraper import kg_extract, models
from scraper.kg_extract import (
    drop_old_evidence,
    normalise_name,
    queue_extracts,
    queue_missing,
    rebuild,
)
from scraper.queue import claim
from scraper.store import save_fetch
from scraper.worker import WORKER_ID, run_job
from tests.test_models import FakeClaude

TERIYAKI = "https://en.wikibooks.org/wiki/Cookbook:Teriyaki_Sauce"
SCALLOPS = "https://en.wikibooks.org/wiki/Cookbook:Bacon-Wrapped_Scallops"
MIRIN = "https://en.wikibooks.org/wiki/Cookbook:Mirin"


def page(conn, url, title, text, doc_type="recipe", recipe=None):
    """Save a page with one version and one large chunk holding text. Returns the chunk id."""
    scrape_id = conn.execute("INSERT INTO scrapes (site, max_pages, max_depth)"
                             " VALUES ('wikibooks', 10, 1) RETURNING id").fetchone()[0]
    page_id, fetch_id = save_fetch(conn, url, "wikibooks", scrape_id, 200,
                                   datetime.now(timezone.utc), "<html></html>")
    version = conn.execute("SELECT count(*) + 1 FROM document_versions WHERE page_id = %s",
                           (page_id,)).fetchone()[0]
    version_id = conn.execute(
        "INSERT INTO document_versions (page_id, version, content_hash, title, blocks,"
        " recipe, doc_type, fetch_id) VALUES (%s, %s, %s, %s, '[]', %s, %s, %s) RETURNING id",
        (page_id, version, f"{url} v{version}", title,
         json.dumps(recipe or {"ingredients": ["x"]}) if doc_type == "recipe" else None,
         doc_type, fetch_id)).fetchone()[0]
    return conn.execute(
        "INSERT INTO chunks (version_id, page_id, document_version, source_url, site, setting,"
        " position, heading_path, text, content_hash, token_count)"
        " VALUES (%s, %s, %s, %s, 'wikibooks', 'large', 0, %s, %s, md5(%s), 10) RETURNING id",
        (version_id, page_id, version, url, title, text, text)).fetchone()[0]


def edge(type, frm, frm_type, to, to_type, span, amount=""):
    return {"type": type, "from": frm, "from_type": frm_type, "to": to, "to_type": to_type,
            "amount": amount, "span": span}


@pytest.fixture
def claude(conn, monkeypatch):
    """A fake Claude; set its reply with reply(fake, subject_type, *edges)."""
    fake = FakeClaude()
    monkeypatch.setattr(models, "llm_client", lambda: fake)
    conn.execute("INSERT INTO domain_slots (host, interval_s) VALUES ('anthropic:bulk', 0)")
    return fake


def reply(fake, *edges, subject_type="none"):
    fake.answer.content[1].text = json.dumps({"subject_type": subject_type, "edges": list(edges)})


def extract(conn, *chunk_ids):
    queue_extracts(conn, list(chunk_ids))
    while (job := claim(conn, WORKER_ID)) is not None:
        run_job(conn, job, sites={})


def rows(conn, sql, *params):
    return conn.execute(sql, params).fetchall()


TERIYAKI_TEXT = "Teriyaki Sauce > Ingredients\n¼ cup soy sauce\n¼ cup mirin"
USES_MIRIN = edge("USES", "Teriyaki Sauce", "Recipe", "mirin", "Ingredient", "¼ cup mirin",
                  amount="¼ cup")


def test_names_are_normalised_to_their_identity_form():
    assert normalise_name("3 Ají Amarillos (fresh)") == "aji amarillo"
    assert normalise_name("¼ cup mirin") == "mirin"
    assert normalise_name("a pinch of salt") == "salt"
    assert normalise_name("2 cloves garlic") == "garlic"
    assert normalise_name("cloves") == "clove"  # the spice: no amount to remove
    assert normalise_name("Tomatoes") == "tomato"
    assert normalise_name("molasses") == "molasses"
    assert normalise_name("1-2-3-4 Cake", amounts=False) == "1-2-3-4 cake"  # a recipe title


def test_a_valid_edge_is_stored_with_its_nodes_aliases_and_evidence(conn, claude):
    chunk_id = page(conn, TERIYAKI, "Teriyaki Sauce", TERIYAKI_TEXT,
                    recipe={"ingredients": ["x"], "total_min": 10, "servings": "4"})
    reply(claude, USES_MIRIN)
    extract(conn, chunk_id)

    nodes = {key: (type, props) for type, key, props in rows(
        conn, "SELECT type, key, props FROM kg_node")}
    assert nodes == {
        "wikibooks:teriyaki sauce": ("Recipe", {"url": TERIYAKI, "site": "wikibooks",
                                                "total_min": 10, "servings": "4"}),
        "mirin": ("Ingredient", {})}
    [(type, src, dst, props, edge_id)] = rows(
        conn, "SELECT e.type, s.key, d.key, e.props, e.id FROM kg_edge e"
              " JOIN kg_node s ON s.id = e.src_id JOIN kg_node d ON d.id = e.dst_id")
    assert (type, src, dst, props) == ("USES", "wikibooks:teriyaki sauce", "mirin",
                                       {"amount": "¼ cup"})
    assert rows(conn, "SELECT document_version, chunk_id, source_url, span FROM kg_evidence"
                      " WHERE edge_id = %s", edge_id) == [(1, chunk_id, TERIYAKI, "¼ cup mirin")]
    assert rows(conn, "SELECT alias FROM kg_alias a JOIN kg_node n ON n.id = a.node_id"
                      " WHERE n.key = 'mirin'") == [("mirin",)]
    assert rows(conn, "SELECT kind FROM model_calls") == [("extract",)]


def test_bad_edges_are_rejected_and_logged_and_the_good_one_kept(conn, claude):
    chunk_id = page(conn, TERIYAKI, "Teriyaki Sauce", TERIYAKI_TEXT)
    reply(claude, USES_MIRIN,
          edge("USES", "Teriyaki Sauce", "Recipe", "saucepan", "Equipment", "¼ cup soy sauce"),
          edge("USES", "Teriyaki Sauce", "Recipe", "sake", "Ingredient", "a splash of sake"))
    extract(conn, chunk_id)

    assert rows(conn, "SELECT count(*) FROM kg_edge") == [(1,)]
    assert rows(conn, "SELECT reason, item ->> 'to' FROM extraction_rejects ORDER BY id") == [
        ("USES must be Recipe -> Ingredient", "saucepan"), ("span not in chunk", "sake")]


def test_a_reference_pages_subject_as_a_recipe_and_placeholder_names_are_rejected(conn, claude):
    iru = "https://en.wikibooks.org/wiki/Cookbook:Iru"
    chunk_id = page(conn, iru, "Iru", "Iru > Use\nIru is made from locust beans. It is used in"
                    " Nigerian cooking, as in Ager Soup. Cuisine: none", doc_type="reference")
    reply(claude,
          edge("MADE_FROM", "Iru", "Ingredient", "locust beans", "Ingredient",
               "made from locust beans"),
          edge("FROM_CUISINE", "Iru", "Recipe", "Nigerian", "Cuisine", "used in Nigerian cooking"),
          edge("FROM_CUISINE", "Ager Soup", "Recipe", "none", "Cuisine", "Cuisine: none"),
          subject_type="Ingredient")
    extract(conn, chunk_id)

    assert rows(conn, "SELECT e.type FROM kg_edge e") == [("MADE_FROM",)]
    assert rows(conn, "SELECT reason FROM extraction_rejects ORDER BY id") == [
        ("a reference page's subject is not a Recipe",), ("empty name",)]
    assert rows(conn, "SELECT count(*) FROM kg_node WHERE type = 'Recipe'") == [(0,)]


def test_two_names_for_one_thing_make_one_node_with_both_aliases(conn, claude):
    teriyaki = page(conn, TERIYAKI, "Teriyaki Sauce", TERIYAKI_TEXT)
    reply(claude, USES_MIRIN)
    extract(conn, teriyaki)
    glaze = page(conn, "https://en.wikibooks.org/wiki/Cookbook:Glaze", "Glaze",
                 "Glaze\n2 tbsp Mirin")
    reply(claude, edge("USES", "Glaze", "Recipe", "Mirin", "Ingredient", "2 tbsp Mirin",
                       amount="2 tbsp"))
    extract(conn, glaze)

    [(node_id,)] = rows(conn, "SELECT id FROM kg_node WHERE type = 'Ingredient'")
    assert {a for (a,) in rows(conn, "SELECT alias FROM kg_alias WHERE node_id = %s",
                               node_id)} == {"Mirin", "mirin"}
    assert rows(conn, "SELECT chunk_id FROM kg_evidence WHERE node_id = %s ORDER BY chunk_id",
                node_id) == [(teriyaki,), (glaze,)]


def test_a_recipe_named_in_another_page_reaches_its_own_pages_node(conn, claude):
    scallops = page(conn, SCALLOPS, "Bacon-Wrapped Scallops",
                    "Bacon-Wrapped Scallops > Procedure\nBrush with Teriyaki Sauce.")
    reply(claude, edge("HAS_COMPONENT", "Bacon-Wrapped Scallops", "Recipe", "Teriyaki Sauce",
                       "Recipe", "Brush with Teriyaki Sauce"))
    extract(conn, scallops)  # the mention comes first: a node with no URL yet
    teriyaki = page(conn, TERIYAKI, "Teriyaki Sauce", TERIYAKI_TEXT)
    reply(claude, USES_MIRIN)
    extract(conn, teriyaki)
    mirin = page(conn, MIRIN, "Mirin", "Mirin\nMirin is a sweet rice wine.", doc_type="reference")
    reply(claude, subject_type="Ingredient")
    extract(conn, mirin)

    assert rows(conn, "SELECT type, key, props ->> 'url' FROM kg_node ORDER BY id") == [
        ("Recipe", "wikibooks:bacon-wrapped scallop", SCALLOPS),
        ("Recipe", "wikibooks:teriyaki sauce", TERIYAKI),  # the mention's node, now with its page
        ("Ingredient", "mirin", MIRIN)]  # the reference page's own node
    chain = rows(conn, """
        SELECT s.name, e.type, d.name FROM kg_edge e
        JOIN kg_node s ON s.id = e.src_id JOIN kg_node d ON d.id = e.dst_id ORDER BY e.id""")
    assert chain == [("Bacon-Wrapped Scallops", "HAS_COMPONENT", "Teriyaki Sauce"),
                     ("Teriyaki Sauce", "USES", "mirin")]


def test_the_same_text_is_sent_to_the_model_once(conn, claude):
    reply(claude, USES_MIRIN)
    # Each version extracted while it is current: a replaced version's job stores nothing.
    extract(conn, page(conn, TERIYAKI, "Teriyaki Sauce", TERIYAKI_TEXT))
    extract(conn, page(conn, TERIYAKI, "Teriyaki Sauce", TERIYAKI_TEXT))  # version 2, same text

    assert len(claude.sent) == 1
    assert rows(conn, "SELECT count(*) FROM extraction_cache") == [(1,)]
    assert rows(conn, "SELECT document_version FROM kg_evidence WHERE edge_id IS NOT NULL"
                      " ORDER BY document_version") == [(1,), (2,)]  # evidence for both


def test_extracting_a_chunk_again_adds_nothing(conn, claude):
    chunk_id = page(conn, TERIYAKI, "Teriyaki Sauce", TERIYAKI_TEXT)
    reply(claude, USES_MIRIN,
          edge("USES", "Teriyaki Sauce", "Recipe", "sake", "Ingredient", "a splash of sake"))
    extract(conn, chunk_id)
    tables = ["kg_node", "kg_alias", "kg_edge", "kg_evidence", "extraction_rejects"]
    before = [rows(conn, f"SELECT count(*) FROM {t}") for t in tables]
    extract(conn, chunk_id)

    assert [rows(conn, f"SELECT count(*) FROM {t}") for t in tables] == before
    assert len(claude.sent) == 1  # the second time from the cache


def test_a_chunk_is_queued_once_per_prompt_version(conn, monkeypatch):
    page(conn, TERIYAKI, "Teriyaki Sauce", TERIYAKI_TEXT)
    assert queue_missing(conn) == 1
    assert queue_missing(conn) == 0  # already queued for this version
    monkeypatch.setattr(kg_extract, "prompt_version", lambda: "a new prompt")
    assert queue_missing(conn, urls=[TERIYAKI]) == 1  # the prompt changed: queued again


def test_a_rebuild_applies_the_current_checks_to_the_cached_replies_without_the_model(
        conn, claude, monkeypatch):
    chunk_id = page(conn, TERIYAKI, "Teriyaki Sauce", TERIYAKI_TEXT)
    reply(claude, USES_MIRIN)
    extract(conn, chunk_id)
    assert rows(conn, "SELECT count(*) FROM kg_edge") == [(1,)]

    monkeypatch.setattr(kg_extract, "problem", lambda edge, chunk: "a stricter check")
    assert rebuild(conn) == (1, 0, 1)
    assert rows(conn, "SELECT count(*) FROM kg_edge") == [(0,)]
    assert rows(conn, "SELECT reason FROM extraction_rejects") == [("a stricter check",)]
    assert len(claude.sent) == 1  # only the first extraction asked the model


def test_an_empty_span_and_a_type_name_as_a_name_are_rejected(conn, claude):
    chunk_id = page(conn, TERIYAKI, "Teriyaki Sauce", TERIYAKI_TEXT)
    reply(claude,
          edge("USES", "Teriyaki Sauce", "Recipe", "mirin", "Ingredient", ""),
          edge("USES", "Teriyaki Sauce", "Recipe", "Ingredient", "Ingredient", "mirin"))
    extract(conn, chunk_id)

    assert rows(conn, "SELECT count(*) FROM kg_edge") == [(0,)]
    assert sorted(rows(conn, "SELECT reason FROM extraction_rejects")) == [
        ("empty name",), ("empty span",)]



STEW = "http://testserver:8080/recipes/test-stew"


def test_a_new_version_replaces_the_old_versions_edges_and_the_nodes_left_with_none(
        conn, claude):
    goulash = page(conn, "https://x.org/goulash", "Goulash", "Goulash\n500 g beef")
    reply(claude, edge("USES", "Goulash", "Recipe", "beef", "Ingredient", "500 g beef"))
    extract(conn, goulash)  # another page uses beef: the Beef node must stay
    reply(claude, edge("USES", "Test stew", "Recipe", "beef", "Ingredient", "500 g beef"),
          edge("USES_EQUIPMENT", "Test stew", "Recipe", "pot", "Equipment", "in a pot"))
    extract(conn, page(conn, STEW, "Test stew", "Test stew\n500 g beef, in a pot"))

    lamb = page(conn, STEW, "Test stew", "Test stew\n500 g lamb")  # version 2
    version_id = rows(conn, "SELECT version_id FROM chunks WHERE id = %s", lamb)[0][0]
    drop_old_evidence(conn, version_id)
    reply(claude, edge("USES", "Test stew", "Recipe", "lamb", "Ingredient", "500 g lamb"))
    extract(conn, lamb)

    assert rows(conn, "SELECT e.type, s.name, d.name FROM kg_edge e"
                      " JOIN kg_node s ON s.id = e.src_id JOIN kg_node d ON d.id = e.dst_id"
                      " ORDER BY 2, 3") == [("USES", "Goulash", "beef"),
                                             ("USES", "Test stew", "lamb")]
    assert {name for (name,) in rows(conn, "SELECT name FROM kg_node")} == {
        "Goulash", "Test stew", "beef", "lamb"}  # the pot went with its edge
    assert rows(conn, "SELECT DISTINCT document_version FROM kg_evidence"
                      " WHERE source_url = %s", STEW) == [(2,)]


def test_an_extract_job_for_a_replaced_version_is_skipped_without_the_model(conn, claude):
    old = page(conn, STEW, "Test stew", "Test stew\n500 g beef")
    page(conn, STEW, "Test stew", "Test stew\n500 g lamb")  # version 2 replaces it
    reply(claude, edge("USES", "Test stew", "Recipe", "beef", "Ingredient", "500 g beef"))
    extract(conn, old)

    assert rows(conn, "SELECT status, last_error FROM jobs") == [("skipped", "old version")]
    assert claude.sent == []
    assert rows(conn, "SELECT count(*) FROM kg_evidence") == [(0,)]
