"""First-run setup: test the model key, then save it. Setup shows until it is finished or a search has already run."""

from typing import Callable, Optional

import os
import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlmodel import Session, func, select

from . import settings
from .db import get_session
from .models import Run, TrackedApp
from .agents.claude import check_anthropic_key
from .providers import PROVIDERS, Provider

router = APIRouter(prefix="/api/setup")

# Returns None for a working key, or a message for the user saying what went wrong.
KeyChecker = Callable[[Provider, str], Optional[str]]


def check_key(provider: Provider, key: str, client: Optional[httpx.Client] = None) -> Optional[str]:
    """Asks the provider whether it accepts the key. The call spends no tokens."""
    if provider.id == "anthropic":
        return check_anthropic_key(key)  # its own SDK and headers
    http = client or httpx.Client(timeout=15)
    try:
        response = http.get(f"{provider.base_url}{provider.key_check_path}", headers={"Authorization": f"Bearer {key}"})
    except httpx.HTTPError:
        return f"Couldn't reach {provider.name}. Check your internet connection and try again."
    finally:
        if client is None:
            http.close()
    if response.status_code in (401, 403):
        return f"{provider.name} refused that key. Copy it again from your {provider.name} account and paste it here."
    if response.status_code >= 400:
        return f"{provider.name} answered with error {response.status_code}. Try again in a minute."
    return None


class KeyRequest(BaseModel):
    provider: str
    api_key: str


def has_key(current: settings.Settings) -> bool:
    if os.environ.get("GTMOS_AI_URL"):  # GTM OS's AI mode serves every model call
        return True
    provider = PROVIDERS.get(current.provider)
    return bool(provider and getattr(current, provider.key_setting).get_secret_value())


@router.get("")
def status(request: Request, session: Session = Depends(get_session)) -> dict:
    current = settings.read(session)
    has_run = session.exec(select(func.count()).select_from(Run)).one() > 0
    demo = getattr(request.app.state, "demo", False)
    apps = session.exec(select(func.count()).select_from(TrackedApp).where(TrackedApp.status == "tracked")).one()
    return {"done": current.setup_done or has_run or demo, "has_key": has_key(current), "apps": apps}


@router.post("/key")
def save_key(body: KeyRequest, request: Request, session: Session = Depends(get_session)) -> dict:
    provider = PROVIDERS.get(body.provider)
    if provider is None:
        raise HTTPException(422, f"Choose {' or '.join(item.name for item in PROVIDERS.values())}.")
    key = body.api_key.strip()
    if not key:
        raise HTTPException(422, f"Paste your {provider.name} key.")
    checker: KeyChecker = getattr(request.app.state, "key_checker", check_key)
    problem = checker(provider, key)
    if problem:
        raise HTTPException(422, problem)
    settings.update(session, {"provider": provider.id, provider.key_setting: key})
    return {"ok": True}


@router.post("/done")
def finish(session: Session = Depends(get_session)) -> dict:
    settings.update(session, {"setup_done": True})
    return {"done": True}
