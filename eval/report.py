"""Tables from the evaluation results (eval/results/*.json), and the hand check. No model calls.

Per category, for each results file:
  Recall@5  questions with any of their source URLs among the top 5 retrieved URLs
            (related_urls aren't counted)
  All@5     questions with every source URL among the top 5: what a multi-hop or
            multi-source answer needs, where finding one page is the easy half
  Judge     the judge's score: correct 1, partial 1/2, wrong 0; a failed question 0
  Refused   questions the system refused: wanted for unanswerable, unwanted elsewhere
  Median s  median seconds per question, as the caller waited
  Words     mean words per answer, citation numbers left out: how verbose the answers are
            (the judge grades facts only)
  Failed    questions with no answer (an API error, e.g. a 504)

--hand-check NAME writes eval/hand_check.csv: 2 answers per category from results NAME,
for you to grade in its your_mark column (correct, partial or wrong). Once it exists, it
isn't rewritten: the report prints how often your marks agree with the judge's.

Run from the repo root: python -m eval.report [--hand-check rag_small]
"""
import argparse
import csv
import json
import re
import statistics
from pathlib import Path

EVAL = Path(__file__).resolve().parent
RESULTS = EVAL / "results"
HAND_CHECK = EVAL / "hand_check.csv"
CATEGORIES = ["single_fact", "multi_source", "multi_hop", "listing", "unanswerable"]
SCORES = {"correct": 1.0, "partial": 0.5, "wrong": 0.0}
TOP = 5  # Recall@5
PER_CATEGORY = 2  # answers per category in the hand check
CITATION = re.compile(r"\[\d+\]")
HAND_CHECK_FIELDS = ["id", "category", "question", "expected", "answer", "verdict", "reason",
                     "your_mark"]


def hit(result):
    """True if any of the question's source URLs is in the top TOP retrieved URLs."""
    return any(url in result.get("retrieved_urls", [])[:TOP] for url in result["source_urls"])


def all_hit(result):
    """True if every one of the question's source URLs is in the top TOP retrieved URLs."""
    return all(url in result.get("retrieved_urls", [])[:TOP] for url in result["source_urls"])


def words(answer):
    return len(CITATION.sub(" ", answer).split())


def score(result):
    return SCORES.get(result.get("verdict"), 0.0)


def row(name, results):
    n = len(results)
    times = [r["seconds"] for r in results]
    counts = [words(r["answer"]) for r in results if "error" not in r]
    return (f"| {name} | {n} | {sum(map(hit, results))}/{n} | {sum(map(all_hit, results))}/{n} "
            f"| {sum(map(score, results)):g}/{n} "
            f"| {sum(bool(r.get('refused')) for r in results)}/{n} "
            f"| {statistics.median(times):.1f} "
            f"| {statistics.mean(counts) if counts else 0:.1f} "
            f"| {sum('error' in r for r in results)} |")


def table(results):
    """A markdown table: one row per category, then all questions."""
    lines = ["| Category | n | Recall@5 | All@5 | Judge | Refused | Median s | Words | Failed |",
             "|---|---|---|---|---|---|---|---|---|"]
    for category in CATEGORIES:
        group = [r for r in results if r["category"] == category]
        if group:
            lines.append(row(category, group))
    lines.append(row("**all**", results))
    return "\n".join(lines)


def hand_check_pick(results):
    """The first PER_CATEGORY answered questions of each category, by id."""
    picked = []
    for category in CATEGORIES:
        answered = sorted((r for r in results if r["category"] == category and "error" not in r),
                          key=lambda r: r["id"])
        picked += answered[:PER_CATEGORY]
    return picked


def agreement(rows):
    """(agreeing, marked): how many of your marks match the judge's verdict."""
    marked = [r for r in rows if r["your_mark"].strip()]
    return sum(r["your_mark"].strip().lower() == r["verdict"] for r in marked), len(marked)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--hand-check", metavar="NAME",
                        help="write eval/hand_check.csv from results NAME, e.g. rag_small")
    args = parser.parse_args()

    for path in sorted(RESULTS.glob("*.json")):
        print(f"\n## {path.stem}\n\n{table(json.loads(path.read_text()))}")

    if args.hand_check and not HAND_CHECK.exists():
        results = json.loads((RESULTS / f"{args.hand_check}.json").read_text())
        with HAND_CHECK.open("w", newline="") as f:
            writer = csv.DictWriter(f, HAND_CHECK_FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(r | {"your_mark": ""} for r in hand_check_pick(results))
        print(f"\nWrote {HAND_CHECK}: fill in your_mark (correct, partial or wrong)")
    elif HAND_CHECK.exists():
        with HAND_CHECK.open(newline="") as f:
            agree, marked = agreement(list(csv.DictReader(f)))
        print(f"\nHand check: you agree with the judge on {agree}/{marked} marked answers")


if __name__ == "__main__":
    main()
