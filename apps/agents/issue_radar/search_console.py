"""Google Search Console: the searches people typed into Google that showed the site, with clicks, impressions and position.

Read through the Search Console API with a service account: in Google Cloud, a service account with the "Google Search
Console API" enabled, and its email added as a user of the property in Search Console. Its JSON key and the property's
name are the settings search_console_key and search_console_site (or the SEARCH_CONSOLE_KEY and SEARCH_CONSOLE_SITE
environment variables). The API is free; its quota is far above one read a day.

A pull reads the last 90 days Search Console has final data for (it runs about three days behind), by search and page,
then keeps one row per search: its totals, its impression-weighted position, and the page Google showed most for it.
Each pull replaces the rows of the one before.
"""

import base64
import json
import time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Optional, Protocol
from urllib.parse import quote

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from sqlmodel import Session, delete

from . import usage
from . import settings as settings_module
from .models import SearchConsoleDay, SearchConsolePull, SearchTerm, SearchTermSnapshot, utcnow

API = "https://searchconsole.googleapis.com/webmasters/v3"
TOKEN_URI = "https://oauth2.googleapis.com/token"
SCOPE = "https://www.googleapis.com/auth/webmasters.readonly"
DAYS = 90
LAG_DAYS = 3  # Search Console's data is final about three days later
ROW_LIMIT = 25000  # the most one request returns
MAX_ROWS = 100000


class SearchConsoleRefused(Exception):
    """Google said no. The message is written for the user."""


@dataclass(frozen=True)
class Row:
    query: str
    page: str
    clicks: int
    impressions: int
    position: float


@dataclass
class DayRow:
    day: str  # YYYY-MM-DD
    clicks: int
    impressions: int
    position: float


class SearchConsoleSource(Protocol):
    site: str

    def rows(self, start: date, end: date) -> list[Row]: ...


def service_email(key_json: str) -> str:
    try:
        return str(json.loads(key_json).get("client_email", ""))
    except (ValueError, AttributeError):
        return ""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def signed_assertion(key: dict, now: Optional[int] = None) -> str:
    """The JWT a service account trades for an access token, signed with its private key (RS256)."""
    now = int(time.time()) if now is None else now
    header = {"alg": "RS256", "typ": "JWT"}
    if key.get("private_key_id"):
        header["kid"] = key["private_key_id"]
    claims = {"iss": key["client_email"], "scope": SCOPE, "aud": TOKEN_URI, "iat": now, "exp": now + 3600}
    message = f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(claims).encode())}"
    try:
        private = serialization.load_pem_private_key(key["private_key"].encode(), password=None)
    except (ValueError, TypeError) as error:
        raise SearchConsoleRefused("The service account key's private_key can't be read. Download a new JSON key and paste it again.") from error
    signature = private.sign(message.encode(), padding.PKCS1v15(), hashes.SHA256())  # type: ignore[call-arg, union-attr]
    return f"{message}.{_b64(signature)}"


def google_reason(response: httpx.Response) -> str:
    """Google's own short reason for an error, such as "invalid_grant: Invalid JWT Signature.", or "" when it gives none."""
    try:
        body = response.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    error = body.get("error")
    if isinstance(error, dict):
        text = str(error.get("message", ""))
    else:
        text = ": ".join(str(part) for part in (error, body.get("error_description")) if part)
    return " ".join(text.split())[:200]


class SearchConsoleClient:
    def __init__(self, key_json: str, site: str, http: Optional[httpx.Client] = None):
        self.key = json.loads(key_json)
        self.site = site
        self.http = http or httpx.Client(timeout=60)
        self._token = ""

    @property
    def email(self) -> str:
        return str(self.key.get("client_email", ""))

    def token(self) -> str:
        if self._token:
            return self._token
        # Always Google's own token endpoint: the key file's token_uri is ignored, so an edited key can't send the signed
        # assertion anywhere else.
        response = self.http.post(TOKEN_URI, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": signed_assertion(self.key)})
        if response.status_code != 200:
            reason = google_reason(response)
            if reason:
                raise SearchConsoleRefused(f"Google refused the service account key: {reason}.")
            raise SearchConsoleRefused(
                "Google refused the service account key. It may have been deleted or disabled: create a new JSON key in Google Cloud "
                "and paste it again."
            )
        self._token = str(response.json().get("access_token", ""))
        return self._token

    def query(self, body: dict) -> list[dict]:
        usage.record("search_console", 1, cost=0.0)
        response = self.http.post(
            f"{API}/sites/{quote(self.site, safe='')}/searchAnalytics/query", json=body, headers={"Authorization": f"Bearer {self.token()}"}
        )
        if response.status_code == 403 and (b"has not been used" in response.content or b"SERVICE_DISABLED" in response.content):
            raise SearchConsoleRefused("The Google Search Console API is off for this Google Cloud project. Enable it, wait a few minutes, then refresh.")
        if response.status_code in (401, 403):
            raise SearchConsoleRefused(
                f"Search Console didn't let {self.email} read {self.site}. In Search Console, open Settings, Users and permissions, "
                "and add that email as a user. Check too that the property is named exactly as in Search Console."
            )
        if response.status_code == 404:
            raise SearchConsoleRefused(f"Search Console has no property called {self.site}. Use its name as Search Console shows it.")
        response.raise_for_status()
        return list(response.json().get("rows", []))

    def rows(self, start: date, end: date) -> list[Row]:
        found: list[Row] = []
        while len(found) < MAX_ROWS:
            page = self.query({
                "startDate": start.isoformat(), "endDate": end.isoformat(), "dimensions": ["query", "page"],
                "rowLimit": ROW_LIMIT, "startRow": len(found), "dataState": "final",
            })
            for row in page:
                keys = row.get("keys", [])
                if len(keys) < 2:
                    continue
                found.append(Row(str(keys[0]), str(keys[1]), int(row.get("clicks", 0)), int(row.get("impressions", 0)), float(row.get("position", 0.0))))
            if len(page) < ROW_LIMIT:
                break
        return found

    def days(self, start: date, end: date) -> list[DayRow]:
        """The whole site's clicks, impressions and position on each day."""
        page = self.query({"startDate": start.isoformat(), "endDate": end.isoformat(), "dimensions": ["date"], "rowLimit": ROW_LIMIT, "dataState": "final"})
        return [
            DayRow(str(row["keys"][0]), int(row.get("clicks", 0)), int(row.get("impressions", 0)), float(row.get("position", 0.0)))
            for row in page if row.get("keys")
        ]


class DemoSearchConsole:
    """Made-up searches for demo mode, so the page can be tried with no Google account."""

    site = "sc-domain:example.com"

    def rows(self, start: date, end: date) -> list[Row]:
        page = "https://example.com"
        return [
            Row("no code ai agent builder", f"{page}/", 40, 2600, 8.4),
            Row("ai agent for invoice reconciliation", f"{page}/use-cases/finance", 12, 900, 11.2),
            Row("automate lead follow up with ai", f"{page}/use-cases/sales", 3, 1400, 24.0),
            Row("self hosted ai agents", f"{page}/self-hosted", 0, 600, 41.5),
            Row("ai agents for small business", f"{page}/", 210, 3100, 2.1),
            Row("how to build an ai agent without code", f"{page}/blog/build-an-agent", 1, 800, 37.0),
            Row("ai employee onboarding automation", f"{page}/use-cases/hr", 9, 450, 14.6),
            Row("ai agent vs workflow automation", f"{page}/blog/agents-vs-workflows", 0, 120, 52.0),
            Row("hyko ai", f"{page}/", 300, 500, 1.0),
        ]

    def days(self, start: date, end: date) -> list[DayRow]:
        span = (end - start).days + 1
        return [
            DayRow((start + timedelta(days=n)).isoformat(), 4 + n // 9 + (n % 7 == 1) * 3, 90 + n * 2 + (n % 7) * 11, round(14 - n / 12, 1))
            for n in range(span)
        ]


def source_for(session: Session) -> Optional[SearchConsoleSource]:
    """The real Search Console, once both settings are set; None until then."""
    current = settings_module.read(session)
    key, site = current.search_console_key.get_secret_value(), current.search_console_site
    if not key or not site:
        return None
    return SearchConsoleClient(key, site)


def window(today: Optional[date] = None) -> tuple[date, date]:
    end = (today or date.today()) - timedelta(days=LAG_DAYS)
    return end - timedelta(days=DAYS - 1), end


def totals(rows: list[Row]) -> list[SearchTerm]:
    """One term per search: clicks and impressions summed over its pages, position weighted by impressions."""
    by_query: dict[str, list[Row]] = {}
    for row in rows:
        query = " ".join(row.query.lower().split())
        if query:
            by_query.setdefault(query, []).append(row)
    terms = []
    for query, group in by_query.items():
        impressions = sum(row.impressions for row in group)
        position = sum(row.position * row.impressions for row in group) / impressions if impressions else min(row.position for row in group)
        by_page: dict[str, int] = {}
        for row in group:
            by_page[row.page] = by_page.get(row.page, 0) + row.impressions
        top = max(by_page, key=lambda page: by_page[page])
        terms.append(SearchTerm(query=query, clicks=sum(row.clicks for row in group), impressions=impressions, position=round(position, 1), page=top))
    return terms


def run_pull(session: Session, source: SearchConsoleSource, pull: SearchConsolePull, today: Optional[date] = None) -> SearchConsolePull:
    start, end = window(today)
    pull.site, pull.start_date, pull.end_date = source.site, start.isoformat(), end.isoformat()
    try:
        terms = totals(source.rows(start, end))
        reader = getattr(source, "days", None)  # optional: a source without it leaves the daily chart as it was
        days = reader(start, end) if reader else None
    except SearchConsoleRefused as error:
        pull.status, pull.error = "failed", str(error)
    except httpx.HTTPError as error:
        pull.status, pull.error = "failed", f"Couldn't reach Search Console: {error}"[:300]
    else:
        session.exec(delete(SearchTerm))  # type: ignore[call-overload]
        for term in terms:
            term.pull_id = pull.id
            session.add(term)
            session.add(SearchTermSnapshot(
                pull_id=pull.id, query=term.query, clicks=term.clicks, impressions=term.impressions, position=term.position, page=term.page,
            ))
        if days is not None:
            session.exec(delete(SearchConsoleDay))  # type: ignore[call-overload]
            for day in days:
                session.add(SearchConsoleDay(day=day.day, clicks=day.clicks, impressions=day.impressions, position=round(day.position, 1)))
        pull.status, pull.rows = "completed", len(terms)
    pull.finished_at = utcnow()
    session.add(pull)
    session.commit()
    session.refresh(pull)
    return pull
