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


def test_gemini_client_refuses_without_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY is not set"):
        GeminiClient()
