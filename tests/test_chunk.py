"""Tests for the chunker (scraper/chunk.py): blocks in, chunks out; then storing chunks
and queueing chunk jobs, against the test database."""
from datetime import datetime, timezone
from pathlib import Path

from scraper.chunk import chunk_document, queue_missing, store_chunks, tokens
from scraper.config import load_sites
from scraper.extract import make_document
from scraper.store import save_fetch, save_version

FIXTURES = Path(__file__).parent / "fixtures"


def h(level, text):
    return {"type": "heading", "level": level, "text": text}


def p(text):
    return {"type": "paragraph", "text": text}


def bullets(*items):
    return {"type": "list", "ordered": False, "items": list(items)}


def table(header, rows):
    return {"type": "table", "header": header, "rows": rows}


def paths(chunks):
    return [c.heading_path for c in chunks]


def test_each_heading_starts_a_section_whose_path_is_the_headings_above_it():
    blocks = [h(1, "Cookbook:Pancakes"), p("A story."),
              h(2, "Ingredients"), bullets("2 eggs", "1 cup flour"),
              h(2, "Method"), h(3, "Batter"), p("Whisk."),
              h(2, "Pancakes"), h(3, "Notes"), p("Eat warm.")]  # a recipe card repeats the title
    # The sections share only the title, so none merge.
    chunks = chunk_document("Pancakes", blocks, None, 200)
    assert paths(chunks) == ["Pancakes", "Pancakes > Ingredients", "Pancakes > Method > Batter",
                             "Pancakes > Notes"]
    # The path is the chunk's first line; a list keeps one item per line.
    assert chunks[1].text == "Pancakes > Ingredients\n- 2 eggs\n- 1 cup flour"


def test_small_sections_merge_under_their_shared_heading_but_not_under_the_title_alone():
    blocks = [h(2, "Why it's good"), h(4, "Banana"), p("Potassium."), h(4, "Cinnamon"),
              p("Warming."), h(2, "Ingredients"), bullets("1 banana"), h(2, "How to"), p("Blend.")]
    chunks = chunk_document("Toast", blocks, None, 600)
    assert paths(chunks) == ["Toast > Why it's good", "Toast > Ingredients", "Toast > How to"]
    # Each merged section's own heading stays in the text.
    assert chunks[0].text == "Toast > Why it's good\nBanana\nPotassium.\nCinnamon\nWarming."


def test_a_big_table_is_split_between_rows_and_every_part_repeats_the_header():
    rows = [[f"Ingredient {i}", f"{i} g"] for i in range(40)]
    chunks = chunk_document("Bread", [h(2, "Ingredients"), table(["Name", "Weight"], rows)],
                            None, 60)
    assert len(chunks) > 1
    for chunk in chunks:
        lines = chunk.text.split("\n")
        assert lines[:2] == ["Bread > Ingredients", "Name | Weight"]
        assert all(line.startswith("Ingredient ") and line.endswith(" g") for line in lines[2:])
    split_rows = [line for c in chunks for line in c.text.split("\n")[2:]]
    assert split_rows == [f"Ingredient {i} | {i} g" for i in range(40)]  # none lost or cut


def test_a_long_paragraph_is_split_between_sentences_and_no_chunk_is_over_the_limit():
    sentences = [f"Sentence number {i} says something about soup." for i in range(30)]
    chunks = chunk_document("Soup", [p(" ".join(sentences))], None, 50)
    assert len(chunks) > 1
    assert all(c.token_count <= 50 and c.token_count == tokens(c.text) for c in chunks)
    body = " ".join(c.text.split("\n", 1)[1] for c in chunks)
    assert body == " ".join(sentences)
    assert all(c.text.split("\n", 1)[1].endswith(".") for c in chunks)  # cut after a sentence


def test_a_recipe_gets_a_details_chunk_from_its_fields_and_a_reference_none():
    recipe = {"ingredients": ["1 banana"], "steps": [], "servings": "2", "prep_min": 10,
              "cook_min": 15, "total_min": 25, "category": "Brunch", "cuisine": None,
              "tags": ["easy", "brunch"], "image_url": None, "extra": {}}
    chunks = chunk_document("Toast", [p("Lovely.")], recipe, 200)
    assert chunks[-1].heading_path == "Toast > Recipe details"
    assert chunks[-1].text.split("\n") == [
        "Toast > Recipe details", "Total time: 25 min", "Prep time: 10 min", "Cook time: 15 min",
        "Servings: 2", "Category: Brunch", "Tags: easy, brunch"]
    assert paths(chunk_document("Flour", [p("Milled grain.")], None, 200)) == ["Flour"]


def test_a_page_with_nothing_but_headings_and_images_has_no_chunks():
    blocks = [h(1, "Category:Muffins"), {"type": "image", "alt": "", "src": "a.jpg"}]
    assert chunk_document("Muffin", blocks, None, 200) == []


def test_the_banana_bread_page_keeps_its_ingredient_table_whole_in_one_chunk():
    # An unmodified copy of https://en.wikibooks.org/wiki/Cookbook:Banana_Bread_I
    html = (FIXTURES / "wikibooks_banana_bread.html").read_text(encoding="utf-8")
    doc = make_document(html, "https://en.wikibooks.org/wiki/Cookbook:Banana_Bread_I",
                        "wikibooks", load_sites()["wikibooks"], datetime.now(timezone.utc))
    chunks = chunk_document(doc.title, [b.model_dump() for b in doc.blocks],
                            doc.recipe.model_dump(), 200)
    assert paths(chunks) == [
        "Banana Bread I", "Banana Bread I > Ingredients", "Banana Bread I > Procedure",
        "Banana Bread I > Notes, tips, and variations", "Banana Bread I > Conversion notes",
        "Banana Bread I > Recipe details"]
    ingredients = chunks[1].text.split("\n")
    assert ingredients[1] == "Ingredient | Count | Volume | Weight | Baker's % (optional)"
    assert "White sugar |  | 1 cup | 200 g | 80%" in ingredients
    assert all(c.text.strip() and c.token_count <= 200 for c in chunks)


# --- storing chunks and queueing chunk jobs ---

BREAD_URL = "https://en.wikibooks.org/wiki/Cookbook:Banana_Bread_I"


def save_bread(conn):
    """Save the banana bread page as a new version, as a scrape would. Returns its id."""
    html = (FIXTURES / "wikibooks_banana_bread.html").read_text(encoding="utf-8")
    scrape_id = conn.execute("INSERT INTO scrapes (site, max_pages, max_depth)"
                             " VALUES ('wikibooks', 10, 1) RETURNING id").fetchone()[0]
    page_id, fetch_id = save_fetch(conn, BREAD_URL, "wikibooks", scrape_id, 200,
                                   datetime.now(timezone.utc), html)
    save_version(conn, page_id, fetch_id, make_document(
        html, BREAD_URL, "wikibooks", load_sites()["wikibooks"], datetime.now(timezone.utc)))
    return conn.execute("SELECT id FROM document_versions WHERE page_id = %s",
                        (page_id,)).fetchone()[0]


def test_store_chunks_stores_both_settings_once(conn):
    version_id = save_bread(conn)
    added = store_chunks(conn, version_id)
    rows = conn.execute("SELECT setting, position, source_url, site, document_version,"
                        " heading_path FROM chunks ORDER BY setting, position").fetchall()
    assert added == len(rows) > 0
    assert {r[0] for r in rows} == {"small", "large"}
    assert all(r[2:5] == (BREAD_URL, "wikibooks", 1) for r in rows)
    small = [r for r in rows if r[0] == "small"]
    assert [r[1] for r in small] == list(range(len(small)))  # positions 0, 1, 2 ...
    assert small[-1][5] == "Banana Bread I > Recipe details"

    assert store_chunks(conn, version_id) == 0  # a chunk job that ran twice adds nothing


def test_catching_up_queues_only_versions_that_never_had_a_chunk_job(conn):
    version_id = save_bread(conn)  # saving queued a chunk job already
    assert queue_missing(conn) == 0

    conn.execute("DELETE FROM jobs")  # as for versions saved before chunking existed
    assert queue_missing(conn) == 1
    assert queue_missing(conn) == 0  # its job is waiting

    # Done, but no chunks: a page with no text. Not queued again.
    conn.execute("UPDATE jobs SET status = 'done'")
    assert queue_missing(conn) == 0

    conn.execute("DELETE FROM jobs")
    store_chunks(conn, version_id)
    assert queue_missing(conn) == 0  # already chunked

