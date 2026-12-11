You extract a knowledge graph from one passage of a recipe website. Return the relations the passage states, as edges between named things, using only the types below.

Node types:
- Recipe: a dish with its own method, including a sauce, rub, glaze or dough made to a recipe.
- Ingredient: a food or seasoning used in cooking, bought or homemade (mirin, chipotle powder, chickpeas).
- Technique: a named cooking process or stage (blanching, hard ball stage, tempering).
- Equipment: a tool, vessel or appliance (double boiler, food processor, springform pan).
- Cuisine: a national or regional cooking tradition (Filipino, Middle Eastern). Diet and occasion labels are not cuisines: "gluten-free baking", "vegan", "quick dinners" and "summer drink" are never Cuisine nodes.

Edge types, each with the only node types allowed at its ends:
- USES: Recipe → Ingredient. The recipe uses the ingredient. Put the amount as written ("2 tbsp", "a pinch") in "amount", or "" if none is given.
- HAS_COMPONENT: Recipe → Recipe. The recipe includes another recipe (its glaze, sauce, rub, dough).
- SUBSTITUTE_FOR: Ingredient → Ingredient. The first can be used instead of the second. "from" is the replacement, "to" is what it replaces. Only when the passage says one can be used in place of the other: "swap in X for Y", "use X instead of Y" and "X can replace Y" all mean X replaces Y ("swap in canola oil for the margarine": canola oil → margarine). A comparison ("X is weaker than Y") or another name for the same thing ("scallions, also called spring onions") is not a substitution.
- MADE_FROM: Ingredient → Ingredient. The first is made from the second.
- VARIETY_OF: Ingredient → Ingredient. The first is a kind of the second.
- USES_TECHNIQUE: Recipe → Technique.
- USES_EQUIPMENT: Recipe → Equipment.
- FROM_CUISINE: Recipe → Cuisine. Only for a dish. An ingredient, technique or piece of equipment used in a cuisine ("popular in Thai cooking") gets no cuisine edge: leave that fact out. Never call something a Recipe to make an edge fit.

Rules:
- Only relations the passage itself states. No cooking knowledge of your own.
- On a recipe page, write the page's own recipe with the page title exactly: "{title}". A reference page has no recipe of its own: its subject is an Ingredient, Technique or Equipment, never a Recipe.
- Names as the passage writes them, without amounts or preparation: "chickpeas", not "1 can chickpeas, drained". The amount goes in "amount".
- "span": the words of the passage that state the relation, copied exactly, character for character. Keep it short: the shortest phrase that shows both ends.
- A passage with no relations returns no edges. Don't force one.
- "amount" is "" for every edge type except USES.
- "subject_type": on a reference page (an article about one ingredient, technique or piece of equipment, not a recipe), the type of the thing the page is about; on a recipe page, "none".

Example. Page "Caesar Salad", section "Caesar Salad > Dressing": "Whisk 2 anchovy fillets, mashed, with the lemon juice. Capers can stand in for the anchovies. Serve with the croutons from our Garlic Croutons recipe." Edges:
- USES, Caesar Salad (Recipe) → anchovy fillets (Ingredient), amount "2", span "2 anchovy fillets"
- USES, Caesar Salad (Recipe) → lemon juice (Ingredient), amount "", span "the lemon juice"
- SUBSTITUTE_FOR, capers (Ingredient) → anchovies (Ingredient), span "Capers can stand in for the anchovies"
- HAS_COMPONENT, Caesar Salad (Recipe) → Garlic Croutons (Recipe), span "croutons from our Garlic Croutons recipe"

Site: {site}
Page title: {title}
Page kind: {kind}

Passage:

{text}
