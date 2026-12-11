"""The web API: login, scrapes, pages, documents, search, the dead-letter queue, health.

Run (inside Compose, the api service does this):
    uvicorn api.main:app --host 0.0.0.0 --port 8000
Interactive documentation (Swagger): http://localhost:8000/docs

Every endpoint needs a token from POST /auth/login, except /health and the login itself.
Endpoints are plain functions (`def`, not `async def`): FastAPI runs them in a thread pool,
each with its own database connection.
"""
import html
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.security import OAuth2PasswordRequestForm
from psycopg.rows import dict_row
from pydantic import BaseModel, Field

from api.auth import check_login, make_token, require_admin, require_viewer, seed_users
from scraper.answer import ANSWER_WAIT, NotAnswered, ask
from scraper.config import load_sites
from scraper.db import connect, create_tables
from scraper.graph_view import find_nodes, neighborhood
from scraper.queue import requeue_dead
from scraper.retrieve import QueryNotEmbedded, hybrid
from scraper.schema import Block, Recipe
from scraper.start import start_scrape

ACTIVE_SECONDS = 30  # a worker whose heartbeat is older than this is not active
STATUSES = ["queued", "running", "done", "skipped", "removed", "dead"]


@asynccontextmanager
async def lifespan(app):
    """At start-up: create any missing tables, and the admin and viewer users."""
    with connect() as conn:
        create_tables(conn)
        seed_users(conn)
    yield


app = FastAPI(
    title="Recipe scraper API",
    description="Scrapes recipe sites, keeps cleaned, versioned documents, and searches them. "
                "Log in with **Authorize** (admin or viewer) to try the endpoints.\n\n"
                "🔴 **admin**: needs the admin login. ⚪ **public**: needs no login. "
                "Unmarked: viewer or admin.",
    lifespan=lifespan,
)


# --- database connections ---

def get_conn():
    """One database connection per request, closed afterwards."""
    with connect() as conn:
        yield conn


def get_conn_or_none():
    """Like get_conn, but None if the database can't be reached (for /health)."""
    try:
        conn = connect()
    except psycopg.OperationalError:
        yield None
        return
    with conn:
        yield conn


def fetch_all(conn, sql, params=()):
    return conn.cursor(row_factory=dict_row).execute(sql, params).fetchall()


def fetch_one(conn, sql, params=()):
    return conn.cursor(row_factory=dict_row).execute(sql, params).fetchone()


def not_found(what):
    return HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")


# --- login and health ---

class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


@app.post("/auth/login", summary="Log in ⚪ public", response_model=Token, tags=["login"])
def login(form: OAuth2PasswordRequestForm = Depends(), conn=Depends(get_conn)):
    """Log in as `admin` or `viewer`. Returns a token valid for 8 hours."""
    role = check_login(conn, form.username, form.password)
    if role is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Wrong user name or password",
                            headers={"WWW-Authenticate": "Bearer"})
    return Token(access_token=make_token(form.username, role))


class Health(BaseModel):
    database: str
    queue_length: int = Field(description="queued jobs")
    running: int
    dead: int
    active_workers: int = Field(description=f"workers seen in the last {ACTIVE_SECONDS} s")


@app.get("/health", summary="Health ⚪ public", response_model=Health, tags=["health"],
         responses={503: {"description": "Database unreachable"}})
def health(conn=Depends(get_conn_or_none)):
    """Public: is the database up, how long is the queue, how many workers are active."""
    if conn is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Database unreachable")
    row = fetch_one(conn, f"""
        SELECT count(*) FILTER (WHERE status = 'queued')  AS queue_length,
               count(*) FILTER (WHERE status = 'running') AS running,
               count(*) FILTER (WHERE status = 'dead')    AS dead,
               (SELECT count(*) FROM workers
                WHERE last_seen > now() - interval '{ACTIVE_SECONDS} seconds') AS active_workers
        FROM jobs""")
    return Health(database="ok", **row)


# --- workers ---

class Worker(BaseModel):
    worker_id: str
    started_at: datetime
    last_seen: datetime
    active: bool
    jobs_done: int = Field(description="jobs this worker finished (done, skipped, removed)")


@app.get("/workers", summary="Workers", response_model=list[Worker], tags=["health"])
def workers(conn=Depends(get_conn), user=Depends(require_viewer)):
    """Every worker that has ever run, active ones first."""
    return fetch_all(conn, f"""
        SELECT w.worker_id, w.started_at, w.last_seen,
               w.last_seen > now() - interval '{ACTIVE_SECONDS} seconds' AS active,
               (SELECT count(*) FROM jobs j WHERE j.worker_id = w.worker_id
                AND j.status IN ('done', 'skipped', 'removed')) AS jobs_done
        FROM workers w ORDER BY active DESC, w.last_seen DESC""")


# --- scrapes ---

@app.get("/sites", summary="Site names", response_model=list[str], tags=["scrapes"])
def sites(user=Depends(require_viewer)):
    """The sites in sites.yaml, by name: what POST /scrapes and the search filter accept."""
    return sorted(load_sites())


class StartScrape(BaseModel):
    site: str = Field(examples=["wikibooks"])
    kind: Literal["full", "incremental"] = "full"
    max_pages: int | None = Field(None, ge=1, description="overrides the site's max_pages")


class ScrapeSummary(BaseModel):
    id: int
    site: str
    kind: str
    max_pages: int
    max_depth: int
    started_at: datetime
    jobs: dict[str, int] = Field(description="job counts by status")
    finished: bool = Field(description="no queued or running jobs left")
    finished_at: datetime | None
    error_count: int = Field(description="jobs with an error (some later succeeded)")
    rejection_count: int = Field(description="fetched documents that failed validation")


class JobError(BaseModel):
    job_id: int
    url: str
    status: str
    attempts: int
    error: str
    finished_at: datetime | None


class Rejection(BaseModel):
    page_id: int
    url: str
    reason: str
    fetched_at: datetime


class ScrapeDetail(ScrapeSummary):
    errors: list[JobError] = Field(description="the 20 most recent jobs with an error")
    rejections: list[Rejection] = Field(description="the 20 most recent invalid documents")


# One row per scrape, with a count column per job status.
SCRAPES = f"""
SELECT s.id, s.site, s.kind, s.max_pages, s.max_depth, s.started_at,
       {", ".join(f"count(j.id) FILTER (WHERE j.status = '{st}') AS {st}" for st in STATUSES)},
       max(j.finished_at) AS last_finished,
       count(j.id) FILTER (WHERE j.last_error IS NOT NULL) AS error_count,
       (SELECT count(*) FROM fetches f
        WHERE f.scrape_id = s.id AND f.rejected IS NOT NULL) AS rejection_count
FROM scrapes s LEFT JOIN jobs j ON j.scrape_id = s.id
"""


def summary(row):
    jobs = {st: row.pop(st) for st in STATUSES}
    finished = jobs["queued"] + jobs["running"] == 0
    last_finished = row.pop("last_finished")
    return {**row, "jobs": jobs, "finished": finished,
            "finished_at": last_finished if finished else None}


@app.post("/scrapes", summary="Start a scrape 🔴 admin", response_model=ScrapeSummary,
          status_code=status.HTTP_201_CREATED, tags=["scrapes"],
          responses={404: {"description": "Unknown site"},
                     409: {"description": "Incremental with no known pages"}})
def create_scrape(body: StartScrape, conn=Depends(get_conn), user=Depends(require_admin)):
    """Admin: start a scrape. **full** starts from the site's start URLs and follows links;
    **incremental** re-checks every page of the site we already know."""
    sites = load_sites()
    if body.site not in sites:
        raise not_found(f"Site {body.site!r}")
    try:
        scrape_id = start_scrape(conn, body.site, sites, body.max_pages,
                                 incremental=body.kind == "incremental")
    except ValueError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e))
    return get_scrape(scrape_id, conn, user)


@app.get("/scrapes", summary="Recent scrapes", response_model=list[ScrapeSummary], tags=["scrapes"])
def list_scrapes(limit: int = Query(20, ge=1, le=100), conn=Depends(get_conn),
                 user=Depends(require_viewer)):
    """The most recent scrapes, newest first, with their progress."""
    rows = fetch_all(conn, SCRAPES + " GROUP BY s.id ORDER BY s.id DESC LIMIT %s", (limit,))
    return [summary(r) for r in rows]


@app.get("/scrapes/{scrape_id}",
         summary="One scrape's progress", response_model=ScrapeDetail, tags=["scrapes"])
def get_scrape(scrape_id: int, conn=Depends(get_conn), user=Depends(require_viewer)):
    """One scrape's progress, recent errors and recent rejected documents."""
    row = fetch_one(conn, SCRAPES + " WHERE s.id = %s GROUP BY s.id", (scrape_id,))
    if row is None:
        raise not_found("Scrape")
    errors = fetch_all(conn, """
        SELECT id AS job_id, url, status, attempts, last_error AS error, finished_at
        FROM jobs WHERE scrape_id = %s AND last_error IS NOT NULL
        ORDER BY coalesce(finished_at, claimed_at) DESC NULLS LAST LIMIT 20""", (scrape_id,))
    rejections = fetch_all(conn, """
        SELECT p.id AS page_id, p.url, f.rejected AS reason, f.fetched_at
        FROM fetches f JOIN pages p ON p.id = f.page_id
        WHERE f.scrape_id = %s AND f.rejected IS NOT NULL
        ORDER BY f.id DESC LIMIT 20""", (scrape_id,))
    return {**summary(row), "errors": errors, "rejections": rejections}


# --- raw pages ---

class RawPage(BaseModel):
    page_id: int
    url: str
    site: str
    removed_at: datetime | None
    fetch_id: int
    scrape_id: int
    status_code: int
    fetched_at: datetime
    rejected: str | None = Field(description="why the document failed validation, if it did")
    html: str


@app.get("/pages/{page_id}/raw",
         summary="Raw HTML of a page", response_model=RawPage, tags=["pages"])
def raw_page(page_id: int, scrape_id: int | None = None, conn=Depends(get_conn),
             user=Depends(require_viewer)):
    """Exactly what the site returned: the latest fetch, or the one from `scrape_id`."""
    row = fetch_one(conn, """
        SELECT p.id AS page_id, p.url, p.site, p.removed_at, f.id AS fetch_id, f.scrape_id,
               f.status_code, f.fetched_at, f.rejected, f.html
        FROM pages p JOIN fetches f ON f.page_id = p.id
        WHERE p.id = %s AND (%s::int IS NULL OR f.scrape_id = %s)
        ORDER BY f.id DESC LIMIT 1""", (page_id, scrape_id, scrape_id))
    if row is None:
        raise not_found("Page or fetch")
    return row


# --- documents ---

class DocumentSummary(BaseModel):
    id: int = Field(description="the page id")
    url: str
    site: str
    title: str
    version: int
    content_hash: str
    scraped_at: datetime = Field(description="when this version's page was fetched")
    removed_at: datetime | None


class DocumentList(BaseModel):
    total: int
    page: int
    page_size: int
    documents: list[DocumentSummary]


class TableOut(BaseModel):
    position: int
    header: list[str] | None
    rows: list[list[str]]


class LinkOut(BaseModel):
    position: int
    url: str
    text: str


class Document(DocumentSummary):
    scrape_id: int
    doc_type: Literal["recipe", "reference"] = Field(
        description="reference: an ingredient or technique page, with no recipe fields")
    blocks: list[Block]
    recipe: Recipe | None = Field(description="the recipe fields; null for a reference")
    tables: list[TableOut]
    links: list[LinkOut]


class Version(BaseModel):
    version: int
    content_hash: str
    title: str
    created_at: datetime
    scrape_id: int
    scraped_at: datetime


# Columns of a document summary, from a version v, its page p and its fetch f.
SUMMARY_COLUMNS = """v.page_id AS id, p.url, p.site, v.title, v.version, v.content_hash,
                     f.fetched_at AS scraped_at, p.removed_at"""

DOCUMENT_FILTER = """
FROM current_versions v JOIN pages p ON p.id = v.page_id JOIN fetches f ON f.id = v.fetch_id
WHERE (%(site)s::text IS NULL OR p.site = %(site)s)
  AND (%(removed)s::boolean IS NULL OR (p.removed_at IS NOT NULL) = %(removed)s)
"""


@app.get("/documents", summary="List documents", response_model=DocumentList, tags=["documents"])
def list_documents(site: str | None = None,
                   removed: bool | None = Query(None, description="true: removed pages only; "
                                                "false: active only; empty: both"),
                   page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                   conn=Depends(get_conn), user=Depends(require_viewer)):
    """Cleaned documents (current versions), sorted by title, then site."""
    params = {"site": site, "removed": removed, "limit": page_size,
              "offset": (page - 1) * page_size}
    total = conn.execute("SELECT count(*) " + DOCUMENT_FILTER, params).fetchone()[0]
    docs = fetch_all(conn, f"SELECT {SUMMARY_COLUMNS} {DOCUMENT_FILTER}"
                           " ORDER BY v.title, p.site, v.page_id"
                           " LIMIT %(limit)s OFFSET %(offset)s", params)
    return {"total": total, "page": page, "page_size": page_size, "documents": docs}


@app.get("/documents/{page_id}",
         summary="One document", response_model=Document, tags=["documents"])
def get_document(page_id: int, version: int | None = Query(None, ge=1,
                 description="an older version; default: the current one"),
                 conn=Depends(get_conn), user=Depends(require_viewer)):
    """One document in full: its type, blocks in page order, recipe fields (null for a
    reference page), tables, links."""
    source = "current_versions" if version is None else "document_versions"
    doc = fetch_one(conn, f"""
        SELECT {SUMMARY_COLUMNS}, v.id AS version_id, f.scrape_id, v.doc_type, v.blocks,
               v.recipe
        FROM {source} v JOIN pages p ON p.id = v.page_id JOIN fetches f ON f.id = v.fetch_id
        WHERE v.page_id = %s AND (%s::int IS NULL OR v.version = %s)""",
        (page_id, version, version))
    if doc is None:
        raise not_found("Document" if version is None else f"Version {version}")
    version_id = doc.pop("version_id")
    doc["tables"] = fetch_all(conn, "SELECT position, header, rows FROM doc_tables"
                                    " WHERE version_id = %s ORDER BY position", (version_id,))
    doc["links"] = fetch_all(conn, "SELECT position, url, text FROM doc_links"
                                   " WHERE version_id = %s ORDER BY position", (version_id,))
    return doc


@app.get("/documents/{page_id}/versions",
         summary="A document's versions", response_model=list[Version], tags=["documents"])
def document_versions(page_id: int, conn=Depends(get_conn), user=Depends(require_viewer)):
    """Every version of the document, oldest first. A new version is stored only when the
    cleaned content changes."""
    rows = fetch_all(conn, """
        SELECT v.version, v.content_hash, v.title, v.created_at, f.scrape_id,
               f.fetched_at AS scraped_at
        FROM document_versions v JOIN fetches f ON f.id = v.fetch_id
        WHERE v.page_id = %s ORDER BY v.version""", (page_id,))
    if not rows:
        raise not_found("Document")
    return rows


# --- search ---

class SearchHit(BaseModel):
    id: int = Field(description="the page id: GET /documents/{id}")
    url: str
    site: str
    title: str
    version: int
    removed_at: datetime | None
    rank: float
    snippet: str = Field(description="matching text; matches wrapped in <mark></mark>, "
                                     "everything else HTML-escaped")


class SearchResults(BaseModel):
    total: int
    results: list[SearchHit]


# ts_headline marks matches with these two characters (from Unicode's private-use area,
# so they never occur in real text). The API escapes the snippet, then turns them into
# <mark> tags: scraped text can't inject HTML into the UI.
MARK_START, MARK_END = "\ue000", "\ue001"

# Matches use the GIN index on document_versions.search; the version check then keeps
# only each page's current version.
SEARCH_MATCHES = """
FROM document_versions v JOIN pages p ON p.id = v.page_id,
     websearch_to_tsquery('english', %(q)s) AS query
WHERE v.search @@ query
  AND v.version = (SELECT max(version) FROM document_versions WHERE page_id = v.page_id)
  AND (%(site)s::text IS NULL OR p.site = %(site)s)
"""


@app.get("/search", summary="Search documents", response_model=SearchResults, tags=["search"])
def search(q: str = Query(min_length=1, description='words to find, e.g. lemon pasta, '
                          '"red cabbage", soup -tomato'),
           site: str | None = None, limit: int = Query(10, ge=1, le=50),
           offset: int = Query(0, ge=0), conn=Depends(get_conn), user=Depends(require_viewer)):
    """Full-text search over current documents (Postgres tsvector and GIN index, English
    word stems: "avocados" finds "avocado"), best matches first, with highlighted snippets.
    A match in the title counts most, then in the ingredients or method, then anywhere else
    on the page; a long page doesn't win just by repeating a word (rank divided by the log
    of its length)."""
    params = {"q": q, "site": site, "limit": limit, "offset": offset,
              "headline": f"StartSel={MARK_START}, StopSel={MARK_END}, "
                          "MaxFragments=2, MaxWords=30, MinWords=10"}
    total = conn.execute("SELECT count(*) " + SEARCH_MATCHES, params).fetchone()[0]
    # Rank and pick the page of results first; make snippets for those rows only.
    rows = fetch_all(conn, f"""
        SELECT m.*, ts_headline('english', m.text, websearch_to_tsquery('english', %(q)s),
                                %(headline)s) AS snippet
        FROM (SELECT v.page_id AS id, p.url, p.site, v.title, v.version, p.removed_at, v.text,
                     ts_rank(v.search, query, 1) AS rank
              {SEARCH_MATCHES}
              ORDER BY rank DESC, v.page_id LIMIT %(limit)s OFFSET %(offset)s) AS m
        ORDER BY m.rank DESC, m.id""", params)
    for r in rows:
        del r["text"]
        r["snippet"] = (html.escape(r["snippet"], quote=False)
                        .replace(MARK_START, "<mark>").replace(MARK_END, "</mark>"))
    return {"total": total, "results": rows}


class HybridChunk(BaseModel):
    id: int = Field(description="the chunk's id")
    page_id: int = Field(description="its page: GET /documents/{page_id}")
    source_url: str
    site: str
    document_version: int
    heading_path: str = Field(description="title > section > subsection")
    text: str = Field(description="the chunk as stored, starting with its heading path")
    keyword_rank: int | None = Field(description="1 = best keyword match; "
                                                 "null if the keyword side didn't find it")
    keyword_score: float | None = Field(description="ts_rank: more matching words, higher")
    vector_rank: int | None = Field(description="1 = nearest in meaning; "
                                                "null if not among the vector side's best")
    distance: float | None = Field(description="cosine distance to the question: "
                                               "0 = same direction, lower is nearer")
    score: float = Field(description="fused: 1/(60 + keyword_rank) + 1/(60 + vector_rank)")


class HybridResults(BaseModel):
    urls: list[str] = Field(description="the first k distinct source URLs, best first")
    chunks: list[HybridChunk]


@app.get("/search/hybrid", summary="Hybrid search (keywords + meaning)",
         response_model=HybridResults, tags=["search"],
         responses={504: {"description": "the question couldn't be embedded in time "
                                         "(no worker free, or the embedding call failed)"}})
def search_hybrid(q: str = Query(min_length=1, description="a question or words, e.g. "
                                 "hard crack stage"),
                  site: str | None = Query(None, description="one site only; testfaults is "
                                           "searched only when named here"),
                  k: int = Query(5, ge=1, le=20, description="distinct source URLs to return"),
                  setting: Literal["small", "large"] = Query("small", description="chunk size"),
                  limit: int = Query(10, ge=1, le=100, description="chunks to return"),
                  conn=Depends(get_conn), user=Depends(require_viewer)):
    """The chunks of current documents that best match q, ranked two ways and fused:
    keywords (full-text search, any of the words) and meaning (the question's embedding
    against each chunk's, cosine distance). Each list's rank adds 1/(60 + rank) to a chunk's
    score, so a chunk both sides rank highly comes first.

    A question not asked before is embedded by a worker (an embed_query job): this waits
    for it, up to 30 s."""
    try:
        chunks, urls = hybrid(conn, q, site=site, k=k, setting=setting)
    except QueryNotEmbedded as e:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, str(e)) from e
    return {"urls": urls, "chunks": chunks[:limit]}


# --- questions ---

class Question(BaseModel):
    # The example Swagger's "Try it out" starts from: the question only. Without it,
    # Swagger fills every field with a placeholder, and "site": "string" is a real value.
    model_config = {"json_schema_extra": {"examples": [
        {"question": "What is the total time for cinnamon banana French toast?"}]}}

    question: str = Field(min_length=1)
    mode: Literal["rag", "graph"] = Field(
        "rag", description="rag: chunks found by hybrid search; graph: chunks and facts "
                           "found through the knowledge graph (large chunks)")
    site: str | None = Field(None, description="search this site only; otherwise sites named "
                                               "in the question steer the search")
    setting: Literal["small", "large"] = Field("small", description="chunk size (rag mode)")


class AnswerCitation(BaseModel):
    n: int = Field(description="the number used in the answer: [n]")
    url: str
    page_id: int = Field(description="GET /documents/{page_id}")
    heading_path: str
    quote: str = Field(description="the cited words, checked to be in that source")


class SubgraphNode(BaseModel):
    id: int
    type: str = Field(description="Recipe, Ingredient, Technique, Equipment or Cuisine")
    name: str


class SubgraphEdge(BaseModel):
    type: str = Field(description="e.g. USES, REFERS_TO")
    from_: int = Field(alias="from", serialization_alias="from", description="a node's id")
    to: int
    source: int = Field(description="the number of the source sent that states it")


class Subgraph(BaseModel):
    nodes: list[SubgraphNode]
    edges: list[SubgraphEdge]


class Answer(BaseModel):
    answer: str = Field(description="sentences, each ending in the numbers of its citations")
    refused: bool = Field(description="true if the scraped pages don't answer the question; "
                                      "the answer then says what they do state, if anything")
    citations: list[AnswerCitation]
    retrieved_urls: list[str] = Field(description="the first 5 distinct source URLs retrieved")
    subgraph: Subgraph | None = Field(None, description="graph mode: the facts sent to the "
                                                        "LLM, as nodes and edges")


@app.post("/ask", summary="Ask a question", response_model=Answer, tags=["questions"],
          responses={504: {"description": f"no answer within {ANSWER_WAIT} s (no worker free, "
                                          "or a model call failed)"}})
def ask_question(body: Question, conn=Depends(get_conn), user=Depends(require_viewer)):
    """Answer a question from the scraped pages, with citations. Workers do the model calls:
    one embeds the question, then one retrieves the best chunks (by hybrid search, or in
    graph mode through the knowledge graph) and asks the LLM. Each
    citation's quote is checked to be in the source it cites; claims without a checked
    citation are dropped. Waits for the answer, up to 60 s."""
    sites = load_sites()
    if body.site is not None and body.site not in sites:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT,
                            f"unknown site {body.site!r}: one of {', '.join(sites)}")
    try:
        return ask(conn, body.question, body.site, body.setting, mode=body.mode)
    except NotAnswered as e:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, str(e)) from e


# --- knowledge graph ---

class GraphNode(BaseModel):
    id: int
    type: str = Field(description="Recipe, Ingredient, Technique, Equipment or Cuisine")
    name: str
    site: str | None = Field(description="a recipe's site; other nodes are shared by all sites")
    url: str | None = Field(description="the node's own page, if it has one")


class FoundNode(GraphNode):
    edges: int = Field(description="edges that start or end at it")


class NearNode(GraphNode):
    hop: int = Field(description="steps from the start node; 0 is the start itself")


class EdgeEvidence(BaseModel):
    url: str
    page_id: int = Field(description="GET /documents/{page_id}")
    span: str = Field(description="the page's words that state the edge")


class GraphEdge(BaseModel):
    id: int
    type: str = Field(description="e.g. USES, REFERS_TO")
    from_: int = Field(alias="from", serialization_alias="from", description="a node's id")
    to: int
    amount: str | None = Field(description="USES only, if the page gives one")
    evidence: list[EdgeEvidence]


class Neighborhood(BaseModel):
    total: int = Field(description="neighbours within depth, also those past limit")
    nodes: list[NearNode] = Field(description="the start node first, then the nearest")
    edges: list[GraphEdge]


@app.get("/graph/nodes", summary="Find graph nodes by name", response_model=list[FoundNode],
         tags=["graph"])
def graph_nodes(q: str = Query(min_length=1, description="part of a name, e.g. teriyaki"),
                limit: int = Query(20, ge=1, le=100), conn=Depends(get_conn),
                user=Depends(require_viewer)):
    """Nodes of the knowledge graph with these words in their name, or in a name a page used
    for them. A node with exactly that name comes first, then the best connected."""
    return find_nodes(conn, q, limit)


@app.get("/graph/nodes/{node_id}/neighbors", summary="The subgraph around a node",
         response_model=Neighborhood, tags=["graph"])
def graph_neighbors(node_id: int, depth: int = Query(1, ge=1, le=2),
                    limit: int | None = Query(None, ge=1, description="at most this many "
                                              "neighbours, nearest first; default: all"),
                    conn=Depends(get_conn), user=Depends(require_viewer)):
    """The nodes within depth steps of a node, following edges both ways, and the edges
    between them, each with the pages and words that state it. Nodes very many pages point at
    (salt) are shown but not walked through, unless one is the start."""
    found = neighborhood(conn, node_id, depth, limit)
    if found is None:
        raise not_found("Node")
    return found


# --- dead-letter queue ---

class DeadJob(BaseModel):
    id: int
    kind: str
    scrape_id: int | None  # None for a model job (embed, extract, ...): no page, no scrape
    site: str | None
    url: str | None
    attempts: int
    last_error: str | None
    finished_at: datetime | None


class DeadJobList(BaseModel):
    total: int
    jobs: list[DeadJob]


@app.get("/dlq",
         summary="Dead jobs 🔴 admin", response_model=DeadJobList, tags=["dead-letter queue"])
def dead_jobs(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
              conn=Depends(get_conn), user=Depends(require_admin)):
    """Admin: jobs that failed MAX_ATTEMPTS times, most recent first."""
    total = conn.execute("SELECT count(*) FROM jobs WHERE status = 'dead'").fetchone()[0]
    jobs = fetch_all(conn, """
        SELECT id, kind, scrape_id, site, url, attempts, last_error, finished_at
        FROM jobs WHERE status = 'dead'
        ORDER BY finished_at DESC NULLS LAST, id DESC LIMIT %s OFFSET %s""", (limit, offset))
    return {"total": total, "jobs": jobs}


class Retried(BaseModel):
    id: int
    status: str


@app.post("/dlq/{job_id}/retry",
          summary="Retry a dead job 🔴 admin", response_model=Retried, tags=["dead-letter queue"])
def retry_dead_job(job_id: int, conn=Depends(get_conn), user=Depends(require_admin)):
    """Admin: put a dead job back in the queue, with its attempts reset to 0."""
    if not requeue_dead(conn, job_id):
        raise not_found("Dead job")
    return Retried(id=job_id, status="queued")
