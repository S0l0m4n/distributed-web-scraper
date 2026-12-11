"""The evaluation's sums (eval/report.py) and its yes/no rule. The run itself needs the API
and a real LLM."""
from eval.report import agreement, all_hit, hand_check_pick, hit, table, words
from eval.run import yes_no_checked

URL = "https://example.com/{}/"


def result(id, category="single_fact", verdict="correct", refused=False, retrieved=(1,),
           sources=(1,), seconds=2.0, error=None, answer="Four words long here. [1]"):
    r = {"id": id, "category": category, "verdict": verdict, "refused": refused,
         "answer": answer,
         "retrieved_urls": [URL.format(n) for n in retrieved],
         "source_urls": [URL.format(n) for n in sources], "seconds": seconds}
    if error:
        r = {k: v for k, v in r.items() if k in ("id", "category", "source_urls", "seconds")}
        r["error"] = error
    return r


def test_recall_counts_any_source_url_in_the_top_5_retrieved_only():
    assert hit(result(1, retrieved=[9, 8, 7, 6, 2], sources=[1, 2]))
    assert not hit(result(1, retrieved=[9, 8, 7, 6, 5, 1], sources=[1]))  # 6th: too late
    assert not hit(result(1, error="504: no answer", sources=[1]))  # nothing retrieved


def test_all_at_5_needs_every_source_url_in_the_top_5():
    assert all_hit(result(1, retrieved=[2, 9, 1], sources=[1, 2]))
    assert not all_hit(result(1, retrieved=[9, 8, 7, 6, 2], sources=[1, 2]))  # 1 missing
    assert not all_hit(result(1, retrieved=[2, 9, 8, 7, 6, 1], sources=[1, 2]))  # 1 is 6th


def test_words_leave_out_citation_numbers():
    assert words("The total time is 25 minutes. [1] It serves 2. [2][3]") == 9


def test_the_table_has_a_row_per_category_present_then_all_questions():
    results = [result(1, verdict="correct", seconds=1.0, answer="one two"),
               result(2, verdict="partial", retrieved=[5], seconds=3.0, answer="one two three"),
               result(3, "unanswerable", verdict="correct", refused=True, seconds=2.0,
                      answer="one two three four five six"),
               result(4, "unanswerable", error="504: no answer", seconds=60.0)]
    lines = table(results).splitlines()
    assert lines[2:] == [
        "| single_fact | 2 | 1/2 | 1/2 | 1.5/2 | 0/2 | 2.0 | 2.5 | 0 |",
        "| unanswerable | 2 | 1/2 | 1/2 | 1/2 | 1/2 | 31.0 | 6.0 | 1 |",  # failed: no words
        "| **all** | 4 | 2/4 | 2/4 | 2.5/4 | 1/4 | 2.5 | 3.7 | 1 |"]


def test_the_hand_check_takes_the_first_two_answered_questions_of_each_category():
    results = [result(5), result(1, error="504"), result(3), result(2),
               result(7, "listing"), result(8, "unanswerable")]
    assert [r["id"] for r in hand_check_pick(results)] == [2, 3, 7, 8]


def test_agreement_counts_only_marked_rows_whatever_their_case():
    rows = [{"verdict": "correct", "your_mark": "Correct "},
            {"verdict": "partial", "your_mark": "wrong"},
            {"verdict": "wrong", "your_mark": ""}]
    assert agreement(rows) == (1, 2)


def test_a_yes_no_answer_not_starting_with_the_references_word_is_at_most_partial():
    no = "No — the recipe uses precooked beetroot."
    assert yes_no_checked(no, "No, the beetroot is pre-cooked. [1]", "correct") == ("correct", None)
    assert yes_no_checked(no, "The recipe does not state a cooking time. [1]", "correct")[0] \
        == "partial"
    assert yes_no_checked(no, "Nothing about cooking. [1]", "correct")[0] == "partial"  # not "no"
    assert yes_no_checked(no, "Yes. [1]", "wrong") == ("wrong", None)  # never raised
    assert yes_no_checked("25 min", "It takes 25 minutes. [1]", "correct") == ("correct", None)
