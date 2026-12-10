"""Checks on the evaluation questions (eval/questions.json), which the eval script reads."""
import json
from collections import Counter
from pathlib import Path

QUESTIONS = json.loads((Path(__file__).parent.parent / "eval" / "questions.json").read_text())


def test_there_are_30_questions_with_unique_ids_split_by_category():
    assert sorted(q["id"] for q in QUESTIONS) == list(range(1, 31))
    assert Counter(q["category"] for q in QUESTIONS) == {
        "single_fact": 10, "multi_source": 6, "multi_hop": 8, "listing": 2, "unanswerable": 4}


def test_every_question_has_an_answer_and_at_least_one_source_url():
    for q in QUESTIONS:
        assert q["question"] and q["answer"], q["id"]
        assert q["source_urls"], q["id"]
        assert all(u.startswith("http") for u in q["source_urls"] + q["related_urls"]), q["id"]


def test_unanswerable_answers_say_not_stated():
    # The judge checks that our answer declines, rather than comparing facts.
    for q in QUESTIONS:
        assert q["answer"].startswith("Not stated") == (q["category"] == "unanswerable"), q["id"]


def test_only_the_link_only_hops_depend_on_link_edges():
    assert [q["id"] for q in QUESTIONS if q.get("depends_on") == "link_edges"] == [17, 21]
