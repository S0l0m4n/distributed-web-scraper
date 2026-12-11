"""Entity resolution (scraper/kg_resolve.py) on graphs built with a fake Claude."""
import pytest

from scraper import models
from scraper.kg_resolve import resolve
from tests.test_kg_extract import (
    TERIYAKI,
    TERIYAKI_TEXT,
    USES_MIRIN,
    edge,
    extract,
    page,
    reply,
    rows,
)
from tests.test_models import FakeClaude

IRU = "https://en.wikibooks.org/wiki/Cookbook:Iru"
NUNE = "https://en.wikibooks.org/wiki/Cookbook:Nune"  # a redirect to Iru
AGER = "https://en.wikibooks.org/wiki/Cookbook:Ager_Soup"
AGER_TEXT = "Ager Soup > Ingredients\n2 tbsp nune (locust bean cake)\n1 cup teriyaki glaze"


@pytest.fixture
def claude(conn, monkeypatch):
    fake = FakeClaude()
    monkeypatch.setattr(models, "llm_client", lambda: fake)
    conn.execute("INSERT INTO domain_slots (host, interval_s) VALUES ('anthropic:bulk', 0)")
    return fake


def stored(conn, claude, url, title, text, *edges, doc_type="recipe", subject_type="none"):
    """A page with one chunk, its edges extracted and stored. Returns the chunk id."""
    chunk_id = page(conn, url, title, text, doc_type=doc_type)
    reply(claude, *edges, subject_type=subject_type)
    extract(conn, chunk_id)
    return chunk_id


def link(conn, chunk_id, position, text, url):
    conn.execute("INSERT INTO doc_links (version_id, position, url, text)"
                 " SELECT version_id, %s, %s, %s FROM chunks WHERE id = %s",
                 (position, url, text, chunk_id))


def nodes(conn, type):
    return {name for (name,) in rows(conn, "SELECT name FROM kg_node WHERE type = %s", type)}


def test_a_page_refers_to_each_page_it_links_to_also_through_a_redirect(conn, claude):
    stored(conn, claude, IRU, "Iru", "Iru\nIru is made from locust beans.",
           edge("MADE_FROM", "Iru", "Ingredient", "locust beans", "Ingredient",
                "made from locust beans"), doc_type="reference", subject_type="Ingredient")
    stored(conn, claude, TERIYAKI, "Teriyaki Sauce", TERIYAKI_TEXT, USES_MIRIN)
    ager = stored(conn, claude, AGER, "Ager Soup", AGER_TEXT,
                  edge("USES", "Ager Soup", "Recipe", "nune", "Ingredient", "2 tbsp nune"),
                  edge("HAS_COMPONENT", "Ager Soup", "Recipe", "teriyaki glaze", "Recipe",
                       "1 cup teriyaki glaze"))
    link(conn, ager, 0, "nune (locust bean cake)", NUNE)
    link(conn, ager, 1, "teriyaki", TERIYAKI)
    conn.execute("INSERT INTO jobs (host, url, status, last_error)"
                 " VALUES ('en.wikibooks.org', %s, 'skipped', %s)", (NUNE, f"alias of {IRU}"))

    resolve(conn)

    assert sorted(rows(conn, "SELECT s.name, d.name, v.span FROM kg_edge e"
                             " JOIN kg_node s ON s.id = e.src_id JOIN kg_node d ON d.id = e.dst_id"
                             " JOIN kg_evidence v ON v.edge_id = e.id"
                             " WHERE e.type = 'REFERS_TO'")) == [
        ("Ager Soup", "Iru", "nune (locust bean cake)"),
        ("Ager Soup", "Teriyaki Sauce", "teriyaki")]


def test_an_inverted_name_merges_with_its_edges_and_aliases(conn, claude):
    stored(conn, claude, TERIYAKI, "Teriyaki Sauce", "Teriyaki Sauce\n2 chili, aji amarillo",
           edge("USES", "Teriyaki Sauce", "Recipe", "chili, aji amarillo", "Ingredient",
                "2 chili, aji amarillo"))
    stored(conn, claude, AGER, "Ager Soup", "Ager Soup\n1 aji amarillo chili",
           edge("USES", "Ager Soup", "Recipe", "aji amarillo chili", "Ingredient",
                "1 aji amarillo chili"))

    merges, _ = resolve(conn)

    assert merges == [("Ingredient", "chili, aji amarillo", "aji amarillo chili")]
    assert nodes(conn, "Ingredient") == {"chili, aji amarillo"}
    assert {a for (a,) in rows(conn, "SELECT alias FROM kg_alias a JOIN kg_node n"
                                     " ON n.id = a.node_id WHERE n.type = 'Ingredient'")} == {
        "chili, aji amarillo", "aji amarillo chili"}
    assert sorted(rows(conn, "SELECT s.name FROM kg_edge e JOIN kg_node s ON s.id = e.src_id"
                             " JOIN kg_node d ON d.id = e.dst_id"
                             " WHERE d.name = 'chili, aji amarillo'")) == [
        ("Ager Soup",), ("Teriyaki Sauce",)]


def test_two_edges_that_become_the_same_are_one_edge_with_both_pieces_of_evidence(conn, claude):
    stored(conn, claude, TERIYAKI, "Teriyaki Sauce",
           "Teriyaki Sauce\nchili, aji amarillo\nlater the aji amarillo chili",
           edge("USES", "Teriyaki Sauce", "Recipe", "chili, aji amarillo", "Ingredient",
                "chili, aji amarillo"),
           edge("USES", "Teriyaki Sauce", "Recipe", "aji amarillo chili", "Ingredient",
                "the aji amarillo chili"))
    assert rows(conn, "SELECT count(*) FROM kg_edge") == [(2,)]

    resolve(conn)

    [(edge_id,)] = rows(conn, "SELECT id FROM kg_edge")
    assert sorted(rows(conn, "SELECT span FROM kg_evidence WHERE edge_id = %s", edge_id)) == [
        ("chili, aji amarillo",), ("the aji amarillo chili",)]


def test_a_cuisine_merges_without_the_word_cuisine_but_never_across_types(conn, claude):
    stored(conn, claude, AGER, "Ager Soup", "Ager Soup\nNigerian Cuisine, Nigerian, Nigerian salt",
           edge("FROM_CUISINE", "Ager Soup", "Recipe", "Nigerian Cuisine", "Cuisine",
                "Nigerian Cuisine"),
           edge("FROM_CUISINE", "Ager Soup", "Recipe", "Nigerian", "Cuisine", "Nigerian,"),
           edge("USES", "Ager Soup", "Recipe", "Nigerian", "Ingredient", "Nigerian salt"))

    resolve(conn)

    assert nodes(conn, "Cuisine") == {"Nigerian Cuisine"}
    assert nodes(conn, "Ingredient") == {"Nigerian"}


def test_names_whose_words_differ_in_order_stay_apart(conn, claude):
    stored(conn, claude, AGER, "Ager Soup", "Ager Soup\nmilk chocolate, chocolate milk",
           edge("USES", "Ager Soup", "Recipe", "milk chocolate", "Ingredient", "milk chocolate"),
           edge("USES", "Ager Soup", "Recipe", "chocolate milk", "Ingredient", "chocolate milk"))

    assert resolve(conn) == ([], [])
    assert nodes(conn, "Ingredient") == {"milk chocolate", "chocolate milk"}

