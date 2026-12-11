"""Tests for the model calls (scraper/models.py), with fake providers: no network, no keys."""
from decimal import Decimal
from types import SimpleNamespace

import anthropic
import httpx2
import pytest
import requests

from scraper import models
from scraper.models import Permanent, RateLimited, Temporary


@pytest.fixture(autouse=True)
def default_models(monkeypatch):
    """The default model names, whatever .env says."""
    monkeypatch.delenv("VOYAGE_MODEL", raising=False)
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)


def calls(conn):
    return conn.execute("SELECT job_id, kind, model, tokens_in, tokens_out, cost_usd,"
                        " duration_ms IS NOT NULL FROM model_calls").fetchall()


# --- Voyage ---

def voyage_answer(status=200, data=(), tokens=0, headers=None):
    """What voyage_post returns: a requests response, as far as embed() reads it."""
    return SimpleNamespace(
        status_code=status, headers=headers or {}, text="error text",
        json=lambda: {"data": list(data), "usage": {"total_tokens": tokens}},
    )


def test_embed_sends_the_input_type_returns_vectors_in_order_and_logs_the_cost(conn, monkeypatch):
    sent = []

    def fake_post(body):
        sent.append(body)
        # Voyage numbers each vector; don't rely on the list order.
        return voyage_answer(data=[{"index": 1, "embedding": [0.2]},
                                   {"index": 0, "embedding": [0.1]}], tokens=1000)

    monkeypatch.setattr(models, "voyage_post", fake_post)
    assert models.embed(conn, ["first", "second"], "document") == [[0.1], [0.2]]
    assert sent == [{"input": ["first", "second"], "model": "voyage-4",
                     "input_type": "document", "truncation": False}]
    assert calls(conn) == [(None, "embed", "voyage-4", 1000, 0, Decimal("0.000060"), True)]

    models.embed(conn, ["a question"], "query")
    assert calls(conn)[1][1] == "embed_query"


@pytest.mark.parametrize("status, error", [(429, RateLimited), (503, Temporary), (400, Permanent)])
def test_a_voyage_error_status_becomes_the_matching_exception(conn, monkeypatch, status, error):
    monkeypatch.setattr(models, "voyage_post", lambda body: voyage_answer(status))
    with pytest.raises(error):
        models.embed(conn, ["text"], "document")
    assert calls(conn) == []  # a refused request isn't billed


def test_no_connection_to_voyage_is_temporary(conn, monkeypatch):
    def no_connection(body):
        raise requests.ConnectionError("Name or service not known")

    monkeypatch.setattr(models, "voyage_post", no_connection)
    with pytest.raises(Temporary):
        models.embed(conn, ["text"], "document")


def test_a_model_without_a_price_is_refused_before_any_call(conn, monkeypatch):
    monkeypatch.setenv("VOYAGE_MODEL", "voyage-99")
    monkeypatch.setattr(models, "voyage_post", lambda body: pytest.fail("called the provider"))
    with pytest.raises(Permanent, match="no price for model voyage-99"):
        models.embed(conn, ["text"], "document")


# --- Anthropic ---

class FakeClaude:
    """Stands in for anthropic.Anthropic(): records each request, gives a set answer."""

    def __init__(self, text="", stop_reason="end_turn", error=None):
        self.sent = []
        self.answer = SimpleNamespace(
            stop_reason=stop_reason,
            usage=SimpleNamespace(input_tokens=2000, output_tokens=500),
            # A thinking block comes first; only the text block is the answer.
            content=[SimpleNamespace(type="thinking", thinking=""),
                     SimpleNamespace(type="text", text=text)],
        )
        self.error = error
        self.messages = self

    def create(self, **request):
        self.sent.append(request)
        if self.error:
            raise self.error
        return self.answer


def test_complete_can_turn_thinking_off_and_leaves_the_default_otherwise(conn, monkeypatch):
    claude = FakeClaude(text='{"edges": []}')
    monkeypatch.setattr(models, "llm_client", lambda: claude)
    models.complete(conn, "Extract.", "extract", {"type": "object"}, thinking="disabled")
    models.complete(conn, "Answer.", "answer", {"type": "object"})
    off, default = claude.sent
    assert off["thinking"] == {"type": "disabled"}
    assert "thinking" not in default  # answers keep the model's default


def status_error(status, headers=None):
    """The exception the Anthropic SDK raises for an HTTP error status."""
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx2.Response(status, headers=headers, request=request)
    return anthropic.APIStatusError(f"error {status}", response=response, body=None)


def test_complete_with_a_schema_returns_the_parsed_object_and_logs_the_cost(conn, monkeypatch):
    claude = FakeClaude(text='{"entities": ["lemon"]}')
    monkeypatch.setattr(models, "llm_client", lambda: claude)
    schema = {"type": "object", "properties": {"entities": {"type": "array"}}}

    assert models.complete(conn, "Find the entities.", "extract", schema) == {"entities": ["lemon"]}
    [request] = claude.sent
    assert request["model"] == "claude-haiku-5-5"
    assert request["output_config"] == {"effort": "low",
                                        "format": {"type": "json_schema", "schema": schema}}
    assert request["messages"] == [{"role": "user", "content": "Find the entities."}]
    # 2,000 in at $0.10/M + 500 out at $0.50/M
    assert calls(conn) == [(None, "extract", "claude-haiku-5-5", 2000, 500,
                            Decimal("0.000450"), True)]


@pytest.mark.parametrize("error, expected", [
    (status_error(529), RateLimited),  # overloaded
    (status_error(500), Temporary),
    (status_error(401), Permanent),  # bad key
    (anthropic.APITimeoutError(request=httpx2.Request("POST", "https://x")), Temporary),
])
def test_an_anthropic_error_becomes_the_matching_exception(conn, monkeypatch, error, expected):
    monkeypatch.setattr(models, "llm_client", lambda: FakeClaude(error=error))
    with pytest.raises(expected):
        models.complete(conn, "Hi", "answer")


def test_an_anthropic_rate_limit_passes_on_how_long_to_wait(conn, monkeypatch):
    error = status_error(429, {"retry-after": "30"})
    monkeypatch.setattr(models, "llm_client", lambda: FakeClaude(error=error))
    with pytest.raises(RateLimited) as raised:
        models.complete(conn, "Hi", "answer")
    assert raised.value.retry_after == "30"


@pytest.mark.parametrize("stop_reason, message", [
    ("refusal", "the model refused"), ("max_tokens", "answer cut off at max_tokens=4096")])
def test_a_refused_or_cut_off_answer_is_permanent_but_still_logged(
        conn, monkeypatch, stop_reason, message):
    monkeypatch.setattr(models, "llm_client", lambda: FakeClaude(stop_reason=stop_reason))
    with pytest.raises(Permanent, match=message):
        models.complete(conn, "Hi", "answer")
    assert len(calls(conn)) == 1  # billed all the same
