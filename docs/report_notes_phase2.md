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
