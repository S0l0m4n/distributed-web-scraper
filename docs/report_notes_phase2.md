# Report notes: Phase 2

Points to work into the Phase 2 report. The Phase 1 notes are in `report_notes.md`.

## Evaluation: why the multi-hop questions stay within one site

**The brief:** The multi-hop category (8 questions) sets no rule about sites. Its example, "What must I complete before CS 450, and who teaches those courses?", does cross from the course catalog to the faculty directory.

**Our choice:** Each multi-hop chain was taken from real links between stored pages (`doc_links`), so every hop can be checked against the data. None of those links crosses from one of our sites to another: of the 7,930 links that reach a stored page, every one stays within its own site, and TheMealDB pages (drawn by JavaScript) have no links at all. Questions whose answer needs two sites are covered by the multi-source category (6 questions), which cites both.

## Evaluation: multi-hop questions that test the link table

Questions 17 and 21 can only be answered by following a link: the recipe's wording ("nune", "hot yellow South American chilis") never names the page it links to (Iru, Aji Amarillo). LLM extraction alone is unlikely to make that hop, so these two show whether adding the Phase 1 link table as extra edges helps retrieval (the brief's bonus). They are marked `"depends_on": "link_edges"` in `questions.json`. 21's recipe title contains "Ají", so loose name matching might connect it without the link: if GraphRAG answers 21 without link edges, that is the likely reason.

## Evaluation: reference pages come from the seeded scrape

The ingredient, technique and equipment pages the multi-hop questions reach (Iru, Cooking Sugar, Double Boiler and others) were fetched by a seeded scrape of the pages our recipes link to: 651 pages, 597 of them references. We fetched no other reference pages. An equipment page that no stored recipe links to can't sit on a multi-hop chain, and the graph gets Equipment nodes from recipe text anyway ("melt the chocolate in a double boiler"); a reference page only adds facts to a node.

## Evaluation: how the listing questions were chosen

**Size:** Each list has 3–5 items, because Recall@5 only scores the top 5 results: a longer list can't be fully retrieved.

**Completeness:** Each list was checked with SQL, not by browsing: browsing can't prove nothing was missed.

**Two kinds:** Question 25 is a reverse graph traversal (every recipe using one ingredient, like the brief's "all courses taught by Dr. Rivera"); question 26 is a plain category filter. Keyword search gets 2 of 4 for 25 (the Lemon Pepper page itself ranks first and pushes recipes down) and 4 of 4 for 26. So 25 is where the graph should gain, and 26 is a control both systems should answer.

**Choosing the ingredient for 25:** Most ingredients were rejected because some recipes mention them without linking to their page, so the answer would differ between a graph built from links and one built by LLM extraction. Lemon pepper has no such gap: exactly four recipes mention it, and the same four link to its page.

**Scoping 26 to TheMealDB:** Wikibooks has "Adobo Chicken (Philippine)" but no category field, and two Life & Lemons recipes mention the Philippines only in their stories. "All Filipino recipes" would turn on what counts as Filipino, so the question names the site, whose pages state the area outright ("Beef · Filipino").

## Graph: a Cuisine node type

Question 26 needs a Cuisine node type and a FROM_CUISINE edge (Recipe → Cuisine). LLM extraction creates them from the "Beef · Filipino" line on TheMealDB pages, and Wikibooks recipes link to "Cuisine of India"-style pages, so Cuisine nodes come from both sites. With the multi-hop set that makes 5 node types (Recipe, Ingredient, Technique, Equipment, Cuisine) and 8 edge types, within the brief's 4–8 and 5–10. The graph doesn't have to win 26: GraphRAG combines the graph with vector search, which finds all four recipes by the word "Filipino".

## Known gap: TheMealDB category and cuisine fields are empty

The Phase 1 extractor leaves the structured `category` and `cuisine` fields empty for TheMealDB (and Wikibooks), although TheMealDB's JSON has them and each page shows them as text. Filling them would let cuisine edges be built straight from the fields, with no LLM. We left it: LLM extraction covers it, and the fix would change tested Phase 1 code. Revisit if extraction misses the cuisine line on some pages.

## Evaluation: how the unanswerable questions were chosen

**What they test:** Each asks about a real page, for a detail an LLM would happily guess (calories, gluten, freezing, storage). The right answer is a refusal, and saying what the page does give is fine.

**Proving absence:** Every current document was searched for the key terms and their synonyms, and a question was dropped if any page partly answered it. "Does X contain meat?" was ruled out: if no meat is listed, the answer is "no", so it's answerable.

**Why no Life & Lemons question:** Most of its recipes mention gluten (215 of 254) and many give storage notes (100 of 254), so absences there are hard to prove. TheMealDB pages never mention calories or gluten, which makes them good sources.

**Question 30's trap:** The Wikibooks Molasses page has a "Selection and storage" heading with nothing under it. A retriever will find the page by that heading, and the model has to notice that the section is empty.

**Weakest question:** 28 (is Amok Trey gluten-free?) has no obviously wheat-based ingredient, so "probably yes" is a tempting inference. The pages never state the gluten content of the bought curry paste, fish sauce or stock, so the expected answer is that the sources don't say.

## Data: recipe and reference documents (`doc_type`)

Phase 2 follows links from recipes to Wikibooks ingredient, technique and equipment pages, so documents now carry a `doc_type`: `recipe` or `reference`. A reference has no recipe fields (`recipe` is NULL). On Wikibooks, a page counts as a recipe when it links to `Category:Recipes`. The infobox can't be used: reference pages such as Flour have one too. `doc_type` is kept out of the content hash, so classifying existing pages didn't create new versions. Wikibooks now holds 246 recipes and 480 references.

## Data: seeded scrape of linked pages

`python -m scraper.start <site> --seed-file <path>` scrapes a given list of URLs instead of following links from the start pages. Seeded scrapes default to depth 0 (the seeds only), and depth > 0 is refused without `--max-pages`, so a seed list can't turn into an unbounded scrape. The seed list (the pages our recipes link to that we hadn't fetched) came from a one-off SQL query, not a committed script. The scrape fetched 651 pages, 597 of them references.

## Data: MediaWiki redirects stored as duplicates

The seeded scrape exposed a duplicate problem. Wikibooks serves a redirect (e.g. `Cookbook:Agar_jelly`) as a normal 200 page at the alias URL, showing the content of the real page (`Cookbook:Agar_Jelly`), so both were stored as separate documents and search showed the recipe twice. The worker now spots an alias (the page says "redirected from" and its canonical link names another URL), queues the canonical URL instead, and finishes the alias job as skipped ("alias of …"). Category pages 2 and later name page 1 as canonical, so the check only applies to document URLs. A one-off cleanup deleted the 170 alias documents already stored, and an incremental scrape followed. Afterwards no two current documents share a content hash.

## Evaluation: how the multi-source questions were chosen

**Finding pairs:** Dishes were matched on titles across the three sites, then both pages were read in full. Only a few dishes appear on two sites, partly because the TheMealDB and Wikibooks scrapes cover mainly titles starting A–B. Baba ganoush is the only dish on all three sites. The six questions cover each pair of sites twice and use three shapes: a differing detail, which version is quicker or simpler, and what plays a role (what makes it creamy, what the batter is made of).

**Question 12 tests recall:** Wikibooks has two Anzac biscuit recipes. The question asks about "the Anzac biscuit recipes on Wikibooks and TheMealDB" without naming either, so a complete answer has to find both Wikibooks pages. An answer that cites only one gets partial credit: its conclusion (TheMealDB's bakes fastest) is still right.

**Site B citations:** Expected sources use the URLs as stored (`http://spa:8080/spa/recipe/<id>`), because the system can only cite what's in `pages.url`. These only resolve inside Docker. The number is TheMealDB's own meal ID, so a reader can find the recipe on themealdb.com.

**Known gap:** TheMealDB's link to each recipe's original source (`strSource`) was not kept when the recipes were downloaded. It isn't needed for any question, since those original pages were never scraped.

## Engineering: model work as queued jobs

**The brief:** All embedding and LLM work runs as queued jobs on the workers, never inside an API request, reusing the Phase 1 retries, backoff and dead-letter queue.

**Phase 1 gap fixed:** The Phase 1 `jobs` table could only hold page fetches: every row needed a scrape, a site, a URL and a depth. It now also has a `kind` (`fetch`, `chunk`, `embed`, `embed_query`, `extract`, `answer`), a JSON `payload` saying what to work on, a JSON `result` holding the output an API request waits for, and a `priority`. Scrape, site, URL and depth are empty for model jobs. The column defaults turned the 2,780 existing rows into `fetch` jobs, with nothing else changed (checked on a restored copy of the database before migrating). One table means model work gets the same claiming, leases, retries, backoff and dead-letter queue as fetching, with no second queue to keep in step.

**Rate limits:** The Phase 1 per-host rate limit (`domain_slots`) also guards the providers' quotas. Each provider has two pseudo-hosts, interactive and bulk (`anthropic:interactive`, `anthropic:bulk`, `voyage:interactive`, `voyage:bulk`), so a backlog of bulk extraction can't take the slots a waiting question needs. Chunking makes no outside call and goes through a `local` pseudo-host with no interval. A 429 from a provider pauses its pseudo-host for every worker, exactly as for a website.

**Priority and leases:** Workers claim the highest-priority job first, oldest first within a priority, so a question's query embedding or answer jumps ahead of a backlog of bulk indexing without a second queue. The lease (how long a job may run before another worker presumes its worker dead and takes it over) depends on the kind: 30 s for a page fetch, whose request times out after 10 s, and 120 s for a model call, which can take a minute. A single lease long enough for model calls would have left a crashed worker's fetch job stuck for two minutes. The worker runs each job through a handler looked up by its kind; a kind with no handler is dead at once, because retrying can't help. Every handler gets the Phase 1 failure handling for free: an exception counts as a failed attempt and the job is retried with backoff, then dead after five attempts.

**Cost:** Every model call is a row in `model_calls` (kind, model, tokens in and out, cost at list price), so the total cost of indexing is one SQL query.

## Models and how they're called

**Embeddings: Voyage `voyage-4`** (1,024 numbers per text, $0.06 per million tokens, the first 200 M tokens free). Each call says whether the text is a document or a query: Voyage prepends a different instruction to each, so a question lands near the passages that answer it, not near other questions. The alternative considered: a local model (e.g. a sentence-transformers model in the worker image), free per call but a few hundred MB of model and PyTorch in every worker image, and slower on a laptop CPU.

**LLM: Anthropic Claude Haiku 5.5** ($0.10 in, $0.50 out per million tokens) for answers and graph extraction. Extraction uses structured outputs: the API guarantees the answer is JSON matching our schema, so no answer is lost to a stray sentence around the JSON. It runs at low effort (little thinking), since pulling entities out of a paragraph needs little reasoning. The alternative considered: a larger model (Sonnet), better on subtle relations but several times the price for about 2,500 extraction calls a run.

**One module, three errors:** All model calls go through `scraper/models.py`, so the model can be swapped in `.env` (with a price added to its table). The providers' own errors become three of ours, which the worker turns into a queue outcome: rate limited (429, or Anthropic's 529 "overloaded": retry later and pause the provider's pseudo-host for every worker, as for a website's 429), temporary (5xx, timeout, no connection: retry with backoff) and permanent (any other 4xx such as a bad request or key, a refusal, an answer cut off at the token limit: dead at once). Both clients have their own retries turned off. Hidden retries inside a call would never show in the job's attempts, the backoff or the dead-letter queue, and a long retry loop could outlast the job's 120 s lease, so a second worker would take the job over and pay for it again.

**Timeouts:** 20 s for an embedding batch, 45 s for an LLM call: about 2–3 times the slowest normal call, and well inside the lease. A timeout is a watchdog for a stuck call, not a speed target: a call cut off by us is usually still billed, so a tight timeout would pay twice for slow but healthy calls. Each call's duration is recorded, so the timeouts can be set from measurements.

**Voyage without its SDK:** The Voyage Python package pulls in about 25 packages (langchain, huggingface_hub, tokenizers, aiohttp) for what is one POST request. It is called with `requests`, already used for fetching, and its status codes map straight onto the three errors.

**Cost log:** One row per call in `model_calls` (job, purpose, model, tokens in and out, cost at list price, duration): a few thousand rows for the whole project. Retries are counted, because a retried job makes several billed calls. Prompts and answers are not stored: they would copy the corpus, and a job's payload is enough to rebuild a prompt.

## Vector store: pgvector

Embeddings live in the same PostgreSQL database, through the pgvector extension (the `pgvector/pgvector:pg16-trixie` image is Postgres 16 with the extension added, so the Phase 1 data volume carried over). The alternative considered was Qdrant, a dedicated vector database. For a few thousand chunks it would add a service to run and a second store to keep in step with Postgres: a new page version would have to replace chunks in both, with no shared transaction. With pgvector, chunks, their vectors and the version they belong to change in one transaction, and retrieval can join on the current version in plain SQL.

**Migration snag, an older build behind the plain tag:** The first switch used the plain `pgvector/pgvector:pg16` tag. It turned out to be an older build than the `postgres:16` image that had created the data: Debian bookworm instead of trixie (C library glibc 2.36 instead of 2.41), Postgres 16.13 instead of 16.16, pgvector 0.8.2. That caused two problems. First, Postgres compares text through the C library, so every text index (page URLs, host names) had been sorted by 2.41's rules and was now searched by 2.36's; where the two disagree, a lookup can miss a row or a unique check can let a duplicate in. Postgres flagged it on connect ("collation version mismatch"). Second, the migration's four new `jobs` columns were added by 16.13, which doesn't stamp new columns with the log position 16.16 records; back on 16.16, every query on `jobs` warned "attribute versions … are non-monotonic". Reproduced on a throwaway volume: rewriting the table or dropping and re-adding the column doesn't clear it, a dump and restore does, because the restore creates every column afresh. The fix: the same image built on trixie (`pg16-trixie`: Postgres 16.16, pgvector 1.0.0), and the database dumped and restored under it (checked identical: row counts of every table and checksums of jobs and document versions). A test restore into the old image before migrating hadn't shown either problem, because restoring rebuilds everything with the local rules; only reusing the volume did. Lesson: pin an image tag that names the same OS release, and compare `postgres --version` across images before reusing a data volume.

## Chunking

**Rules:** The chunker works on the Phase 1 blocks, not the raw HTML, so it knows where headings, lists and tables are. Every heading starts a section, and each chunk's text starts with its heading path ("Cinnamon Banana French Toast > Ingredients"): a list of ingredients on its own doesn't say which recipe it belongs to, so the path goes into both the embedding and the keyword index. A section too big for one chunk is split between blocks, then between list items, table rows or sentences; a split table repeats its header row in every part, so the columns keep their names. Small neighbouring sections merge while they fit, but only when they share a heading below the title (the "why it's good for you" subsections of a Life & Lemons post); sections that share only the title, such as Ingredients and Method, always stay apart, so a question about the method doesn't retrieve a chunk mostly made of ingredients. Token counts are estimated at 4 characters per token, which only decides where to cut; the embedding provider reports the real count.

**Recipe details chunk (Phase 1 gap fixed):** Every recipe also gets one chunk built from its recipe fields: total, prep and cook time, servings, category, cuisine, tags. Life & Lemons' recipe card is removed when cleaning, so these values exist only in the fields, never in the text, and questions such as "what is the total time for the French toast?" could not otherwise be answered.

**Tuned on the real data before storing anything:** A first version merged any neighbouring sections that fit, and put the end of a story, the recipe card's introduction, the ingredients and the method into one 570-token chunk under the bare title. Wikibooks' level-1 heading ("Cookbook:Lamb and Mutton", where the stored title is "Lamb and Mutton") also slipped into every path and made all of a page's sections look like siblings. Both were found by running the chunker over all 1,105 documents and reading the output, and fixed before any chunk was stored.

**Counts (all 1,105 current documents, chunked as 1,105 queued jobs on two workers):**

| Site | Small: chunks | Small: avg tokens | Large: chunks | Large: avg tokens |
|---|---|---|---|---|
| Life & Lemons (254) | 3,333 | 121 | 1,990 | 191 |
| TheMealDB (120) | 470 | 87 | 363 | 110 |
| Wikibooks (246 recipes, 480 references) | 4,755 | 106 | 3,343 | 148 |
| testfaults (5) | 15 | 15 | 15 | 15 |
| **Total** | **8,573** | | **5,711** | |

The large setting averages well under its 600-token limit because sections are never merged across headings that share only the title: many sections (an ingredient list, a short method) are smaller than 600 tokens on their own. The two settings differ most on long sections, such as Life & Lemons' stories and Wikibooks' reference pages. One page has no chunks: a Wikibooks category page with nothing but a heading.

**Re-indexing:** A new page version is queued for chunking in the same transaction that saves it, so no version can be left unchunked. A catch-up command (`python -m scraper.chunk`) queues versions saved before chunking existed; it skips any version that has ever had a chunk job, so the page with no text isn't queued again on every run.

## Embeddings

**One table as cache and vector store:** Vectors are stored in `embedding_cache`, keyed by the text's SHA-256, the model and the input type (document or query). A chunk finds its vector through its own content hash, so the same text is embedded once, whichever chunk size or page version it appears in. Of 14,284 chunks (8,573 small, 5,711 large), 4,002 small chunks have exactly the same text as a large chunk of the same page (a section too small to merge with anything), so only 10,282 distinct texts were embedded: about 28% fewer calls. The plan's separate `chunk_embeddings` table was dropped: keyed by content, it would have held a second copy of every vector to keep in step.

**No approximate index yet:** Retrieval compares a question with every vector (exact search). With about 10,000 vectors that takes milliseconds and is always right. An HNSW index (an approximate nearest-neighbour graph) pays off around a million vectors, and combined with filters (current version, site, chunk size) it can return fewer results than asked for unless pgvector's iterative scan is turned on. To be revisited if step 3's latency measurement shows a need.

**The run:** All current chunks were embedded as 81 queued jobs of up to 128 texts on two workers, in about 6 minutes: 1.51 M tokens, $0.09 at list price (inside Voyage's free 200 M tokens), no errors or retries. A second run of the catch-up queues nothing.

**Re-indexing shown on the test stew:** A changed page is re-chunked and only texts not seen before are embedded. Version 3 (beef, 60 min, after version 2's lamb, 45 min) stored 6 chunks (3 per size, identical for a page this short) and embedded 3 texts: every section had changed. Version 4 changed back to lamb, word for word version 2: its 6 chunks were stored and 0 embed jobs queued, as every text was already in the cache. Old versions' chunks stay stored, but retrieval reads only current versions.

**Timeouts set from measurements:** A batch call took 6 to 20 s (median 9 s), much longer than the single-text test call (0.4 s) the first timeout was based on: the slowest succeeded at 20.1 s against a 20 s timeout, saved only because the HTTP client's timeout counts the gap between bytes rather than the whole call. The embedding timeout was raised to 60 s (about 3x the slowest call, half the job's 120 s lease). A call cut off by a timeout that's too short is still billed and is paid for again on the retry, while one that's too long only delays a background worker when a call has truly hung. Lesson: bulk model runs now start with a trial of a couple of jobs (`--limit`), and the timings in `model_calls` are checked before the full run.

## Hybrid retrieval

**Both sides rank chunks:** The keyword side moved from documents (Phase 1's `/search`) to chunks: a generated full-text column on `chunks` (heading path weight A, text B) with a GIN index. Reciprocal rank fusion adds `1/(60 + rank)` from each list, so both lists must rank the same items: a page-level keyword score would lift every chunk of a matching page, relevant or not. RRF uses ranks only, because the two raw scores (`ts_rank` around 0.1, cosine distance around 0.3) have no common scale.

**Any word, not every word:** Phase 1's search box requires every word (`websearch_to_tsquery`), which suits short searches. Retrieval gets whole questions ("How long do I cook French toast?"), and few chunks contain every word of one, so the keyword side would mostly come back empty. Its query uses OR instead (the stems of `plainto_tsquery` joined with `|`), and `ts_rank` puts chunks with more matches first. A known weakness: `ts_rank` scores each chunk alone, with no statistics over the collection, so a rare word ("toast") counts no more than a common one ("cook"). BM25, the usual search-engine score, weights each word by its rarity (inverse document frequency), but Postgres has it only through an extension (ParadeDB's `pg_search`). We rely on the vector side to rank "French toast" above "cook for a long time", and step 6's Recall@5 shows whether the keyword side loses answers.

**What is searched:** Only current versions of pages not removed, one chunk size at a time, and not the test server's `testfaults` site unless the site filter names it. Older versions' chunks stay stored but are never returned: the test stew's current version (lamb) is found for "beef" only through its vector, never through the word.

**The question's vector:** An `embed_query` job (on `voyage:interactive`, priority 10, so it never waits behind bulk embedding) embeds the question with Voyage's `query` input type and caches it in `embedding_cache` like a chunk. The caller waits for the job, then the search reads the vector straight from the cache inside SQL: the vector never passes through Python or `jobs.result`. A question asked before queues no job at all, so re-running the 30 evaluation questions makes no embedding calls.

**First result ("hard crack stage", small chunks):** Cooking Sugar's "Hard Crack" and "Soft Crack" sections rank first and second on both sides; the source URLs are Cooking Sugar, Hard Cooked Eggs, Knife, Acid Drops and Egg, so the plan's check (Cooking Sugar and Acid Drops in the top 5) passes. Hard Cooked Eggs takes 6 of the top 10 chunks through the one word "hard": the keyword side's blind spot for common words, seen in practice. The URL list counts that page once, so it costs one place in the top 5, not six.

**Search time:** 150 to 170 ms per search over the 8,558 current small chunks. Of that, the vector side takes about 130 ms (a distance for every candidate chunk, then a sort), the keyword side about 5 ms (GIN index). The question's embedding call adds about 0.5 s the first time and nothing for a cached question. Fast enough for an interactive question, which then waits seconds for the LLM; an HNSW index would bring the vector side to a few milliseconds, at the cost of approximate results, and isn't worth it at this size.

**The endpoint:** `GET /search/hybrid` (viewer) returns the first k distinct source URLs and the fused chunks, each with both sides' ranks and raw scores, so Swagger shows why a chunk ranks where it does. The API process queues the question's `embed_query` job and polls its row; a worker makes the Voyage call; the API then runs the search SQL itself (one query, no outside call, so nothing to queue). If no worker finishes the job within 30 s, the answer is 504.

**Workers never wait on the queue:** If a worker's job queued another job and waited for it, two workers would be tied up per question, and with every worker waiting, none would be left to do the jobs they wait for (a deadlock until the timeouts). So the caller outside the worker pool (the API) runs the chain: for `/ask`, first the question's `embed_query` job, then the `answer` job, which finds the question's vector already cached. Each job makes one provider's calls, under that provider's rate limit.

## Cited answers

**Prompt** (`prompts/answer.md`): The top 8 chunks are sent as numbered sources, each with its URL and its text (which starts with the page title and section). The model must use only what the sources state, answer in one-sentence claims, and cite each claim with a source number and a quote copied from it. It refuses when the sources don't answer, and a fact not stated counts as unknown, not as "no" (aimed at questions such as "is it gluten-free?"). The reply is JSON, guaranteed by structured outputs and parsed with Pydantic.

**Citation check:** Code checks every citation: the number must be one of the sources sent, and the quote must appear in that source's text after normalising both (lower case, single spaces, one kind of quote mark and dash). A citation failing either is dropped; a claim with none left is dropped; no claims left means a refusal ("The scraped pages don't answer this.").

**Informative refusals:** The first prompt had the model either refuse with no claims, or answer "the part it could" and say what wasn't stated. For Q28 (is the Amok Trey gluten-free?) it chose the second: "The sources do not state whether the Amok Trey … is gluten-free", then the bought ingredients (fish sauce, stock, curry paste) whose gluten content no page gives. That is the expected answer word for word, but flagged as answered, so the evaluation would have counted it wrong. Now a refusal may carry cited claims about what the sources do state, as long as none answers the question; the result is `refused: true` with that explanation, so the refusal is both counted and useful. The answer shown is built from the claims that survive, so every sentence has a checked citation; in the plan, a free-text answer next to the claims would have kept a dropped claim's sentence, uncited. Citations are renumbered [1], [2] ... in order of first use.

**Exact rather than fuzzy matching:** A fuzzy match (an edit-distance score above a threshold) would also accept paraphrases, but in recipes the facts are mostly numbers, and "Bake for 15 minutes" against a source saying 45 is a one-character edit: about 95% similar, so a fuzzy check would pass exactly the error it exists to catch. Exact matching after normalising fails safe: a correct claim the model paraphrased loses its citation and is dropped, making the answer more cautious, never wrong. Step 6 counts how often that happens.

**The answer job:** On `anthropic:interactive` at priority 10. It only runs once the question's `embed_query` job is done; a worker that finds the question not embedded marks the job dead at once rather than queueing an embedding and waiting for it. Its result is saved in `jobs.result` in the same statement that marks the job done.

**First answers:** Q1 (cinnamon banana French toast total time) answered "25 minutes", citing the Life & Lemons page: 2,272 tokens in, 71 out, $0.00026, Claude 2.9 s. An answer takes about 3 s, nearly all of it the LLM call; retrieval adds 0.2 s.

**Warm-up:** Each worker's first answer took 10 to 11 s: 7 to 8 s more than later ones, spent loading the Anthropic SDK (imported on first use, so commands that never call the LLM start fast) and opening the first HTTPS connection. Workers now create the LLM client when they start, so that cost falls at container start, when no one is waiting.

**Multi-source questions:** A comparison ("the Life & Lemons baba ganoush and TheMealDB's baba ghanoush") can lose one side entirely: one site's chunks may fill all 8 sources. So the sites a question names steer retrieval. Two or more named: each site is searched on its own and the results taken in turn (one from each, then the next), so each gets an equal share of the 8 sources. One named ("the Wikibooks Molasses page"): only that site is searched, which removes near-misses from the other sites. None named: all sites. A site filter given by the caller overrides the names. Names are matched from a short list per site ("Life & Lemons", "Life and Lemons"; "TheMealDB"; "Wikibooks"). All 6 multi-source questions name both their sites, and no evaluation question's expected sources lie outside the sites it names, so the restriction can't cost Recall@5. The plan's other trigger ("the top results all come from one site") was dropped: it would add other sites' chunks to every question about a single recipe, as noise.

**First multi-source answers:** Q11 (baba ganoush, Life & Lemons vs TheMealDB) cites both pages with the right times (about 15 minutes under the oven grill; 25 to 30 minutes on an outdoor grill): 675 tokens out, 3.6 s. Q13 (asparagus soup) took 5.8 s for 1,199 tokens out, of which roughly 850 were thinking: answer time follows output tokens, since the model writes one token at a time but reads its input in parallel. Two prompt problems seen, left for tuning against step 6's scores rather than two examples: answers repeat themselves (Q11's last claim restates the 25 to 30 minutes), and the strict "only what's stated" rule makes the model hedge what a page plainly supports (Q13: it quotes "Due to the cashews used" yet says the sources don't say the cashews make the soup creamy).

**`POST /ask`** (viewer): `{question, mode: "rag", site?, setting?}` returns `{answer, refused, citations: [{n, url, page_id, heading_path, quote}], retrieved_urls}`. The API process runs the chain (embed the question, then answer it), each step a queued job done by a worker, and waits up to 60 s in all before answering 504. `mode` accepts only `rag` until graph mode exists. An unknown `site` is rejected (422): Swagger's "Try it out" filled `site` with its placeholder `"string"`, which searched a site with no pages, so the model was asked with no sources and refused. Now nothing retrieved means a refusal without an LLM call, and Swagger's example body holds the question alone.

## Ask page (UI)

The Streamlit UI gets an Ask page: a question, a site filter, a RAG/GraphRAG choice (GraphRAG disabled until graph mode exists), the answer, and each citation with its quote, a link to our document page and the source address. Streamlit re-runs the whole page script after every click, so answers are kept in the session by question, site and mode: only a new question calls `/ask` (a paid model call). The question lives in the URL, as Search's words do, so the browser's back button works. A document opened from a citation carries `from=ask` in its URL, and its back link returns to the answer instead of the search: the URL rather than a note in the session, because the browser's own back button and a new tab would leave a session note stale. The dashboard's Search and Ask are text buttons: no icon reads as "ask a question" the way a magnifying glass reads as search.

