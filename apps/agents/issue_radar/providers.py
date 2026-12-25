"""Model providers: one entry per service the bot can use. OpenRouter and Groq are OpenAI-compatible endpoints;
Anthropic is called through its own SDK (agents/claude.py).

Adding a provider means adding an entry here plus its key and model settings in settings.py.
Nothing else in the API or the web app names a provider.
"""

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    label: str
    base_url: str
    key_setting: str
    model_setting: str
    key_hint: str
    cost_note: str
    key_check_path: str  # a GET that needs the key and spends no tokens


PROVIDERS: dict[str, Provider] = {
    provider.id: provider
    for provider in (
        Provider(
            id="openrouter",
            name="OpenRouter",
            label="OpenRouter (NVIDIA Nemotron)",
            base_url="https://openrouter.ai/api/v1",
            key_setting="openrouter_api_key",
            model_setting="openrouter_model_id",
            key_hint="sk-or-...",
            cost_note="Models ending in :free cost nothing but are capped per day. Any other model is billed to your OpenRouter credits.",
            key_check_path="/key",
        ),
        Provider(
            id="groq",
            name="Groq",
            label="Groq",
            base_url="https://api.groq.com/openai/v1",
            key_setting="groq_api_key",
            model_setting="groq_model_id",
            key_hint="gsk_...",
            cost_note="Groq's free limits differ by model, and its free plan may cap tokens per minute.",
            key_check_path="/models",
        ),
        Provider(
            id="anthropic",
            name="Anthropic",
            label="Anthropic (Claude)",
            base_url="https://api.anthropic.com",
            key_setting="anthropic_api_key",
            model_setting="anthropic_model_id",
            key_hint="sk-ant-...",
            cost_note="Billed to your Anthropic Console credits, with no daily cap like the free tiers. Claude Haiku 5.5 is the cheapest, at $0.10 / $0.50 per million tokens in and out.",
            key_check_path="/v1/models",
        ),
    )
}


def describe() -> list[dict[str, str]]:
    """What the Settings page draws from, in display order."""
    return [asdict(provider) for provider in PROVIDERS.values()]
