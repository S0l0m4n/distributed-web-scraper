# Phase 2 plan of attack

* **Budget:** 18 hours of work. Code and report only (video afterwards).
* **Track:** 1 (GraphRAG). `phase2-notes.md` already fixes the ontology and the questions need graph hops.
* **Order:** every milestone leaves something submittable. M1 (step 6) = Part A + Part B done with plain RAG. M2 (step 12) = Track 1 working. Bonuses only if ahead.
* **How to use:** feed one step at a time to Claude Code. Each step says what to build, how to check it, and what to append to `docs/report_notes_phase2.md` (so the report is mostly assembled by the end).
* **Assumption:** no Phase 2 code exists yet except `eval/questions.json` and the seeded scrape of 651 reference pages. Step 0 checks this; adjust later steps if wrong.

## Points vs hours

| Area | Points | Steps | Hours |
|---|---|---|---|
| A. RAG core | 25 | 1–5 | 6.25 |
| B. Evaluation | 15 | 6 | 1.5 |
| C. Track 1 GraphRAG | 30 | 7–11, 13 | 6.75 |
| API and UI | 10 | 5, 9, 12 | (inside steps) + 1.25 |
| Engineering (jobs, cache, cost) | 5 | 1–2 | (inside steps) |
| Report | 15 (incl. video) | 14 | 2 |
| Bonus: link edges / re-rank | 4 + 4 | 15, 16 | only if ahead |

**Cut order if behind:** re-rank → link edges → graph-view polish → chunking comparison on correctness (keep it on Recall@5 only) → UI graph view (keep the endpoint).

## Technologies introduced

| Tech | What it is | Why we need it |
|---|---|---|
| **Embedding model** (hosted, e.g. OpenAI `text-embedding-3-small` or Voyage) | A function: text in, ~1,000 numbers out. Texts with similar meaning give nearby numbers. | Vector search: find chunks that *mean* the question, even with different words ("aubergine" vs "eggplant"). |
| **pgvector** | A Postgres extension adding a `vector` column type and a "nearest neighbours" index (HNSW). | Our vector store. Same database, same transactions as everything else, no new service. Rejected alternative: Qdrant (separate service to keep in step with Postgres, for a few thousand chunks). |
| **LLM** (hosted, cheap tier: e.g. Claude Haiku or an OpenAI mini model) | Reads retrieved text and writes an answer; also extracts entities/edges as JSON. | Answers (Part A) and graph extraction (Part C). One interface (`scraper/models.py`) so the model can be swapped. |
| **Reciprocal Rank Fusion (RRF)** | Merges two ranked lists: each item scores `1/(60 + rank)` in each list, summed. | Combines Phase 1 keyword search with vector search without having to compare their incompatible scores. |
| **WITH RECURSIVE** | SQL that repeats a join until no new rows: a loop in a query. | Walks graph edges several hops (Recipe → sub-recipe → ingredient). |
| **st-link-analysis** | A Streamlit component wrapping Cytoscape.js (a JavaScript graph-drawing library). | The graph view, without writing JavaScript. |
| **LLM judge** | A second LLM call that compares our answer with the expected answer and says correct/incorrect. | Grades 30 questions × 2 modes × several runs; you hand-check 10 to report agreement. |
| **Re-ranker** (bonus) | A model that scores (question, chunk) pairs directly; slower but sharper than vector distance. | Reorders the top ~20 before picking the top 5. |

## Design decisions to settle once (step 0 records them)

1. **Model calls are jobs.** The brief says all embedding and LLM work runs as queued jobs, never inside an API request. So the `jobs` table gets a `kind` (`fetch`, `chunk`, `embed`, `extract`, `answer`, `embed_query`) and a JSON `payload`. Workers dispatch on `kind`; retries, backoff and DLQ are reused unchanged. `POST /ask` and `GET /search/hybrid` enqueue a job and wait for it (poll the row, up to ~60 s), then return the result. Report this as our reading of the brief.
2. **Model rate limit reuses `domain_slots`.** The model provider is a pseudo-host (e.g. `llm:openai`) with its own request interval, so the Phase 1 shared rate limit also protects the API quota. A 429 from the provider pauses the "host" exactly as for a website.
3. **Cache by content hash.** `embedding_cache(text_hash, model) → vector` and `extraction_cache(chunk_hash, model, prompt_version) → JSON`. Unchanged chunks are never sent twice. Every call is logged in `model_calls` (kind, model, tokens in/out, cost) so the total cost is one SQL query.
4. **Current version only.** Chunks and graph evidence belong to a document version. Retrieval joins on each page's latest version, so old chunks stop being retrieved without being deleted.
5. **Postgres image:** switch `postgres:16` to `pgvector/pgvector:pg16` (same Postgres, plus the extension). Back up first: `docker compose exec db pg_dump -U pancakes -d recipes -Fc > backup_phase1.dump`.

---

## Steps

### 0. Audit and foundations (0.5 h)
**Prompt:** Read `docs/`, `scraper/db.py`, `scraper/worker.py`, `scraper/queue.py`, `api/`, `eval/questions.json`. Report what Phase 2 work exists. Then: switch the db image to `pgvector/pgvector:pg16` and enable the extension in the schema; add `kind` + `payload` to `jobs` and make the worker dispatch on `kind` (existing fetch jobs = `fetch`); add `scraper/models.py` with `embed(texts) -> list[vector]` and `complete(prompt, json_schema=None) -> str`, provider and model names from `.env`, each call logged to `model_calls` with tokens and cost; add the provider pseudo-host to `domain_slots`. Declare Track 1 in the README.
**Done when:** existing tests pass; a test enqueues a dummy model job that is claimed, rate-limited and retried like a fetch job.
`docker compose exec db psql -U pancakes -d recipes -c "SELECT kind, status, count(*) FROM jobs GROUP BY 1,2 ORDER BY 1,2;"`

### 1. Chunking (1.25 h)
**Prompt:** Create `chunks` (id, page_id, document_version, source_url, site, heading_path, text, content_hash, setting, token_count). Structure-aware chunker in `scraper/chunk.py` working on the Phase 1 blocks: start a new chunk at each heading, keep the heading path ("Banana Bread > Ingredients"); merge small sections up to a max size, split big ones at block then sentence boundaries; a table is never split mid-row (if too big, split between rows and repeat the header). Prefix each chunk's text with "title > heading path" before embedding (contextual header). Two settings for the comparison: `small` (~200 tokens) and `large` (~600 tokens), stored side by side via the `setting` column. Chunking runs as `chunk` jobs, one per document version, enqueued for every current version (and by the worker whenever it saves a new version).
**Done when:** unit tests on saved fixtures (table not split, heading path right, never empty); all current versions chunked.
`docker compose exec db psql -U pancakes -d recipes -c "SELECT site, setting, count(*), round(avg(token_count)) FROM chunks GROUP BY 1,2 ORDER BY 1,2;"`
**Report note:** chunking rules, the two settings, chunk counts.

### 2. Embeddings and re-indexing (1.25 h)
**Prompt:** `chunk_embeddings(chunk_id, model, embedding vector(N))` with an HNSW index (cosine). `embed` jobs take a batch of chunk ids (e.g. 64), look up `embedding_cache` by text hash first, call `models.embed` only for misses. When a page gets a new version: chunk the new version, embed only its chunks; retrieval uses only the latest version's chunks. Test with the test stew (scrape, edit, re-scrape): only the stew's chunks are new, and a query for "beef" stops returning the stew.
**Done when:** every current chunk has an embedding; re-running the embed jobs makes 0 model calls (cache); the stew test passes.
`docker compose exec db psql -U pancakes -d recipes -c "SELECT kind, model, count(*), sum(tokens_in), round(sum(cost_usd)::numeric,4) FROM model_calls GROUP BY 1,2;"`
**Report note:** model choice and one alternative, vector store justification (pgvector vs Qdrant), cost so far, re-indexing evidence.

### 3. Hybrid retrieval (1 h)
**Prompt:** `scraper/retrieve.py`: `hybrid(query, site=None, k=5, setting=...)`. Keyword side: a `tsvector` on chunks (weighted like Phase 1: heading path A, text B) ranked with `ts_rank_cd`. Vector side: nearest chunks by cosine. Take top 50 of each, fuse with RRF (k=60), filter by site, return chunks with both sub-scores and the fused score. Also return the top-k distinct source URLs (Recall@5 is per URL). `GET /search/hybrid?q=&site=&k=` (viewer), which runs the query embedding as an `embed_query` job.
**Done when:** `/search/hybrid?q=hard crack stage` returns Cooking Sugar and Acid Drops in the top 5; Swagger shows scores.

### 4. Cited answers, refusals, multi-source (1.75 h)
**Prompt:** `prompts/answer.md` (template in the repo, as the brief requires). The `answer` job: retrieve top chunks (numbered [1]..[n] with URL), ask the LLM for JSON `{answer, claims: [{text, citations: [chunk_no], snippet}], refused: bool}`. Validate with Pydantic. Drop any citation whose chunk wasn't retrieved, and any snippet that isn't actually in the cited chunk (fuzzy match). If nothing survives, or the model says the sources don't answer it, return a refusal. Multi-source: when the question names two sites, or the top results come from one site only, also retrieve the top chunks per named site so both are in the context. `POST /ask {question, mode: "rag", site?}` → `{answer, citations: [{n, url, snippet}], refused, retrieved_urls}`.
**Done when:** Q1 (French toast 25 min) cited correctly; Q11 cites both Life & Lemons and Site B; Q28 (Amok Trey gluten) refused.
**Report note:** prompt design, citation filtering rule, refusal rule.

### 5. Ask page in the UI (0.5 h)
**Prompt:** Streamlit "Ask" page: question box, site filter, RAG / GraphRAG toggle (GraphRAG disabled until step 10), answer with numbered citations; each citation shows its snippet and opens the source (the document page and the original URL).
**Done when:** you can ask Q13 in the UI and click both citations.

### 6. Evaluation script, baseline, chunking comparison (1.5 h) → **Milestone M1**
**Prompt:** `eval/run.py --mode rag|graph --setting small|large`: runs all 30 questions through the API, stores `eval/results/<mode>_<setting>.json` (answer, citations, retrieved URLs, refused). Metrics per category: Recall@5 (any expected URL in the top 5 retrieved URLs), answer correctness via an LLM judge (`prompts/judge.md`; the judge is evaluation tooling, called directly, logged in `model_calls`), refusal rate on the 4 unanswerable questions. `eval/report.py` prints a markdown table per category and writes `eval/hand_check.csv` with 10 answers for you to mark.
Run `rag/small` and `rag/large`; keep the better one as the default.
**Done when:** both tables exist; you've hand-checked 10 answers and recorded agreement.
**Report note:** the chunking comparison table, judge agreement (x/10), first observations.
**At this point Part A + B are submittable.**

### 7. Ontology document (0.25 h)
**Prompt:** Write `graph/ontology.md` from `phase2-notes.md`: node types Recipe, Ingredient, Technique, Equipment, Cuisine with properties; edge types USES, HAS_COMPONENT, SUBSTITUTE_FOR, MADE_FROM, VARIETY_OF, USES_TECHNIQUE, USES_EQUIPMENT, FROM_CUISINE with allowed source/target types; identity rules per type (Recipe: site + normalized title, or the page URL when it has its own page; Ingredient/Technique/Equipment/Cuisine: normalized name: lower case, accents stripped, singular, quantities and parentheses removed). Note which fields come from Phase 1 (Recipe node from title and recipe fields; cuisine/category if filled) and which need the LLM.

### 8. Graph tables and extraction jobs (2.5 h)
**Prompt:** Create `kg_node`, `kg_alias`, `kg_edge`, `kg_evidence` as in the brief's worked example. `prompts/extract.md`: given the recipe/page title, heading path and chunk text, return JSON of nodes and edges using only ontology types, each edge with a supporting `span` copied from the chunk. Pydantic model with `Literal` types; reject (and log to a `extraction_rejects` table) anything invalid, including spans not found in the chunk. `extract` jobs: one per chunk (large setting), cache by chunk hash + model + prompt version. Recipe nodes and the page's own identity come from Phase 1 fields, not the LLM. Every node and edge gets a `kg_evidence` row (document id, version, chunk id, URL, span).
First run on 20 documents and estimate the full cost from `model_calls`, then run everything.
**Done when:** the Q17–Q24 chains exist as edges (check Q22: Bacon-Wrapped Scallops -HAS_COMPONENT-> Teriyaki Sauce -USES-> Mirin).
`docker compose exec db psql -U pancakes -d recipes -c "SELECT type, count(*) FROM kg_edge GROUP BY type ORDER BY 2 DESC;"`
**Report note:** prompt, rejection count and top reasons, extraction cost.

### 9. Entity resolution and merge check (1 h)
**Prompt:** Rule 1 (exact): same type + normalized name → one node, original names kept in `kg_alias`. Rule 2 (link): if a recipe's ingredient text links (Phase 1 `doc_links`) to a reference page, the mention resolves to that page's node ("nune" → Iru). Rule 3 (loose): plural/singular and word-order variants ("chili, aji amarillo" vs "aji amarillo chili"), only within type. Write `graph/merge_check.csv` with 20 merges, at least half from rules 2–3, for you to mark correct/incorrect.
**Done when:** the 20 are marked and counted. `GET /graph/nodes/{id}/neighbors?depth=` returns nodes, edges and each edge's source URLs.
**Report note:** rules, merge-check result (x/20), examples of a bad merge.

### 10. Graph retrieval and `mode: graph` (2 h)
**Prompt:** Graph answer job: (a) find question entities: match n-grams of the question against node names and aliases (trigram similarity via `pg_trgm`), plus the top hybrid chunks' nodes; (b) traverse 2–3 hops with `WITH RECURSIVE` along edges in both directions; (c) turn edges into fact lines ("Teriyaki Sauce USES Mirin"), each paired with its evidence chunk; (d) add the top hybrid chunks; (e) answer with the same citation rules as step 4. Return `subgraph` (nodes + edges) in the response. Recall@5 for graph mode = the first 5 distinct URLs among the chunks passed to the LLM, in rank order. Enable the UI toggle.
**Done when:** Q22 and Q24 answered in graph mode with all three pages cited.
**Report note:** the sequence diagram from URL to cited answer (both modes).

### 11. Updates (0.75 h)
**Prompt:** When a page gets a new version: delete its old-version evidence, enqueue extraction for the new chunks, then delete edges (and nodes) with no evidence left, as in the brief's step 7. Test with the test stew: v1 beef → v2 lamb; afterwards there's no `USES Beef` edge from the stew and `/ask` answers "lamb".
**Done when:** the test passes.
**Report note:** the before/after rows.

### 12. Graph view (0.75 h) → **Milestone M2**
**Prompt:** Streamlit "Graph" page using `st-link-analysis`: search a node by name, show its neighbourhood (depth 1–2) from `/graph/nodes/{id}/neighbors`; clicking an edge lists its source URLs and spans.
**Done when:** you can open Teriyaki Sauce and see Mirin and Bacon-Wrapped Scallops, with sources.

### 13. Full comparison and failure analysis (0.75 h)
**Prompt:** Run `eval/run.py` for `rag` and `graph` on the chosen setting; produce the per-category comparison table. Pick 3 failures (ideally one retrieval miss, one wrong hop or bad merge, one wrong refusal) and write up for each: what was retrieved, why it went wrong, what would fix it. If GraphRAG doesn't win multi-hop, explain why from the data.
**Report note:** table + three failures.

### 14. Report and deliverables (2 h)
**Prompt:** Draft the Phase 2 report sections from `docs/report_notes_phase2.md` and the eval results: updated architecture diagram (new job kinds, pgvector, model provider), sequence diagram URL → cited answer, chunking comparison, models + alternatives + total cost (one SQL query on `model_calls`), ontology + merge check, evaluation per category with RAG vs GraphRAG and three failures, Phase 1 gaps fixed (jobs `kind`). Produce the deliverables: `eval/questions.json` + results, `graph/ontology.md`, `prompts/`, and a DB dump:
`docker compose exec db pg_dump -U pancakes -d recipes -Fc > recipes_phase2.dump`
You then edit for voice.

### 15. Bonus: link-table edges (0.5 h, only if ahead)
**Prompt:** Add `LINKS_TO` edges between nodes whose pages are linked in `doc_links` (evidence = the link text and position). A flag turns them on in graph retrieval. Re-run the 8 multi-hop questions with and without; Q17 and Q21 are the test (see report notes).

### 16. Bonus: re-ranking (1 h, only if ahead)
**Prompt:** After RRF, re-rank the top 20 with a hosted re-ranker (or an LLM scoring prompt) behind `models.py`, as a job. Re-run Part B with and without; report the per-category difference and the extra cost/latency.

## Schedule (18 h)

| Block | Steps | Hours | End state |
|---|---|---|---|
| Day 1 morning | 0–2 | 3 | Chunks embedded, cache and re-indexing work |
| Day 1 afternoon | 3–6 | 4.75 | **M1:** RAG + evaluation submittable |
| Day 2 morning | 7–9 | 3.75 | Graph built, merges checked |
| Day 2 afternoon | 10–13 | 4.25 | **M2:** GraphRAG + comparison |
| Day 2 evening / day 3 | 14 (+15, 16) | 2 (+1.5) | Report and deliverables |
