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

Run from the repo root: python -m scraper.answer "question" [--site S] [--setting large]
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
ANSWER_WAIT = 60  # seconds to wait for a worker to answer
PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "answer.md"
REFUSAL = "The scraped pages don't answer this."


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


def prompt(question, chunks):
    return (PROMPT.read_text(encoding="utf-8")
            .replace("{question}", question).replace("{sources}", sources_text(chunks)))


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


def answer(conn, question, site=None, setting="small", job_id=None):
    """The checked answer to the question: what an answer job does. The question must be
    embedded already: a worker never waits for another job."""
    if not is_cached(conn, question_hash(question)):
        raise Permanent("the question isn't embedded: run its embed_query job first")
    chunks, urls = hybrid(conn, question, site=site, setting=setting)
    chunks = chunks[:CONTEXT_CHUNKS]
    reply = Reply.model_validate(
        models.complete(conn, prompt(question, chunks), "answer", SCHEMA, job_id=job_id))
    return checked(reply, chunks) | {"retrieved_urls": urls}


def queue_answer(conn, question, site=None, setting="small"):
    return enqueue(conn, "answer", HOST,
                   {"question": question, "site": site, "setting": setting}, PRIORITY)


def ask(conn, question, site=None, setting="small", timeout=ANSWER_WAIT):
    """Embed the question, then answer it, each by a worker; wait for both, at most
    timeout seconds in all. Returns the answer job's result. Raises NotAnswered."""
    deadline = time.monotonic() + timeout
    try:
        embed_question(conn, question, min(QUERY_WAIT, timeout))
        job_id = queue_answer(conn, question, site, setting)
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
    args = parser.parse_args()
    with connect() as conn:
        create_tables(conn)
        started = time.monotonic()
        result = ask(conn, args.question, args.site, args.setting)
    print(f"({time.monotonic() - started:.1f} s)\n\n{result['answer']}\n")
    for c in result["citations"]:
        print(f"[{c['n']}] {c['heading_path']}\n    \"{c['quote']}\"\n    {c['url']}")
    print("\nretrieved:", *result["retrieved_urls"], sep="\n  ")


if __name__ == "__main__":
    main()
