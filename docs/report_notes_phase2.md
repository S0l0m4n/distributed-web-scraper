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

The Phase 1 extractor leaves the structured `category` and `cuisine` fields empty for TheMealDB (and Wikibooks), although TheMealDB's JSON has them and each page shows them as text. Filling them would let cuisine edges be built straight from the fields, with no LLM. We left it: LLM extraction covers it, and the fix would change tested Phase 1 code. Revisit if extraction misses the cuisine line on some pages. Checked when writing the ontology: the field is filled only for Life & Lemons, and there only about half its values (131 of 254) are a cuisine alone ("Italian", "German-inspired"); the rest are diet labels or kinds of dish ("Gluten-free baking", "Smoothies"), some mixed with a cuisine ("American, gluten-free baking"). So FROM_CUISINE comes from the LLM on every site, and the field isn't used.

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

## Evaluation: the script and the LLM judge

`eval/run.py` sends each of the 30 questions through `POST /ask`, as a user would, so a run measures the whole system (API, queue, workers, retrieval, answer prompt). An LLM judge (`prompts/judge.md`, Claude Haiku) then grades each answer against the question's reference answer: correct (1), partial (1/2) or wrong (0), giving its reason before its verdict so the verdict follows from it. The judge is evaluation tooling, not part of the system: it's the one model call made outside the queue, still logged in `model_calls` (kind `judge`). `eval/report.py` makes the per-category tables from the stored results at no cost: Recall@5 (any expected source URL among the top 5 retrieved; `related_urls` not counted), judge score, refusals, median seconds, and mean words per answer, since the judge grades facts and would not show verbosity. Results are shown as counts (7.5/10), not percentages: with 2 listing questions, one answer moves a percentage by 50 points.

The 3-question trial caught the judge being lenient. Asked whether the beetroot recipe needs cooking, the system listed a prep time and "pre-cooked beetroot" but never said "no"; the judge marked it correct, its reason saying the answer matched "the key fact that no cooking is needed", a conclusion the judge drew itself. System and judge are the same model and fill the same gap. Telling the judge that the answer must state the reference's answer itself wasn't enough: on the re-run the system answered "does not state a cooking time" and the judge accepted it as meaning "no". So the rule is now checked in code (`yes_no_checked` in `eval/run.py`): when the reference starts with Yes or No (Q2, Q3), the answer must start with the same word, or a "correct" verdict becomes "partial". A fixed rule like this is cheaper and more reliable in code than in a prompt; the judge keeps the judgements code can't make. This is what the hand check of 10 answers is for.

## Answer prompt tuning

The first trial answers were right but padded (about 24 words against 2–8-word references): every citable fact near the topic was stated, yes/no questions got the facts without the yes or no, and claims said "according to the source". Asked whether the beetroot hummus includes a cooking time for the beetroot, the model even refused: it over-applied the rule that an unstated fact is unknown, though "pre-cooked beetroot" is stated and settles it. The prompt now says: answer in the first claim, starting with Yes or No for a yes/no question; give only what was asked; don't refer to the sources in the text; and a stated fact that settles the question does answer it. Its examples are deliberately not from the evaluation questions (an earlier example quoted Q1's "Total Time: 25 min" word for word), so the prompt can't hand the model an answer it is then scored on.

## Context selection: two slots for other pages

The first small run refused 7 of 8 multi-hop questions, though both pages they need were often retrieved. The 8 chunks sent to the model went by rank, and one page's sections took nearly all of them: for Q19, 7 of 8 were sections of Cooking Sugar, and the Acid Drops page (which says which sugar stage it uses) wasn't sent; for Q21, 7 of 8 were Ají de Gallina, and Aji Amarillo, the 3rd page by rank, got none. A cap of 3 chunks per page was considered and rejected: a question about one page whose answer spans 4 or more sections would lose them to weaker chunks from other pages. Instead the first 6 slots still go by rank and the last 2 go to the best chunk of each next page not yet sent (`context()` in `scraper/answer.py`); with only one page matching, they go by rank, so 8 chunks are still sent. Q19 and Q21 now send every page they need. Q22–24 don't: their third page (Mirin, Agar Jelly, Barbecue Rub) ranks nowhere near the top, because the question never names it; this is the case for graph traversal.

## Evaluation: one question reworded, one fault kept

Q5 asked what the hollandaise sauce page "suggests serving it with". The page's only suggestion is "enjoy it with whatever you like"; asparagus comes up as a German tradition, not a suggestion, so a careful reader could answer otherwise and be right. The question now asks which vegetable the page says is eaten with the sauce. The test for changing a question after seeing results: is the reference the only reasonable answer to the question as written? Q9 passed it and stays as it is: the system quoted "Babi panggang is an Indonesian term" and still said the sources don't state the language, an over-literal refusal, the same fault behind Q2's refusal and the answers that flip between runs. That was fixed in the answer prompt instead, with an example from outside the questions (a fact stated in other words is stated). The two small runs before these changes differed in 3 of 30 verdicts (1.5 points of judge score): the noise any comparison here has to beat.

## Evaluation: results and the chunk-size comparison

Final runs, after the prompt fixes, the two reserved context slots and the Q5 rewording (`eval/results/rag_small.json`, `rag_large.json`). Judge score: correct 1, partial 1/2, wrong 0.

| Category | n | Small: judge | Large: judge | Small: refused | Large: refused | Small: All@5 | Large: All@5 |
|---|---|---|---|---|---|---|---|
| single_fact | 10 | 10 | 10 | 0 | 0 | 10 | 10 |
| multi_source | 6 | 3 | 3.5 | 0 | 0 | 6 | 6 |
| multi_hop | 8 | 2 | 2 | 4 | 6 | 6 | 4 |
| listing | 2 | 1 | 0.5 | 1 | 1 | 0 | 0 |
| unanswerable | 4 | 4 | 4 | 4 | 4 | 4 | 4 |
| **all** | 30 | **20** | **20** | 9 | 11 | 26 | 24 |

Median time per question: 3.4 s small, 3.0 s large. Mean answer length: 23.5 and 27.1 words. Cost per answer: $0.00046 small, $0.00050 large (2,483 against 2,845 input tokens: a "large" chunk is often a whole short page, so large sends only 15% more, not the 3 times its nominal size suggests).

**Noise.** Two runs of small with nothing changed (`rag_small_before_a.json`, `rag_small_before_b.json`) differed in 3 of 30 verdicts and scored 18.5 and 17. All three changes were partial to wrong on questions at the refusal boundary, where the model wavers between answering in part and refusing. So a difference under about 3 verdicts (1.5 points) isn't evidence of anything.

**Before and after.** Before the fixes: small 18.5 and 17, large 17.5 (`rag_large_before.json`). After: 20 and 20. Single-fact rose from 8–8.5 to 10 in both settings, beyond the noise: Q5 (reworded) and Q9 (the "stated in other words" rule) are now correct. Multi-hop rose from 1–1.5 to 2, and small's refusals there fell from 6–7 of 8 to 4; Q19 became correct once the reserved slots sent the Acid Drops page next to Cooking Sugar. The three changes went into one run, so their effects can't be separated; with this noise, telling them apart would take several runs each.

**Chunk size: no winner; small kept.** Small and large tie at 20/30, and before the fixes they differed by 1 point, inside the noise. Cost and speed differences are negligible. Small stays the default because its citations point at a narrower passage (a reader who opens the source lands nearer the fact), and because it is already the default throughout API, UI and tests. Graph extraction uses large chunks either way (one call covers more text, and an edge needs both ends in one chunk).

**Q21: a fact only a link holds.** The Ají de Gallina recipe asks for "3 hot yellow South American chilis", and only the hyperlink on those words says they are Aji Amarillo. The Aji Amarillo chunk is now sent, but no text links it to the recipe, so the system refuses, which is right for a text-only system. `questions.json` marks Q21 (and Q17) `depends_on: "link_edges"`; the link-table bonus is what would answer it.

**Still weak:** multi-source (3–3.5 of 6), where the answer often covers one site and leaves out the other, and multi-hop with three pages (Q22–24), whose third page ranks nowhere near the top because the question never names it.

**Caveat on Recall@5 and All@5.** Both are taken from the top 5 distinct URLs of the whole ranked list, not only from the 8 chunks sent to the model, so they overstate what the model saw: a page can count as retrieved without any of its chunks being sent. Small and large are measured the same way, so the comparison holds; the judge score and refusals reflect what the model could actually use.

**Judge agreement: 10/10.** I graded 10 answers of the final small run by hand (`eval/hand_check.csv`): the first two questions of each category by id, so every category is covered, and the sample held 5 correct, 3 partial and 2 wrong verdicts. My marks matched the judge's on all 10. This is after the yes/no fix: the earlier judge had passed an answer that never said "no" (see "the script and the LLM judge"), so the agreement holds for the judge as it now is, not as it started.

## Ontology

`graph/ontology.md` fixes 5 node types (Recipe, Ingredient, Technique, Equipment, Cuisine) and 8 edge types (USES, HAS_COMPONENT, SUBSTITUTE_FOR, MADE_FROM, VARIETY_OF, USES_TECHNIQUE, USES_EQUIPMENT, FROM_CUISINE), each there because a multi-hop or listing question needs it for a hop. Identity: a recipe by its site and normalised title (its URL a property); every other type by normalised name (lower case, accents stripped, singular, quantities and parenthesised notes removed), with the original names kept as aliases. Recipe nodes and a reference page's own node come from Phase 1 fields; all edges come from the LLM, per chunk, each with a supporting span that must be found in its chunk. Detail goes into properties, not new types: the amount a recipe uses is a property of USES, as the brief's "recommended" is a property of REQUIRES. Category, tags and nutrition were left out: filters or rarely stated, not hops. A method such as Q22's mirin substitute (sugar dissolved in sake) isn't an edge: graph retrieval reaches the Mirin node, and the method comes from the chunks behind it.

## Graph extraction

One `extract` job per current large chunk (5,696), on the `anthropic:bulk` pseudo-host, queued by the chunk job that stores a version's chunks (as it queues embed jobs), so a new page version is extracted without anyone stepping in. Large chunks because an edge needs both ends and the words linking them in one chunk, and each call repeats the same instructions: graph mode's evidence chunks are large even though hybrid retrieval uses small ones. The prompt (`prompts/extract.md`) lists the ontology's types with their allowed ends and asks for edges only, each with a span copied from the chunk; a node is the end of some edge, since a node with no edge can't be traversed, and a shorter reply matters under Haiku's 2 M output tokens a day. Its example is invented (a Caesar salad), not from a page behind the questions. It defines a cuisine as a national or regional tradition and rules out diet labels, which Life & Lemons' recipe-facts chunks carry as "Cuisine: …".

**Validation, per edge:** the type, the types at its ends (USES must be Recipe → Ingredient, ...), the span found in the chunk (after the same normalising as citation quotes), and non-empty, different ends. A bad edge goes to `extraction_rejects` with its reason; the reply's other edges are kept, so one mistake costs one edge, not the chunk.

**Identity as nodes are stored:** a node's key is its normalised name (lower case, accents stripped, parenthesised notes and a leading amount removed, the last word singular; "3 Ají Amarillos (fresh)" → `aji amarillo`), and a recipe's key starts with its site. `UNIQUE (type, key)` makes the first merge rule (same type, same normalised name) a property of the table. Recipes were first to be keyed by URL (plan and first ontology draft); changed to site and title because a recipe named in another recipe's text has no URL, so a URL key would split the page's node from its mentions and break hops like Q22's (Bacon-Wrapped Scallops → Teriyaki Sauce). Checked first: no two current pages on one site share a title. A recipe page's own node comes from Phase 1's fields (title, URL, times, servings), not the LLM; a reference page's own node takes its name and URL from Phase 1 and its type (Ingredient, Technique, Equipment) from the model, since Phase 1 knows only "reference".

**Caching:** the model's reply, before validation, is kept by chunk text hash, model and prompt version (a hash of the prompt file). The same text in a new page version or a re-run is never sent again, and the graph can be rebuilt from the cache without the model when the storing rules change. A job run twice adds no rows (unique evidence and reject rows).

**Rate:** `anthropic:bulk` lowered from 1 to 0.5 s between calls, so the full run takes about 48 minutes with 6 workers rather than 95. The daily output-token budget, not the rate, is the binding limit.

**Trial (129 chunks behind questions 17–25) and thinking.** With the model's default thinking, a chunk cost 485 output tokens on average, projecting 2.76 M for the full run, over Haiku's 2 M a day; chunks with edges averaged 747, of which only about 270 were the JSON kept, and one chunk (Atomic Fudge Cake's method, Q20's double boiler) thought past the 2,000-token cap and died. With thinking off (`thinking: disabled`, allowed for Haiku 5.5 at low effort) the same chunks averaged 263 tokens (max 1,464), projecting 1.50 M and $1.95, and gave slightly more edges (388 against 358), including the lost double-boiler edge. Rejects rose from 1 to 7 (1.8%). Answers keep thinking; only extraction turns it off. The settings are part of the cache key with the prompt, so changing either re-queues and re-asks. Checking the extra edges found two faults, fixed in the prompt: the model gave cuisines to ingredient pages (Iru, Mirin "commonly used in Japanese cooking") by calling them Recipes so FROM_CUISINE would fit, and it read "swap in the lentils for chickpeas" backwards. The prompt now limits FROM_CUISINE to dishes, says a reference page's subject is never a Recipe, and spells out that "swap in X for Y" means X replaces Y, and that comparisons and other names aren't substitutions. Structured outputs guarantee the reply's shape, not its truth: an edge can be well-formed and still be a type bent to fit.

**Prompt rules lowered the type-bending; a code check ended it.** With the two new rules the model still called a reference page's subject a Recipe 10 times in 129 chunks (Cooking Sugar USES_TECHNIQUE Soft Ball, Iru FROM_CUISINE Nigerian, Double Boiler USES water). The rule is exact, so it is now checked in code: on a reference page, an edge with the page's own title as its Recipe end is rejected ("a reference page's subject is not a Recipe"), as are placeholder names ("none", "unknown"). The facts on those pages aren't lost: they stay in the pages' chunks, which graph retrieval sends. Because the cache holds replies before validation, the new check was applied to the trial by replaying the cache (`python -m scraper.kg_extract --rebuild`), with no model calls.

**Q22 is an entity-resolution case, not an extraction one.** The Bacon-Wrapped Scallops page never names Teriyaki Sauce: it says "1 cup teriyaki glaze", and its link on "teriyaki" goes to `Cookbook:Teriyaki`, a redirect the worker recorded as an alias of `Cookbook:Teriyaki_Sauce`. Extraction correctly gives HAS_COMPONENT → "teriyaki glaze"; joining that to the Teriyaki Sauce node needs the link rule of entity resolution, following the alias.

**Full extraction run.** 5,711 large chunks, 0 dead jobs, $2.18 (13.7 M input tokens, 1.62 M output; the longest reply 2,931 tokens, under the 4,000 cap). Output for the day, trials included, was 1.81 M of Haiku's 2 M. The graph holds 16,333 edges (USES 11,873, VARIETY_OF 1,483, USES_EQUIPMENT 1,008, SUBSTITUTE_FOR 637, MADE_FROM 608, FROM_CUISINE 321, USES_TECHNIQUE 237, HAS_COMPONENT 166) over 4,739 nodes (3,352 Ingredient, 720 Recipe, 415 Equipment, 142 Technique, 110 Cuisine); 1,075 edges (6%) were rejected, 471 of them a reference page's subject typed as a Recipe.

**Two faults found by reading rows, fixed by replaying the cache.** The workers ran the full extraction with an image built before the reference-page check was written: the image is a snapshot of the code, and the jobs only record the prompt's version, not the code's. Reading the graph afterwards also showed 15 edges with an empty span pointing at a node named "Ingredient": an empty span passed the "span is in the chunk" check, because the empty string is contained in every string. Both were fixed in `problem()` and applied with `--rebuild`, with no model calls. The rebuild is one transaction (about 150,000 statements), so the graph is never seen half-built; the machine froze during one rebuild (most likely disk I/O on a nearly full disk), and Postgres's crash recovery rolled the unfinished rebuild back, leaving the previous graph intact.

**Found for entity resolution and traversal.** The same cuisine under several names ("Nigerian" and "Nigerian Cuisine"; "American" and "United States"); 96 recipe nodes without a page of their own, the sub-recipes that the link rule must join to their pages (Q19, Q22); and hub nodes (salt on 689 recipes, water on 373) that a 2-hop walk must not expand, or one hop through salt reaches most of the graph.

## Entity resolution

**Three rules** (`scraper/kg_resolve.py`, run at the end of every rebuild, in its transaction): exact (same type and normalised name: applied as nodes are stored), link, and loose. Resolution reads only the graph and Phase 1's links, so it costs no model calls and takes about 6 seconds.

**The link rule became an edge between pages, not a merge.** The plan said a mention that links to a reference page "resolves to" that page's node. The links showed why that's unsafe: of the recipe pages' 6,147 links, 3,944 reach a reference page, and Wikibooks editors link a word to the nearest general page, not to the same thing ("Powdered sugar" → Sugar, "evaporated milk" → Condensed Milk, "chicken stock" → Broth and Stock). A merge would make each pair one node for every question. Linking the mention by an edge instead was tried first (a dry run, rolled back) and failed for a second reason: mention nodes are global (one "chili" for every recipe) while a link belongs to one page, so Ají de Gallina's link from "yellow South American chilis" to Aji Amarillo became "every chili refers to aji amarillo"; and the model had typed Q22's "teriyaki glaze" as an Ingredient while Teriyaki Sauce is a Recipe, so a same-type match missed it. The rule now adds a REFERS_TO edge from the linking page's node to the linked page's node, following redirects, with the link's words as the evidence span. It is exact (the page does link there), and all four multi-hop chains that need a link now exist: Ager Soup → Iru ("nune (locust bean cake)", Q17), Acid Drops → Cooking Sugar ("310°F (155°C/hard crack stage)", Q19), Ají de Gallina → Aji Amarillo ("yellow South American chilis", through a redirect, Q21), Bacon-Wrapped Scallops → Teriyaki Sauce ("teriyaki", through a redirect, Q22). 7,732 REFERS_TO edges. REFERS_TO is a 9th edge type, within the brief's 5–10, and comes from Phase 1's links, not the LLM: the extraction prompt is unchanged, so nothing was extracted again.

**The loose rule was narrowed after a dry run.** Same words in any order merged "chocolate milk" with "milk chocolate" and "palm oil" with "oil palms" (the tree). It now merges only names that differ in punctuation, spacing or plurals ("Stir-fry" / "stir fry", "goats cheese" / "goat cheese", "half and half" / "half-and-half") or as an inverted list ("chili, aji amarillo"), and a cuisine's "cuisine" and "cooking" ("Middle Eastern Cuisine" / "Middle-Eastern"): 35 merges. "American" and "United States" stay apart (that would need a country-to-adjective table).

**Merge check: 20/20 merges right; links would have merged the wrong thing half the time.** `graph/merge_check.csv` holds 30 rows picked at random (fixed seed), marked by hand with one test: would one node for both still answer questions correctly? Rule 1 (exact): 10/10, all plurals and accents ("Leek" / "leeks", "Gruyere" / "Gruyère"); rule 3 (loose): 10/10, all punctuation and plurals ("non-stick frying pan" / "non stick frying pan"). So the merges the graph actually makes were right 20 times out of 20. Rule 2's rows ask whether merging a link's words into the linked page would have been right: 5 of 10 yes (spelling variants such as "amchur" / Amchoor and "food colouring" / "food coloring", which no string rule finds) and 5 no ("smoked fish" → Fish, "pot" → Cookware, "India" → Cuisine of India, "minced" → Knife Skills, "roll it out" → dough). A coin toss is no basis for a merge, which is why rule 2 adds an edge instead. Examples of a bad merge, for the report: "pot" → Cookware would make every pot the general Cookware node; "India" → Cuisine of India would put a country among the cuisines. The random sample of rule 1 found no error but could miss its riskiest case, an amount or note stripped from a name that needed it, which is rare among about 5,000 aliases.

**Found for traversal.** Unit pages are linked from most recipes (Cup from 163 pages, Teaspoon 118, Tablespoon 111, typed as Equipment by extraction), as are Knife Skills and Salt: hubs a traversal must not expand.

## Graph retrieval

**How graph mode finds its sources** (`scraper/graph_retrieve.py`, `answer.graph_sources`). The question's runs of 1–5 words, normalised as node names are, are matched against node keys and, in lower case, against the names pages wrote (aliases); the longest match wins and nothing inside it is matched again ("ager soup", not "soup"). From those nodes a walk goes 2 hops along edges in both directions; a hub (more than 60 edges pointing at it: salt, Cup, Tablespoon) is reached but not walked through, or one common ingredient would reach every recipe that uses it. The chunks behind what was reached (each edge's evidence, and the pages of the nodes that have one) are ranked by vector distance to the question plus 0.05 per hop. The best chunk of a page the question names in two or more words comes first; a one-word match counts a hop further out, because one-word matches are often noise ("can", "each", "chile" from "smoked chile"). The 8 sources are the best chunk of each of the top 5 pages, then the next 3 chunks: a multi-hop answer needs one fact from each of several pages more than a second chunk of one. If the graph yields fewer than 8 chunks, hybrid search's large chunks fill the rest, so a question naming nothing in the graph is answered as in RAG. The edges among the sources (at most 30) go before them in the prompt as fact lines numbered by the source that states them ("[3] Asian Barbecue Ribs HAS_COMPONENT Barbecue Rub"); the model must still cite and quote the source, so the citation check is unchanged. The API returns them as `subgraph`.

**Chosen by measurement, before any model call.** Each variant was scored on questions 17–26 by whether every page a question needs reaches the first 5 pages sent (All@5), with database queries only:

| Variant | All pages in the top 5 |
|---|---|
| 2 hops, hubs by all edges > 60, ranked by distance | 7 of 10 |
| 3 hops, same | 7 of 10 (four times the nodes, no page gained) |
| hub cap 30 | 4 of 10 (a recipe has many outgoing edges, so recipes became hubs) |
| hubs by incoming edges > 60, + 0.05 per hop | 8 of 10 |
| the same, interleaved with hybrid search's ranking | 4 of 10 (hybrid's pages took the chain's slots) |
| named pages first, sources chosen page first, one-word seeds a hop out | 10 of 10 |

The last row was reached in steps, each fixing a miss seen in the data: a named page's every chunk came first and filled the sources, so only its best chunk does; RAG's source choice (6 chunks by rank, 2 for other pages) let 3 pages take 6 slots, so graph mode takes 5 pages first; and pages reached from the generic word "chile" outranked Q24's Barbecue Rub, one hop from the named recipe, so one-word matches count a hop further out (and still walk 2 hops, or Q23's one-word "gelatin" no longer reached Agar Jelly). These settings were tuned on the evaluation's own questions, so 10 of 10 is optimistic; on all 30 questions (All@5, graph against RAG): single fact 9 vs 10, multi-source 6 vs 6, multi-hop 8 vs 6, listing 2 vs 0, unanswerable 4 vs 4.

**Answer order.** Q22 in graph mode was answered correctly, with all three pages cited, but final step first: how to make a mirin substitute, then that the Teriyaki Sauce glaze uses mirin. Kept: the question asks for the substitute, and the answer prompt puts the answer first (the step-6 rules on yes/no and verbosity); the Mirin chunk also ranks above the Teriyaki Sauce chunk, being closer to the question's wording, and the model follows the sources' order. A rule to answer in the chain's order was considered and left out, as a competitor to "answer first".

**Deviations from the plan.** No pg_trgm: exact matching found the entities of every question it was tuned on (17–26; not of Q5, see "Three failures of graph mode"), and fuzzy matching adds seeds, which is where the noise comes from. Hybrid chunks' nodes aren't used as seeds: hybrid's chunks fill empty slots instead. 2 hops, not 3. Graph mode always uses the large chunks, the ones the graph was built from.

**Considered and left out: LLM summaries of nodes.** Microsoft's GraphRAG has the LLM write descriptions of entities and summaries of communities (clusters of nodes), which helps with broad questions about a whole collection. Our nodes hold only names, Phase 1 fields and evidence copied from the pages; the LLM gets the original chunks behind a node, and fact lines put together by code from the edges. Four reasons: the questions need exact facts joined across pages, which the source chunk states better than a summary; a summary is the model's own text, so it can't be cited, and an error in it is hard to spot; a changed page would need every node it touches summarised again, where now its evidence rows are just replaced; and it could add about 4,700 LLM calls, one per node. The cost is on overview questions ("what kinds of sauces are there?"), where summaries could help.

## Updates

**A new page version replaces its graph rows** (`kg_extract.drop_old_evidence`, called by the chunk job). In the transaction that stores the new version's chunks and queues their extract jobs, the page's evidence from older versions is deleted, then the edges left with no evidence, then the nodes left with no evidence and no edges. Evidence works as a reference count: an edge another page also states (`USES onion`) keeps that page's evidence and stays, and a shared node (Beef) stays while any recipe uses it. Unchanged text is re-extracted from the cache at no cost. Only rows the page had a hand in are looked at, never the whole graph.

**Deviation from the brief's wording:** a node is deleted only when it has no evidence *and* no edges. Another page's REFERS_TO edge to it has its evidence on that other page, and deleting the node would delete the edge with it (`ON DELETE CASCADE`), with nothing to put it back.

**A queued job for an old version stores nothing.** An extract job whose chunk belongs to a replaced version finishes as `skipped` ("old version") without calling the model; otherwise a job still in the `anthropic:bulk` backlog when the new version arrives would bring back the evidence the cleanup had just deleted. It is checked again after the model call, with the page row locked (`FOR SHARE`, against the cleanup's `FOR UPDATE`), so a new version arriving while the model works is caught too.

**Trade-offs.** Between the chunk job and its extract jobs the page has no edges for a few seconds, and edges it keeps (onions, stock) come back as new rows with new ids; pruning only after a version's last extract job would avoid both, at the cost of a "last job" check. A new version's own REFERS_TO links, and rule-3 merges of names new to the graph, appear only when entity resolution runs (`python -m scraper.kg_resolve`), as for any page added after a rebuild.

**Shown on the test stew** (`USES` edges from the stew's node, with the page versions holding their evidence):

| Stew page | Edges | Evidence held by |
|---|---|---|
| v4 (lamb), before | lamb, onions, stock | v4 |
| v5 (beef), after a reset and an incremental scrape | Beef, onions, stock | v5 |
| v6 (lamb), after the edit and another scrape | lamb, onions, stock | v6 |

After each scrape only the newest version held evidence (12 rows: nodes and edges), and the Beef node, which 86 edges from other pages still reach, stayed while the stew's edge to it came and went. v5's beef text cost 3 extraction calls, its first time under the current prompt; v6's lamb text, word for word v4's, came from the cache with no call. Asked in graph mode with `site=testfaults` ("What meat goes in the test stew?"), the answer was "Lamb goes in the test stew. [1]", citing the stew page.

## Graph view

**Endpoints.** `GET /graph/nodes/{id}/neighbors?depth=` (1 or 2) returns the subgraph around a node, each edge with its source URLs and spans, reusing graph mode's walk: a hub is shown but not walked through, unless it is the start. `GET /graph/nodes?q=` finds nodes by part of a name or alias; it isn't in the brief, but the page needs it, since people type names and not ids.

**The page draws direct neighbours only** (a deviation from our plan's depth 1–2; the brief asks for "its neighborhood"). At two hops Teriyaki Sauce has 187 neighbours, Beef 729 and salt 2,500, which no drawing makes readable. Clicking a node opens its own neighbours instead, so a chain is followed one node at a time (Bacon-Wrapped Scallops, Teriyaki Sauce, mirin) and the browser's Back returns along it. At one hop the median recipe has 20 neighbours and 95% have at most 38, so the page's cap of 40 cuts only the largest nodes, and it says so ("40 of 65 neighbours shown"). Neighbours joined by a fact come before those joined only by a link.

**Parallel edges are one line.** Several edges from one node to another (USES without an amount, USES with one, REFERS_TO) are drawn as one line, "USES, REFERS_TO"; clicking it lists every edge with its sources.

**Library:** `st-link-analysis` (Cytoscape.js as a Streamlit widget). Its automatic layouts ran lines behind unrelated nodes and hid all names at 40 neighbours, so the page gives the positions itself: the open node in the middle, the others around it at two alternating distances. Its side panel writes values into the page as HTML, so `<` and `>` in names, which come from scraped pages, are replaced first.

## RAG against GraphRAG: the comparison

**Setup.** All 30 questions went through `POST /ask` twice in each mode, the modes taking turns (`eval/results/compare_rag_a`, `_b`, `compare_graph_a`, `_b`), with the same prompt, judge and code. RAG uses small chunks (its default), graph mode the large ones the graph was built from. RAG was run again because its step 6 runs predate the graph work. No question failed. Two runs each, because unchanged runs of one mode differed by 1.5 points before.

| Category | n | All pages in the top 5: RAG | Graph | Judge score, RAG (two runs) | Judge score, graph (two runs) |
|---|---|---|---|---|---|
| Single fact | 10 | 10 | 9 | 9.5, 9.5 | 8, 8 |
| Multi-source | 6 | 6 | 6 | 2.5, 3 | 2.5, 3 |
| Multi-hop | 8 | 6 | 8 | 2, 2.5 | **5, 5** |
| Listing | 2 | 0 | 2 | 1, 1 | 2, 2 |
| Unanswerable | 4 | 4 | 4 | 4, 4 | 4, 4 |
| **All** | 30 | 26 | 29 | 19, 20 | 21.5, 22 |

| | RAG | Graph |
|---|---|---|
| Recall@5 (any expected page), both runs | 29 of 30 | 29 of 30 |
| Unanswerable questions refused | 4 of 4 | 4 of 4 |
| Answerable questions refused, per run | 6 of 26 | 3 of 26 |
| Median seconds per question, per run | 3.4, 3.4 | 4.2, 3.7 |
| Cost per answer | $0.00049 | $0.00066 (a third more: larger chunks, and the fact lines) |

**GraphRAG wins where the answer is a chain, and loses a little on simple facts.** Multi-hop doubles, by the same questions in both runs: Q20 and Q24 become correct, and Q22 and Q23 go from refused to partly answered. Listing gains Q25. Single fact loses Q3 and Q5 and gains Q2. Multi-source doesn't move. The overall gain (about 2 points) is hardly beyond the noise; the multi-hop gain (about 3 of 8) is the result that counts. It also refuses half as many questions it could have answered.

**Caveats.** Graph mode's settings were tuned on questions 17–26, by which pages it retrieved, so its multi-hop and listing scores are optimistic; RAG's source choice was also adjusted after seeing results in step 6. The modes use different chunk sizes, though small and large tied in RAG. With 8 and 2 questions, one answer is a large share of a category. The two modes' page counts aren't taken the same way: RAG's top 5 comes from its whole ranked list, graph mode's only from the chunks sent, so RAG's is flattered.

## Three failures of graph mode

Found by rebuilding what each question sent to the LLM and looking for the missing fact in it. The plan hoped for a wrong hop or a bad merge among the three; none of the wrong answers came from one.

**1. Wrong starting point (Q5): "Which vegetable does the hollandaise sauce page say is eaten with the sauce?"** Expected asparagus; graph mode refused in both runs, RAG was right in both.
- **Retrieved:** the pages Vegetable, Vegan Smothered Cabbage, Cabbage, Bulgarian Green Salad and Carrot. The hollandaise page isn't among the 50 chunks gathered.
- **Why:** the page's node is named "Easy Sauce Hollandaise". Names are matched exactly, so "hollandaise sauce" (another word order, no "easy") matched nothing, and the walk began at the general nodes "sauce" and "vegetable". Hybrid search only fills places left when the walk finds fewer than 8 chunks; it found 50, all wrong, so nothing noticed.
- **Fix:** match names in any word order and with extra words; or always keep 2 of the 8 places for hybrid search's best chunks, which ranks this page first.

**2. The link was followed, but its words were lost (Q21): "The Ají de Gallina recipe calls for 3 hot yellow South American chilis. Which chili variety is meant...?"** Expected Aji Amarillo; both modes refused in both runs.
- **Retrieved:** both right pages, with the passage giving Aji Amarillo's Scoville heat and flavour.
- **Why:** only the recipe's link says that these chilis are Aji Amarillo. The graph holds that edge (`Ají de Gallina REFERS_TO ají amarillo`) with the decisive words as its evidence, "yellow South American chilis", but they never reach the LLM, for two reasons. A fact line is sent only if its evidence chunk is sent, and every link edge's evidence is recorded against the page's first chunk, which wasn't. And a fact line doesn't show the link's words. Q17 ("nune") has the same fault: its edge was dropped by the limit of 30 fact lines (43 qualified). So the model had both pages and nothing joining them, and refusing was right.
- **Fix:** show a link's words in its fact line (`Ají de Gallina REFERS_TO ají amarillo ("yellow South American chilis")`), and send link facts first when both ends' pages are among the sources.

**3. Right page, wrong section (Q23): "...Which recipe in the collection is built on that agent, how much of it does the recipe use, and how long does it chill to set?"** Expected Agar Jelly, 5 g, about 15 minutes; graph mode named Agar Jelly and stopped (partial in both runs). RAG refused in both.
- **Retrieved:** all three pages of the chain (Gelatin, Agar, Agar Jelly), but of Agar Jelly only its introduction, ranked 12th. Its Ingredients (5 grams) and Procedure (chilling) were gathered too, at 18 and 17, outside the 8 sent.
- **Why:** sections are ranked by how close they are to the whole question's wording. An ingredients list reads nothing like a three-part question about gelatin, so the introduction, which mentions agar as a thickener, wins.
- **This is graph mode's commonest fault:** in Q3, Q12 (one of its three recipes), Q16, Q18 and Q23 the section with the answer was gathered and not sent. The walk finds the page; the ranking picks the wrong part of it.
- **Fix:** re-rank the gathered chunks with a model that reads question and chunk together (the brief's re-ranking bonus), or send a chosen page's neighbouring sections too.

**A fault both modes share: the LLM can't tell which source is TheMealDB.** Multi-source stays at 2.5–3 of 6 in both. Sources are labelled with their URL, and our copy of TheMealDB is served at `http://spa:8080`, so nothing sent names the site. The answers say so: "the sources do not state that the recipe at http://spa:8080 comes from TheMealDB" (Q12). RAG's Q14 left out TheMealDB's half although the passage was sent. The fix is to put the site's name beside each source's URL.

**One question is open to argument (Q14):** "which method has fewer steps?" for shaping alfajores dough. Graph mode described both methods correctly, then counted the recipes' numbered steps (three against six) where the reference counts the shaping steps. Marked wrong, as the rules say; the question could have been clearer.

## Bonus: Phase 1's link table as extra edges

**Already in the graph.** The plan's `LINKS_TO` (step 15) became `REFERS_TO` in step 9, built from the same table, `doc_links`: 7,732 edges, each with its link's words as evidence. Step 15 therefore only had to measure them. `python -m eval.links` runs graph mode's retrieval on the 30 questions with these edges and without them (hidden by a temporary table, so nothing is changed and no model is called):

| All pages in the top 5 | n | Without link edges | With link edges |
|---|---|---|---|
| Single fact | 10 | 9 | 9 |
| Multi-source | 6 | 6 | 6 |
| Multi-hop | 8 | 6 | 8 |
| Listing | 2 | 2 | 2 |
| Unanswerable | 4 | 4 | 4 |

**They help retrieval:** Q17 (Ager Soup's "nune" links to Iru) and Q19 (Acid Drops links to Cooking Sugar) are found only with them, and nothing is lost. Q21, the other question marked as needing a link, is found either way.

**They didn't visibly improve the answers.** Q17 scores the same in both modes (partial) and Q19 was already correct in RAG, which finds both pages by other means. Failure 2 is the reason for Q17: the link brings the page in, but its words don't reach the LLM. Graph mode's answers without link edges weren't run, so this compares with RAG only.
