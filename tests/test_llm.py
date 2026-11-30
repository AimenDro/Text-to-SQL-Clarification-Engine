"""Tests for the LLM layer: the offline stub and the Gemini guard rails."""

import pytest

from clarifysql import FakeLLMClient, GeminiClient, QueryPlan


def _plan():
    return QueryPlan(table="customers", metric="count", column="id")


def test_stub_returns_canned_plan():
    stub = FakeLLMClient({"how many customers?": _plan()})
    assert stub.plan("How many customers?") == _plan()


def test_stub_lookup_is_case_insensitive():
    stub = FakeLLMClient({"HOW MANY CUSTOMERS?": _plan()})
    assert stub.plan("how many customers?") == _plan()


def test_stub_raises_for_unknown_question():
    stub = FakeLLMClient({})
    with pytest.raises(KeyError):
        stub.plan("Something nobody prepared for")


def test_stub_normalises_punctuation_and_whitespace():
    # REGRESSION: "Show me last month's best customer" (no trailing period)
    # raised a raw KeyError instead of answering. Punctuation, case and
    # extra whitespace must not matter for the offline lookup.
    stub = FakeLLMClient({"Show me last month's best customer.": _plan()})
    assert stub.plan("Show me last month's best customer") == _plan()
    assert stub.plan("  SHOW   ME last month's best customer!  ") == _plan()
    assert stub.plan("Show me last month's best customer?") == _plan()


def test_stub_known_questions_lists_originals():
    stub = FakeLLMClient(
        {"How many customers?": _plan(), "Who are our top customers?": _plan()}
    )
    assert stub.known_questions() == [
        "How many customers?",
        "Who are our top customers?",
    ]


def test_gemini_client_refuses_without_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY is not set"):
        GeminiClient()


def test_gemini_empty_response_is_a_value_error(monkeypatch):
    # REGRESSION: when Gemini returns no text at all (blocked / empty
    # response), plan() raised a raw TypeError from json.loads(None)
    # instead of the ValueError every other bad reply gets.
    from unittest.mock import MagicMock

    client = GeminiClient(api_key="dummy-key")
    fake_response = MagicMock()
    fake_response.text = None
    client._client.models.generate_content = MagicMock(
        return_value=fake_response
    )
    with pytest.raises(ValueError, match="empty response"):
        client.plan("How many customers are from Lahore?")


def test_gemini_api_error_becomes_clean_llm_error():
    # REGRESSION: a live 503 "high demand" crashed the CLI with a raw
    # traceback. plan() must raise LLMError carrying the status code
    # and the model name, not the raw google-genai exception.
    from unittest.mock import MagicMock

    from google.genai import errors as genai_errors

    from clarifysql import LLMError

    client = GeminiClient(api_key="dummy-key", model="gemini-3.6-flash")
    client._client.models.generate_content = MagicMock(
        side_effect=genai_errors.ServerError(
            503,
            {"error": {"code": 503, "message": "This model is currently experiencing high demand.", "status": "UNAVAILABLE"}},
            None,
        )
    )
    with pytest.raises(LLMError) as excinfo:
        client.plan("How many customers are from Lahore?")
    assert "503" in str(excinfo.value)
    assert "gemini-3.6-flash" in str(excinfo.value)
    assert "Traceback" not in str(excinfo.value)


def test_gemini_null_agg_is_accepted():
    # REGRESSION: for "How many new customers signed up last month?"
    # Gemini returned agg: null and plan() crashed with a raw
    # ValidationError traceback. agg is now nullable, so the plan is
    # accepted.
    from unittest.mock import MagicMock

    client = GeminiClient(api_key="dummy-key")
    fake_response = MagicMock()
    fake_response.text = (
        '{"table": "customers", "metric": "count", "column": "id", '
        '"agg": null, "filters": [{"field": "signup_date", "op": "between", '
        '"value": ["2026-10-01", "2026-10-31"]}]}'
    )
    client._client.models.generate_content = MagicMock(
        return_value=fake_response
    )
    plan = client.plan("How many new customers signed up last month?")
    assert plan.metric == "count" and plan.agg is None


def test_gemini_invalid_plan_is_a_value_error():
    # A plan that is still invalid after parsing (here: an unknown
    # metric) must raise ValueError, not a raw ValidationError.
    from unittest.mock import MagicMock

    client = GeminiClient(api_key="dummy-key")
    fake_response = MagicMock()
    fake_response.text = (
        '{"table": "customers", "metric": "median", "column": "id"}'
    )
    client._client.models.generate_content = MagicMock(
        return_value=fake_response
    )
    with pytest.raises(ValueError, match="invalid plan"):
        client.plan("How many customers are from Lahore?")
