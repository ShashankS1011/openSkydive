"""Which model endpoint to use, worked out from names alone.

Keys are never read here: settings name the variable that holds the key.
"""

import re
from dataclasses import dataclass, replace
from typing import Mapping

DEFAULT_PROVIDER = "openrouter"
DEFAULT_MODEL = "anthropic/claude-haiku-5.5"
PROVIDER_VARIABLE = "OPENSKYDIVE_PROVIDER"
MODEL_VARIABLE = "OPENSKYDIVE_MODEL"
CUSTOM_BASE_VARIABLE = "OPENSKYDIVE_API_BASE"
CUSTOM_KEY_VARIABLE = "OPENSKYDIVE_API_KEY"
MAX_TOKENS_VARIABLE = "OPENSKYDIVE_MAX_TOKENS"
# Each call's output limit. Unset, OpenRouter reserves the model's maximum against the balance,
# so a small balance fails every call; one step of computer use needs far less.
MAX_OUTPUT_TOKENS = 8192
# Most providers are reached through their OpenAI-compatible endpoint.
CLIENT_PROVIDER = "OpenAI"
# OpenRouter caches an Anthropic model's prompt only where the request marks it with cache_control. openJiuwen's
# OpenAI client adds the marks (the last tool, the first message, the end of the prefix shared with the previous
# call and the last message) once told the endpoint is OpenRouter; without it no mark is sent and no call hits.
OPENROUTER_PROFILE = "openrouter"
# The model makers whose models openJiuwen marks there (its OPENROUTER_EXPLICIT_PROMPT_CACHING_PROVIDERS). Other
# models get no profile: openJiuwen would only log a warning on every call that it adds no marks for them.
_OPENROUTER_CACHED_MAKERS = frozenset({"anthropic", "qwen"})
# Provider anthropic is reached through openJiuwen's Anthropic client (the Messages API), which marks the
# tools, the system prompt and the conversation for prompt caching: each step's call then reads the long
# unchanged prefix from the cache.
ANTHROPIC_CLIENT = "Anthropic"
# That client sends each signed thinking block back. A block stays valid only while everything before it
# is unchanged, and computer-use rewrites earlier tool replies before each call (it drops older
# screenshots and cuts older trees short), so on the models that check this the next call is refused.
# With this setting the API drops the outdated blocks instead and the call goes on; the model thinks
# again where they were. It needs adaptive thinking, which these models use anyway.
THINKING_BINDING_BETA = "thinking-binding-controls-2026-08-01"
DROP_OUTDATED_THINKING = {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
# Claude models from 5.1 on (Opus 5.5, Sonnet 5.5, Haiku 5.5, Fable 5.1 and later) check it.
_CHECKS_THINKING_FROM = (5, 1)
# claude-<family>-<major>[-<minor>], then the end or a date, a snapshot or a context suffix. Names it does not
# parse (aliases such as claude-sonnet-latest, other naming schemes) get no setting; failure.py then names the
# cause if the API refuses a call.
_CLAUDE_VERSION = re.compile(r"^claude-[a-z]+-(\d+)(?:-(\d{1,2}))?(?:$|[-@\[])")

# provider -> (address, variable that holds its key or None when it needs none)
_PROVIDERS: Mapping[str, tuple[str, str | None]] = {
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
    "anthropic": ("https://api.anthropic.com", "ANTHROPIC_API_KEY"),
    "google": ("https://generativelanguage.googleapis.com/v1beta/openai/", "GEMINI_API_KEY"),
    "ollama": ("http://localhost:11434/v1", None),
    "lmstudio": ("http://localhost:1234/v1", None),
}
CUSTOM = "custom"
# Every variable that may hold a model key the bridge is given.
KEY_VARIABLES = (*(key for _, key in _PROVIDERS.values() if key is not None), CUSTOM_KEY_VARIABLE)


class ConfigError(ValueError):
    """The model settings cannot be used as they are."""


class MissingKey(ConfigError):
    """A variable the chosen provider needs is not set."""

    def __init__(self, variable: str, provider: str):
        super().__init__(f"Set {variable} to use the {provider} provider.")
        self.variable = variable


class UnknownProvider(ConfigError):
    def __init__(self, provider: str):
        known = ", ".join([*_PROVIDERS, CUSTOM])
        super().__init__(f"Unknown provider {provider!r}. Choose one of: {known}.")


@dataclass(frozen=True)
class ModelSettings:
    api_base: str
    api_key_env: str | None
    model: str
    client_provider: str = CLIENT_PROVIDER
    max_tokens: int = MAX_OUTPUT_TOKENS
    endpoint_profile: str | None = None


def checks_thinking_history(model: str) -> bool:
    """Whether this Anthropic model refuses a thinking block sent back after earlier messages changed."""
    found = _CLAUDE_VERSION.match(model.strip().lower())
    return bool(found) and (int(found[1]), int(found[2] or 0)) >= _CHECKS_THINKING_FROM


def _openrouter_caches(model: str) -> bool:
    """Whether openJiuwen marks this OpenRouter model's prompt for caching: maker/model, read as it reads it."""
    maker, slash, _ = model.partition("/")
    return bool(slash) and maker.lstrip("~").lower() in _OPENROUTER_CACHED_MAKERS


def _is_set(env: Mapping[str, str], variable: str) -> bool:
    return bool((env.get(variable) or "").strip())


def _custom(model: str, env: Mapping[str, str]) -> ModelSettings:
    if not _is_set(env, CUSTOM_BASE_VARIABLE):
        raise MissingKey(CUSTOM_BASE_VARIABLE, CUSTOM)
    key_env = CUSTOM_KEY_VARIABLE if _is_set(env, CUSTOM_KEY_VARIABLE) else None
    return ModelSettings(api_base=env[CUSTOM_BASE_VARIABLE].strip(), api_key_env=key_env, model=model)


def resolve(provider: str, model: str, env: Mapping[str, str]) -> ModelSettings:
    name = provider.strip().lower()
    if name == CUSTOM:
        return _custom(model, env)
    if name not in _PROVIDERS:
        raise UnknownProvider(provider)
    api_base, key_env = _PROVIDERS[name]
    if key_env is not None and not _is_set(env, key_env):
        raise MissingKey(key_env, name)
    if name == "anthropic":
        return ModelSettings(api_base=api_base, api_key_env=key_env, model=model, client_provider=ANTHROPIC_CLIENT)
    if name == "openrouter" and _openrouter_caches(model):
        return ModelSettings(api_base=api_base, api_key_env=key_env, model=model, endpoint_profile=OPENROUTER_PROFILE)
    return ModelSettings(api_base=api_base, api_key_env=key_env, model=model)


def from_env(env: Mapping[str, str]) -> ModelSettings:
    """Settings chosen by OPENSKYDIVE_PROVIDER and OPENSKYDIVE_MODEL."""
    provider = (env.get(PROVIDER_VARIABLE) or "").strip() or DEFAULT_PROVIDER
    model = (env.get(MODEL_VARIABLE) or "").strip() or DEFAULT_MODEL
    return replace(resolve(provider, model, env), max_tokens=_max_tokens(env))


def _max_tokens(env: Mapping[str, str]) -> int:
    try:
        value = int((env.get(MAX_TOKENS_VARIABLE) or "").strip())
    except ValueError:
        return MAX_OUTPUT_TOKENS
    return value if value > 0 else MAX_OUTPUT_TOKENS
