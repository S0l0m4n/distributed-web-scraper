"""Calls to the model providers: Voyage for embeddings, Anthropic for the LLM.

Every call is a row in model_calls (tokens, cost at list price, duration), so the total
cost is one query. A provider's error becomes one of three exceptions, which the worker
turns into a queue outcome:
  RateLimited  429 or overloaded: retry later, and pause the job's pseudo-host
  Temporary    5xx, timeout, no connection: retry later
  Permanent    any other 4xx (bad request, bad key), a refusal, a cut-off answer: dead
Neither client retries by itself: the queue does, so every attempt shows in the job.

Call these outside a transaction: a slow network call shouldn't hold locks, and a
rollback would also undo the model_calls row of a call that was paid for.
"""
import json
import os
import time

import requests

VOYAGE_URL = "https://api.voyageai.com/v1/embeddings"
# Seconds to wait for a stuck call: about 2-3x the slowest normal call, and well inside
# the 120 s lease of a model job. A call cut off here is usually still billed.
# Embedding: a batch of 128 texts took 6-20 s (median 9 s) in the first full run.
EMBED_TIMEOUT = 60
COMPLETE_TIMEOUT = 45

# US dollars per million tokens: (input, output). Haiku 5.5 costs 5x more for a prompt
# over 100K tokens; ours are far shorter. Voyage's first 200M tokens are free, but
# costs are recorded at list price.
PRICES = {
    "voyage-4": (0.06, 0.0),
    "claude-haiku-5-5": (0.10, 0.50),
}

LOG_CALL = """
INSERT INTO model_calls (job_id, kind, model, tokens_in, tokens_out, cost_usd, duration_ms)
VALUES (%s, %s, %s, %s, %s, %s, %s)
"""


class RateLimited(Exception):
    """The provider asked us to slow down. retry_after: its Retry-After header, if any."""

    def __init__(self, message, retry_after=None):
        super().__init__(message)
        self.retry_after = retry_after


class Temporary(Exception):
    """A failure that may pass: try again later."""


class Permanent(Exception):
    """Trying again won't help."""


def raise_for_status(status, retry_after, message):
    """Raise the exception for an HTTP error status from a provider."""
    if status in (429, 529):  # 529: Anthropic is overloaded
        raise RateLimited(f"HTTP {status}", retry_after)
    if status >= 500:
        raise Temporary(f"HTTP {status}")
    raise Permanent(f"HTTP {status}: {message}"[:300])


def price(model):
    """(input, output) dollars per million tokens. Checked before a call, not after:
    a model without a price would otherwise be paid for and then fail."""
    if model not in PRICES:
        raise Permanent(f"no price for model {model}: add it to PRICES in scraper/models.py")
    return PRICES[model]


def log_call(conn, job_id, kind, model, tokens_in, tokens_out, started):
    per_in, per_out = price(model)
    cost = (tokens_in * per_in + tokens_out * per_out) / 1_000_000
    duration_ms = round((time.monotonic() - started) * 1000)
    conn.execute(LOG_CALL, (job_id, kind, model, tokens_in, tokens_out, cost, duration_ms))


# --- embeddings (Voyage) ---

def voyage_post(body):
    """POST to Voyage's embeddings endpoint. Tests replace this function."""
    return requests.post(
        VOYAGE_URL, json=body, timeout=EMBED_TIMEOUT,
        headers={"Authorization": f"Bearer {os.environ['VOYAGE_API_KEY']}"},
    )


def embed_model():
    """The embedding model's name: part of the embedding cache's key."""
    return os.environ.get("VOYAGE_MODEL", "voyage-4")


def embed(conn, texts, input_type, job_id=None):
    """One vector (1,024 numbers) per text, in the same order.

    input_type: "document" for text we store, "query" for a question. Voyage adds a
    different instruction to each, so that a question lands near the passages that
    answer it rather than near other questions.
    """
    model = embed_model()
    price(model)
    # truncation off: a text too long for the model is an error, not silently cut short.
    body = {"input": texts, "model": model, "input_type": input_type, "truncation": False}
    started = time.monotonic()
    try:
        resp = voyage_post(body)
    except requests.RequestException as e:
        raise Temporary(f"{type(e).__name__}: {e}") from e
    if resp.status_code != 200:
        raise_for_status(resp.status_code, resp.headers.get("Retry-After"), resp.text)
    answer = resp.json()
    kind = "embed_query" if input_type == "query" else "embed"
    log_call(conn, job_id, kind, model, answer["usage"]["total_tokens"], 0, started)
    return [item["embedding"] for item in sorted(answer["data"], key=lambda d: d["index"])]


# --- the LLM (Anthropic) ---

def llm_model():
    """The LLM's name, from .env (ANTHROPIC_MODEL)."""
    return os.environ.get("ANTHROPIC_MODEL", "claude-haiku-5-5")


_client = None


def llm_client():
    """The Anthropic client, made on first use (so importing this needs no key).
    Tests replace this function."""
    # Imported here, not at the top: it takes seconds to load, and most commands that
    # import this module (embedding, retrieval) never call the LLM.
    import anthropic
    global _client
    if _client is None:
        _client = anthropic.Anthropic(max_retries=0, timeout=COMPLETE_TIMEOUT)
    return _client


def complete(conn, prompt, kind, schema=None, effort="low", max_tokens=4096, job_id=None,
             thinking=None):
    """Ask the LLM. Returns its answer's text or, given a JSON schema, the parsed object.

    kind: what the call is for, for the cost breakdown: extract, answer or judge.
    schema: with one, the answer is guaranteed to be JSON matching it (structured outputs).
    effort: how hard the model thinks before answering (low, medium, high); thinking
    tokens are billed as output and count towards max_tokens.
    thinking: "disabled" turns thinking off (Haiku 5.5 allows it at low to high effort):
    for copying facts out of text, where thinking costs output tokens and adds little.
    None leaves the model's default.
    """
    import anthropic  # for its error classes; loaded on first use (see llm_client)
    model = llm_model()
    price(model)
    output_config = {"effort": effort}
    if schema is not None:
        output_config["format"] = {"type": "json_schema", "schema": schema}
    started = time.monotonic()
    try:
        extra = {"thinking": {"type": thinking}} if thinking else {}
        resp = llm_client().messages.create(
            model=model, max_tokens=max_tokens, output_config=output_config,
            messages=[{"role": "user", "content": prompt}], **extra,
        )
    except anthropic.APIStatusError as e:
        raise_for_status(e.status_code, e.response.headers.get("retry-after"), e.message)
    except anthropic.APIConnectionError as e:  # includes timeouts
        raise Temporary(f"{type(e).__name__}: {e}") from e
    # Logged before the checks below: a refused or cut-off answer is still billed.
    log_call(conn, job_id, kind, model, resp.usage.input_tokens, resp.usage.output_tokens,
             started)
    if resp.stop_reason == "refusal":
        raise Permanent("the model refused")
    if resp.stop_reason == "max_tokens":
        raise Permanent(f"answer cut off at max_tokens={max_tokens}")
    text = "".join(block.text for block in resp.content if block.type == "text")
    return text if schema is None else json.loads(text)
