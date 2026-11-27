"""Choose and build the backend from settings.

LLM_BACKEND wins when set. Otherwise the one provider whose key is present is
used. Several keys and no LLM_BACKEND is a configuration error, so a paid key
is never picked by accident. The model variable is optional; each adapter has
a built-in default. Adapters are imported lazily, so a missing optional SDK
only matters for the provider that needs it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from specflow.config import ConfigError, Settings
from specflow.llm.port import Backend


@dataclass(frozen=True)
class Provider:
    name: str
    key_var: str
    model_var: str
    extra_vars: tuple[str, ...] = ()


PROVIDERS = {
    "openai": Provider("openai", "OPENAI_API_KEY", "OPENAI_MODEL", ("OPENAI_BASE_URL",)),
    "gemini": Provider("gemini", "GEMINI_API_KEY", "GEMINI_MODEL"),
    "anthropic": Provider("anthropic", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL"),
}


@dataclass(frozen=True)
class BackendChoice:
    provider: Provider
    api_key: str
    model: str | None  # None: the adapter's default
    fallbacks: tuple[str, ...]
    base_url: str | None = None


def choose(settings: Settings) -> BackendChoice:
    wanted = (settings.get("LLM_BACKEND") or "").lower()
    if wanted:
        if wanted not in PROVIDERS:
            raise ConfigError(f"LLM_BACKEND={wanted!r} is not supported; use one of: {', '.join(PROVIDERS)}")
        provider = PROVIDERS[wanted]
        if not settings.get(provider.key_var):
            raise ConfigError(f"LLM_BACKEND={wanted} but {provider.key_var} is empty; paste the key into .env")
    else:
        present = [p for p in PROVIDERS.values() if settings.get(p.key_var)]
        if not present:
            raise ConfigError(
                "no API key found; put one of GEMINI_API_KEY, OPENAI_API_KEY or ANTHROPIC_API_KEY into .env "
                "(see .env.example)"
            )
        if len(present) > 1:
            names = ", ".join(p.name for p in present)
            raise ConfigError(f"several API keys are set ({names}); choose one with LLM_BACKEND=<name> in .env")
        provider = present[0]

    fallbacks = tuple(
        m.strip() for m in (settings.get(provider.model_var + "_FALLBACKS") or "").split(",") if m.strip()
    )
    return BackendChoice(
        provider=provider,
        api_key=settings.get(provider.key_var) or "",
        model=settings.get(provider.model_var),
        fallbacks=fallbacks,
        base_url=settings.get("OPENAI_BASE_URL") if provider.name == "openai" else None,
    )


def build(choice: BackendChoice, http_client: Any = None) -> Backend:
    name = choice.provider.name
    if name == "openai":
        from specflow.llm.backends.openai import OpenAIBackend

        return OpenAIBackend(choice.api_key, choice.model, choice.base_url, http_client=http_client)
    if name == "gemini":
        from specflow.llm.backends.gemini import GeminiBackend

        return GeminiBackend(choice.api_key, choice.model, http_client=http_client)
    if name == "anthropic":
        from specflow.llm.backends.anthropic import AnthropicBackend

        return AnthropicBackend(choice.api_key, choice.model, http_client=http_client)
    raise ConfigError(f"unknown backend {name}")


def fallback_chain(choice: BackendChoice, backend: Backend) -> tuple[str, ...]:
    """Fallbacks from .env, then the adapter's built-in default and fallback models."""
    chain = [m for m in choice.fallbacks if m != backend.model]
    for model in (getattr(backend, "default_model", None), *getattr(backend, "builtin_fallbacks", ())):
        if model and model != backend.model and model not in chain:
            chain.append(model)
    return tuple(chain)
