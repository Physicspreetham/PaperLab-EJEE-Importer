"""Central pipeline configuration.

Import this module FIRST in every entry point (before ``database``,
``directory_manager``, or any tool module)::

    import config  # noqa: F401 -- pins env as a side effect
    import database
    import tools_indexer

Importing ``config`` resolves ``config.yaml`` (plus ``.env`` next to it for
secrets) and pins ``PHYSICS_ARCHIVE_DB`` / ``PHYSICS_OUTPUT_BASE`` in
``os.environ`` (without overriding explicitly set variables), so all
subsequently imported modules bind to the same database file and Outputs
tree.

Precedence: explicit env vars > ``config.yaml`` (+ ``.env`` for secrets) >
provider preset defaults. API keys live ONLY in the environment (``.env``
file or real env) -- they are never written to yaml and never logged.

LLM providers are OpenAI-compatible presets:

* ``opencode`` (default): https://opencode.ai/inference/openai/v1
* ``opencode-go``: https://opencode.ai/inference/go/openai/v1
* ``openai``: https://api.openai.com/v1
* ``openai-compatible`` (aliases ``custom``/``compatible``): requires an
  explicit base URL and model, e.g. for a local server or another vendor.

API key env vars are provider-specific:
``OPENCODE_API_KEY``, ``OPENCODE_GO_API_KEY``, ``OPENAI_API_KEY``,
``OPENAI_COMPATIBLE_API_KEY``. Any other provider name is treated as a
custom OpenAI-compatible endpoint: set ``LLM_BASE_URL`` and ``LLM_MODEL``,
and use ``LLM_API_KEY``, ``<PROVIDER>_API_KEY`` (for example
``GROQ_API_KEY``), ``CUSTOM_API_KEY``, or ``OPENAI_API_KEY``.
"""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlparse

import yaml
from dotenv import load_dotenv

CONFIG_PATH = Path(os.environ.get("PIPELINE_CONFIG", Path(__file__).parent / "config.yaml"))
ENV_PATH = CONFIG_PATH.parent / ".env"

# Load secrets first so yaml/env resolution below can see them. Keep values
# literal (no ${VAR} interpolation) so API keys containing "$" round-trip.
load_dotenv(ENV_PATH, interpolate=False)

_DEFAULTS = {
    "database_path": "./physics_archive.db",
    "outputs_dir": "./Outputs",
    "llm": {
        "provider": "opencode",
        "use_responses_api": False,
        "reasoning_effort": "low",
        "retry_max_attempts": 8,
        "retry_base_sec": 2.0,
        "retry_budget_sec": 300.0,
    },
    "pricing": {
        "input_per_mtok": 0.10,
        "cache_read_per_mtok": 0.002,
        "output_per_mtok": 0.20,
    },
    "currency": {
        "default": "INR",
        "usd_to_inr": 95.0,
    },
}

# Built-in OpenAI-compatible provider presets. Only non-secret defaults live
# here; credentials always come from the environment.
LLM_PROVIDER_PRESETS = {
    "opencode": {
        "base_url": "https://opencode.ai/inference/openai/v1",
        "model": "deepseek-v4.1-flash",
        "api_key_env": "OPENCODE_API_KEY",
    },
    "opencode-go": {
        "base_url": "https://opencode.ai/inference/go/openai/v1",
        "model": "deepseek-v4.1-flash",
        "api_key_env": "OPENCODE_GO_API_KEY",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-5.4-mini",
        "api_key_env": "OPENAI_API_KEY",
    },
    "openai-compatible": {
        "base_url": None,
        "model": None,
        "api_key_env": "OPENAI_COMPATIBLE_API_KEY",
    },
}

# Older/shared variable names still work as fallbacks when the dedicated
# provider variable is empty. Dedicated variables always win.
_LLM_KEY_FALLBACKS = {
    "opencode-go": ("OPENCODE_API_KEY",),
    "openai-compatible": ("CUSTOM_API_KEY", "OPENAI_API_KEY"),
}
_CUSTOM_KEY_FALLBACKS = ("CUSTOM_API_KEY", "OPENAI_API_KEY")

_PROVIDER_METADATA = {
    "opencode": {
        "label": "OpenCode",
        "description": "OpenCode Console API (built-in default)",
    },
    "opencode-go": {
        "label": "OpenCode Go",
        "description": "OpenCode Go subscription endpoint",
    },
    "openai": {
        "label": "OpenAI",
        "description": "OpenAI v1 API",
    },
    "openai-compatible": {
        "label": "OpenAI-compatible",
        "description": "Any OpenAI v1 endpoint; requires a base URL and model",
    },
}

_LLM_PROVIDER_ALIASES = {
    "opencode-zen": "opencode",
    "opencode-console": "opencode",
    "compatible": "openai-compatible",
    "custom": "openai-compatible",
}

PLACEHOLDER_MARKERS = (
    "paste-your-key", "paste_your_key", "your-key-here", "your_key_here",
)

_REASONING_EFFORTS = {"minimal", "low", "medium", "high", "xhigh"}
_PROVIDER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
_LOCK = threading.RLock()


def is_usable_api_key(key: str | None) -> bool:
    """True when *key* is present and not an example placeholder."""
    if not key or not key.strip():
        return False
    lowered = key.strip().lower()
    return not any(marker in lowered for marker in PLACEHOLDER_MARKERS)


def _load_yaml(path: Path) -> dict:
    if not path.exists():
        if os.environ.get("PIPELINE_CONFIG"):
            raise FileNotFoundError(f"Pipeline config not found: {path}")
        return {}
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Pipeline config must be a mapping: {path}")
    return data


def _env_text(name: str) -> str | None:
    """Non-empty stripped env value, or None (empty vars mean 'unset')."""
    value = os.environ.get(name)
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _yaml_text(value) -> str | None:
    if value is None:
        return None
    value = str(value).strip()
    return value or None


def _as_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _env_flag(name: str) -> bool:
    return _as_bool(os.environ.get(name, ""))


def topic_primary_mode() -> int:
    """Read the ranking mode at the start of a Node 3 run."""
    topics = _load_yaml(CONFIG_PATH).get("topics")
    if topics is None:
        return 1
    if not isinstance(topics, dict):
        raise ValueError("topics must be a mapping in the pipeline config")
    mode = topics.get("primary_mode", 1)
    if type(mode) is not int or mode not in (1, 2):
        raise ValueError("topics.primary_mode must be 1 or 2 in the pipeline config")
    return mode


def _resolve(raw: str) -> str:
    p = Path(raw)
    if not p.is_absolute():
        p = CONFIG_PATH.parent / p
    return str(p)


def _env_or_yaml_text(env_name: str, yaml_value) -> tuple[str | None, str, str | None]:
    """Resolve one scalar with source metadata: (value, source, env var)."""
    env = _env_text(env_name)
    if env:
        return env, "environment", env_name
    yam = _yaml_text(yaml_value)
    if yam:
        return yam, "config.yaml", None
    return None, "default", None


def _normalize_provider(raw: str) -> str:
    provider = raw.strip().lower().replace("_", "-")
    return _LLM_PROVIDER_ALIASES.get(provider, provider)


def _resolve_all() -> dict:
    cfg = _load_yaml(CONFIG_PATH)
    raw = {**_DEFAULTS, **cfg}
    raw_llm = raw.get("llm") or {}
    if not isinstance(raw_llm, dict):
        raise ValueError("llm must be a mapping in the pipeline config")
    llm = {**_DEFAULTS["llm"], **raw_llm}
    pricing_cfg = raw.get("pricing") or {}
    if not isinstance(pricing_cfg, dict):
        raise ValueError("pricing must be a mapping in the pipeline config")
    pricing = {**_DEFAULTS["pricing"], **pricing_cfg}
    currency_cfg = raw.get("currency") or {}
    if not isinstance(currency_cfg, dict):
        raise ValueError("currency must be a mapping in the pipeline config")
    currency = {**_DEFAULTS["currency"], **currency_cfg}

    archive_db = os.environ.get(
        "PHYSICS_ARCHIVE_DB", _resolve(str(raw["database_path"]))
    )
    output_base = os.environ.get(
        "PHYSICS_OUTPUT_BASE", _resolve(str(raw["outputs_dir"]))
    )

    sources: dict[str, str] = {}
    source_envs: dict[str, str] = {}

    def _record(field: str, source: str, env_name: str | None = None) -> None:
        sources[field] = source
        if env_name:
            source_envs[field] = env_name

    # Provider preset: env > config.yaml > built-in default.
    provider_raw = _env_text("LLM_PROVIDER")
    if provider_raw:
        provider = _normalize_provider(provider_raw)
        _record("provider", "environment", "LLM_PROVIDER")
    elif _yaml_text(raw_llm.get("provider")):
        provider = _normalize_provider(str(raw_llm["provider"]))
        _record("provider", "config.yaml")
    else:
        provider = "opencode"
        _record("provider", "default")

    preset = LLM_PROVIDER_PRESETS.get(provider)
    custom_provider = preset is None
    if custom_provider:
        preset = {"base_url": None, "model": None, "api_key_env": None}

    # Base URL: openai/openai-compatible also honor OPENAI_BASE_URL.
    base_env_name = None
    if provider in ("openai", "openai-compatible"):
        for candidate in ("LLM_BASE_URL", "OPENAI_BASE_URL"):
            if _env_text(candidate):
                base_env_name = candidate
                break
    elif _env_text("LLM_BASE_URL"):
        base_env_name = "LLM_BASE_URL"

    yaml_base = _yaml_text(raw_llm.get("base_url"))
    if base_env_name:
        base_url = str(_env_text(base_env_name)).strip().rstrip("/")
        _record("base_url", "environment", base_env_name)
    elif yaml_base:
        base_url = yaml_base.rstrip("/")
        _record("base_url", "config.yaml")
    elif preset.get("base_url"):
        base_url = str(preset["base_url"]).rstrip("/")
        _record("base_url", "preset")
    else:
        base_url = ""
        _record("base_url", "none")
    if not base_url:
        raise ValueError(
            f"llm.base_url is required for provider {provider!r}; "
            "set LLM_BASE_URL or llm.base_url in config.yaml"
        )

    # Model: env > config.yaml > preset default.
    model_val, model_source, model_env = _env_or_yaml_text(
        "LLM_MODEL", raw_llm.get("model")
    )
    if model_val is not None:
        model = model_val
        _record("model", model_source, model_env)
    elif preset.get("model"):
        model = str(preset["model"])
        _record("model", "preset")
    else:
        model = ""
        _record("model", "none")
    if not model:
        raise ValueError(
            f"llm.model is required for provider {provider!r}; "
            "set LLM_MODEL or llm.model in config.yaml"
        )
    # OpenCode's own config writes model IDs as opencode/<id> (or
    # opencode-go/<id>); the direct OpenAI-compatible API expects the bare ID.
    if provider in ("opencode", "opencode-go"):
        model_prefix = f"{provider}/"
        if model.startswith(model_prefix):
            model = model[len(model_prefix):]

    # Responses API flag.
    if ("LLM_USE_RESPONSES_API" in os.environ
            and os.environ.get("LLM_USE_RESPONSES_API", "").strip()):
        use_responses = _as_bool(os.environ["LLM_USE_RESPONSES_API"])
        _record("use_responses_api", "environment", "LLM_USE_RESPONSES_API")
    elif "use_responses_api" in raw_llm:
        use_responses = _as_bool(raw_llm["use_responses_api"])
        _record("use_responses_api", "config.yaml")
    else:
        use_responses = _as_bool(llm.get("use_responses_api", False))
        _record("use_responses_api", "default")

    # Reasoning effort (blank in env/yaml means omit).
    if "LLM_REASONING_EFFORT" in os.environ:
        reasoning_val = os.environ.get("LLM_REASONING_EFFORT", "").strip()
        _record("reasoning_effort", "environment", "LLM_REASONING_EFFORT")
    elif "reasoning_effort" in raw_llm:
        reasoning_val = _yaml_text(raw_llm.get("reasoning_effort")) or ""
        _record("reasoning_effort", "config.yaml")
    else:
        reasoning_val = _yaml_text(llm.get("reasoning_effort")) or ""
        _record("reasoning_effort", "default")
    reasoning_effort = reasoning_val or None

    # Credential env name: explicit env > yaml > provider convention.
    key_env_override = _env_text("LLM_API_KEY_ENV")
    yaml_key_env = _yaml_text(raw_llm.get("api_key_env"))
    if key_env_override:
        key_env = key_env_override
        _record("api_key_env", "environment", "LLM_API_KEY_ENV")
    elif yaml_key_env:
        key_env = yaml_key_env
        _record("api_key_env", "config.yaml")
    elif preset.get("api_key_env"):
        key_env = str(preset["api_key_env"])
        _record("api_key_env", "preset")
    elif custom_provider:
        key_env = (
            re.sub(r"[^A-Z0-9]+", "_", provider.upper()).strip("_") + "_API_KEY"
        )
        _record("api_key_env", "derived")
    else:
        key_env = "LLM_API_KEY"
        _record("api_key_env", "preset")

    # Credential lookup: explicit LLM_API_KEY wins; otherwise read the
    # provider's conventional env var (customisable with LLM_API_KEY_ENV /
    # llm.api_key_env). Keys are never read from yaml or included in
    # as_dict()/logs.
    key_env_names: list[str] = ["LLM_API_KEY"]
    if key_env_override or yaml_key_env:
        key_env_names.append(str(key_env_override or yaml_key_env))
    if preset.get("api_key_env"):
        key_env_names.append(str(preset["api_key_env"]))
    if custom_provider:
        key_env_names.append(key_env)
        key_env_names.extend(_CUSTOM_KEY_FALLBACKS)
    else:
        key_env_names.extend(_LLM_KEY_FALLBACKS.get(provider, ()))
        if (provider in ("opencode", "opencode-go")
                and (base_env_name or yaml_base)
                and "opencode.ai" not in base_url):
            # Default OpenCode provider pointed at another explicit endpoint:
            # accept the standard OpenAI key when no OpenCode key is present.
            key_env_names.append("OPENAI_API_KEY")

    disabled = _env_flag("PAPERLAB_DISABLE_LLM")
    api_key = None
    api_key_source = None
    if not disabled:
        for env_name in dict.fromkeys(key_env_names):
            candidate = _env_text(env_name)
            if candidate:
                api_key = candidate
                api_key_source = env_name
                break

    session_id = _env_text("LLM_SESSION_ID") or ""

    retry_max_attempts = int(
        os.environ.get("LLM_RETRY_MAX_ATTEMPTS", llm.get("retry_max_attempts", 8))
    )
    retry_base_sec = float(
        os.environ.get("LLM_RETRY_BASE_SEC", llm.get("retry_base_sec", 2.0))
    )
    retry_budget_sec = float(
        os.environ.get("LLM_RETRY_BUDGET_SEC", llm.get("retry_budget_sec", 300.0))
    )

    return {
        "ARCHIVE_DB": archive_db,
        "OUTPUT_BASE": output_base,
        "LLM_PROVIDER": provider,
        "LLM_BASE_URL": base_url,
        "LLM_MODEL": model,
        "LLM_USE_RESPONSES_API": use_responses,
        "LLM_REASONING_EFFORT": reasoning_effort,
        "LLM_API_KEY_ENV": key_env,
        "LLM_API_KEY": api_key,
        "LLM_SESSION_ID": session_id,
        "LLM_RETRY_MAX_ATTEMPTS": retry_max_attempts,
        "LLM_RETRY_BASE_SEC": retry_base_sec,
        "LLM_RETRY_BUDGET_SEC": retry_budget_sec,
        "PRICING": {
            "input_per_mtok": float(
                os.environ.get("PRICE_INPUT", pricing["input_per_mtok"])
            ),
            "cache_read_per_mtok": float(
                os.environ.get("PRICE_CACHE_READ", pricing["cache_read_per_mtok"])
            ),
            "output_per_mtok": float(
                os.environ.get("PRICE_OUTPUT", pricing["output_per_mtok"])
            ),
        },
        "CURRENCY_DEFAULT": os.environ.get(
            "CURRENCY_DEFAULT", str(currency["default"])
        ),
        "USD_TO_INR": float(os.environ.get("USD_TO_INR", currency["usd_to_inr"])),
        "_LLM_SOURCES": sources,
        "_LLM_SOURCE_ENVS": source_envs,
        "_LLM_API_KEY_SOURCE": api_key_source,
        "_LLM_DISABLED": disabled,
    }


def _apply_resolved(values: dict) -> None:
    for name, value in values.items():
        globals()[name] = value


_resolved = _resolve_all()
_apply_resolved(_resolved)

# Pin for subsequently imported modules (setdefault: explicit env wins).
os.environ.setdefault("PHYSICS_ARCHIVE_DB", ARCHIVE_DB)
os.environ.setdefault("PHYSICS_OUTPUT_BASE", OUTPUT_BASE)

# Keep private/source state readable as module globals.
LLM_SOURCES = _resolved["_LLM_SOURCES"]
LLM_SOURCE_ENVS = _resolved["_LLM_SOURCE_ENVS"]
LLM_API_KEY_SOURCE = _resolved["_LLM_API_KEY_SOURCE"]
LLM_DISABLED = _resolved["_LLM_DISABLED"]


def reload() -> dict:
    """Re-read ``config.yaml`` and ``.env`` and update module globals in place.

    Used by the admin Settings page so saved provider/model changes apply to
    new LLM calls without restarting the API process.
    """
    global LLM_SOURCES, LLM_SOURCE_ENVS, LLM_API_KEY_SOURCE, LLM_DISABLED
    with _LOCK:
        load_dotenv(ENV_PATH, override=False, interpolate=False)
        values = _resolve_all()
        _apply_resolved(values)
        LLM_SOURCES = values["_LLM_SOURCES"]
        LLM_SOURCE_ENVS = values["_LLM_SOURCE_ENVS"]
        LLM_API_KEY_SOURCE = values["_LLM_API_KEY_SOURCE"]
        LLM_DISABLED = values["_LLM_DISABLED"]
    return as_dict()


def as_dict() -> dict:
    """Resolved settings for startup logging / assertions (never the key)."""
    return {
        "config_file": str(CONFIG_PATH),
        "database_path": ARCHIVE_DB,
        "outputs_dir": OUTPUT_BASE,
        "llm_provider": LLM_PROVIDER,
        "llm_model": LLM_MODEL,
        "llm_base_url": LLM_BASE_URL,
        "llm_use_responses_api": LLM_USE_RESPONSES_API,
        "llm_reasoning_effort": LLM_REASONING_EFFORT,
        "llm_api_key_env": LLM_API_KEY_ENV,
        "llm_api_key_set": LLM_API_KEY is not None,
        "llm_retry_max_attempts": LLM_RETRY_MAX_ATTEMPTS,
        "llm_retry_base_sec": LLM_RETRY_BASE_SEC,
        "llm_retry_budget_sec": LLM_RETRY_BUDGET_SEC,
        "pricing": dict(PRICING),
        "currency_default": CURRENCY_DEFAULT,
        "usd_to_inr": USD_TO_INR,
    }


def provider_catalog() -> list[dict]:
    """Safe UI metadata for built-in provider presets."""
    out = []
    for provider_id, preset in LLM_PROVIDER_PRESETS.items():
        meta = _PROVIDER_METADATA.get(provider_id, {})
        out.append({
            "id": provider_id,
            "label": meta.get("label", provider_id),
            "description": meta.get("description", ""),
            "base_url": preset.get("base_url") or "",
            "model": preset.get("model") or "",
            "api_key_env": preset.get("api_key_env") or "",
            "requires_base_url": not preset.get("base_url"),
            "requires_model": not preset.get("model"),
        })
    return out


def llm_settings_status() -> dict:
    """Secret-free resolved LLM settings plus source metadata for the GUI."""
    provider = LLM_PROVIDER
    meta = _PROVIDER_METADATA.get(provider, {})
    return {
        "provider": provider,
        "provider_label": meta.get("label", provider),
        "model": LLM_MODEL,
        "base_url": LLM_BASE_URL,
        "use_responses_api": LLM_USE_RESPONSES_API,
        "reasoning_effort": LLM_REASONING_EFFORT,
        "api_key_env": LLM_API_KEY_ENV,
        "api_key_set": LLM_API_KEY is not None,
        "api_key_usable": is_usable_api_key(LLM_API_KEY),
        "api_key_source": LLM_API_KEY_SOURCE,
        "llm_disabled": LLM_DISABLED,
        "sources": dict(LLM_SOURCES),
        "env_overrides": dict(LLM_SOURCE_ENVS),
        "providers": provider_catalog(),
    }


def _yaml_scalar(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def _atomic_write(path: Path, text: str, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        if mode is None:
            mode = (
                stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644
            )
        if hasattr(os, "fchmod"):
            os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            fd = -1
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    finally:
        if fd >= 0:
            os.close(fd)
        if tmp_path.exists():
            tmp_path.unlink()


def _update_yaml_llm(path: Path, updates: dict) -> None:
    """Line-preserving update of flat keys under top-level ``llm:``.

    Keeps unrelated sections, formatting, and comments; only managed key
    lines are rewritten or appended. Falls back cleanly when no ``llm:``
    section exists.
    """
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    lines = text.splitlines(keepends=True)

    start = None
    for i, line in enumerate(lines):
        if re.match(r"^llm\s*:\s*(?:#.*)?(?:\r?\n)?$", line):
            start = i
            break

    if start is None:
        if lines and not lines[-1].endswith(("\n", "\r")):
            lines[-1] += "\n"
        if lines:
            lines.append("\n")
        lines.append("llm:\n")
        for key, value in updates.items():
            lines.append(f"  {key}: {_yaml_scalar(value)}\n")
        new_text = "".join(lines)
    else:
        end = len(lines)
        for i in range(start + 1, len(lines)):
            stripped = lines[i].strip()
            if stripped and not lines[i][0].isspace():
                end = i
                break
        insert_at = end
        while insert_at > start + 1:
            prev = lines[insert_at - 1]
            if not prev.strip() or prev.lstrip().startswith("#"):
                insert_at -= 1
            else:
                break

        indent = "  "
        for i in range(start + 1, end):
            m = re.match(r"^([ \t]+)([A-Za-z0-9_.-]+)\s*:", lines[i])
            if m:
                indent = m.group(1)
                break

        remaining = dict(updates)
        for i in range(start + 1, end):
            m = re.match(
                r"^([ \t]+)([A-Za-z0-9_.-]+)\s*:\s*(.*?)(\r?\n)?$", lines[i]
            )
            if not m:
                continue
            key = m.group(2)
            if key not in updates:
                continue
            newline = m.group(4) or ("\r\n" if lines[i].endswith("\r\n") else "\n")
            lines[i] = f"{m.group(1)}{key}: {_yaml_scalar(updates[key])}{newline}"
            remaining.pop(key, None)

        additions = [
            f"{indent}{key}: {_yaml_scalar(value)}\n"
            for key, value in remaining.items()
        ]
        lines[insert_at:insert_at] = additions
        new_text = "".join(lines)

    # Validate before replacing the live file.
    parsed = yaml.safe_load(new_text) or {}
    if not isinstance(parsed, dict) or not isinstance(parsed.get("llm"), dict):
        raise ValueError("Refusing to save malformed config.yaml")
    for key, value in updates.items():
        if parsed["llm"].get(key) != value:
            raise ValueError(f"Saved config.yaml did not retain llm.{key}")
    _atomic_write(path, new_text)


def _validate_llm_settings(
    *, provider: str, model: str, base_url: str,
    use_responses_api: bool, reasoning_effort: str | None,
) -> dict:
    provider = _normalize_provider(str(provider or ""))
    if not _PROVIDER_ID_RE.match(provider):
        raise ValueError(
            "Provider ID must be 1-40 lowercase letters, digits, or hyphens"
        )
    preset = LLM_PROVIDER_PRESETS.get(provider)
    custom_provider = preset is None
    if custom_provider:
        preset = {"base_url": None, "model": None}

    base_url = str(base_url or "").strip().rstrip("/")
    if not base_url and preset.get("base_url"):
        base_url = str(preset["base_url"]).rstrip("/")
    if not base_url:
        raise ValueError("Base URL is required for this provider")
    if len(base_url) > 2048 or any(ord(ch) < 32 for ch in base_url):
        raise ValueError("Base URL is invalid")
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Base URL must start with http:// or https://")
    if parsed.username or parsed.password:
        raise ValueError("Base URL must not contain credentials; use the API key field")
    if parsed.query or parsed.fragment:
        raise ValueError("Base URL must not include a query string or fragment")
    if base_url.endswith("/chat/completions") or base_url.endswith("/responses"):
        raise ValueError(
            "Base URL must be the API root (for example .../v1), not a "
            "chat/completions or responses path"
        )

    model = str(model or "").strip()
    if not model and preset.get("model"):
        model = str(preset["model"])
    if not model:
        raise ValueError("Model is required for this provider")
    if len(model) > 200 or any(ord(ch) < 32 for ch in model):
        raise ValueError("Model ID is invalid")
    if provider in ("opencode", "opencode-go") and model.startswith(f"{provider}/"):
        model = model[len(provider) + 1:]

    reasoning = str(reasoning_effort or "").strip().lower()
    if reasoning and reasoning not in _REASONING_EFFORTS:
        allowed = ", ".join(sorted(_REASONING_EFFORTS))
        raise ValueError(f"Reasoning effort must be blank or one of: {allowed}")

    return {
        "provider": provider,
        "model": model,
        "base_url": base_url,
        "use_responses_api": bool(use_responses_api),
        "reasoning_effort": reasoning or None,
    }


def save_llm_settings(
    *, provider: str, model: str, base_url: str,
    use_responses_api: bool = False, reasoning_effort: str | None = None,
) -> dict:
    """Validate and persist non-secret LLM settings to config.yaml."""
    with _LOCK:
        updates = _validate_llm_settings(
            provider=provider, model=model, base_url=base_url,
            use_responses_api=use_responses_api,
            reasoning_effort=reasoning_effort,
        )
        _update_yaml_llm(CONFIG_PATH, updates)
        reload()
    return llm_settings_status()


def _dotenv_key_pattern(name: str) -> re.Pattern:
    return re.compile(rf"^\s*(?:export\s+)?{re.escape(name)}\s*=")


def _write_dotenv_value(name: str, value: str) -> str | None:
    """Set KEY in ``.env`` (0600), preserving other lines. Returns old text."""
    old_text = ENV_PATH.read_text(encoding="utf-8") if ENV_PATH.exists() else None
    text = old_text or ""
    lines = text.splitlines(keepends=True)
    pattern = _dotenv_key_pattern(name)
    new_line = f"{name}={json.dumps(value, ensure_ascii=False)}\n"
    out: list[str] = []
    replaced = False
    for line in lines:
        if pattern.match(line):
            if not replaced:
                out.append(new_line)
                replaced = True
            continue
        out.append(line)
    if not replaced:
        if out and not out[-1].endswith(("\n", "\r")):
            out[-1] += "\n"
        out.append(new_line)
    _atomic_write(ENV_PATH, "".join(out), mode=0o600)
    return old_text


def _remove_dotenv_value(name: str) -> str | None:
    if not ENV_PATH.exists():
        return None
    old_text = ENV_PATH.read_text(encoding="utf-8")
    pattern = _dotenv_key_pattern(name)
    lines = old_text.splitlines(keepends=True)
    out = [line for line in lines if not pattern.match(line)]
    _atomic_write(ENV_PATH, "".join(out), mode=0o600)
    return old_text


def _restore_dotenv(old_text: str | None) -> None:
    if old_text is None:
        if ENV_PATH.exists():
            ENV_PATH.unlink()
    else:
        _atomic_write(ENV_PATH, old_text, mode=0o600)


def _validated_secret(value: str) -> str:
    key = str(value or "").strip()
    if not key:
        raise ValueError("API key cannot be empty")
    if len(key) > 4096:
        raise ValueError("API key is too long")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in key):
        raise ValueError("API key contains invalid control characters")
    return key


def set_api_key(value: str) -> dict:
    """Save the active provider's key to ``.env`` and apply it at runtime.

    The key is never written to config.yaml, returned, logged, or included in
    any error message.
    """
    key = _validated_secret(value)
    with _LOCK:
        target = LLM_API_KEY_ENV
        if target != "LLM_API_KEY" and _env_text("LLM_API_KEY"):
            raise ValueError(
                "LLM_API_KEY is set and overrides provider-specific keys; "
                "remove or update that env override first"
            )
        old_env = os.environ.get(target)
        old_text = _write_dotenv_value(target, key)
        os.environ[target] = key
        try:
            reload()
        except Exception:
            _restore_dotenv(old_text)
            if old_env is None:
                os.environ.pop(target, None)
            else:
                os.environ[target] = old_env
            raise
        if LLM_API_KEY != key:
            # A different higher-priority env var won the lookup; roll back
            # instead of reporting a false success.
            _restore_dotenv(old_text)
            if old_env is None:
                os.environ.pop(target, None)
            else:
                os.environ[target] = old_env
            reload()
            raise ValueError(
                f"{LLM_API_KEY_SOURCE or 'another env var'} overrides "
                f"{target}; remove that override first"
            )
    return llm_settings_status()


def clear_api_key() -> dict:
    """Remove the active provider's key from ``.env`` and process env."""
    with _LOCK:
        target = LLM_API_KEY_ENV
        if (target != "LLM_API_KEY" and LLM_API_KEY_SOURCE == "LLM_API_KEY"
                and _env_text("LLM_API_KEY")):
            raise ValueError(
                "The active key comes from LLM_API_KEY; edit that env "
                "override to remove it"
            )
        old_env = os.environ.get(target)
        old_text = _remove_dotenv_value(target)
        os.environ.pop(target, None)
        try:
            reload()
        except Exception:
            _restore_dotenv(old_text)
            if old_env is not None:
                os.environ[target] = old_env
            raise
    return llm_settings_status()
