"""Download recipes from TheMealDB's free API into testserver/mealdb.json. Run once:

    python -m testserver.fetch_mealdb

TheMealDB (https://www.themealdb.com) lets anyone copy and modify what its official API
returns, with credit; its free key "1" is for development and educational use. The test
server serves the saved file as Site B, so a scrape never touches TheMealDB itself.
"""
import json
import re
from pathlib import Path

import requests

from scraper.config import USER_AGENT

SEARCH = "https://www.themealdb.com/api/json/v1/1/search.php?f={letter}"  # meals by first letter
WANTED = 120
OUT = Path(__file__).resolve().parent / "mealdb.json"
STEP_LABEL = re.compile(r"^(step\s*)?\d+[.):]?$", re.IGNORECASE)  # "STEP 1", "2." on own lines


def steps(instructions):
    """The method as a list of steps: one per non-empty line, step-number lines dropped."""
    lines = (line.strip() for line in (instructions or "").splitlines())
    return [line for line in lines if line and not STEP_LABEL.match(line)]


def meal(raw):
    """The fields we serve, from one TheMealDB meal."""
    ingredients = []
    for i in range(1, 21):
        name = (raw.get(f"strIngredient{i}") or "").strip()
        measure = (raw.get(f"strMeasure{i}") or "").strip()
        if name:
            ingredients.append(f"{measure} {name}".strip())
    return {"id": int(raw["idMeal"]), "name": raw["strMeal"].strip(),
            "category": raw.get("strCategory") or "", "area": raw.get("strArea") or "",
            "image": raw.get("strMealThumb") or "", "ingredients": ingredients,
            "steps": steps(raw.get("strInstructions"))}


def main():
    meals = {}
    for letter in "abcdefghijklmnopqrstuvwxyz":
        resp = requests.get(SEARCH.format(letter=letter), headers={"User-Agent": USER_AGENT},
                            timeout=30)
        resp.raise_for_status()
        for raw in resp.json().get("meals") or []:
            m = meal(raw)
            if m["ingredients"] and m["steps"]:
                meals.setdefault(m["id"], m)
        print(f"{letter}: {len(meals)} meals so far")
        if len(meals) >= WANTED:
            break
    chosen = sorted(meals.values(), key=lambda m: m["id"])[:WANTED]
    OUT.write_text(json.dumps(chosen, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"saved {len(chosen)} meals to {OUT}")


if __name__ == "__main__":
    main()
