"""Settings: every setting is described once, in the Settings model below.

The interface is three functions:
- read(session) -> Settings: typed values, for the rest of the API.
- view(session) -> dict: what the web sees; secrets are shown only as {"set", "last4"}, plus the provider list.
- update(session, changes) -> Settings: validates and saves; raises InvalidSetting with a readable message.

Storage is one text row per setting in the `setting` table; only this module reads or writes it.

Keys can also come from the environment, for hosting: an environment variable named after the setting in capitals
(ANTHROPIC_API_KEY, TAVILY_API_KEY, SEARCH_CONSOLE_KEY, SEARCH_CONSOLE_SITE ...) wins over the saved value, so keys never have to sit in the database.
"""

import ipaddress
import json
import os
import re
import time
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError, field_validator
from sqlmodel import Session, select

from .models import Setting
from .providers import PROVIDERS, describe


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    provider: str = "openrouter"
    openrouter_api_key: SecretStr = SecretStr("")
    openrouter_model_id: str = "nvidia/nemotron-3-ultra-550b-a55b:free"
    groq_api_key: SecretStr = SecretStr("")
    groq_model_id: str = "openai/gpt-oss-120b"
    anthropic_api_key: SecretStr = SecretStr("")
    anthropic_model_id: str = "claude-haiku-5-5"  # the cheapest Claude; pick another in Settings
    tavily_api_key: SecretStr = SecretStr("")
    firecrawl_api_key: SecretStr = SecretStr("")
    reddit_client_id: SecretStr = SecretStr("")  # a "script" app from reddit.com/prefs/apps, for the official API
    reddit_client_secret: SecretStr = SecretStr("")
    youtube_api_key: SecretStr = SecretStr("")  # YouTube Data API v3, free from Google Cloud: comments on videos
    odoo_api_key: SecretStr = SecretStr("")  # the team's Odoo CRM: an API key from the user's Odoo preferences (odoo.py)
    apify_api_token: SecretStr = SecretStr("")  # Reddit posts and comments through an Apify actor (agents/apify_reddit.py)
    search_console_key: SecretStr = SecretStr("")  # a Google service account's JSON key, with read access to the site
    search_console_site: str = ""  # the Search Console property: sc-domain:example.com or https://example.com/
    schedule_time: str = "09:00"
    schedule_enabled: bool = True
    interview_threshold: int = 5
    odoo_url: str = ""  # the Odoo address, like https://crm.example.com
    odoo_db: str = ""  # the Odoo database's name
    linkedin_budget: float = 5.0  # the most one LinkedIn search may cost on Apify, in dollars: a search over it is refused
    linkedin_schools: str = ""  # schools whose recent graduates the LinkedIn finder looks for, comma-separated
    linkedin_fields: str = ""  # the fields of study it narrows them to (linkedin.FIELDS), comma-separated; none is all
    first_run_years: int = 1  # how far back the first read of each app and source reaches; 0 is all time
    search_trading: bool = False
    setup_done: bool = False
    # About Wasat: what every writer knows, so scripts, posts and emails never claim what Wasat doesn't do (knowledge.py).
    app_stage: Literal["pre_launch", "launched"] = "pre_launch"
    app_about: str = ""  # a few sentences in the team's words
    app_does: str = ""  # one thing per line: the only features a writer may mention
    app_doesnt: str = ""  # one thing per line: what a writer must never say or suggest
    app_link: str = ""  # the waitlist before launch, the download page after

    @field_validator("provider", mode="before")
    @classmethod
    def known_provider(cls, value: Any) -> Any:
        if value not in PROVIDERS:
            raise ValueError(f"Choose {' or '.join(provider.name for provider in PROVIDERS.values())}.")
        return value

    @field_validator("search_console_key")
    @classmethod
    def service_account_key(cls, value: SecretStr) -> SecretStr:
        text = value.get_secret_value().strip()
        if not text:
            return value
        try:
            key = json.loads(text)
        except ValueError:
            raise ValueError("Paste the whole JSON key file of the service account, from { to }.") from None
        if not isinstance(key, dict) or not key.get("client_email") or not key.get("private_key"):
            raise ValueError("This JSON is not a service account key: it needs client_email and private_key.")
        return SecretStr(text)

    @field_validator("search_console_site")
    @classmethod
    def search_console_property(cls, value: str) -> str:
        """A bare domain becomes a domain property; a web address keeps its own form, with the slash Google expects."""
        value = value.strip()
        if not value:
            return value
        if value.startswith("sc-domain:"):
            domain = value.removeprefix("sc-domain:").strip().lower()
        elif re.match(r"https?://", value):
            return value if value.endswith("/") else f"{value}/"
        else:
            domain = value.lower().removeprefix("www.").rstrip("/")
        if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", domain):
            raise ValueError("Use the property as Search Console names it: sc-domain:example.com or https://example.com/.")
        return f"sc-domain:{domain}"

    @field_validator("schedule_time")
    @classmethod
    def clock_time(cls, value: str) -> str:
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", value):
            raise ValueError("Use a time like 09:00.")
        return value

    @field_validator("first_run_years")
    @classmethod
    def sensible_history(cls, value: int) -> int:
        if not 0 <= value <= 5:
            raise ValueError("Use 1 to 5 years, or 0 for all time.")
        return value

    @field_validator("app_about", "app_does", "app_doesnt")
    @classmethod
    def short_enough(cls, value: str) -> str:
        if len(value) > 4000:
            raise ValueError("Keep each part of About Wasat under 4,000 characters.")
        return value.strip()

    @field_validator("app_link")
    @classmethod
    def web_link(cls, value: str) -> str:
        value = value.strip()
        if value and not re.fullmatch(r"https?://\S+", value):
            raise ValueError("Use a full link, like https://wasat.com/waitlist.")
        return value

    @field_validator("odoo_url")
    @classmethod
    def odoo_link(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if value and not re.fullmatch(r"https?://[^\s/]+(/\S*)?", value):
            raise ValueError("Use the Odoo address, like https://crm.example.com.")
        if value.startswith("http://") and not private_host(urlsplit(value).hostname or ""):
            raise ValueError("Use HTTPS for Odoo, so the API key isn't sent in the clear. Plain http:// works only on this machine or over Tailscale.")
        return value.removesuffix("/odoo").removesuffix("/web")

    @field_validator("odoo_db")
    @classmethod
    def odoo_database(cls, value: str) -> str:
        value = value.strip()
        if value and not re.fullmatch(r"[\w.-]+", value):
            raise ValueError("Use the database's name as Odoo shows it, like wasat_crm.")
        return value

    @field_validator("linkedin_budget")
    @classmethod
    def sensible_budget(cls, value: float) -> float:
        if not 0.5 <= value <= 500:
            raise ValueError("Use a limit from $0.50 to $500.")
        return round(value, 2)

    @field_validator("interview_threshold")
    @classmethod
    def sensible_threshold(cls, value: int) -> int:
        if not 1 <= value <= 20:
            raise ValueError("Use a number from 1 to 20.")
        return value


def private_host(host: str) -> bool:
    """A host where plain HTTP can't expose the key: this machine, or a Tailscale address, whose traffic Tailscale
    encrypts end to end. A LAN address doesn't count: anyone on that network can listen."""
    if host == "localhost" or host.endswith(".ts.net"):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address in ipaddress.ip_network("100.64.0.0/10")


class InvalidSetting(Exception):
    """A change was refused. The message is written for the user."""


def _to_text(value: Any) -> str:
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


SECRETS = [key for key, field in Settings.model_fields.items() if field.annotation is SecretStr]
FROM_ENV = [*SECRETS, "search_console_site"]  # settings an environment variable can set; the rest are kept here only


def env_name(key: str) -> str:
    return key.upper()


def from_env(key: str) -> str:
    return os.environ.get(env_name(key), "").strip()


GTMOS_TTL = 60.0  # seconds a read of GTM OS's keys is reused
GTMOS_KEYS = {  # the Research agents and Agents integrations' fields in GTM OS (agentsKeys in internal/api/agentsai.go)
    "tavily_api_key", "firecrawl_api_key", "youtube_api_key", "apify_api_token", "reddit_client_id", "reddit_client_secret",
    "search_console_key", "search_console_site",
    "schedule_enabled", "schedule_time", "linkedin_budget", "linkedin_schools", "linkedin_fields", "first_run_years",
    "search_trading", "app_stage", "app_about", "app_does", "app_doesnt", "app_link",
}
GTMOS_LISTS = {"app_does", "app_doesnt"}  # one item per line here; GTM OS's fields are one line, so items there end in ";"
_gtmos_cache: dict = {"at": 0.0, "keys": {}}


def from_gtmos() -> dict[str, str]:
    """The keys set in GTM OS (Settings → Integrations → Research agents), when running inside it. Read at most once a
    minute, so a key changed there reaches the next run without a restart. GTM OS unreachable: the last read stands."""
    url = os.environ.get("GTMOS_AI_URL", "")
    if not url:
        return {}
    now = time.monotonic()
    if _gtmos_cache["at"] and now - _gtmos_cache["at"] < GTMOS_TTL:
        return _gtmos_cache["keys"]
    try:
        response = httpx.get(url.rstrip("/") + "/settings", timeout=10,
                             headers={"Authorization": "Bearer " + os.environ.get("GTMOS_AI_TOKEN", "")})
        response.raise_for_status()
        keys = {key: str(value) for key, value in response.json().items() if key in GTMOS_KEYS}
        for key in GTMOS_LISTS & keys.keys():
            keys[key] = "\n".join(item.strip() for item in keys[key].split(";") if item.strip())
        _gtmos_cache.update(at=now, keys=keys)
    except (httpx.HTTPError, ValueError):
        _gtmos_cache["at"] = now  # try again after the TTL, not on every read
    return _gtmos_cache["keys"]


def read(session: Session) -> Settings:
    stored = {row.key: row.value for row in session.exec(select(Setting)) if row.key in Settings.model_fields}
    stored.update(from_gtmos())  # GTM OS's keys win over the engine's own; the environment still wins over both
    settings = Settings()
    for key, text in stored.items():
        try:
            setattr(settings, key, text)
        except ValidationError:
            pass  # a stored value that no longer validates falls back to its default
    for key in FROM_ENV:
        if value := from_env(key):
            try:
                setattr(settings, key, value)
            except ValidationError:
                pass  # a malformed value in the environment is ignored, as a stored one is
    return settings


def view(session: Session) -> dict[str, Any]:
    settings = read(session)
    shown: dict[str, Any] = {}
    for key in Settings.model_fields:
        value = getattr(settings, key)
        if isinstance(value, SecretStr):
            secret = value.get_secret_value()
            shown[key] = {"set": bool(secret), "last4": secret[-4:] if secret else None}
            if from_env(key):
                shown[key]["env"] = True  # set on the server; it wins over a key saved here
        else:
            shown[key] = value
    shown["providers"] = describe()
    return shown


def update(session: Session, changes: dict[str, Any]) -> Settings:
    unknown = sorted(set(changes) - set(Settings.model_fields))
    if unknown:
        raise InvalidSetting(f"Unknown setting: {unknown[0]}.")
    current = read(session).model_dump()
    try:
        settings = Settings.model_validate({**current, **changes})
    except ValidationError as error:
        raise InvalidSetting(error.errors()[0]["msg"].removeprefix("Value error, ")) from error
    for key in changes:
        text = _to_text(getattr(settings, key))
        row = session.get(Setting, key)
        if row:
            row.value = text
        else:
            row = Setting(key=key, value=text)
        session.add(row)
    session.commit()
    return settings
