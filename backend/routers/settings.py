"""Admin settings for the LLM provider (non-secret YAML + write-only key)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict

import config
from backend.deps import require_admin

router = APIRouter()


def _status() -> dict:
    return config.llm_settings_status()


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


@router.get("/llm", dependencies=[Depends(require_admin)])
def get_llm_settings(response: Response):
    _no_store(response)
    return _status()


class LLMSettingsBody(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    provider: str
    model: str
    base_url: str
    use_responses_api: bool = False
    reasoning_effort: str | None = None


@router.put("/llm", dependencies=[Depends(require_admin)])
def put_llm_settings(body: LLMSettingsBody, response: Response):
    _no_store(response)
    try:
        config.save_llm_settings(
            provider=body.provider,
            model=body.model,
            base_url=body.base_url,
            use_responses_api=body.use_responses_api,
            reasoning_effort=body.reasoning_effort,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except OSError:
        raise HTTPException(
            status_code=500, detail="Could not write configuration file"
        ) from None
    return _status()


class APIKeyBody(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    api_key: str = ""


@router.post("/llm/key", dependencies=[Depends(require_admin)])
def save_llm_key(body: APIKeyBody, response: Response):
    """Write the active provider key to ``.env``; never echo or log it."""
    _no_store(response)
    try:
        config.set_api_key(body.api_key)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except OSError:
        raise HTTPException(
            status_code=500, detail="Could not write environment file"
        ) from None
    return _status()


@router.delete("/llm/key", dependencies=[Depends(require_admin)])
def remove_llm_key(response: Response):
    _no_store(response)
    try:
        config.clear_api_key()
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    except OSError:
        raise HTTPException(
            status_code=500, detail="Could not write environment file"
        ) from None
    return _status()
