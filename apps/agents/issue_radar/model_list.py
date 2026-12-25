"""The models each provider offers, for the Settings page's model picker.

OpenRouter lists its models and their prices without a key. Groq and Anthropic need the saved key. Listing models spends
no tokens. Anthropic's list has no prices, so the prices of Claude models are kept here.
"""

from dataclasses import asdict, dataclass
from typing import Any, Callable, Optional

import anthropic
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlmodel import Session

from . import settings
from .agents.claude import CLAUDE_PRICES
from .db import get_session
from .providers import PROVIDERS, Provider

router = APIRouter(prefix="/api/settings")

PER_MILLION = 1_000_000


@dataclass
class ModelOption:
    id: str
    name: str
    input: Optional[float] = None  # dollars per million tokens; None when the provider doesn't say
    output: Optional[float] = None


class ListFailed(Exception):
    """What to tell the user when the list can't be fetched."""


ModelLister = Callable[[Provider, str], list[ModelOption]]


def per_million(value: Any) -> Optional[float]:
    try:
        price = float(value)
    except (TypeError, ValueError):
        return None
    return round(price * PER_MILLION, 4) if price >= 0 else None  # OpenRouter uses -1 for "varies"


def openrouter_models(http: httpx.Client) -> list[ModelOption]:
    response = http.get(f"{PROVIDERS['openrouter'].base_url}/models")
    response.raise_for_status()
    found = []
    for item in response.json().get("data", []):
        pricing = item.get("pricing") or {}
        found.append(ModelOption(item["id"], item.get("name") or item["id"], per_million(pricing.get("prompt")), per_million(pricing.get("completion"))))
    return found


def groq_models(http: httpx.Client, key: str) -> list[ModelOption]:
    response = http.get(f"{PROVIDERS['groq'].base_url}/models", headers={"Authorization": f"Bearer {key}"})
    response.raise_for_status()
    return [ModelOption(item["id"], item["id"]) for item in response.json().get("data", []) if item.get("active", True)]


def anthropic_models(key: str) -> list[ModelOption]:
    client = anthropic.Anthropic(api_key=key, max_retries=1, timeout=15)
    found = []
    for model in client.models.list(limit=100):
        price = CLAUDE_PRICES.get(model.id)
        found.append(ModelOption(model.id, model.display_name, *(price or (None, None))))
    return found


def list_models(provider: Provider, key: str) -> list[ModelOption]:
    """Every model the provider offers, free and cheapest first; models with no known price last."""
    if provider.id != "openrouter" and not key:
        raise ListFailed(f"Save your {provider.name} key first, then the list of models loads.")
    try:
        if provider.id == "anthropic":
            found = anthropic_models(key)
        else:
            with httpx.Client(timeout=20) as http:
                found = openrouter_models(http) if provider.id == "openrouter" else groq_models(http, key)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as error:
        raise ListFailed(f"{provider.name} refused the saved key.") from error
    except (anthropic.APIError, httpx.HTTPError) as error:
        raise ListFailed(f"Couldn't load {provider.name}'s models. Type a model name instead.") from error
    return sorted(found, key=lambda option: (option.input is None, (option.input or 0) + (option.output or 0), option.id))


@router.get("/models")
def models(provider: str, request: Request, session: Session = Depends(get_session)) -> dict:
    chosen = PROVIDERS.get(provider)
    if chosen is None:
        raise HTTPException(404, "Unknown provider")
    key = getattr(settings.read(session), chosen.key_setting).get_secret_value()
    lister: ModelLister = getattr(request.app.state, "model_lister", list_models)
    try:
        return {"models": [asdict(option) for option in lister(chosen, key)], "message": None}
    except ListFailed as failure:
        return {"models": [], "message": str(failure)}
