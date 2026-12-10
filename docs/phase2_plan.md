# Phase 2 plan of attack

* **Deadline:** code and report by end of Sat 12 Dec 2026.
* **Budget:** 18 hours of work. Code and report only (video afterwards).
* **Track:** 1 (GraphRAG). `phase2-notes.md` already fixes the ontology and the questions need graph hops.
* **Order:** every milestone leaves something submittable. M1 (step 6) = Part A + Part B done with plain RAG. M2 (step 12) = Track 1 working. Bonuses only if ahead.
* **How to use:** feed one step at a time to Claude Code. Each step says what to build, how to check it, and what to append to `docs/report_notes_phase2.md` (so the report is mostly assembled by the end).
* **Starting point (audited):** no Phase 2 code exists. The seeded scrape of 651 linked pages is done. `eval/questions.json` doesn't exist yet: the 30 questions are only in `../phase2-notes.md`, and step 0a converts them.

## Points vs hours

| Area | Points | Steps | Hours |
|---|---|---|---|
| A. RAG core | 25 | 0–5 | 6.75 |
| B. Evaluation | 15 | 0a, 6 | 1.75 |
| C. Track 1 GraphRAG | 30 | 7–11, 13 | 7.25 |
| API and UI | 10 | 5, 9, 12 | (inside steps) + 0.75 |
| Engineering (jobs, cache, cost) | 5 | 0–2 | (inside steps) |
| Report | 15 (incl. video) | 14 | 2 |
| **Total without bonus** | | | **18.5** |
| Bonus: link edges / re-rank | 4 + 4 | 15, 16 | only if ahead |

The core steps run 0.5 h over the 18 h budget. If behind, apply the cut order below from graph-view polish onwards (the bonuses are outside the 18 h already).

**Cut order if behind:** re-rank → link edges → graph-view polish → chunking comparison on correctness (keep it on Recall@5 only) → UI graph view (keep the endpoint).

## Technologies introduced

| Tech | What it is | Why we need it |
|---|---|---|
| **Embedding model** (hosted: Voyage; exact model and vector size chosen in step 0) | A function: text in, ~1,000 numbers out. Texts with similar meaning give nearby numbers. | Vector search: find chunks that *mean* the question, even with different words ("aubergine" vs "eggplant"). |
| **pgvector** | A Postgres extension adding a `vector` column type and a "nearest neighbours" index (HNSW). | Our vector store. Same database, same transactions as everything else, no new service. Rejected alternative: Qdrant (separate service to keep in step with Postgres, for a few thousand chunks). |
| **LLM** (hosted: Anthropic, Claude Haiku 5.5 `claude-haiku-5-5`) | Reads retrieved text and writes an answer; also extracts entities/edges as JSON. | Answers (Part A) and graph extraction (Part C). One interface (`scraper/models.py`) so the model can be swapped. |
| **Reciprocal Rank Fusion (RRF)** | Merges two ranked lists: each item scores `1/(60 + rank)` in each list, summed. | Combines keyword search (Phase 1's full-text method, run on chunks) with vector search without having to compare their incompatible scores. |
| **WITH RECURSIVE** | SQL that repeats a join until no new rows: a loop in a query. | Walks graph edges several hops (Recipe → sub-recipe → ingredient). |
| **st-link-analysis** | A Streamlit component wrapping Cytoscape.js (a JavaScript graph-drawing library). | The graph view, without writing JavaScript. |
| **LLM judge** | A second LLM call that compares our answer with the expected answer and says correct/incorrect. | Grades 30 questions × 2 modes × several runs; you hand-check 10 to report agreement. |
| **Re-ranker** (bonus) | A model that scores (question, chunk) pairs directly; slower but sharper than vector distance. | Reorders the top ~20 before picking the top 5. |

## Design decisions to settle once (step 0 records them)

1. **Model calls are jobs.** The brief says all embedding and LLM work runs as queued jobs, never inside an API request. Today's `jobs` table only fits fetching, so it changes:
   - `kind` (`fetch`, `chunk`, `embed`, `extract`, `answer`, `embed_query`) and a JSON `payload`. Workers dispatch on `kind`; retries, backoff and DLQ are reused unchanged.
   - `result JSONB`: the worker stores the job's output there (the answer, the query vector) for the API to read.
   - `scrape_id`, `url` and `depth` become nullable: a model job belongs to no scrape and has no URL. `/dlq` (`DeadJob` in `api/main.py` declares both as required) and the dashboard must handle such rows.
   - `priority`: jobs are claimed highest priority first, then oldest (`ORDER BY priority DESC, id`), so `answer` and `embed_query` jobs never wait behind a bulk `embed` or `extract` backlog.
   - A lease per kind (30 s for fetches, about 120 s for model jobs), so a slow LLM call isn't taken over by another worker mid-call.
   - Jobs chain: a `chunk` job queues its version's `embed` jobs, and later its `extract` jobs, in the transaction that saves the chunks. So a new page version flows through without anyone stepping in.
   - No duplicate work: `UNIQUE (scrape_id, url)` doesn't apply when `scrape_id` is NULL, so each kind must be safe to run twice. Chunks are unique per `(version_id, setting, position)`, and a `chunk` job does nothing if its version is already chunked; `embed` and `extract` skip what the caches already hold.

   `POST /ask` and `GET /search/hybrid` enqueue a job, poll its row until it's finished (up to ~60 s), then return its `result`. Report this as our reading of the brief.
2. **Model rate limits reuse `domain_slots`.** Each provider gets two pseudo-hosts, one for interactive work and one for bulk work (`anthropic:interactive`, `anthropic:bulk`, `voyage:interactive`, `voyage:bulk`), so a bulk backlog can't take the slots answers need. Every job needs a host row, because claiming joins `jobs` to `domain_slots`: `host` stays `NOT NULL`, and each kind maps to one host:

   | Kind | Host |
   |---|---|
   | `fetch` | the site's host, as now |
   | `chunk` | `local` (interval 0: no outside call) |
   | `embed` | `voyage:bulk` |
   | `embed_query` | `voyage:interactive` |
   | `extract` | `anthropic:bulk` |
   | `answer` | `anthropic:interactive` |

   Each provider's two intervals together stay under its quota: set them from the account's real limits. Voyage (with credit added): 2,000 requests and 8 M tokens per minute. Anthropic (Haiku 5.5): 13,000 requests, 10 M input and 2 M output tokens per 24 hours. These are daily budgets, not rates: intervals of about 1 s keep bursts polite, and the budget is managed by running the full extraction once (step 8). A 429 from the provider pauses the pseudo-host exactly as for a website. The rows are created with the schema: `scraper/start.py` only adds rows for the sites it scrapes.
3. **Cache by content hash.** `embedding_cache(text_hash, model, input_type) → vector` and `extraction_cache(chunk_hash, model, prompt_version) → JSON`. Unchanged chunks are never sent twice. `input_type` (`document` for chunks, `query` for questions) is part of the key because Voyage embeds the same text differently for each. Query embeddings go through `embedding_cache` too, so re-running the 30 eval questions makes no embedding calls after the first run. Every call is logged in `model_calls` (kind, model, tokens in/out, cost) so the total cost is one SQL query.
4. **Current version only.** Chunks and graph evidence belong to a document version. Retrieval joins on each page's latest version, so old chunks stop being retrieved without being deleted. Retrieval, graph traversal included, also skips removed pages (`removed_at` set) and the `testfaults` site, unless the site filter names it. The test stew lives there: its checks pass `site=testfaults`, and otherwise its `USES Beef` edge would turn up when walking back from Beef.
5. **Postgres image:** switch `postgres:16` to `pgvector/pgvector:pg16-trixie` (same Postgres, plus the extension, on the same Debian release: the plain `pg16` tag is bookworm, whose older C library sorts text differently from the one that built the existing indexes) in `docker-compose.yml` and in `.github/workflows/ci.yml`, or `CREATE EXTENSION vector` fails in CI. Back up first: `docker compose exec db pg_dump -U pancakes -d recipes -Fc > backup_phase1.dump`.
6. **Providers:** Anthropic for the LLM (Claude Haiku 5.5), Voyage for embeddings. Keys `ANTHROPIC_API_KEY` and `VOYAGE_API_KEY` in `.env`, with empty placeholders in `.env.example`; model names in `.env` too, so they can be swapped.

---

## Steps

### 0. Foundations (1 h)
**Audit:** done. Its findings are folded into this plan: design decisions 1–6 and steps 0a, 1, 3, 4 and 8.
**Prompt:** Switch the db image to `pgvector/pgvector:pg16-trixie` in Compose and CI, and enable the extension in the schema. Make the `jobs` changes from design decision 1 (`kind`, `payload`, `result`, `priority`, nullable `scrape_id`/`url`/`depth`, lease per kind); `claim()` returns `kind` and `payload`, and the worker dispatches on `kind` (existing jobs = `fetch`). Create the pseudo-host rows from decision 2 with the schema. Make `DeadJob` and the dashboard handle jobs with no scrape or URL. Add `scraper/models.py` with `embed(texts) -> list[vector]` (Voyage) and `complete(prompt, json_schema=None) -> str` (Anthropic), model names from `.env`, each call logged to `model_calls` with tokens and cost. Add `anthropic`, `voyageai` and `pgvector` (psycopg's adapter for the `vector` type) to `requirements.txt`. Tests never call the real providers: they replace `models.embed` and `models.complete` with fakes (CI has no keys, and real calls cost money). Declare Track 1 in the README; update `CLAUDE.md`'s layout (db image, new job kinds).
**Done when:** existing tests pass; a test enqueues a dummy model job that is claimed, rate-limited and retried like a fetch job; a high-priority job is claimed before older low-priority ones; a dead model job shows in `/dlq`.
`docker compose exec db psql -U pancakes -d recipes -c "SELECT kind, status, count(*) FROM jobs GROUP BY 1,2 ORDER BY 1,2;"`

### 0a. `eval/questions.json` (0.25 h)
**Prompt:** Convert the 30 questions in `../phase2-notes.md` into `eval/questions.json`: one object per question with id, category (`single_fact`, `multi_source`, `multi_hop`, `listing`, `unanswerable`), question, expected answer and source URLs copied exactly as stored in `pages.url`, plus `depends_on: "link_edges"` for 17 and 21. Pages that help but aren't part of the answer go in a separate `related_urls` field, which Recall@5 ignores: Q25's Lemon Pepper hub page ranks first in keyword search, so counting it would score a hit without a single recipe retrieved. Check that every URL is in `pages`.
**Done when:** 30 entries, 10/6/8/2/4 per category, every URL found.

### 1. Chunking (1.25 h)
**Prompt:** Create `chunks` (id, version_id (references `document_versions`, as `doc_links` does), page_id, document_version, source_url, site, setting, position (0 = the version's first chunk), heading_path, text, content_hash, token_count), unique per `(version_id, setting, position)` so a chunk job run twice adds nothing. Structure-aware chunker in `scraper/chunk.py` working on the Phase 1 blocks: start a new chunk at each heading, keep the heading path ("Banana Bread > Ingredients"); merge small sections up to a max size, split big ones at block then sentence boundaries; a table is never split mid-row (if too big, split between rows and repeat the header). Prefix each chunk's text with "title > heading path" before embedding (contextual header). Each recipe also gets one **recipe facts** chunk built from its `recipe` fields (total/prep/cook time, servings, tags, category, cuisine), heading path "Title > Recipe details": Life & Lemons' recipe card is removed when cleaning, so those values exist only in the fields, and Q1, Q3, Q4 and Q18 depend on them. Two settings for the comparison: `small` (~200 tokens) and `large` (~600 tokens), stored side by side via the `setting` column. Chunking runs as `chunk` jobs, one per document version, enqueued for every current version (and by the worker whenever it saves a new version); each chunk job queues the embed jobs for its chunks (design decision 1).
**Done when:** unit tests on saved fixtures (table not split, heading path right, never empty, recipe facts chunk present); all current versions chunked; the French toast's recipe facts chunk says 25 min.
`docker compose exec db psql -U pancakes -d recipes -c "SELECT site, setting, count(*), round(avg(token_count)) FROM chunks GROUP BY 1,2 ORDER BY 1,2;"`
**Report note:** chunking rules, the two settings, chunk counts; the recipe facts chunk as the Phase 1 gap fixed (recipe card values held only in fields, not in the text).

### 2. Embeddings and re-indexing (1.25 h)
**Prompt:** `chunk_embeddings(chunk_id, model, embedding vector(N))` with an HNSW index (cosine). `embed` jobs take a batch of chunk ids (e.g. 64), capped so one request stays under Voyage's per-request token limit, look up `embedding_cache` by text hash, model and `input_type='document'` first, call `models.embed` only for misses. When a page gets a new version: chunk the new version, embed only its chunks; retrieval uses only the latest version's chunks. Check the providers' rate limits and set the pseudo-host intervals before the full run. Test with the test stew (scrape, edit, re-scrape): only the stew's chunks are new, and a query for "beef" with `site=testfaults` stops returning the stew.
**Done when:** every current chunk has an embedding; re-running the embed jobs makes 0 model calls (cache); the stew test passes.
`docker compose exec db psql -U pancakes -d recipes -c "SELECT kind, model, count(*), sum(tokens_in), round(sum(cost_usd)::numeric,4) FROM model_calls GROUP BY 1,2;"`
**Report note:** model choice and one alternative, vector store justification (pgvector vs Qdrant), cost so far, re-indexing evidence.

### 3. Hybrid retrieval (1 h)
**Prompt:** `scraper/retrieve.py`: `hybrid(query, site=None, k=5, setting=...)`. Keyword side: Phase 1's full-text method at chunk level: a generated `tsvector` column on `chunks` with a GIN index (heading path, which starts with the title, weight A; text B), queried with `websearch_to_tsquery('english', q)` and ranked with `ts_rank(search, query, 1)` as in Phase 1. This is a new query, not `SEARCH_MATCHES`: that one ranks whole documents, and RRF needs chunks on both sides. `/search` stays unchanged. Vector side: nearest chunks by cosine. Take top 50 of each, fuse with RRF (k=60), filter by site, skip removed pages and `testfaults` (design decision 4), return chunks with both sub-scores and the fused score. Also return the top-k distinct source URLs (Recall@5 is per URL). `GET /search/hybrid?q=&site=&k=` (viewer), which runs the query embedding as an `embed_query` job.
**Done when:** `/search/hybrid?q=hard crack stage` returns Cooking Sugar and Acid Drops in the top 5; Swagger shows scores.
**Report note:** the keyword side moved from documents to chunks, and why (RRF fuses lists of the same unit; a page-level score would lift all of a page's chunks).

### 4. Cited answers, refusals, multi-source (1.75 h)
**Prompt:** `prompts/answer.md` (template in the repo, as the brief requires). The `answer` job: retrieve top chunks (numbered [1]..[n] with URL), ask the LLM for JSON `{answer, claims: [{text, citations: [chunk_no], snippet}], refused: bool}`. Validate with Pydantic. Drop any citation whose chunk wasn't retrieved, and any snippet that isn't actually in the cited chunk (fuzzy match). If nothing survives, or the model says the sources don't answer it, return a refusal. Multi-source: when the question names two sites, or the top results come from one site only, also retrieve the top chunks per named site so both are in the context. `POST /ask {question, mode: "rag", site?}` → `{answer, citations: [{n, url, snippet}], refused, retrieved_urls}`. The worker stores this response in the job's `result`; `/ask` polls the row and returns it.
**Done when:** Q1 (French toast 25 min) cited correctly; Q11 cites both Life & Lemons and Site B; Q28 (Amok Trey gluten) refused.
**Report note:** prompt design, citation filtering rule, refusal rule.

### 5. Ask page in the UI (0.5 h)
**Prompt:** Streamlit "Ask" page: question box, site filter, RAG / GraphRAG toggle (GraphRAG disabled until step 10), answer with numbered citations; each citation shows its snippet and opens the source (the document page and the original URL).
**Done when:** you can ask Q13 in the UI and click both citations.

### 6. Evaluation script, baseline, chunking comparison (1.5 h) → **Milestone M1**
**Prompt:** `eval/run.py --mode rag|graph --setting small|large`: runs all 30 questions through the API, stores `eval/results/<mode>_<setting>.json` (answer, citations, retrieved URLs, refused). Metrics per category: Recall@5 (any expected source URL in the top 5 retrieved URLs; `related_urls` don't count), answer correctness via an LLM judge (`prompts/judge.md`; the judge is evaluation tooling, called directly, logged in `model_calls`), refusal rate on the 4 unanswerable questions. `eval/report.py` prints a markdown table per category and writes `eval/hand_check.csv` with 10 answers for you to mark.
Run `rag/small` and `rag/large`; keep the better one as the default.
**Done when:** both tables exist; you've hand-checked 10 answers and recorded agreement.
**Report note:** the chunking comparison table, judge agreement (x/10), first observations; the judge as the one LLM call outside the queue (evaluation tooling, not part of the system).
**At this point Part A + B are submittable.**

### 7. Ontology document (0.25 h)
**Prompt:** Write `graph/ontology.md` from `phase2-notes.md`: node types Recipe, Ingredient, Technique, Equipment, Cuisine with properties; edge types USES, HAS_COMPONENT, SUBSTITUTE_FOR, MADE_FROM, VARIETY_OF, USES_TECHNIQUE, USES_EQUIPMENT, FROM_CUISINE with allowed source/target types; identity rules per type (Recipe: site + normalized title, or the page URL when it has its own page; Ingredient/Technique/Equipment/Cuisine: normalized name: lower case, accents stripped, singular, quantities and parentheses removed). Note which fields come from Phase 1 (Recipe node from title and recipe fields; cuisine/category if filled) and which need the LLM.

### 8. Graph tables and extraction jobs (2.5 h)
**Prompt:** Create `kg_node`, `kg_alias`, `kg_edge`, `kg_evidence` as in the brief's worked example. `prompts/extract.md`: given the recipe/page title, heading path and chunk text, return JSON of nodes and edges using only ontology types, each edge with a supporting `span` copied from the chunk. Pydantic model with `Literal` types; reject (and log to a `extraction_rejects` table) anything invalid, including spans not found in the chunk. `extract` jobs: one per chunk (always the large setting, whatever step 6 picked), cache by chunk hash + model + prompt version. Large because an edge is only extracted when both ends and the sentence linking them are in one chunk, and each call repeats the same instructions, so about three times as many small chunks would cost about three times the overhead. So graph mode's evidence chunks are large even if its hybrid chunks are small; the report says so. Code in `scraper/kg_extract.py` (`scraper/extract.py` is Phase 1's HTML cleaner). Extract every chunk, Life & Lemons' story text included: it holds swap suggestions (SUBSTITUTE_FOR) and sub-recipe mentions, and the expected total is only a few dollars. Revisit skipping story chunks only if the 20-document estimate is far above that. Recipe nodes and the page's own identity come from Phase 1 fields, not the LLM. Every node and edge gets a `kg_evidence` row (document id, version, chunk id, URL, span).
First run on 20 documents and estimate the full cost from `model_calls`, then run everything. Tune the prompt on those 20 only: a new prompt version misses the cache, and a full run is roughly 2,500 requests and 5 M input tokens, half of Anthropic's daily input budget. Run it once, early in the day, with more workers (`--scale worker=6`): calls take seconds each, so two workers would need hours.
**Done when:** the Q17–Q24 chains exist as edges (check Q22: Bacon-Wrapped Scallops -HAS_COMPONENT-> Teriyaki Sauce -USES-> Mirin).
`docker compose exec db psql -U pancakes -d recipes -c "SELECT type, count(*) FROM kg_edge GROUP BY type ORDER BY 2 DESC;"`
**Report note:** prompt, rejection count and top reasons, extraction cost.

### 9. Entity resolution and merge check (1 h)
**Prompt:** Rule 1 (exact): same type + normalized name → one node, original names kept in `kg_alias`. Rule 2 (link): if a recipe's ingredient text links (Phase 1 `doc_links`) to a reference page, the mention resolves to that page's node ("nune" → Iru). Rule 3 (loose): plural/singular and word-order variants ("chili, aji amarillo" vs "aji amarillo chili"), only within type. Write `graph/merge_check.csv` with 20 merges, at least half from rules 2–3, for you to mark correct/incorrect.
**Done when:** the 20 are marked and counted. `GET /graph/nodes/{id}/neighbors?depth=` returns nodes, edges and each edge's source URLs.
**Report note:** rules, merge-check result (x/20), examples of a bad merge.

### 10. Graph retrieval and `mode: graph` (2 h)
**Prompt:** Graph answer job: (a) find question entities: match n-grams of the question against node names and aliases (trigram similarity via `pg_trgm`, enabled in the schema), plus the top hybrid chunks' nodes; (b) traverse 2–3 hops with `WITH RECURSIVE` along edges in both directions; (c) turn edges into fact lines ("Teriyaki Sauce USES Mirin"), each paired with its evidence chunk; (d) add the top hybrid chunks; (e) answer with the same citation rules as step 4. Return `subgraph` (nodes + edges) in the response. Recall@5 for graph mode = the first 5 distinct URLs among the chunks passed to the LLM, in rank order. Enable the UI toggle.
**Done when:** Q22 and Q24 answered in graph mode with all three pages cited.
**Report note:** the sequence diagram from URL to cited answer (both modes).

### 11. Updates (0.75 h)
**Prompt:** When a page gets a new version: delete its old-version evidence, enqueue extraction for the new chunks, then delete edges (and nodes) with no evidence left, as in the brief's step 7. Test with the test stew: v1 beef → v2 lamb; afterwards there's no `USES Beef` edge from the stew and `/ask` with `site=testfaults` answers "lamb".
**Done when:** the test passes.
**Report note:** the before/after rows.

### 12. Graph view (0.75 h) → **Milestone M2**
**Prompt:** Streamlit "Graph" page using `st-link-analysis` (added to `ui/requirements.txt`): search a node by name, show its neighbourhood (depth 1–2) from `/graph/nodes/{id}/neighbors`; clicking an edge lists its source URLs and spans.
**Done when:** you can open Teriyaki Sauce and see Mirin and Bacon-Wrapped Scallops, with sources.

### 13. Full comparison and failure analysis (0.75 h)
**Prompt:** Run `eval/run.py` for `rag` and `graph` on the chosen setting; produce the per-category comparison table. Pick 3 failures (ideally one retrieval miss, one wrong hop or bad merge, one wrong refusal) and write up for each: what was retrieved, why it went wrong, what would fix it. If GraphRAG doesn't win multi-hop, explain why from the data.
**Report note:** table + three failures.

### 14. Report and deliverables (2 h)
**Prompt:** Draft the Phase 2 report sections from `docs/report_notes_phase2.md` and the eval results: updated architecture diagram (new job kinds, pgvector, model provider), sequence diagram URL → cited answer, chunking comparison, models + alternatives + total cost (one SQL query on `model_calls`), ontology + merge check, evaluation per category with RAG vs GraphRAG and three failures, Phase 1 gaps fixed (jobs table opened up to model work, recipe facts chunk). Produce the deliverables: `eval/questions.json` + results, `graph/ontology.md`, `prompts/`, and a DB dump:
`docker compose exec db pg_dump -U pancakes -d recipes -Fc > recipes_phase2.dump`
You then edit for voice.

### 15. Bonus: link-table edges (0.5 h, only if ahead)
**Prompt:** Add `LINKS_TO` edges between nodes whose pages are linked in `doc_links` (evidence = the link text and position). A flag turns them on in graph retrieval. Re-run the 8 multi-hop questions with and without; Q17 and Q21 are the test (see report notes).

### 16. Bonus: re-ranking (1 h, only if ahead)
**Prompt:** After RRF, re-rank the top 20 with a hosted re-ranker (or an LLM scoring prompt) behind `models.py`, as a job. Re-run Part B with and without; report the per-category difference and the extra cost/latency.

## Schedule (18.5 h)

| Block | Steps | Hours | End state |
|---|---|---|---|
| Thu 10 Dec, morning | 0, 0a, 1, 2 | 3.75 | Questions file, chunks embedded, cache and re-indexing work |
| Thu 10 Dec, afternoon | 3–6 | 4.75 | **M1:** RAG + evaluation submittable |
| Fri 11 Dec, morning | 7–9 | 3.75 | Graph built, merges checked |
| Fri 11 Dec, afternoon | 10–13 | 4.25 | **M2:** GraphRAG + comparison |
| Sat 12 Dec | 14 (+15, 16) | 2 (+1.5) | Report and deliverables |
