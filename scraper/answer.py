"""Cited answers: retrieve chunks for a question, ask the LLM, keep only checked citations.

The caller (the API, or this module's command) runs two jobs one after the other, so no
worker ever waits on another job:
  1. embed_query: a worker embeds the question (scraper/retrieve.py);
  2. answer: a worker retrieves the top chunks, asks the LLM (prompts/answer.md) and
     stores the checked answer in the job's result.

The LLM answers in claims, each citing sources by number with a quote copied from them.
Code then checks every citation: the number must be a source we sent, and the quote must
be in that source's text (after normalise()). A citation failing either is dropped, and a
claim left with none is dropped. The answer is built from the claims left, so every
sentence shown has a checked citation. A refusal ("refused": the sources don't answer
the question) keeps its checked claims as the explanation of what the sources do say; a
refusal with none, or an answer left with no claims, gets the fixed REFUSAL text.

Sites named in the question steer retrieval (unless a site filter is given): one site
named searches only that site; two or more get the top chunks of each, so every recipe
compared is in the sources.

Two modes. rag: the sources come from hybrid search. graph: they come from the knowledge
graph (scraper/graph_retrieve.py), from the large chunks the graph was built from, and
the graph's facts about them are listed before them; hybrid search fills the places left.
The prompt, the checks and the citations are the same in both.

Run from the repo root:
  python -m scraper.answer "question" [--site S] [--setting large] [--mode graph]
"""
import argparse
import time
from pathlib import Path

from pydantic import BaseModel

from scraper import models
from scraper.db import connect, create_tables
from scraper.models import Permanent
from scraper.queue import enqueue
from scraper.retrieve import (
    QUERY_WAIT,
    QueryNotEmbedded,
    embed_question,
    hybrid,
    is_cached,
    question_hash,
    wait_for,
)

HOST = "anthropic:interactive"  # not anthropic:bulk: answers never wait behind extraction
PRIORITY = 10  # claimed before bulk jobs
CONTEXT_CHUNKS = 8  # sources sent to the LLM: ~1,600 tokens of small chunks
OTHER_PAGES = 2  # of those, kept for pages the best-ranked ones don't cover (see context)
ANSWER_WAIT = 60  # seconds to wait for a worker to answer
PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "answer.md"
REFUSAL = "The scraped pages don't answer this."
URLS = 5  # distinct source URLs reported as retrieved (Recall@5)

# How questions name each site (sites.yaml's names), matched in lower case.
SITE_NAMES = {
    "wikibooks": ["wikibooks"],
    "life-and-lemons": ["life & lemons", "life and lemons", "lifeandlemons"],
    "mealdb": ["themealdb", "the meal db", "mealdb"],
}


class NotAnswered(Exception):
    """No answer: a job went dead, or no worker finished it in time."""


# What the LLM must return (structured outputs: the API guarantees JSON of this shape).
class Citation(BaseModel):
    source: int  # the source's number, [1] ... [CONTEXT_CHUNKS]
    quote: str  # words copied from that source


class Claim(BaseModel):
    text: str
    citations: list[Citation]


class Reply(BaseModel):
    refused: bool
    claims: list[Claim]


SCHEMA = {
    "type": "object",
    "properties": {
        "refused": {"type": "boolean"},
        "claims": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "citations": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"source": {"type": "integer"}, "quote": {"type": "string"}},
                    "required": ["source", "quote"], "additionalProperties": False}},
            },
            "required": ["text", "citations"], "additionalProperties": False}},
    },
    "required": ["refused", "claims"], "additionalProperties": False,
}

# Characters that differ between a page and a model's copy of it without changing meaning.
SAME = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
                      " ": " "})


def normalise(text):
    """Lower case, one kind of quote mark and dash, single spaces: what a quote and its
    source are compared in. Words and numbers must still match exactly."""
    return " ".join(text.translate(SAME).lower().split())


def sources_text(chunks):
    """The chunks as numbered sources for the prompt. Each chunk's text starts with its
    heading path (page title > section)."""
    return "\n\n".join(f"[{n}] ({c['source_url']})\n{c['text']}"
                       for n, c in enumerate(chunks, 1))


# Put before the sources in graph mode: the facts are a map of them, not sources.
FACTS_HEADER = ("Facts from the knowledge graph, each followed by the number of the source "
                "below that states it. Cite and quote that source, never a fact line:")


def prompt(question, chunks, fact_lines=()):
    text = sources_text(chunks)
    if fact_lines:
        text = FACTS_HEADER + "\n" + "\n".join(fact_lines) + "\n\nSources:\n\n" + text
    return (PROMPT.read_text(encoding="utf-8")
            .replace("{question}", question).replace("{sources}", text))


def checked(reply, chunks):
    """The answer built from the reply's claims whose citations check out, with the
    citations numbered [1], [2] ... in order of first use."""
    sentences, citations, number_of = [], [], {}
    for claim in reply.claims:
        kept = []
        for cite in claim.citations:
            if not 1 <= cite.source <= len(chunks):
                continue  # not a source we sent
            chunk = chunks[cite.source - 1]
            if normalise(cite.quote) not in normalise(chunk["text"]):
                continue  # the quote isn't in that source
            key = (cite.source, cite.quote)
            if key not in number_of:
                number_of[key] = len(citations) + 1
                citations.append({"n": number_of[key], "url": chunk["source_url"],
                                  "page_id": chunk["page_id"],
                                  "heading_path": chunk["heading_path"], "quote": cite.quote})
            if number_of[key] not in kept:
                kept.append(number_of[key])
        if kept:
            sentences.append(claim.text.strip() + " " + "".join(f"[{n}]" for n in kept))
    if not sentences:
        return {"answer": REFUSAL, "refused": True, "citations": []}
    return {"answer": " ".join(sentences), "refused": reply.refused, "citations": citations}


def named_sites(question):
    """The sites the question names, in the order it first names them."""
    text = question.lower()
    found = [(min(i for name in names if (i := text.find(name)) >= 0), site)
             for site, names in SITE_NAMES.items() if any(name in text for name in names)]
    return [site for _, site in sorted(found)]


def interleave(lists):
    """One from each list in turn: [a1, b1, a2, b2, ...], the rest of a longer list last."""
    out = []
    for i in range(max(map(len, lists), default=0)):
        out += [items[i] for items in lists if i < len(items)]
    return out


def context(ranked):
    """The CONTEXT_CHUNKS chunks to send, in rank order. The first slots go by rank; the
    last OTHER_PAGES go to the best chunk of each next page not yet sent, so one page's
    many sections can't crowd out a second page the question also needs (a multi-hop
    question's next step). Slots left over, as when only one page matches, go by rank."""
    chosen = set(range(min(CONTEXT_CHUNKS - OTHER_PAGES, len(ranked))))
    pages = {ranked[i]["source_url"] for i in chosen}
    for i in range(len(chosen), len(ranked)):  # the best chunk of each page not yet sent
        if len(chosen) == CONTEXT_CHUNKS:
            break
        if ranked[i]["source_url"] not in pages:
            chosen.add(i)
            pages.add(ranked[i]["source_url"])
    rest = [i for i in range(len(ranked)) if i not in chosen]  # too few other pages
    chosen.update(rest[:CONTEXT_CHUNKS - len(chosen)])
    return [ranked[i] for i in sorted(chosen)]


def sources(conn, question, site=None, setting="small"):
    """The chunks to send (at most CONTEXT_CHUNKS) and the first URLS distinct source URLs.
    A given site is searched alone. Otherwise the sites the question names decide: one is
    searched alone; two or more take turns, so each gets an equal share of the sources.
    The last sources go to pages the first ones don't cover (context)."""
    names = [site] if site else named_sites(question)
    found = [hybrid(conn, question, site=s, setting=setting)[0] for s in names or [None]]
    ranked = interleave(found)
    urls = list(dict.fromkeys(c["source_url"] for c in ranked))[:URLS]
    return context(ranked), urls


def graph_context(ranked):
    """Graph mode's CONTEXT_CHUNKS chunks, in rank order: first the best chunk of each of
    the first URLS pages, then the next best chunks. A multi-hop answer needs one fact from
    each of several pages more than a second chunk of one, so pages go first."""
    chosen, pages = [], set()
    for i, c in enumerate(ranked):
        if len(pages) == URLS:
            break
        if c["source_url"] not in pages:
            chosen.append(i)
            pages.add(c["source_url"])
    rest = [i for i in range(len(ranked)) if i not in chosen]
    chosen += rest[:CONTEXT_CHUNKS - len(chosen)]
    return [ranked[i] for i in sorted(chosen)]


def graph_sources(conn, question, site=None):
    """Graph mode's (chunks, urls, fact lines, subgraph): the graph's ranked chunks, then
    hybrid's best large chunks behind them (a question naming nothing in the graph is
    answered from those alone), chosen page first (graph_context)."""
    # Imported here: graph_retrieve uses kg_extract, which uses this module's normalise().
    from scraper.graph_retrieve import facts, ranked_chunks
    ranked, edges = ranked_chunks(conn, question, site)
    if len(ranked) < CONTEXT_CHUNKS:
        seen = {c["id"] for c in ranked}
        found, _ = hybrid(conn, question, site=site, setting="large")
        ranked += [c for c in found if c["id"] not in seen]
    chunks = graph_context(ranked)
    urls = list(dict.fromkeys(c["source_url"] for c in chunks))[:URLS]
    lines, subgraph = facts(conn, edges, chunks)
    return chunks, urls, lines, subgraph


def answer(conn, question, site=None, setting="small", job_id=None, mode="rag"):
    """The checked answer to the question: what an answer job does. The question must be
    embedded already: a worker never waits for another job. Graph mode adds subgraph:
    the nodes and edges of the facts sent."""
    if not is_cached(conn, question_hash(question)):
        raise Permanent("the question isn't embedded: run its embed_query job first")
    if mode == "graph":
        chunks, urls, lines, subgraph = graph_sources(conn, question, site)
        extra = {"subgraph": subgraph}
    else:
        (chunks, urls), lines, extra = sources(conn, question, site, setting), [], {}
    if not chunks:  # nothing to answer from: no need to ask
        return {"answer": REFUSAL, "refused": True, "citations": [],
                "retrieved_urls": []} | extra
    reply = Reply.model_validate(models.complete(
        conn, prompt(question, chunks, lines), "answer", SCHEMA, job_id=job_id))
    return checked(reply, chunks) | {"retrieved_urls": urls} | extra


def queue_answer(conn, question, site=None, setting="small", mode="rag"):
    return enqueue(conn, "answer", HOST, {"question": question, "site": site,
                                          "setting": setting, "mode": mode}, PRIORITY)


def ask(conn, question, site=None, setting="small", timeout=ANSWER_WAIT, mode="rag"):
    """Embed the question, then answer it, each by a worker; wait for both, at most
    timeout seconds in all. Returns the answer job's result. Raises NotAnswered."""
    deadline = time.monotonic() + timeout
    try:
        embed_question(conn, question, min(QUERY_WAIT, timeout))
        job_id = queue_answer(conn, question, site, setting, mode)
        wait_for(conn, job_id, max(deadline - time.monotonic(), 0))
    except QueryNotEmbedded as e:
        raise NotAnswered(str(e)) from e
    return conn.execute("SELECT result FROM jobs WHERE id = %s", (job_id,)).fetchone()[0]


def main():
    """`python -m scraper.answer "question"`: ask a question, print the cited answer.
    Needs workers running."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("question")
    parser.add_argument("--site", help="search this site only")
    parser.add_argument("--setting", default="small", choices=["small", "large"])
    parser.add_argument("--mode", default="rag", choices=["rag", "graph"])
    args = parser.parse_args()
    with connect() as conn:
        create_tables(conn)
        started = time.monotonic()
        result = ask(conn, args.question, args.site, args.setting, mode=args.mode)
    print(f"({time.monotonic() - started:.1f} s)\n\n{result['answer']}\n")
    for c in result["citations"]:
        print(f"[{c['n']}] {c['heading_path']}\n    \"{c['quote']}\"\n    {c['url']}")
    print("\nretrieved:", *result["retrieved_urls"], sep="\n  ")


if __name__ == "__main__":
    main()
