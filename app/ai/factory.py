from __future__ import annotations

from app.config.settings import ConfigError


def build_provider(settings):
    """LLM_PROVIDER: none (default) | mock (dev/test only) | anthropic | groq."""
    name = settings.env.get("LLM_PROVIDER", "none").strip().lower()
    if name in ("", "none"):
        return None
    if name == "mock":
        if settings.app_env == "production":
            raise ConfigError("LLM_PROVIDER=mock is not allowed in production")
        from .mock import RuleBasedMockLLM
        return RuleBasedMockLLM()
    if name == "anthropic":
        key, model = settings.get("LLM_API_KEY"), settings.get("LLM_MODEL")
        if not key or not model:
            raise ConfigError("LLM_PROVIDER=anthropic needs LLM_API_KEY and LLM_MODEL (not placeholders)")
        from .anthropic_provider import AnthropicProvider
        return AnthropicProvider(key, model)
    if name == "groq":
        key, model = settings.get("LLM_API_KEY"), settings.get("LLM_MODEL")
        if not key or not model:
            raise ConfigError("LLM_PROVIDER=groq needs LLM_API_KEY and LLM_MODEL (not placeholders)")
        from .groq_provider import DEFAULT_BASE_URL, GroqProvider
        return GroqProvider(key, model, settings.get("LLM_BASE_URL") or DEFAULT_BASE_URL)
    raise ConfigError(f"unknown LLM_PROVIDER '{name}' (use none | mock | anthropic | groq)")
