"""Admin Settings API: safe provider config + write-only provider keys."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import config
from backend.main import app

KEY_ENV_VARS = (
    "LLM_API_KEY", "OPENCODE_API_KEY", "OPENCODE_GO_API_KEY",
    "OPENAI_API_KEY", "OPENAI_COMPATIBLE_API_KEY", "CUSTOM_API_KEY",
    "META_API_KEY", "LLM_API_KEY_ENV",
)
OVERRIDE_ENV_VARS = (
    "LLM_PROVIDER", "LLM_MODEL", "LLM_BASE_URL", "OPENAI_BASE_URL",
    "LLM_USE_RESPONSES_API", "LLM_REASONING_EFFORT", "LLM_SESSION_ID",
)
SNAPSHOT_ATTRS = (
    "ARCHIVE_DB", "OUTPUT_BASE", "LLM_PROVIDER", "LLM_BASE_URL", "LLM_MODEL",
    "LLM_USE_RESPONSES_API", "LLM_REASONING_EFFORT", "LLM_API_KEY_ENV",
    "LLM_API_KEY", "LLM_SESSION_ID", "LLM_RETRY_MAX_ATTEMPTS",
    "LLM_RETRY_BASE_SEC", "LLM_RETRY_BUDGET_SEC", "PRICING",
    "CURRENCY_DEFAULT", "USD_TO_INR", "LLM_SOURCES", "LLM_SOURCE_ENVS",
    "LLM_API_KEY_SOURCE", "LLM_DISABLED",
)
PASSWORD = "settings-test-password"


@pytest.fixture()
def settings_client(tmp_path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "# test config\nllm:\n  provider: opencode\n"
        "  use_responses_api: false\n  reasoning_effort: low\n",
        encoding="utf-8",
    )
    env_path = tmp_path / ".env"
    snapshot = {name: getattr(config, name) for name in SNAPSHOT_ATTRS}
    with monkeypatch.context() as m:
        m.setattr(config, "CONFIG_PATH", cfg)
        m.setattr(config, "ENV_PATH", env_path)
        m.setenv("PIPELINE_CONFIG", str(cfg))
        m.setenv("PAPERLAB_ADMIN_PASSWORD", PASSWORD)
        for key in KEY_ENV_VARS:
            m.setenv(key, "")
        for key in OVERRIDE_ENV_VARS:
            m.delenv(key, raising=False)
        config.reload()
        client = TestClient(app)
        try:
            yield client, cfg, env_path
        finally:
            client.close()
            for name, value in snapshot.items():
                setattr(config, name, value)


def _login(client: TestClient) -> None:
    r = client.post("/api/auth/login", json={"password": PASSWORD})
    assert r.status_code == 204


def test_settings_routes_require_archivist_login(settings_client):
    client, _, _ = settings_client
    assert client.get("/api/settings/llm").status_code == 401
    assert client.put("/api/settings/llm", json={
        "provider": "openai", "model": "m",
        "base_url": "https://api.openai.com/v1",
    }).status_code == 401
    assert client.post("/api/settings/llm/key", json={"api_key": "sk-x"}).status_code == 401
    assert client.delete("/api/settings/llm/key").status_code == 401


def test_get_and_put_llm_settings(settings_client):
    client, cfg, _ = settings_client
    _login(client)
    r = client.get("/api/settings/llm")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["provider"] == "opencode"
    assert body["api_key_env"] == "OPENCODE_API_KEY"
    assert body["api_key_set"] is False
    assert [p["id"] for p in body["providers"]] == [
        "opencode", "opencode-go", "openai", "openai-compatible",
    ]
    assert {p["id"]: p["api_key_env"] for p in body["providers"]} == {
        "opencode": "OPENCODE_API_KEY",
        "opencode-go": "OPENCODE_GO_API_KEY",
        "openai": "OPENAI_API_KEY",
        "openai-compatible": "OPENAI_COMPATIBLE_API_KEY",
    }

    r = client.put("/api/settings/llm", json={
        "provider": "openai",
        "model": "gpt-test",
        "base_url": "https://api.openai.com/v1/",
        "use_responses_api": True,
        "reasoning_effort": "medium",
    })
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["provider"] == "openai"
    assert body["model"] == "gpt-test"
    assert body["base_url"] == "https://api.openai.com/v1"
    assert body["use_responses_api"] is True
    assert body["reasoning_effort"] == "medium"
    assert body["api_key_env"] == "OPENAI_API_KEY"
    assert body["sources"]["provider"] == "config.yaml"
    text = cfg.read_text(encoding="utf-8")
    assert "# test config" in text
    assert 'provider: "openai"' in text
    assert 'model: "gpt-test"' in text


def test_put_settings_rejects_bad_endpoint_without_changing_yaml(settings_client):
    client, cfg, _ = settings_client
    _login(client)
    before = cfg.read_text(encoding="utf-8")
    r = client.put("/api/settings/llm", json={
        "provider": "openai-compatible",
        "model": "local-model",
        "base_url": "not-a-url",
    })
    assert r.status_code == 422
    assert "Base URL" in r.json()["detail"]
    assert cfg.read_text(encoding="utf-8") == before
    r = client.put("/api/settings/llm", json={
        "provider": "openai",
        "model": "m",
        "base_url": "https://api.openai.com/v1/responses",
    })
    assert r.status_code == 422
    assert "API root" in r.json()["detail"]


def test_save_and_remove_api_key_never_echoes_or_stores_in_yaml(settings_client):
    client, cfg, env_path = settings_client
    _login(client)
    r = client.put("/api/settings/llm", json={
        "provider": "openai",
        "model": "gpt-test",
        "base_url": "https://api.openai.com/v1",
    })
    assert r.status_code == 200
    secret = "sk-live-super-secret-123"
    r = client.post("/api/settings/llm/key", json={"api_key": secret})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    assert secret not in r.text
    assert r.json()["api_key_set"] is True
    assert r.json()["api_key_usable"] is True
    assert r.json()["api_key_env"] == "OPENAI_API_KEY"
    assert r.json()["api_key_source"] == "OPENAI_API_KEY"
    assert secret not in cfg.read_text(encoding="utf-8")
    assert secret in env_path.read_text(encoding="utf-8")
    assert (env_path.stat().st_mode & 0o777) == 0o600
    # The read endpoint never returns the key either.
    r = client.get("/api/settings/llm")
    assert r.status_code == 200 and secret not in r.text

    r = client.post("/api/settings/llm/key", json={"api_key": "bad\nNEW=1"})
    assert r.status_code == 422
    assert "bad" not in r.json()["detail"] and "NEW" not in r.json()["detail"]
    assert (env_path.stat().st_mode & 0o777) == 0o600

    r = client.delete("/api/settings/llm/key")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    assert r.json()["api_key_set"] is False
    assert secret not in env_path.read_text(encoding="utf-8")
    assert "OPENAI_API_KEY=" not in env_path.read_text(encoding="utf-8")


def test_key_endpoints_report_env_override_conflict(settings_client, monkeypatch):
    client, cfg, _ = settings_client
    _login(client)
    monkeypatch.setenv("LLM_API_KEY", "sk-generic")
    r = client.post("/api/settings/llm/key", json={"api_key": "sk-provider"})
    assert r.status_code == 422
    assert "LLM_API_KEY" in r.json()["detail"]
    assert "sk-provider" not in r.text and "sk-generic" not in r.text


def test_key_endpoints_use_dedicated_open_code_go_and_compatible_vars(settings_client):
    client, cfg, env_path = settings_client
    _login(client)

    r = client.put("/api/settings/llm", json={
        "provider": "opencode-go",
        "model": "",
        "base_url": "",
    })
    assert r.status_code == 200, r.text
    assert r.json()["api_key_env"] == "OPENCODE_GO_API_KEY"

    r = client.post("/api/settings/llm/key", json={"api_key": "oc-go-secret"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["api_key_env"] == "OPENCODE_GO_API_KEY"
    assert body["api_key_source"] == "OPENCODE_GO_API_KEY"
    env_text = env_path.read_text(encoding="utf-8")
    assert "OPENCODE_GO_API_KEY=" in env_text
    assert "OPENCODE_API_KEY=" not in env_text
    assert "OPENAI_API_KEY=" not in env_text

    r = client.put("/api/settings/llm", json={
        "provider": "openai-compatible",
        "model": "gateway-model",
        "base_url": "https://gateway.example/v1",
    })
    assert r.status_code == 200, r.text
    assert r.json()["api_key_env"] == "OPENAI_COMPATIBLE_API_KEY"

    r = client.post("/api/settings/llm/key", json={"api_key": "compat-secret"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["api_key_env"] == "OPENAI_COMPATIBLE_API_KEY"
    assert body["api_key_source"] == "OPENAI_COMPATIBLE_API_KEY"
    env_text = env_path.read_text(encoding="utf-8")
    assert "OPENAI_COMPATIBLE_API_KEY=" in env_text
    assert "OPENAI_API_KEY=" not in env_text
    # The OpenCode Go key is still preserved for switching back.
    assert "OPENCODE_GO_API_KEY=" in env_text
