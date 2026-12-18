"""Config tests: yaml resolution, provider presets, precedence, env pinning."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
PINNED_KEYS = (
    "PHYSICS_ARCHIVE_DB", "PHYSICS_OUTPUT_BASE", "PIPELINE_CONFIG",
    "LLM_PROVIDER", "LLM_MODEL", "LLM_BASE_URL", "LLM_USE_RESPONSES_API",
    "LLM_REASONING_EFFORT", "LLM_API_KEY", "LLM_API_KEY_ENV",
    "LLM_SESSION_ID", "OPENCODE_API_KEY", "OPENCODE_GO_API_KEY",
    "OPENAI_API_KEY", "OPENAI_COMPATIBLE_API_KEY", "CUSTOM_API_KEY",
    "OPENAI_BASE_URL", "META_API_KEY", "LLM_RETRY_MAX_ATTEMPTS",
    "LLM_RETRY_BASE_SEC", "LLM_RETRY_BUDGET_SEC", "PRICE_INPUT",
    "PRICE_CACHE_READ", "PRICE_OUTPUT", "CURRENCY_DEFAULT", "USD_TO_INR",
    "PAPERLAB_DISABLE_LLM",
)
KEY_ENV_KEYS = (
    "LLM_API_KEY", "OPENCODE_API_KEY", "OPENCODE_GO_API_KEY",
    "OPENAI_API_KEY", "OPENAI_COMPATIBLE_API_KEY", "CUSTOM_API_KEY",
    "META_API_KEY",
)


def _load_fresh(monkeypatch, tmp_path, yaml_text=None, extra_env=None):
    """Exec a pristine copy of config.py under controlled env; restore env after.

    Uses a separate module name so sys.modules['config'] is never disturbed.
    """
    saved = dict(os.environ)
    try:
        for k in PINNED_KEYS:
            monkeypatch.delenv(k, raising=False)
        # Block secrets in the developer's root .env from leaking into tests.
        for k in KEY_ENV_KEYS:
            monkeypatch.setenv(k, "")
        for k, v in (extra_env or {}).items():
            monkeypatch.setenv(k, v)
        if yaml_text is not None:
            cfg = tmp_path / "config.yaml"
            cfg.write_text(yaml_text, encoding="utf-8")
            monkeypatch.setenv("PIPELINE_CONFIG", str(cfg))
        spec = importlib.util.spec_from_file_location(
            "config_under_test", str(ROOT / "config.py")
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        pinned = {
            "PHYSICS_ARCHIVE_DB": os.environ.get("PHYSICS_ARCHIVE_DB"),
            "PHYSICS_OUTPUT_BASE": os.environ.get("PHYSICS_OUTPUT_BASE"),
        }
        return mod, pinned
    finally:
        os.environ.clear()
        os.environ.update(saved)


def test_yaml_values_used_and_resolved_relative(tmp_path, monkeypatch):
    mod, pinned = _load_fresh(
        monkeypatch, tmp_path,
        "database_path: ./db/a.db\noutputs_dir: ./out\n",
    )
    assert mod.ARCHIVE_DB == str(tmp_path / "db" / "a.db")
    assert mod.OUTPUT_BASE == str(tmp_path / "out")
    assert pinned["PHYSICS_ARCHIVE_DB"] == mod.ARCHIVE_DB
    assert pinned["PHYSICS_OUTPUT_BASE"] == mod.OUTPUT_BASE


def test_explicit_env_beats_yaml(tmp_path, monkeypatch):
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        "database_path: ./db/a.db\noutputs_dir: ./out\n",
        extra_env={"PHYSICS_ARCHIVE_DB": "/env/override.db"},
    )
    assert mod.ARCHIVE_DB == "/env/override.db"
    assert mod.OUTPUT_BASE == str(tmp_path / "out")


def test_defaults_without_yaml(tmp_path, monkeypatch):
    mod, _ = _load_fresh(monkeypatch, tmp_path)
    assert mod.ARCHIVE_DB.endswith("physics_archive.db")
    assert mod.OUTPUT_BASE.endswith("Outputs")
    assert set(mod.as_dict()) == {
        "config_file", "database_path", "outputs_dir",
        "llm_provider", "llm_model", "llm_base_url",
        "llm_use_responses_api", "llm_reasoning_effort", "llm_api_key_env",
        "llm_api_key_set", "llm_retry_max_attempts",
        "llm_retry_base_sec", "llm_retry_budget_sec",
        "pricing", "currency_default", "usd_to_inr",
    }
    assert mod.LLM_PROVIDER == "opencode"
    assert mod.LLM_BASE_URL == "https://opencode.ai/inference/openai/v1"
    assert mod.LLM_MODEL == "deepseek-v4.1-flash"
    assert mod.LLM_API_KEY_ENV == "OPENCODE_API_KEY"
    assert mod.LLM_API_KEY is None
    assert mod.LLM_REASONING_EFFORT == "low"
    assert mod.CURRENCY_DEFAULT == "INR"
    assert mod.USD_TO_INR == 95.0


def test_currency_yaml_and_env_override(tmp_path, monkeypatch):
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        "currency:\n  default: USD\n  usd_to_inr: 80.0\n",
    )
    assert mod.CURRENCY_DEFAULT == "USD"
    assert mod.USD_TO_INR == 80.0
    mod2, _ = _load_fresh(
        monkeypatch, tmp_path,
        "currency:\n  default: USD\n  usd_to_inr: 80.0\n",
        extra_env={"CURRENCY_DEFAULT": "INR", "USD_TO_INR": "90.5"},
    )
    assert mod2.CURRENCY_DEFAULT == "INR"
    assert mod2.USD_TO_INR == 90.5


def test_explicit_missing_config_errors(tmp_path, monkeypatch):
    with pytest.raises(FileNotFoundError):
        _load_fresh(
            monkeypatch, tmp_path,
            extra_env={"PIPELINE_CONFIG": str(tmp_path / "nope.yaml")},
        )


def test_topic_primary_mode_reads_current_yaml(tmp_path, monkeypatch):
    mod, _ = _load_fresh(monkeypatch, tmp_path, "outputs_dir: ./out\n")
    assert mod.topic_primary_mode() == 1
    mod.CONFIG_PATH.write_text("topics:\n  primary_mode: 2\n", encoding="utf-8")
    assert mod.topic_primary_mode() == 2


@pytest.mark.parametrize("mode", ["3", "true", '"2"', "null"])
def test_invalid_topic_primary_mode_is_rejected(tmp_path, monkeypatch, mode):
    mod, _ = _load_fresh(monkeypatch, tmp_path, f"topics:\n  primary_mode: {mode}\n")
    with pytest.raises(ValueError, match=r"topics\.primary_mode must be 1 or 2"):
        mod.topic_primary_mode()


def test_llm_defaults_from_yaml(tmp_path, monkeypatch):
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        "database_path: ./db/a.db\noutputs_dir: ./out\n"
        "llm:\n  provider: opencode\n  model: custom-model\n"
        "  base_url: https://yaml.example/v1\n  use_responses_api: false\n",
    )
    assert mod.LLM_PROVIDER == "opencode"
    assert mod.LLM_MODEL == "custom-model"
    assert mod.LLM_BASE_URL == "https://yaml.example/v1"
    assert mod.LLM_USE_RESPONSES_API is False
    assert mod.LLM_API_KEY is None  # no key anywhere -> None, never crash


def test_llm_env_overrides_yaml(tmp_path, monkeypatch):
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        "llm:\n  provider: opencode\n  model: yaml-model\n"
        "  base_url: https://yaml.example/v1\n",
        extra_env={"LLM_MODEL": "env-model", "OPENCODE_API_KEY": "sk-test",
                   "LLM_USE_RESPONSES_API": "true",
                   "LLM_REASONING_EFFORT": "high"},
    )
    assert mod.LLM_MODEL == "env-model"
    assert mod.LLM_BASE_URL == "https://yaml.example/v1"
    assert mod.LLM_USE_RESPONSES_API is True
    assert mod.LLM_REASONING_EFFORT == "high"
    assert mod.LLM_API_KEY == "sk-test"


def test_openai_provider_preset(tmp_path, monkeypatch):
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            "LLM_PROVIDER": "openai",
            "OPENAI_API_KEY": "sk-openai",
            "OPENCODE_API_KEY": "sk-opencode",
        },
    )
    assert mod.LLM_PROVIDER == "openai"
    assert mod.LLM_BASE_URL == "https://api.openai.com/v1"
    assert mod.LLM_MODEL == "gpt-5.4-mini"
    assert mod.LLM_API_KEY_ENV == "OPENAI_API_KEY"
    assert mod.LLM_API_KEY == "sk-openai"


def test_local_meta_key_is_not_assumed_for_opencode(tmp_path, monkeypatch):
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={"META_API_KEY": "sk-meta-only"},
    )
    assert mod.LLM_PROVIDER == "opencode"
    assert mod.LLM_API_KEY is None
    assert mod.as_dict()["llm_api_key_set"] is False


def test_provider_keys_do_not_cross_leak(tmp_path, monkeypatch):
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            "LLM_PROVIDER": "openai",
            "OPENCODE_API_KEY": "sk-opencode",
        },
    )
    assert mod.LLM_API_KEY is None
    mod2, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            "LLM_PROVIDER": "opencode",
            "OPENAI_API_KEY": "sk-openai",
        },
    )
    assert mod2.LLM_API_KEY is None


def test_generic_llm_api_key_overrides_provider_key(tmp_path, monkeypatch):
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            "LLM_PROVIDER": "opencode",
            "OPENCODE_API_KEY": "sk-provider",
            "LLM_API_KEY": "sk-generic",
        },
    )
    assert mod.LLM_API_KEY == "sk-generic"
    # An empty generic override falls back to the provider key.
    mod2, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            "LLM_PROVIDER": "opencode",
            "OPENCODE_API_KEY": "sk-provider",
            "LLM_API_KEY": "",
        },
    )
    assert mod2.LLM_API_KEY == "sk-provider"


def test_explicit_openai_endpoint_with_default_provider_uses_openai_key(
        tmp_path, monkeypatch):
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            "LLM_BASE_URL": "https://api.openai.com/v1",
            "LLM_MODEL": "gpt-test",
            "OPENAI_API_KEY": "sk-openai",
        },
    )
    assert mod.LLM_PROVIDER == "opencode"
    assert mod.LLM_BASE_URL == "https://api.openai.com/v1"
    assert mod.LLM_MODEL == "gpt-test"
    assert mod.LLM_API_KEY == "sk-openai"


def test_openai_compatible_requires_endpoint_and_model(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="llm.base_url is required"):
        _load_fresh(
            monkeypatch, tmp_path,
            extra_env={"LLM_PROVIDER": "openai-compatible",
                       "LLM_MODEL": "local-model"},
        )
    with pytest.raises(ValueError, match="llm.model is required"):
        _load_fresh(
            monkeypatch, tmp_path,
            extra_env={"LLM_PROVIDER": "custom",
                       "LLM_BASE_URL": "http://127.0.0.1:11434/v1"},
        )
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            "LLM_PROVIDER": "custom",
            "LLM_BASE_URL": "http://127.0.0.1:11434/v1/",
            "LLM_MODEL": "local-model",
            "OPENAI_API_KEY": "sk-local",
        },
    )
    assert mod.LLM_PROVIDER == "openai-compatible"
    assert mod.LLM_BASE_URL == "http://127.0.0.1:11434/v1"
    assert mod.LLM_MODEL == "local-model"
    assert mod.LLM_API_KEY_ENV == "OPENAI_COMPATIBLE_API_KEY"
    assert mod.LLM_API_KEY == "sk-local"
    assert mod.LLM_API_KEY_SOURCE == "OPENAI_API_KEY"


def test_opencode_go_uses_dedicated_key_env_with_legacy_fallback(
        tmp_path, monkeypatch):
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            "LLM_PROVIDER": "opencode-go",
            "OPENCODE_GO_API_KEY": "sk-go",
            "OPENCODE_API_KEY": "sk-legacy",
        },
    )
    assert mod.LLM_API_KEY_ENV == "OPENCODE_GO_API_KEY"
    assert mod.LLM_API_KEY == "sk-go"
    assert mod.LLM_API_KEY_SOURCE == "OPENCODE_GO_API_KEY"
    legacy, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            "LLM_PROVIDER": "opencode-go",
            "OPENCODE_API_KEY": "sk-legacy",
        },
    )
    assert legacy.LLM_API_KEY_ENV == "OPENCODE_GO_API_KEY"
    assert legacy.LLM_API_KEY == "sk-legacy"
    assert legacy.LLM_API_KEY_SOURCE == "OPENCODE_API_KEY"


def test_openai_compatible_dedicated_key_and_fallback_order(
        tmp_path, monkeypatch):
    base_env = {
        "LLM_PROVIDER": "openai-compatible",
        "LLM_BASE_URL": "https://gateway.example/v1",
        "LLM_MODEL": "gateway-model",
    }
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            **base_env,
            "OPENAI_COMPATIBLE_API_KEY": "sk-compatible",
            "CUSTOM_API_KEY": "sk-custom",
            "OPENAI_API_KEY": "sk-openai",
        },
    )
    assert mod.LLM_API_KEY_ENV == "OPENAI_COMPATIBLE_API_KEY"
    assert mod.LLM_API_KEY == "sk-compatible"
    assert mod.LLM_API_KEY_SOURCE == "OPENAI_COMPATIBLE_API_KEY"

    custom, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            **base_env,
            "CUSTOM_API_KEY": "sk-custom",
            "OPENAI_API_KEY": "sk-openai",
        },
    )
    assert custom.LLM_API_KEY == "sk-custom"
    assert custom.LLM_API_KEY_SOURCE == "CUSTOM_API_KEY"

    generic, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            **base_env,
            "CUSTOM_API_KEY": "sk-custom",
            "LLM_API_KEY": "sk-generic",
        },
    )
    assert generic.LLM_API_KEY == "sk-generic"
    assert generic.LLM_API_KEY_SOURCE == "LLM_API_KEY"


def test_named_custom_provider_uses_its_own_key_env(tmp_path, monkeypatch):
    base_env = {
        "LLM_PROVIDER": "groq",
        "LLM_BASE_URL": "https://api.groq.com/openai/v1",
        "LLM_MODEL": "some-model",
    }
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            **base_env,
            "GROQ_API_KEY": "gsk-test",
            "CUSTOM_API_KEY": "sk-custom",
            "OPENAI_API_KEY": "sk-openai",
        },
    )
    assert mod.LLM_PROVIDER == "groq"
    assert mod.LLM_API_KEY_ENV == "GROQ_API_KEY"
    assert mod.LLM_API_KEY == "gsk-test"
    fallback, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            **base_env,
            "CUSTOM_API_KEY": "sk-custom",
            "OPENAI_API_KEY": "sk-openai",
        },
    )
    assert fallback.LLM_API_KEY_ENV == "GROQ_API_KEY"
    assert fallback.LLM_API_KEY == "sk-custom"
    assert fallback.LLM_API_KEY_SOURCE == "CUSTOM_API_KEY"


def test_openai_base_url_env_and_llm_base_url_precedence(tmp_path, monkeypatch):
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={"LLM_PROVIDER": "openai",
                   "OPENAI_BASE_URL": "https://proxy.example/v1"},
    )
    assert mod.LLM_BASE_URL == "https://proxy.example/v1"
    mod2, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={"LLM_PROVIDER": "openai",
                   "OPENAI_BASE_URL": "https://proxy.example/v1",
                   "LLM_BASE_URL": "https://llm-override.example/v1"},
    )
    assert mod2.LLM_BASE_URL == "https://llm-override.example/v1"


def test_opencode_provider_aliases_and_model_prefix(tmp_path, monkeypatch):
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            "LLM_PROVIDER": "opencode-go",
            "LLM_MODEL": "opencode-go/some-model",
        },
    )
    assert mod.LLM_BASE_URL == "https://opencode.ai/inference/go/openai/v1"
    assert mod.LLM_MODEL == "some-model"
    mod2, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={"LLM_PROVIDER": "opencode-zen"},
    )
    assert mod2.LLM_PROVIDER == "opencode"
    assert mod2.LLM_BASE_URL == "https://opencode.ai/inference/openai/v1"


def test_as_dict_never_leaks_key(tmp_path, monkeypatch):
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={"OPENCODE_API_KEY": "sk-super-secret"},
    )
    dumped = str(mod.as_dict())
    assert "sk-super-secret" not in dumped
    assert mod.as_dict()["llm_api_key_set"] is True
    assert mod.as_dict()["llm_api_key_env"] == "OPENCODE_API_KEY"


def test_paperlab_disable_llm_hides_all_keys(tmp_path, monkeypatch):
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        extra_env={
            "OPENCODE_API_KEY": "sk-super-secret",
            "LLM_API_KEY": "sk-generic-secret",
            "PAPERLAB_DISABLE_LLM": "1",
        },
    )
    assert mod.LLM_API_KEY is None
    assert mod.as_dict()["llm_api_key_set"] is False


def test_retry_defaults_and_overrides(tmp_path, monkeypatch):
    mod, _ = _load_fresh(monkeypatch, tmp_path)
    assert (mod.LLM_RETRY_MAX_ATTEMPTS, mod.LLM_RETRY_BASE_SEC,
            mod.LLM_RETRY_BUDGET_SEC) == (8, 2.0, 300.0)
    mod2, _ = _load_fresh(
        monkeypatch, tmp_path,
        "llm:\n  retry_max_attempts: 3\n  retry_base_sec: 0.5\n"
        "  retry_budget_sec: 60.0\n",
        extra_env={"LLM_RETRY_MAX_ATTEMPTS": "5"},
    )
    assert mod2.LLM_RETRY_MAX_ATTEMPTS == 5  # env beats yaml
    assert mod2.LLM_RETRY_BASE_SEC == 0.5
    assert mod2.LLM_RETRY_BUDGET_SEC == 60.0


def test_save_llm_settings_updates_yaml_and_reloads(tmp_path, monkeypatch):
    for k in KEY_ENV_KEYS:
        monkeypatch.setenv(k, "")
    yaml_text = (
        "# top comment\n"
        "llm:\n"
        "  provider: opencode\n"
        "  # keep this comment\n"
        "  use_responses_api: false\n"
        "  reasoning_effort: low\n"
        "topics:\n"
        "  primary_mode: 2\n"
    )
    mod, _ = _load_fresh(monkeypatch, tmp_path, yaml_text)
    status = mod.save_llm_settings(
        provider="openai",
        model="gpt-test",
        base_url="https://api.openai.com/v1/",
        use_responses_api=True,
        reasoning_effort="high",
    )
    assert status["provider"] == "openai"
    assert status["model"] == "gpt-test"
    assert status["base_url"] == "https://api.openai.com/v1"
    assert status["use_responses_api"] is True
    assert status["reasoning_effort"] == "high"
    assert status["api_key_env"] == "OPENAI_API_KEY"
    assert status["sources"]["provider"] == "config.yaml"
    assert mod.LLM_PROVIDER == "openai"
    assert mod.LLM_MODEL == "gpt-test"
    saved = (tmp_path / "config.yaml").read_text(encoding="utf-8")
    assert "# top comment" in saved
    assert "# keep this comment" in saved
    assert "primary_mode: 2" in saved
    assert "provider: \"openai\"" in saved
    assert "model: \"gpt-test\"" in saved
    assert "base_url: \"https://api.openai.com/v1\"" in saved
    assert "use_responses_api: true" in saved
    assert "reasoning_effort: \"high\"" in saved
    assert mod.topic_primary_mode() == 2


def test_save_llm_settings_uses_preset_defaults_and_rejects_bad_input(
        tmp_path, monkeypatch):
    for k in KEY_ENV_KEYS:
        monkeypatch.setenv(k, "")
    mod, _ = _load_fresh(monkeypatch, tmp_path, "llm:\n  provider: openai\n")
    status = mod.save_llm_settings(
        provider="opencode", model="", base_url="",
        use_responses_api=False, reasoning_effort="",
    )
    assert status["provider"] == "opencode"
    assert status["model"] == "deepseek-v4.1-flash"
    assert status["base_url"] == "https://opencode.ai/inference/openai/v1"
    assert status["reasoning_effort"] is None
    with pytest.raises(ValueError, match="Base URL"):
        mod.save_llm_settings(
            provider="openai-compatible", model="m", base_url="",
            use_responses_api=False, reasoning_effort=None,
        )
    with pytest.raises(ValueError, match="Base URL must start"):
        mod.save_llm_settings(
            provider="openai-compatible", model="m", base_url="ftp://x/v1",
            use_responses_api=False, reasoning_effort=None,
        )
    with pytest.raises(ValueError, match="must not contain credentials"):
        mod.save_llm_settings(
            provider="openai-compatible", model="m",
            base_url="https://user:pass@example.test/v1",
            use_responses_api=False, reasoning_effort=None,
        )
    with pytest.raises(ValueError, match="API root"):
        mod.save_llm_settings(
            provider="openai-compatible", model="m",
            base_url="https://example.test/v1/chat/completions",
            use_responses_api=False, reasoning_effort=None,
        )
    with pytest.raises(ValueError, match="Model"):
        mod.save_llm_settings(
            provider="openai-compatible", model="", base_url="http://127.0.0.1:1/v1",
            use_responses_api=False, reasoning_effort=None,
        )
    with pytest.raises(ValueError, match="Reasoning effort"):
        mod.save_llm_settings(
            provider="openai", model="m", base_url="https://api.openai.com/v1",
            use_responses_api=False, reasoning_effort="turbo",
        )


def test_set_and_clear_api_key_stay_in_dotenv(tmp_path, monkeypatch):
    for k in KEY_ENV_KEYS:
        monkeypatch.setenv(k, "")
    mod, _ = _load_fresh(
        monkeypatch, tmp_path, "llm:\n  provider: openai\n",
    )
    env_path = tmp_path / ".env"
    env_path.write_text(
        "# existing comment\n"
        "PAPERLAB_ADMIN_PASSWORD=keep-me\n"
        "OPENAI_API_KEY=sk-old\n",
        encoding="utf-8",
    )
    secret = "sk-new-super-secret"
    status = mod.set_api_key(secret)
    assert "sk-new-super-secret" not in str(status)
    assert "sk-new-super-secret" not in str(mod.as_dict())
    assert "sk-new-super-secret" not in (tmp_path / "config.yaml").read_text()
    dotenv_text = env_path.read_text(encoding="utf-8")
    assert secret in dotenv_text
    assert "# existing comment" in dotenv_text
    assert "PAPERLAB_ADMIN_PASSWORD=keep-me" in dotenv_text
    assert "sk-old" not in dotenv_text
    assert (env_path.stat().st_mode & 0o777) == 0o600
    assert mod.LLM_API_KEY == secret
    assert status["api_key_set"] is True
    assert status["api_key_usable"] is True
    assert status["api_key_source"] == "OPENAI_API_KEY"
    # A malformed key is rejected without echoing it.
    with pytest.raises(ValueError) as excinfo:
        mod.set_api_key("secret\nINJECTED=1")
    assert "INJECTED" not in str(excinfo.value)
    assert "INJECTED" not in env_path.read_text(encoding="utf-8")
    cleared = mod.clear_api_key()
    assert mod.LLM_API_KEY is None
    assert cleared["api_key_set"] is False
    assert "OPENAI_API_KEY=" not in env_path.read_text(encoding="utf-8")
    assert "PAPERLAB_ADMIN_PASSWORD=keep-me" in env_path.read_text(encoding="utf-8")


def test_generic_llm_key_override_blocks_provider_key_gui(tmp_path, monkeypatch):
    for k in KEY_ENV_KEYS:
        monkeypatch.setenv(k, "")
    mod, _ = _load_fresh(monkeypatch, tmp_path, "llm:\n  provider: openai\n")
    monkeypatch.setenv("LLM_API_KEY", "sk-generic")
    with pytest.raises(ValueError, match="LLM_API_KEY"):
        mod.set_api_key("sk-provider")
    assert not (tmp_path / ".env").exists()


def test_llm_status_reports_env_override_sources(tmp_path, monkeypatch):
    for k in KEY_ENV_KEYS:
        monkeypatch.setenv(k, "")
    mod, _ = _load_fresh(
        monkeypatch, tmp_path,
        "llm:\n  provider: openai\n  model: yaml-model\n",
        extra_env={"LLM_MODEL": "env-model"},
    )
    status = mod.llm_settings_status()
    assert status["provider"] == "openai"
    assert status["model"] == "env-model"
    assert status["sources"]["model"] == "environment"
    assert status["env_overrides"]["model"] == "LLM_MODEL"
    assert all("sk-" not in str(p) for p in status["providers"])


def test_set_api_key_keeps_dollar_braces_literal(tmp_path, monkeypatch):
    for k in KEY_ENV_KEYS:
        monkeypatch.setenv(k, "")
    mod, _ = _load_fresh(
        monkeypatch, tmp_path, "llm:\n  provider: openai\n",
    )
    secret = "sk-${HOME}-literal-$TOKEN"
    mod.set_api_key(secret)
    assert mod.LLM_API_KEY == secret
    # A later reload re-reads .env without expanding ${...}.
    mod.reload()
    assert mod.LLM_API_KEY == secret
    assert secret not in str(mod.as_dict())
    assert secret not in (tmp_path / "config.yaml").read_text(encoding="utf-8")
