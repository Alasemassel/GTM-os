"""What each outside API costs: every call is counted as it happens, by day and API, and the Settings page's Costs card
shows this month's use and spend next to each API's prices and free allowance.

Counting never gets in the way of the work: with no database attached, or if saving fails, a call is simply not counted.

What is counted, and how it is priced:
- Anthropic: tokens, at the model's price (agents/claude.py), so its cost is exact.
- OpenRouter and Groq: tokens. A ":free" OpenRouter model costs nothing; other OpenRouter models are priced from
  OpenRouter's own list. Groq lists no prices, so its tokens are shown unpriced.
- Firecrawl: credits, 2 per 10 search results plus 1 per page read, priced at the plan's price per credit.
- Tavily: credits, 1 per basic search, priced pay-as-you-go.
- Apify: results. A run that reports its own cost is counted at that cost; otherwise at a price per result.
- YouTube Data API and Search Console: free, counted against their quotas.
Prices that depend on the user's plan can be changed in Settings; the defaults are the public prices.
"""

import json
import logging
import re
import threading
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import text
from sqlmodel import Session, SQLModel, select

from . import settings as settings_module
from .db import get_session
from .models import ApiUsage, Setting

log = logging.getLogger(__name__)
PER_MILLION = 1_000_000
PRICES_KEY = "api_prices"
HISTORY_KEY = "api_usage_from_notes"  # the day counting began, once older runs' notes were read into the card
CHECKED = "2026-12-19"  # when the default prices below were last checked against each provider's pricing page


@dataclass(frozen=True)
class Api:
    id: str
    name: str
    used_for: str
    unit: str  # what units counts, plural
    price: str  # how it bills, in words
    free: str  # its free allowance, in words
    unit_price: Optional[float]  # dollars per unit for what is counted unpriced; None when it can't be known
    editable: bool  # whether the unit price depends on the user's plan
    key_setting: str
    allowance: float = 0  # free units per period, 0 for none worth tracking
    period: str = "month"  # month or day
    billing_url: str = ""


APIS: tuple[Api, ...] = (
    Api(
        "anthropic", "Anthropic (Claude)", "Grouping complaints, finding questions and events, writing drafts", "tokens",
        "Per token, by model. Claude Haiku 5.5 is $0.10 in and $0.50 out per million tokens; Sonnet 5.5 is $2 and $10.",
        "None: billed to your Anthropic Console credits.", None, False, "anthropic_api_key",
        billing_url="https://console.anthropic.com/settings/billing",
    ),
    Api(
        "openrouter", "OpenRouter", "The AI model, when OpenRouter is the provider or a backup", "tokens",
        "Per token, at each model's listed price. Models ending in :free cost nothing.",
        "Models ending in :free are free, with a daily cap.", None, False, "openrouter_api_key",
        billing_url="https://openrouter.ai/activity",
    ),
    Api(
        "groq", "Groq", "The AI model, when Groq is the provider or a backup", "tokens",
        "Free plan with rate limits; paid plans bill per token by model. Groq lists no prices to the app, so its tokens are unpriced.",
        "Free plan, capped per minute and per day.", None, False, "groq_api_key",
        billing_url="https://console.groq.com/settings/billing",
    ),
    Api(
        "firecrawl", "Firecrawl", "Web search that reads each result page in full", "credits",
        "A search costs 2 credits per 10 results, plus 1 credit per page read. Hobby is $16 for 5,000 credits ($3.20 per 1,000); Standard $83 for 100,000.",
        "1,000 credits a month on the free plan.", 0.0032, True, "firecrawl_api_key", allowance=1000,
        billing_url="https://www.firecrawl.dev/app/usage",
    ),
    Api(
        "tavily", "Tavily", "Web search, after Firecrawl", "credits",
        "A basic search costs 1 credit. Pay as you go is $0.008 a credit.",
        "1,000 credits a month.", 0.008, True, "tavily_api_key", allowance=1000,
        billing_url="https://app.tavily.com/billing",
    ),
    Api(
        "apify", "Apify (Reddit and LinkedIn)", "Reading Reddit posts about competitors, and public LinkedIn posts for leads", "results",
        "The Reddit and LinkedIn scrapers charge per item they return. A run's own reported cost is used when Apify sends it.",
        "$5 of credit a month on the free plan.", 0.002, True, "apify_api_token",
        billing_url="https://console.apify.com/billing",
    ),
    Api(
        "youtube", "YouTube Data API", "Comments on videos about each app", "quota units",
        "Free. A video search uses 100 units and a page of comments 1.",
        "10,000 units a day, reset at midnight Pacific time.", 0.0, False, "youtube_api_key", allowance=10000, period="day",
        billing_url="https://console.cloud.google.com/apis/api/youtube.googleapis.com/quotas",
    ),
    Api(
        "search_console", "Google Search Console", "Your site's searches, clicks and rankings", "requests",
        "Free.", "Far above one read a day.", 0.0, False, "search_console_key",
        billing_url="https://search.google.com/search-console",
    ),
)
BY_ID = {api.id: api for api in APIS}

_engine: Any = None
_lock = threading.Lock()


def attach(engine: Any) -> None:
    """Count calls into this database from now on. The app attaches its own at start-up."""
    global _engine
    _engine = engine


def today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def record(api: str, units: float, cost: Optional[float] = None, calls: int = 1, day: Optional[str] = None) -> None:
    """Count calls to an API. cost is the dollars they cost when known; None counts the units as unpriced."""
    if _engine is None or api not in BY_ID or (units <= 0 and calls <= 0):
        return
    priced, unpriced = (float(cost), 0.0) if cost is not None else (0.0, float(units))
    try:
        with _lock, _engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO api_usage (day, api, calls, units, cost, unpriced) VALUES (:day, :api, :calls, :units, :cost, :unpriced) "
                    "ON CONFLICT(day, api) DO UPDATE SET calls = api_usage.calls + :calls, units = api_usage.units + :units, "
                    "cost = api_usage.cost + :cost, unpriced = api_usage.unpriced + :unpriced"
                ),
                {"day": day or today(), "api": api, "calls": calls, "units": float(units), "cost": priced, "unpriced": unpriced},
            )
    except Exception:  # counting must never stop a run
        log.warning("Couldn't count a call to %s", api, exc_info=True)


# Token prices for OpenAI-compatible providers


_openrouter_prices: dict[str, tuple[Optional[float], Optional[float]]] = {}
_openrouter_loaded = False


def openrouter_price(model: str) -> Optional[tuple[float, float]]:
    """Dollars per million tokens in and out, from OpenRouter's public model list, read once per server start."""
    global _openrouter_loaded
    if model.endswith(":free"):
        return (0.0, 0.0)
    if not _openrouter_loaded:
        _openrouter_loaded = True
        try:
            import httpx

            from .model_list import openrouter_models

            with httpx.Client(timeout=20) as http:
                for option in openrouter_models(http):
                    _openrouter_prices[option.id] = (option.input, option.output)
        except Exception:
            log.info("Couldn't read OpenRouter's prices; its tokens are counted unpriced", exc_info=True)
    price_in, price_out = _openrouter_prices.get(model, (None, None))
    return (price_in, price_out) if price_in is not None and price_out is not None else None


def token_price(api: str, model: str) -> Optional[tuple[float, float]]:
    if api == "openrouter":
        return openrouter_price(model)
    return None


def record_tokens(api: str, model: str, tokens_in: int, tokens_out: int, cost: Optional[float] = None) -> None:
    if cost is None:
        price = token_price(api, model)
        cost = (tokens_in * price[0] + tokens_out * price[1]) / PER_MILLION if price else None
    record(api, tokens_in + tokens_out, cost)


def usage_callback(api: str, model: str) -> Any:
    """A LangChain callback that counts the tokens of every call a chat model makes."""
    from langchain_core.callbacks import BaseCallbackHandler

    class UsageCallback(BaseCallbackHandler):
        def on_llm_end(self, response: Any, **kwargs: Any) -> None:
            for generations in getattr(response, "generations", []):
                for generation in generations:
                    found = getattr(getattr(generation, "message", None), "usage_metadata", None)
                    if found:
                        record_tokens(api, model, int(found.get("input_tokens") or 0), int(found.get("output_tokens") or 0))

    return UsageCallback()


# Reading it back


def saved_prices(session: Session) -> dict[str, float]:
    row = session.get(Setting, PRICES_KEY)
    try:
        data = json.loads(row.value) if row and row.value else {}
    except json.JSONDecodeError:
        return {}
    return {key: float(value) for key, value in data.items() if key in BY_ID and isinstance(value, (int, float)) and value >= 0}


def unit_price(api: Api, prices: dict[str, float]) -> Optional[float]:
    return prices.get(api.id, api.unit_price) if api.editable else api.unit_price


def sums(rows: list[ApiUsage]) -> dict[str, float]:
    return {
        "calls": sum(row.calls for row in rows), "units": sum(row.units for row in rows),
        "cost": sum(row.cost for row in rows), "unpriced": sum(row.unpriced for row in rows),
    }


def spend(total: dict[str, float], price: Optional[float]) -> Optional[float]:
    """Known cost plus the unpriced units at the unit price; None when units have no price to use."""
    if total["unpriced"] and price is None:
        return None
    return round(total["cost"] + total["unpriced"] * (price or 0.0), 4)


# Claude spend from before counting began: each run noted it, as "127 Claude calls: 888,491 tokens in (...) and 234,579
# out, about $0.18" (agents/claude.py Meter.note). Those notes are read into the card once, on the days the runs started.
NOTED = re.compile(r"([\d,]+) Claude calls?: ([\d,]+) tokens in(?: \([^)]*\))? and ([\d,]+) out, about \$(\d+(?:\.\d+)?)")


def number_in(text_: str) -> int:
    return int(text_.replace(",", ""))


@dataclass
class Noted:
    calls: int = 0
    tokens: int = 0
    dollars: float = 0.0


_history_lock = threading.Lock()  # two first loads of the card at once must not both read the notes in


def read_old_notes(session: Session) -> Optional[str]:
    """Adds the Claude spend runs noted before counting began, once. Returns the day counting began."""
    with _history_lock:
        session.expire_all()  # see a marker another request saved while this one waited
        done = session.get(Setting, HISTORY_KEY)
        if done is not None:
            return done.value or None
        first = session.exec(select(ApiUsage).order_by(ApiUsage.day)).first()  # type: ignore[arg-type]
        since = first.day if first else None
        found: dict[str, Noted] = {}
        for table in SQLModel.metadata.sorted_tables:
            if "note" not in table.c or "started_at" not in table.c:
                continue
            for note, started in session.execute(table.select().with_only_columns(table.c.note, table.c.started_at)):
                day = started.date().isoformat() if isinstance(started, datetime) else str(started or "")[:10]
                if not day or (since is not None and day >= since):
                    continue
                for calls, tokens_in, tokens_out, dollars in NOTED.findall(note or ""):  # a backup model notes its own line
                    noted = found.setdefault(day, Noted())
                    noted.calls += number_in(calls)
                    noted.tokens += number_in(tokens_in) + number_in(tokens_out)
                    noted.dollars += float(dollars)
        for day, noted in found.items():
            row = session.exec(select(ApiUsage).where(ApiUsage.day == day, ApiUsage.api == "anthropic")).first()
            row = row or ApiUsage(day=day, api="anthropic")
            row.calls, row.units, row.cost = row.calls + noted.calls, row.units + noted.tokens, row.cost + noted.dollars
            session.add(row)
        session.add(Setting(key=HISTORY_KEY, value=since or ""))
        session.commit()
        return since


def report(session: Session, on: Optional[date] = None) -> dict:
    on = on or datetime.now(timezone.utc).date()
    from_notes_until = read_old_notes(session)
    month_start, chart_start = on.replace(day=1), on - timedelta(days=29)
    first = min(month_start, chart_start).isoformat()
    rows = list(session.exec(select(ApiUsage).where(ApiUsage.day >= first)).all())
    current = settings_module.read(session)
    prices = saved_prices(session)
    apis, month_total, unknown = [], 0.0, False
    for api in APIS:
        mine = [row for row in rows if row.api == api.id]
        price = unit_price(api, prices)
        month = sums([row for row in mine if row.day >= month_start.isoformat()])
        on_day = sums([row for row in mine if row.day == on.isoformat()])
        month_cost = spend(month, price)
        if month_cost is None:
            unknown = True
        else:
            month_total += month_cost
        used = on_day["units"] if api.period == "day" else month["units"]
        key = getattr(current, api.key_setting, None)
        apis.append({
            **asdict(api),
            "default_unit_price": api.unit_price,
            "unit_price": price,
            "connected": bool(key.get_secret_value()) if key is not None else False,
            "month": {**month, "spend": month_cost},
            "today": {**on_day, "spend": spend(on_day, price)},
            "allowance_used": used if api.allowance else None,
            "daily": [  # this API's spend each of the last 30 days, for the small chart beside its key
                spend(sums([row for row in mine if row.day == (chart_start + timedelta(days=offset)).isoformat()]), price) or 0.0
                for offset in range(30)
            ],  # the card's own chart adds these up
        })
    days = [(chart_start + timedelta(days=offset)).isoformat() for offset in range(30)]
    daily = [{"day": day, "spend": round(sum(item["daily"][index] for item in apis), 4)} for index, day in enumerate(days)]
    first_row = session.exec(select(ApiUsage).order_by(ApiUsage.day)).first()  # type: ignore[arg-type]
    return {
        "month": month_start.isoformat()[:7],
        "month_spend": round(month_total, 4),
        "month_spend_partial": unknown,  # some units had no price, so the total leaves them out
        "counting_since": first_row.day if first_row else None,
        "from_notes_until": from_notes_until,  # Claude spend before this day comes from what each run noted
        "prices_checked": CHECKED,
        "apis": apis,
        "daily": daily,
    }


router = APIRouter(prefix="/api/costs")


class PriceUpdate(BaseModel):
    api: str
    unit_price: Optional[float] = None  # None goes back to the default


@router.get("")
def costs(session: Session = Depends(get_session)) -> dict:
    return report(session)


@router.patch("/prices")
def set_price(update: PriceUpdate, session: Session = Depends(get_session)) -> dict:
    api = BY_ID.get(update.api)
    if api is None or not api.editable:
        raise HTTPException(422, "That API's price can't be changed here.")
    if update.unit_price is not None and not 0 <= update.unit_price <= 10:
        raise HTTPException(422, "Use a price between $0 and $10 per unit.")
    prices = saved_prices(session)
    if update.unit_price is None:
        prices.pop(api.id, None)
    else:
        prices[api.id] = update.unit_price
    row = session.get(Setting, PRICES_KEY) or Setting(key=PRICES_KEY)
    row.value = json.dumps(prices)
    session.add(row)
    session.commit()
    return report(session)
