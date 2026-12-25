"""Claude, through the official Anthropic SDK, for users who choose Anthropic as their model provider.

The rest of the bot calls `model.invoke(prompt).content`, as with the LangChain clients the other providers use, so
ClaudeChat offers the same: one user message in, the reply's text out.

Tokens are kept low on purpose:
- A single call (read these results, answer in JSON) runs at low effort: little to reason about, so little thinking,
  which is billed as output, the dearest kind of token.
- The deep agents, which plan their own searches, run at medium effort. deepagents caches their growing history, so
  each turn re-reads it at the cache price.
- Every call's tokens are counted, so each run can say what it cost.
"""

from dataclasses import dataclass, field
from typing import Any, Optional

import anthropic
from langchain_core.callbacks import BaseCallbackHandler

from .. import usage
from .retry import DailyLimitReached

MAX_TOKENS = 8000  # a cap, not a cost: replies here are a JSON list, far shorter even with thinking
# Models that take the server-side fallback: when one declines a request, the API runs it again on another model.
SERVER_FALLBACK_MODELS = ("claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5")
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models that take output_config.effort.
EFFORT_PREFIXES = ("claude-fable-5", "claude-mythos-5", "claude-opus-5", "claude-sonnet-5", "claude-haiku-5", "claude-opus-4-8", "claude-opus-4-7")
CALL_EFFORT = "low"
AGENT_EFFORT = "medium"

PER_MILLION = 1_000_000
# Dollars per million tokens in and out, at Anthropic's own API rates.
CLAUDE_PRICES: dict[str, tuple[float, float]] = {
    "claude-fable-5-2": (8.0, 40.0),
    "claude-mythos-5-2": (8.0, 40.0),
    "claude-fable-5-1": (10.0, 50.0),
    "claude-mythos-5-1": (10.0, 50.0),
    "claude-fable-5": (10.0, 50.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-opus-4-7": (5.0, 25.0),
    "claude-opus-4-6": (5.0, 25.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.0, 5.0),
}
# Reading from the cache, where Anthropic prices it below a tenth of the input rate; other models pay a tenth.
CACHE_READ_PRICES: dict[str, float] = {
    "claude-fable-5-2": 0.20, "claude-mythos-5-2": 0.20, "claude-opus-5-5": 0.20, "claude-sonnet-5-5": 0.10,
}
CACHE_WRITE_FACTOR = 1.25  # five-minute cache writes cost a quarter more than plain input


def price(model: str, fresh: int, cache_write: int, cache_read: int, output: int) -> Optional[float]:
    """Dollars for these tokens at Anthropic's rates; None for a model with no known price."""
    if model not in CLAUDE_PRICES:
        return None
    price_in, price_out = CLAUDE_PRICES[model]
    cached = CACHE_READ_PRICES.get(model, price_in / 10)
    return (fresh * price_in + cache_write * price_in * CACHE_WRITE_FACTOR + cache_read * cached + output * price_out) / PER_MILLION


@dataclass
class Meter:
    """Tokens one model spent during a run."""

    calls: int = 0
    fresh: int = 0  # input read at the full price
    cache_write: int = 0
    cache_read: int = 0
    output: int = 0  # thinking included
    model: str = ""  # counted in the Costs card (usage.py) at this model's price; empty counts nothing

    def add(self, fresh: int, cache_write: int, cache_read: int, output: int) -> None:
        fresh, cache_write, cache_read, output = max(fresh, 0), max(cache_write, 0), max(cache_read, 0), max(output, 0)
        self.calls += 1
        self.fresh += fresh
        self.cache_write += cache_write
        self.cache_read += cache_read
        self.output += output
        if self.model:
            usage.record_tokens("anthropic", self.model, fresh + cache_write + cache_read, output, price(self.model, fresh, cache_write, cache_read, output))

    def cost(self, model: str) -> Optional[float]:
        return price(model, self.fresh, self.cache_write, self.cache_read, self.output)

    def note(self, model: str) -> str:
        if not self.calls:
            return ""
        tokens_in = self.fresh + self.cache_write + self.cache_read
        cached = f" ({self.cache_read:,} of them read from the cache)" if self.cache_read else ""
        cost = self.cost(model)
        price = f", about ${cost:.2f}" if cost is not None else ""
        calls = "1 Claude call" if self.calls == 1 else f"{self.calls:,} Claude calls"
        return f"This run made {calls}: {tokens_in:,} tokens in{cached} and {self.output:,} out{price}."


class MeterCallback(BaseCallbackHandler):
    """Counts the tokens of the deep agents' calls, which go through LangChain."""

    def __init__(self, meter: Meter) -> None:
        self.meter = meter

    def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        for generations in getattr(response, "generations", []):
            for generation in generations:
                usage = getattr(getattr(generation, "message", None), "usage_metadata", None)
                if not usage:
                    continue
                details = usage.get("input_token_details") or {}
                read, write = int(details.get("cache_read") or 0), int(details.get("cache_creation") or 0)
                total_in = int(usage.get("input_tokens") or 0)  # LangChain's input count includes the cached tokens
                self.meter.add(total_in - read - write, write, read, int(usage.get("output_tokens") or 0))


@dataclass
class Answer:
    content: str


@dataclass
class ClaudeChat:
    api_key: str
    model: str
    client: Optional[Any] = None
    meter: Meter = field(default_factory=Meter)

    def __post_init__(self) -> None:
        self.client = self.client or anthropic.Anthropic(api_key=self.api_key, timeout=180)
        self.meter.model = self.model

    def chat_model(self) -> Any:
        """The same model as a LangChain chat model, for the deep agents, which call tools."""
        from langchain_anthropic import ChatAnthropic

        effort: dict[str, Any] = {"effort": AGENT_EFFORT} if self.model.startswith(EFFORT_PREFIXES) else {}
        return ChatAnthropic(
            model=self.model, api_key=self.api_key, max_tokens=MAX_TOKENS, timeout=180, max_retries=0,
            callbacks=[MeterCallback(self.meter)], **effort,
        )

    def invoke(self, prompt: str) -> Answer:
        params: dict[str, Any] = {"model": self.model, "max_tokens": MAX_TOKENS, "messages": [{"role": "user", "content": prompt}]}
        if self.model.startswith(EFFORT_PREFIXES):
            params["output_config"] = {"effort": CALL_EFFORT}
        assert self.client is not None
        try:
            if self.model in SERVER_FALLBACK_MODELS:
                response = self.client.beta.messages.create(**params, betas=[FALLBACK_BETA], fallbacks="default")
            else:
                response = self.client.messages.create(**params)
        except anthropic.BadRequestError as error:
            if "credit balance" in str(error).lower():
                # Like a free tier's daily cap: the run moves on to the next provider with a saved key.
                raise DailyLimitReached("Your Anthropic credit balance is too low. Add credits in the Anthropic Console.") from error
            raise
        usage = getattr(response, "usage", None)
        if usage is not None:
            self.meter.add(
                int(getattr(usage, "input_tokens", 0) or 0), int(getattr(usage, "cache_creation_input_tokens", 0) or 0),
                int(getattr(usage, "cache_read_input_tokens", 0) or 0), int(getattr(usage, "output_tokens", 0) or 0),
            )
        if response.stop_reason == "refusal":
            raise RuntimeError("Claude declined this request.")
        return Answer("".join(block.text for block in response.content if block.type == "text"))

    def spend_note(self) -> str:
        return self.meter.note(self.model)


def spend_notes(owner: Any) -> list[str]:
    """What a run's Claude calls cost, as a note for the run, when its agent used Claude."""
    note = getattr(owner, "spend_note", None)
    text = note() if callable(note) else ""
    return [text] if isinstance(text, str) and text else []


def check_anthropic_key(key: str, client: Optional[Any] = None) -> Optional[str]:
    """None when Anthropic accepts the key, else what to tell the user. Listing models spends no tokens."""
    try:
        (client or anthropic.Anthropic(api_key=key, max_retries=0, timeout=15)).models.list(limit=1)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
        return "Anthropic refused that key. Copy it again from the Anthropic Console (API keys) and paste it here."
    except anthropic.APIConnectionError:
        return "Couldn't reach Anthropic. Check your internet connection and try again."
    except anthropic.APIStatusError as error:
        return f"Anthropic answered with error {error.status_code}. Try again in a minute."
    return None
