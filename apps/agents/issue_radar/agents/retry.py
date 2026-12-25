import re
import time
from datetime import datetime
from typing import Callable, Optional, TypeVar

T = TypeVar("T")


class RateLimited(Exception):
    pass


class DailyLimitReached(RateLimited):
    """The provider's daily cap is used up. Retrying is pointless until it resets, so the run stops."""


class StopRequested(Exception):
    """The user pressed Stop. Raised from inside the agents before their next model or tool call."""


def looks_daily_limited(error: Exception) -> bool:
    text = str(error).lower()
    return looks_rate_limited(error) and ("per-day" in text or "per day" in text or "_daily" in text)


def header(error: Exception, name: str, pattern: str) -> str | None:
    """A rate-limit header: from the HTTP response the client kept (the live case), else from the error text."""
    headers = getattr(getattr(error, "response", None), "headers", None) or {}
    for key, value in dict(headers).items():
        if str(key).lower() == name.lower() and re.fullmatch(pattern, str(value)):
            return str(value)
    found = re.search(name + r"['\"]?\s*:\s*['\"]?(" + pattern + ")", str(error))
    return found.group(1) if found else None


def daily_limit_message(error: Exception) -> str:
    text = str(error)
    provider = "OpenRouter" if "openrouter" in text.lower() else "The model provider"
    limit = header(error, "X-RateLimit-Limit", r"\d+")
    reset = header(error, "X-RateLimit-Reset", r"\d{10,13}")
    size = f" of {limit} free requests" if limit else ""
    message = f"{provider}'s daily limit{size} is used up, so this run stopped."
    if reset:
        stamp = int(reset)
        when = datetime.fromtimestamp(stamp / 1000 if stamp > 10**11 else stamp).astimezone()
        message += f" It resets at {when:%H:%M} ({when:%b %d})."
    if "10 credits" in text:
        message += " Adding 10 credits on OpenRouter raises it to 1000 a day, or switch to Groq in Settings."
    return message


def looks_rate_limited(error: Exception) -> bool:
    text = str(error).lower()
    return getattr(error, "status_code", None) == 429 or "429" in text or "rate limit" in text or "too many requests" in text


RETRY_ATTEMPTS = 6
LONGEST_WAIT = 60.0  # a per-minute limit is clear by then


def provider_wait(error: Exception) -> Optional[float]:
    """How long the provider asked us to wait: its Retry-After header, or "try again in 7.66s" in the message."""
    headers = getattr(getattr(error, "response", None), "headers", None) or {}
    for key, value in dict(headers).items():
        if str(key).lower() == "retry-after":
            try:
                return float(value)
            except ValueError:
                pass
    found = re.search(r"try again in (?:(\d+)m)?(\d+(?:\.\d+)?)s", str(error), re.IGNORECASE)
    if found:
        return float(found.group(1) or 0) * 60 + float(found.group(2))
    return None


def retry_rate_limited(
    call: Callable[[], T], attempts: int = RETRY_ATTEMPTS, base: float = 5.0, sleep: Callable[[float], None] = time.sleep
) -> T:
    """Retry only rate-limit errors. Waits as long as the provider says (plus a second), else 5s, 10s, 20s... up to a
    minute, so a per-minute limit has time to ease. A daily cap is not retried. Any other error is raised at once."""
    for attempt in range(attempts):
        try:
            return call()
        except Exception as error:
            if not looks_rate_limited(error):
                raise
            if looks_daily_limited(error):
                raise DailyLimitReached(daily_limit_message(error)) from error
            if attempt == attempts - 1:
                raise RateLimited(f"Rate limited by the model provider after {attempts} tries. Try again later.") from error
            asked = provider_wait(error)
            sleep(min(asked + 1, LONGEST_WAIT) if asked is not None else min(base * (2**attempt), LONGEST_WAIT))
    raise RateLimited("Rate limited.")  # unreachable, keeps type checkers happy
