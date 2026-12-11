# Ontology: the recipe knowledge graph

The graph holds the facts that connect recipe pages: what a recipe uses, which other recipes it is built on, what an ingredient is made from or can be replaced with. Its types were chosen from the multi-hop questions in `eval/questions.json` (17–24) and the listing question 25: each type is there because a question needs it to make a hop.

Extraction may use only these types. An edge whose type, or whose ends' types, isn't listed here is rejected and logged, never stored.

## Node types

| Node type | Same entity when | Properties | Comes from |
|---|---|---|---|
| Recipe | same site and normalised title | title, site, url (when it has its own page), total_min, prep_min, cook_min, servings | Phase 1 fields (title, recipe card); the LLM only for sub-recipes named in text |
| Ingredient | same normalised name | name, url (when it has its own reference page) | LLM; a reference page's own node from its title |
| Technique | same normalised name | name, url | LLM; a reference page's own node from its title |
| Equipment | same normalised name | name, url | LLM; a reference page's own node from its title |
| Cuisine | same normalised name | name | LLM |

**Normalised name:** lower case, accents stripped, singular, quantities and parenthesised notes removed. "3 Ají Amarillos (fresh)" becomes `aji amarillo`. Every original name is kept as an alias of its node, so the graph can still be searched by the words a page used.

**Recipe identity:** a recipe is identified by its site and normalised title, with its page's URL as a property. A recipe is often named in another recipe's text ("brush with Teriyaki Sauce"), where there is no URL, only the name: keyed by title, the mention and the recipe's own page reach the same node whichever is stored first, so the hop between them exists from the start. Keyed by URL, they would be two nodes until a later step matched them by title anyway. The risk, two different recipes with one title on one site becoming one node, was checked: no two current pages on a site share a title. Recipes keep their site in the key because the same title on two sites is two recipes (Life & Lemons' and TheMealDB's banana pancakes differ); an ingredient is the same thing on every site, so its key has none, and that is what connects the sites. Recipe titles keep their numbers when normalised ("1-2-3-4 Cake").

**Reference pages:** an ingredient, technique or equipment page (Phase 1's `doc_type = 'reference'`, e.g. Wikibooks' Iru or Double Boiler pages) gives the node it is about, named from the page title without its "Cookbook:" prefix and with the page's URL. Phase 1 knows only that the page is a reference, not what kind, so its type (Ingredient, Technique or Equipment) comes from extraction.

## Edge types

| Edge type | From → To | Properties | Meaning | Questions |
|---|---|---|---|---|
| USES | Recipe → Ingredient | amount (as written, e.g. "2 tbsp"), optional | the recipe lists the ingredient | 17, 18, 21–25 |
| HAS_COMPONENT | Recipe → Recipe | — | the recipe includes another recipe (a sauce, a rub, a glaze) | 18, 22, 24 |
| SUBSTITUTE_FOR | Ingredient → Ingredient | — | the first can be used instead of the second | 17, 22, 23 |
| MADE_FROM | Ingredient → Ingredient | — | the first is made from the second (iru from locust beans) | 17, 24 |
| VARIETY_OF | Ingredient → Ingredient | — | the first is a kind of the second (morita is a chipotle) | 24 |
| USES_TECHNIQUE | Recipe → Technique | — | the method uses the technique (cooked to the hard crack stage) | 19 |
| USES_EQUIPMENT | Recipe → Equipment | — | the method needs the equipment (melted in a double boiler) | 20 |
| FROM_CUISINE | Recipe → Cuisine | — | the page places the recipe in a cuisine ("Beef · Filipino") | 26 |
| REFERS_TO | a page's node → another page's node | — | the page links to the other page, the link's words kept as evidence (Ager Soup → Iru, "nune (locust bean cake)"); from Phase 1's links, not the LLM (see Entity resolution) | 17, 19, 21, 22 |

Direction matters and is fixed by the table: in "agar can be used as a gelatin substitute", agar is the edge's source (agar SUBSTITUTE_FOR gelatin). A question asking the other way ("what replaces gelatin?") walks the edge backwards; the graph doesn't store a second, reversed edge.

## Provenance

Every node and edge records where it was found: the chunk, the document version, the source URL and a span, the words of the chunk that support it, copied exactly. A span not found in its chunk rejects the node or edge, as a citation's quote must be found in its source. One edge can have many pieces of evidence (several pages saying the same thing); it is removed only when the last one is gone, when the page versions behind it are replaced.

## Entity resolution

Three rules join names for the same thing (`scraper/kg_resolve.py`):

1. **Exact:** the same type and normalised name are one node (lower case, accents, parenthesised notes, amounts and plurals removed). Every name used is kept as an alias.
2. **Link:** a page's node REFERS_TO the node of each page it links to, following redirects, with the link's words as evidence. This is an edge, not a merge: Wikibooks links a word to the nearest general page ("Powdered sugar" → Sugar, "evaporated milk" → Condensed Milk), so a link says "see", not "is". It joins pages, not mentions: a mention's node is shared by every page ("chili"), while a link is one page's, so linking the mention would say every chili is aji amarillo.
3. **Loose:** within a type, recipes excepted, names that differ only in punctuation, spacing or plurals ("Stir-fry" and "stir fry"), or as an inverted list ("chili, aji amarillo" and "aji amarillo chili"), are one node, and a cuisine's "cuisine" and "cooking" are dropped ("Nigerian Cuisine" is "Nigerian"). Other word orders stay apart: "milk chocolate" isn't "chocolate milk". These nodes are merged; the one with a page of its own is kept.

A Recipe and an Ingredient with the same name (a recipe's own mayonnaise, the Mayonnaise page) stay apart: rules 1 and 3 work within a type.

## What comes from Phase 1, and what from the LLM

| Fact | Source | Why |
|---|---|---|
| Recipe nodes and their properties | Phase 1 fields | already extracted by selectors (the brief asks us to reuse them) |
| A reference page's own node (name, URL) | Phase 1 title and URL | the type still comes from extraction |
| Every edge, and the Ingredient, Technique, Equipment and Cuisine nodes they reach | LLM, per chunk | only free text says what a recipe uses or what replaces what |
| FROM_CUISINE | LLM | Phase 1's `cuisine` field is empty for Wikibooks and TheMealDB. For Life & Lemons it is filled on 254 recipes, but only about half (131) hold a cuisine alone ("Italian", "German-inspired"); the rest are diet labels or kinds of dish ("Gluten-free baking", "Smoothies"), some mixed with a cuisine ("American, gluten-free baking"). The LLM reads the same value in the recipe-facts chunk and keeps only the cuisines. |

Phase 1's `ingredients` field holds the raw lines ("250 gr. of beetroot, pre-cooked"). The same lines are in the chunks, so the LLM reads them there, with the rest of the section around them; the field isn't parsed separately.

## Types considered and left out

- **Category** (TheMealDB's "Beef", "Dessert"): a filter, not a hop; question 26 is answered by FROM_CUISINE and by vector search finding the word.
- **Tag** (Life & Lemons' "gluten-free", "vegan option"): free-form labels whose meaning varies from page to page; they stay in the recipe-facts chunk, where retrieval finds them.
- **Nutrition and diet** (calories, gluten-free): stated on too few pages to answer a question across recipes, and the unanswerable questions 27 and 28 depend on the system not inventing them.

## Example: question 22 as a path

The Bacon-Wrapped Scallops page says its glaze is the Teriyaki Sauce recipe; the Teriyaki Sauce page matches ¼ cup of soy sauce with ¼ cup of mirin; the Mirin page says how to make a substitute:

```
(Recipe: Bacon-Wrapped Scallops) -HAS_COMPONENT-> (Recipe: Teriyaki Sauce)
(Recipe: Teriyaki Sauce)         -USES {amount: "¼ cup"}-> (Ingredient: mirin, url: …/Cookbook:Mirin)
```

Two hops reach the mirin node, whose URL is the Mirin page. The substitute itself (sugar dissolved in sake, 3 parts to 1) is a method, not a single ingredient, so it isn't an edge: it comes from the Mirin page's chunks, which graph retrieval sends with the facts. The question never names mirin, so vector search doesn't find that page; following edges does. Question 24 has the same shape with an Ingredient chain at the end: Barbecue Rub USES chipotle powder, chipotle MADE_FROM jalapeño, morita and meco VARIETY_OF chipotle.
