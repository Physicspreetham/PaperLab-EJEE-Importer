"""LLM factory tests (no network calls)."""
from __future__ import annotations

import pytest

import config
import llm


class _FakeChatOpenAI:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


def _patch(monkeypatch, **overrides):
    defaults = {
        "LLM_PROVIDER": "opencode",
        "LLM_MODEL": "opencode-model",
        "LLM_BASE_URL": "https://opencode.ai/inference/openai/v1",
        "LLM_API_KEY": "sk-test",
        "LLM_API_KEY_ENV": "OPENCODE_API_KEY",
        "LLM_USE_RESPONSES_API": False,
        "LLM_REASONING_EFFORT": "low",
        "LLM_SESSION_ID": "ses_test",
    }
    defaults.update(overrides)
    for name, value in defaults.items():
        monkeypatch.setattr(config, name, value)


def test_get_llm_builds_configured_opencode_client(monkeypatch):
    _patch(monkeypatch, LLM_USE_RESPONSES_API=True, LLM_REASONING_EFFORT="high")
    monkeypatch.setattr(llm, "ChatOpenAI", _FakeChatOpenAI)
    built = llm.get_llm()
    assert isinstance(built, _FakeChatOpenAI)
    assert built.kwargs == {
        "model_name": "opencode-model",
        "openai_api_base": "https://opencode.ai/inference/openai/v1",
        "openai_api_key": "sk-test",
        "use_responses_api": True,
        "reasoning_effort": "high",
        "temperature": 0,
        "default_headers": {"x-opencode-session": "ses_test"},
    }


def test_get_llm_openai_client_has_no_opencode_session_header(monkeypatch):
    _patch(
        monkeypatch,
        LLM_PROVIDER="openai",
        LLM_MODEL="gpt-model",
        LLM_BASE_URL="https://api.openai.com/v1",
        LLM_API_KEY_ENV="OPENAI_API_KEY",
    )
    monkeypatch.setattr(llm, "ChatOpenAI", _FakeChatOpenAI)
    built = llm.get_llm()
    assert built.kwargs["model_name"] == "gpt-model"
    assert built.kwargs["openai_api_base"] == "https://api.openai.com/v1"
    assert "default_headers" not in built.kwargs


@pytest.mark.parametrize("key", [None, "", "   ", "oc_sk_paste_your_key_here"])
def test_get_llm_rejects_missing_or_placeholder_key_without_leaking_it(
        monkeypatch, key):
    _patch(monkeypatch, LLM_API_KEY=key)
    monkeypatch.setattr(llm, "ChatOpenAI", _FakeChatOpenAI)
    with pytest.raises(RuntimeError) as excinfo:
        llm.get_llm()
    message = str(excinfo.value)
    assert "OPENCODE_API_KEY" in message
    assert "opencode" in message
    if key:
        assert key not in message


def test_get_llm_disabled_llm_reports_key_env(monkeypatch):
    _patch(
        monkeypatch,
        LLM_PROVIDER="openai",
        LLM_API_KEY=None,
        LLM_API_KEY_ENV="OPENAI_API_KEY",
    )
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        llm.get_llm()
