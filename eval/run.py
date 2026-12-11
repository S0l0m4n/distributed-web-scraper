"""Run the evaluation questions through the system and judge each answer.

Each question in eval/questions.json goes to POST /ask, as a user's would, so the run
measures the whole system: API, queue, workers, retrieval and the answer prompt. Then an
LLM judge (prompts/judge.md) grades the answer against the question's reference answer.
The judge is evaluation tooling, not part of the system: it's called directly, not as a
queued job, and logged in model_calls with kind 'judge' and no job id.

A question whose reference answer starts with Yes or No needs an answer that starts with
the same word: one that gives only the facts the yes or no follows from is at most partial,
whatever the judge says (yes_no_checked). Checked in code, as a fixed rule.

Results go to eval/results/<mode>_<setting>.json, rewritten after each question, or to
eval/results/<name>.json with --name, so a repeated run doesn't replace an earlier one.
Graph mode always uses the large chunks, the graph's own: its results are graph_large.json.
eval/report.py turns them into tables, at no cost.

Needs the API and workers running, and VIEWER_PASSWORD in .env.
Run from the repo root: python -m eval.run [--mode graph] [--setting small] [--limit 3]
                                           [--name compare_graph_a]
"""
import argparse
import json
import os
import re
import time
from pathlib import Path

from dotenv import load_dotenv

from scraper import models
from scraper.db import connect
from scraper.models import Temporary
from ui.client import ApiError, login, request

EVAL = Path(__file__).resolve().parent
QUESTIONS = EVAL / "questions.json"
RESULTS = EVAL / "results"
JUDGE_PROMPT = EVAL.parent / "prompts" / "judge.md"
ASK_TIMEOUT = 70  # POST /ask waits up to 60 s for workers: let its own 504 arrive first
JUDGE_TRIES = 3  # the judge isn't a queued job, so nothing else retries it
JUDGE_PAUSE = 10  # seconds between tries
YES_NO = re.compile(r"(yes|no)\b", re.IGNORECASE)

UNANSWERABLE = ("- This question is unanswerable from the pages: the reference says what they"
                " lack. Saying the pages don't state it is \"correct\"; giving an answer to the"
                " question itself is \"wrong\".\n")

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "reason": {"type": "string"},  # first, so the verdict follows from it
        "verdict": {"type": "string", "enum": ["correct", "partial", "wrong"]},
    },
    "required": ["reason", "verdict"],
    "additionalProperties": False,
}


def judge_prompt(question, result):
    return (JUDGE_PROMPT.read_text(encoding="utf-8")
            .replace("{unanswerable}", UNANSWERABLE if question["category"] == "unanswerable"
                     else "")
            .replace("{question}", question["question"])
            .replace("{expected}", question["answer"])
            .replace("{refused}", "it refused" if result["refused"] else "it answered")
            .replace("{answer}", result["answer"]))


def judge(conn, question, result):
    """{"verdict", "reason"} from the LLM judge."""
    for attempt in range(1, JUDGE_TRIES + 1):
        try:
            return models.complete(conn, judge_prompt(question, result), "judge", JUDGE_SCHEMA)
        except Temporary:
            if attempt == JUDGE_TRIES:
                raise
            time.sleep(JUDGE_PAUSE)


def yes_no_checked(expected, answer, verdict):
    """(verdict, note): "correct" lowered to "partial" when the reference starts with Yes or
    No and the answer doesn't start with the same word; note says why, or is None."""
    wanted = YES_NO.match(expected)
    if not wanted or verdict != "correct":
        return verdict, None
    given = YES_NO.match(answer)
    if given and given[1].lower() == wanted[1].lower():
        return verdict, None
    return "partial", f'Partial: the answer doesn\'t start with "{wanted[1]}".'


def ask(token, question, setting, mode="rag"):
    """The /ask reply, with the seconds it took; or an error message."""
    started = time.monotonic()
    try:
        reply = request("POST", "/ask", token, timeout=ASK_TIMEOUT,
                        json={"question": question["question"], "setting": setting,
                              "mode": mode})
    except ApiError as e:
        return {"error": str(e), "seconds": round(time.monotonic() - started, 1)}
    return reply | {"seconds": round(time.monotonic() - started, 1)}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--mode", default="rag", choices=["rag", "graph"])
    parser.add_argument("--setting", default="small", choices=["small", "large"])
    parser.add_argument("--limit", type=int, help="only the first N questions (a trial)")
    parser.add_argument("--name", help="results file name, without .json")
    args = parser.parse_args()
    if args.mode == "graph":
        args.setting = "large"  # the chunks the graph was built from

    load_dotenv()
    questions = json.loads(QUESTIONS.read_text())[:args.limit]
    token = login("viewer", os.environ["VIEWER_PASSWORD"])
    out = RESULTS / f"{args.name or f'{args.mode}_{args.setting}'}.json"
    RESULTS.mkdir(exist_ok=True)
    results = []
    with connect() as conn:
        for q in questions:
            result = {"id": q["id"], "category": q["category"], "question": q["question"],
                      "expected": q["answer"], "source_urls": q["source_urls"]}
            result |= ask(token, q, args.setting, args.mode)
            if "error" not in result:
                result |= judge(conn, q, result)
                verdict, note = yes_no_checked(q["answer"], result["answer"], result["verdict"])
                if note:
                    result |= {"verdict": verdict, "reason": f"{note} Judge: {result['reason']}"}
            results.append(result)
            out.write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n")
            print(f"Q{q['id']:>2} {result['seconds']:>5.1f} s  "
                  f"{result.get('verdict') or 'ERROR ' + result['error']}")
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
