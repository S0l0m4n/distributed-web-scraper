"""Shared database code: connection settings and table creation.
Saving pages and documents: scraper/store.py."""
import os

import psycopg
from dotenv import load_dotenv

# Full-text search: word stems of the title (weight A, ranks highest), the recipe's
# ingredients and method (B), and the rest of the page's text (C). So "lemon" in the
# ingredients ranks above "pairs perfectly with lemon pasta" in a blog paragraph.
# "pancakes" and "pancake" share a stem.
SEARCH_EXPRESSION = """
    setweight(to_tsvector('english', title), 'A') ||
    setweight(jsonb_to_tsvector('english', coalesce(recipe->'ingredients', '[]') ||
                                           coalesce(recipe->'steps', '[]'), '["string"]'), 'B') ||
    setweight(to_tsvector('english', text), 'C')"""

# A chunk's full-text search: word stems of its heading path (weight A: the title and
# section names) and of its text (B). The text starts with the heading path too.
CHUNK_SEARCH_EXPRESSION = """
    setweight(to_tsvector('english', heading_path), 'A') ||
    setweight(to_tsvector('english', text), 'B')"""

SCHEMA = f"""
-- pgvector: adds the vector column type and nearest-neighbour indexes (embeddings).
CREATE EXTENSION IF NOT EXISTS vector;

-- One URL we know about, across all scrapes. Its raw fetches and cleaned
-- versions hang off it (tables below).
CREATE TABLE IF NOT EXISTS pages (
    id            SERIAL PRIMARY KEY,
    url           TEXT NOT NULL UNIQUE,          -- one row per URL
    site          TEXT NOT NULL,                 -- a name from sites.yaml
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    removed_at    TIMESTAMPTZ                    -- first found gone (404/410); NULL = active
);
ALTER TABLE pages ADD COLUMN IF NOT EXISTS removed_at TIMESTAMPTZ;

-- One scrape run of one site. Its limits are copied from sites.yaml at start,
-- so editing the file doesn't change a scrape that's already running.
CREATE TABLE IF NOT EXISTS scrapes (
    id          SERIAL PRIMARY KEY,
    site        TEXT NOT NULL,                   -- a name from sites.yaml
    max_pages   INTEGER NOT NULL,
    max_depth   INTEGER NOT NULL,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    kind        TEXT NOT NULL DEFAULT 'full'     -- full, or incremental: known pages only
);
ALTER TABLE scrapes ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'full';

-- The to-do list shared by all workers. One row = one piece of work: a URL to fetch in
-- one scrape (kind 'fetch'), or model work such as embedding or answering a question.
-- Model jobs belong to no scrape: scrape_id, site, url and depth are NULL for them.
CREATE TABLE IF NOT EXISTS jobs (
    id          SERIAL PRIMARY KEY,
    kind        TEXT NOT NULL DEFAULT 'fetch',   -- fetch chunk embed embed_query extract answer
    payload     JSONB,                           -- model jobs: what to work on, e.g. chunk ids
    result      JSONB,                           -- model jobs: the output the API waits for
    priority    INTEGER NOT NULL DEFAULT 0,      -- higher is claimed first (interactive work)
    scrape_id   INTEGER REFERENCES scrapes (id),
    site        TEXT,                            -- copied from the scrape, saves a join
    host        TEXT NOT NULL,                   -- e.g. en.wikibooks.org, or a model provider's
                                                 -- pseudo-host such as anthropic:bulk (rate limit)
    url         TEXT,                            -- normalized (scraper/urls.py)
    depth       INTEGER,                         -- 0 = start URL
    status      TEXT NOT NULL DEFAULT 'queued',  -- queued running done skipped removed dead
    worker_id   TEXT,                            -- who took it
    claimed_at  TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    last_error  TEXT,
    lease_until TIMESTAMPTZ,                     -- the owner must finish by then
    attempts    INTEGER NOT NULL DEFAULT 0,      -- times claimed
    run_after   TIMESTAMPTZ,                     -- retry: not claimable before (NULL = now)
    UNIQUE (scrape_id, url)                      -- the "seen" set: a URL once per scrape
);
-- NOTE: Using CREATE TABLE IF NOT EXISTS leaves an existing jobs table as it was.
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS run_after TIMESTAMPTZ;
-- Existing jobs are all fetches: the defaults fill them in.
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS kind TEXT NOT NULL DEFAULT 'fetch';
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS payload JSONB;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS result JSONB;
ALTER TABLE jobs ADD COLUMN IF NOT EXISTS priority INTEGER NOT NULL DEFAULT 0;
ALTER TABLE jobs ALTER COLUMN scrape_id DROP NOT NULL;
ALTER TABLE jobs ALTER COLUMN site DROP NOT NULL;
ALTER TABLE jobs ALTER COLUMN url DROP NOT NULL;
ALTER TABLE jobs ALTER COLUMN depth DROP NOT NULL;

-- Rate limit shared by all workers: at most one request per interval_s to each host.
-- A job is claimable only when its host's row is here and next_slot_at has passed.
CREATE TABLE IF NOT EXISTS domain_slots (
    host         TEXT PRIMARY KEY,                  -- e.g. en.wikibooks.org
    interval_s   DOUBLE PRECISION NOT NULL,         -- seconds between requests (sites.yaml)
    next_slot_at TIMESTAMPTZ NOT NULL DEFAULT now() -- the next request may go out from then
);

-- One page in one scrape: exactly what the site returned. A repeat of the job in
-- the same scrape overwrites it; the next scrape adds a new row.
CREATE TABLE IF NOT EXISTS fetches (
    id          SERIAL PRIMARY KEY,
    page_id     INTEGER NOT NULL REFERENCES pages (id),
    scrape_id   INTEGER NOT NULL REFERENCES scrapes (id),
    status_code INTEGER NOT NULL,
    fetched_at  TIMESTAMPTZ NOT NULL,
    html        TEXT NOT NULL,
    rejected    TEXT,                            -- why the document failed validation
    UNIQUE (page_id, scrape_id)
);

-- One cleaned version of a page (scraper/schema.py Document). A new version is
-- added only when the content hash changes; old versions are never changed.
-- JSONB: a JSON value that SQL can still look inside.
CREATE TABLE IF NOT EXISTS document_versions (
    id           SERIAL PRIMARY KEY,
    page_id      INTEGER NOT NULL REFERENCES pages (id),
    version      INTEGER NOT NULL,               -- 1, 2, 3 ... per page
    content_hash TEXT NOT NULL,
    title        TEXT NOT NULL,
    blocks       JSONB NOT NULL,                 -- the content blocks, in page order
    recipe       JSONB,                          -- the recipe fields; NULL for a reference
    fetch_id     INTEGER NOT NULL REFERENCES fetches (id),  -- the raw HTML it came from
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    text         TEXT NOT NULL DEFAULT '',       -- plain text of the blocks, for search
    -- Full-text search (SEARCH_EXPRESSION), kept up to date by Postgres itself.
    search       TSVECTOR GENERATED ALWAYS AS ({SEARCH_EXPRESSION}) STORED,
    doc_type     TEXT NOT NULL DEFAULT 'recipe'  -- or reference: an ingredient or technique page
                 CHECK (doc_type IN ('recipe', 'reference')),
    UNIQUE (page_id, version)
);
ALTER TABLE document_versions ADD COLUMN IF NOT EXISTS text TEXT NOT NULL DEFAULT '';
ALTER TABLE document_versions ADD COLUMN IF NOT EXISTS search TSVECTOR GENERATED ALWAYS AS (
    {SEARCH_EXPRESSION}) STORED;
-- Rows stored before doc_type existed are all recipes: the default fills them in.
ALTER TABLE document_versions ADD COLUMN IF NOT EXISTS doc_type TEXT NOT NULL DEFAULT 'recipe'
    CHECK (doc_type IN ('recipe', 'reference'));
ALTER TABLE document_versions ALTER COLUMN recipe DROP NOT NULL;
-- GIN index: from each word stem to the versions containing it, like a book's index.
CREATE INDEX IF NOT EXISTS document_versions_search ON document_versions USING GIN (search);

-- The latest version of each page: what "the document" shows and search looks in.
CREATE OR REPLACE VIEW current_versions AS
SELECT DISTINCT ON (page_id) * FROM document_versions ORDER BY page_id, version DESC;

-- The tables of one version, as rows and columns. Also inside blocks, but here
-- SQL can reach them directly (e.g. every table with a "Weight" column).
CREATE TABLE IF NOT EXISTS doc_tables (
    id         SERIAL PRIMARY KEY,
    version_id INTEGER NOT NULL REFERENCES document_versions (id),
    position   INTEGER NOT NULL,                 -- 0 = the page's first table
    header     JSONB,                            -- column names, or NULL if none
    rows       JSONB NOT NULL,                   -- list of rows, each a list of cell texts
    UNIQUE (version_id, position)
);

-- The links in one version's content area.
CREATE TABLE IF NOT EXISTS doc_links (
    id         SERIAL PRIMARY KEY,
    version_id INTEGER NOT NULL REFERENCES document_versions (id),
    position   INTEGER NOT NULL,                 -- 0 = the first link on the page
    url        TEXT NOT NULL,
    text       TEXT NOT NULL,                    -- the words you click on
    UNIQUE (version_id, position)
);

-- A version's content cut into pieces for retrieval (scraper/chunk.py), in two sizes.
-- A chunk job running twice adds nothing: the same version, size and position is one row.
CREATE TABLE IF NOT EXISTS chunks (
    id               SERIAL PRIMARY KEY,
    version_id       INTEGER NOT NULL REFERENCES document_versions (id),
    page_id          INTEGER NOT NULL REFERENCES pages (id),
    document_version INTEGER NOT NULL,         -- the page's version number: 1, 2, 3 ...
    source_url       TEXT NOT NULL,            -- for citations, without a join
    site             TEXT NOT NULL,            -- for the site filter (and leaving out testfaults)
    setting          TEXT NOT NULL,            -- small or large (chunk.SETTINGS)
    position         INTEGER NOT NULL,         -- 0 = the version's first chunk
    heading_path     TEXT NOT NULL,            -- e.g. Banana Bread > Ingredients
    text             TEXT NOT NULL,            -- starts with the heading path
    content_hash     TEXT NOT NULL,            -- SHA-256 of text
    token_count      INTEGER NOT NULL,         -- estimated
    -- Full-text search (CHUNK_SEARCH_EXPRESSION), for the keyword side of hybrid retrieval.
    search           TSVECTOR GENERATED ALWAYS AS ({CHUNK_SEARCH_EXPRESSION}) STORED,
    UNIQUE (version_id, setting, position)
);
ALTER TABLE chunks ADD COLUMN IF NOT EXISTS search TSVECTOR
    GENERATED ALWAYS AS ({CHUNK_SEARCH_EXPRESSION}) STORED;
CREATE INDEX IF NOT EXISTS chunks_search ON chunks USING GIN (search);

-- Embeddings by content (scraper/embed.py): the same text is embedded once, whichever
-- chunk size or page version it appears in. Chunks find theirs through content_hash.
CREATE TABLE IF NOT EXISTS embedding_cache (
    text_hash  TEXT NOT NULL,                    -- chunks.content_hash, or a question's hash
    model      TEXT NOT NULL,                    -- e.g. voyage-4
    input_type TEXT NOT NULL,                    -- document (a chunk) or query (a question)
    embedding  vector(1024) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (text_hash, model, input_type)
);

-- API logins. Created from .env (ADMIN_PASSWORD, VIEWER_PASSWORD) when the API starts.
CREATE TABLE IF NOT EXISTS users (
    name          TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,                 -- bcrypt: the password itself is never stored
    role          TEXT NOT NULL CHECK (role IN ('admin', 'viewer'))
);

-- One row per worker process, updated every few seconds (a heartbeat). A worker seen
-- in the last 30 s counts as active; a killed one simply stops updating.
CREATE TABLE IF NOT EXISTS workers (
    worker_id  TEXT PRIMARY KEY,
    started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per call to an embedding model or LLM, so the total cost is one query:
-- SELECT sum(cost_usd) FROM model_calls;
CREATE TABLE IF NOT EXISTS model_calls (
    id         SERIAL PRIMARY KEY,
    job_id     INTEGER REFERENCES jobs (id),    -- NULL: called outside the queue (the eval judge)
    kind       TEXT NOT NULL,                   -- embed embed_query extract answer judge
    model      TEXT NOT NULL,                   -- e.g. claude-haiku-5-5, voyage-4
    tokens_in  INTEGER NOT NULL,
    tokens_out INTEGER NOT NULL DEFAULT 0,      -- embeddings have no output tokens
    cost_usd   NUMERIC(12, 6) NOT NULL,         -- at list price, even while free tokens cover it
    duration_ms INTEGER,                        -- how long the call took: sets the timeouts
    called_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE model_calls ADD COLUMN IF NOT EXISTS duration_ms INTEGER;

-- The knowledge graph (scraper/kg_extract.py; types in graph/ontology.md), laid out as in
-- the brief's worked example. A node is one entity, whichever pages name it: its key is
-- the identity rule's result, so two chunks naming the same thing reach the same row.
CREATE TABLE IF NOT EXISTS kg_node (
    id    BIGSERIAL PRIMARY KEY,
    type  TEXT NOT NULL,                         -- Recipe, Ingredient, Technique, ... (5 types)
    key   TEXT NOT NULL,                         -- e.g. 'wikibooks:teriyaki sauce', 'mirin'
    name  TEXT NOT NULL,                         -- as first written, e.g. 'Teriyaki Sauce'
    props JSONB NOT NULL DEFAULT '{{}}',           -- url, site, total_min, servings ...
    UNIQUE (type, key)
);
-- Every name a page used for a node ('Mirin', 'mirin', 'hon mirin (sweet rice wine)').
CREATE TABLE IF NOT EXISTS kg_alias (
    node_id BIGINT REFERENCES kg_node (id) ON DELETE CASCADE,
    alias   TEXT NOT NULL,
    PRIMARY KEY (node_id, alias)
);
CREATE TABLE IF NOT EXISTS kg_edge (
    id     BIGSERIAL PRIMARY KEY,
    type   TEXT NOT NULL,                        -- USES, HAS_COMPONENT, SUBSTITUTE_FOR ...
    src_id BIGINT NOT NULL REFERENCES kg_node (id) ON DELETE CASCADE,
    dst_id BIGINT NOT NULL REFERENCES kg_node (id) ON DELETE CASCADE,
    props  JSONB NOT NULL DEFAULT '{{}}',          -- USES: {{"amount": "1/4 cup"}}
    UNIQUE (type, src_id, dst_id, props)         -- one edge, many pieces of evidence
);
CREATE INDEX IF NOT EXISTS kg_edge_src ON kg_edge (src_id, type);
CREATE INDEX IF NOT EXISTS kg_edge_dst ON kg_edge (dst_id, type);
-- Where each node and edge was found: one row per chunk that says so. An edge whose
-- last row goes (its page versions replaced) is removed.
CREATE TABLE IF NOT EXISTS kg_evidence (
    node_id          BIGINT REFERENCES kg_node (id) ON DELETE CASCADE,
    edge_id          BIGINT REFERENCES kg_edge (id) ON DELETE CASCADE,
    document_id      BIGINT NOT NULL,            -- pages.id
    document_version INT NOT NULL,
    chunk_id         BIGINT NOT NULL,
    source_url       TEXT NOT NULL,
    span             TEXT NOT NULL,              -- the chunk's words that say it, copied exactly
    CHECK ((node_id IS NULL) <> (edge_id IS NULL)),          -- exactly one of the two
    UNIQUE NULLS NOT DISTINCT (node_id, edge_id, chunk_id, span)  -- a job run twice adds nothing
);
CREATE INDEX IF NOT EXISTS kg_evidence_document ON kg_evidence (document_id, document_version);
-- The model's reply for each chunk text, before validation: a text is sent once per model
-- and prompt version, and the graph can be rebuilt from here without calling the model.
CREATE TABLE IF NOT EXISTS extraction_cache (
    chunk_hash     TEXT NOT NULL,                -- chunks.content_hash
    model          TEXT NOT NULL,
    prompt_version TEXT NOT NULL,                -- a hash of prompts/extract.md
    result         JSONB NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (chunk_hash, model, prompt_version)
);
-- Edges the validator threw away, and why (the brief: invalid output is rejected and logged).
CREATE TABLE IF NOT EXISTS extraction_rejects (
    id        BIGSERIAL PRIMARY KEY,
    chunk_id  BIGINT NOT NULL,
    job_id    INTEGER,
    reason    TEXT NOT NULL,                     -- e.g. 'span not in chunk'
    item      JSONB NOT NULL,                    -- the edge as the model gave it
    logged_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (chunk_id, reason, item)              -- a job run twice logs nothing new
);
"""

# Rate-limit rows for work that doesn't go to a website (seconds between requests). Each
# provider has two pseudo-hosts, so a backlog of bulk work never takes the slots that
# interactive work (a question waiting for its answer) needs. Together they stay under the
# account's limits: Voyage 2,000 requests a minute; Anthropic 13,000 requests a day, so
# its interval only keeps bursts polite. "local" is work with no outside call (chunking).
MODEL_HOSTS = {
    "local": 0,
    "voyage:bulk": 0.1,
    "voyage:interactive": 0.1,
    "anthropic:bulk": 0.5,  # graph extraction: ~5,700 calls; ~3 s each, so 6 workers keep up
    "anthropic:interactive": 1.0,
}

# The interval comes from MODEL_HOSTS each time, so changing it here takes effect at the
# next start. A pause (next_slot_at) set after a 429 is kept.
ADD_MODEL_HOST = """
INSERT INTO domain_slots (host, interval_s) VALUES (%s, %s)
ON CONFLICT (host) DO UPDATE SET interval_s = EXCLUDED.interval_s
"""


def add_model_hosts(conn):
    """Create or update the domain_slots rows of MODEL_HOSTS."""
    with conn.cursor() as cur:
        cur.executemany(ADD_MODEL_HOST, list(MODEL_HOSTS.items()))


def connect(dbname=None):
    """Open a connection using the settings in .env.

    dbname: use this database instead of POSTGRES_DB (the tests use this).

    autocommit=True: each statement commits on its own, unless we group
    statements with `with conn.transaction():` (all-or-nothing).
    """
    load_dotenv()
    return psycopg.connect(
        host=os.environ["POSTGRES_HOST"],
        port=os.environ["POSTGRES_PORT"],
        dbname=dbname or os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        autocommit=True,
    )


# Any fixed number: every container asks for the same one (see create_tables).
SCHEMA_LOCK = 4801


def create_tables(conn):
    """Create any missing tables and columns, and the model pseudo-hosts' rate-limit rows
    (MODEL_HOSTS). Safe when several containers start at once.

    CREATE TABLE IF NOT EXISTS checks, then creates: two containers starting together on
    an empty database can both see "no table" and one then fails. So the schema runs
    under an advisory lock, a lock on a number of our choosing that every container
    asks for, like a mutex in the database. One container creates the tables; the others
    wait, then find them. "xact": the lock is released when the transaction ends, even
    if the container dies.
    """
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (SCHEMA_LOCK,))
        drop_old_search_column(conn)
        conn.execute(SCHEMA)
        add_model_hosts(conn)


# The search column's formula as Postgres stores it, if the column exists.
SEARCH_FORMULA = """
SELECT pg_get_expr(d.adbin, d.adrelid)
FROM pg_attrdef d JOIN pg_attribute a ON a.attrelid = d.adrelid AND a.attnum = d.adnum
WHERE d.adrelid = to_regclass('document_versions') AND a.attname = 'search'
"""


def drop_old_search_column(conn):
    """A search column made by an older SEARCH_EXPRESSION (title and text only) is
    dropped, with its index; SCHEMA then adds it back with today's formula, computed for
    every existing version. Postgres 16 can't change a generated column's formula in place."""
    row = conn.execute(SEARCH_FORMULA).fetchone()
    if row and "jsonb_to_tsvector" not in row[0]:
        # CASCADE: the current_versions view uses the column; SCHEMA recreates the view.
        conn.execute("ALTER TABLE document_versions DROP COLUMN search CASCADE")
