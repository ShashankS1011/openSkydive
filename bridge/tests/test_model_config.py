import pytest

from openskydive_bridge.model_config import (
    DROP_OUTDATED_THINKING, MAX_OUTPUT_TOKENS, THINKING_BINDING_BETA, MissingKey, ModelSettings, UnknownProvider,
    checks_thinking_history, from_env, resolve,
)

KEYS = {
    "OPENROUTER_API_KEY": "k-or", "OPENAI_API_KEY": "k-oa", "ANTHROPIC_API_KEY": "k-an", "GEMINI_API_KEY": "k-ge",
}


@pytest.mark.parametrize(
    ("provider", "api_base", "key_env"),
    [
        ("openai", "https://api.openai.com/v1", "OPENAI_API_KEY"),
        ("google", "https://generativelanguage.googleapis.com/v1beta/openai/", "GEMINI_API_KEY"),
    ],
)
def test_hosted_providers_have_a_fixed_address_and_name_their_key_variable(provider, api_base, key_env):
    assert resolve(provider, "some-model", KEYS) == ModelSettings(
        api_base=api_base, api_key_env=key_env, model="some-model", client_provider="OpenAI"
    )


def test_anthropic_goes_through_the_anthropic_client_which_caches_the_prompt():
    assert resolve("anthropic", "claude-sonnet-5-5", KEYS) == ModelSettings(
        api_base="https://api.anthropic.com", api_key_env="ANTHROPIC_API_KEY", model="claude-sonnet-5-5",
        client_provider="Anthropic"
    )


@pytest.mark.parametrize("model", ["anthropic/claude-haiku-5.5", "~anthropic/claude-sonnet-latest", "qwen/qwen3-max"])
def test_openrouter_stays_on_the_openai_compatible_endpoint_and_names_it_for_prompt_caching(model):
    assert resolve("openrouter", model, KEYS) == ModelSettings(
        api_base="https://openrouter.ai/api/v1", api_key_env="OPENROUTER_API_KEY", model=model, client_provider="OpenAI",
        endpoint_profile="openrouter",
    )


@pytest.mark.parametrize("model", ["openai/gpt-5.6", "moonshotai/kimi-k3", "claude-haiku-5.5", "openrouter/auto"])
def test_openrouter_models_it_does_not_cache_get_no_profile_so_no_warning_each_call(model):
    assert resolve("openrouter", model, KEYS) == ModelSettings(
        api_base="https://openrouter.ai/api/v1", api_key_env="OPENROUTER_API_KEY", model=model, client_provider="OpenAI"
    )


@pytest.mark.parametrize(("provider", "model"), [
    ("anthropic", "claude-sonnet-5-5"), ("openai", "gpt-5.6"), ("openrouter", "openai/gpt-5.6"),
    ("ollama", "llama"),
])
def test_a_config_without_a_profile_sends_no_endpoint_profile_field(provider, model):
    pytest.importorskip("openjiuwen")
    from openskydive_bridge.real_agent import RealAgent

    config = RealAgent(KEYS)._model(resolve(provider, model, KEYS)).model_client_config
    assert "endpoint_profile" not in config.model_fields_set
    assert config.endpoint_profile is None


def test_an_openrouter_model_it_caches_sends_the_profile():
    pytest.importorskip("openjiuwen")
    from openskydive_bridge.real_agent import RealAgent

    config = RealAgent(KEYS)._model(resolve("openrouter", "anthropic/claude-haiku-5.5", KEYS)).model_client_config
    assert config.endpoint_profile == "openrouter"


@pytest.mark.parametrize("provider", ["openai", "anthropic", "google", "ollama", "lmstudio"])
def test_only_openrouter_names_an_endpoint_profile(provider):
    assert resolve(provider, "m", KEYS).endpoint_profile is None
    assert resolve("custom", "m", {"OPENSKYDIVE_API_BASE": "https://llm.example/v1"}).endpoint_profile is None


def test_custom_stays_openai_compatible_even_for_claude_models():
    env = {"OPENSKYDIVE_API_BASE": "https://llm.example/v1"}
    assert resolve("custom", "claude-sonnet-5-5", env).client_provider == "OpenAI"


@pytest.mark.parametrize(
    ("provider", "api_base"), [("ollama", "http://localhost:11434/v1"), ("lmstudio", "http://localhost:1234/v1")]
)
def test_local_providers_need_no_key(provider, api_base):
    assert resolve(provider, "llama", {}) == ModelSettings(
        api_base=api_base, api_key_env=None, model="llama", client_provider="OpenAI"
    )


@pytest.mark.parametrize(
    ("provider", "key_env"),
    [("openrouter", "OPENROUTER_API_KEY"), ("openai", "OPENAI_API_KEY"), ("anthropic", "ANTHROPIC_API_KEY"),
     ("google", "GEMINI_API_KEY")],
)
def test_a_missing_key_is_an_error_that_names_the_variable(provider, key_env):
    with pytest.raises(MissingKey) as error:
        resolve(provider, "m", {})
    assert key_env in str(error.value)


def test_an_empty_key_counts_as_missing():
    with pytest.raises(MissingKey):
        resolve("openai", "m", {"OPENAI_API_KEY": "  "})


def test_settings_never_hold_the_key_itself():
    assert "k-oa" not in repr(resolve("openai", "m", KEYS))


def test_custom_takes_its_address_and_key_from_the_environment():
    env = {"OPENSKYDIVE_API_BASE": "https://llm.example/v1", "OPENSKYDIVE_API_KEY": "k"}
    assert resolve("custom", "m", env) == ModelSettings(
        api_base="https://llm.example/v1", api_key_env="OPENSKYDIVE_API_KEY", model="m", client_provider="OpenAI"
    )


def test_custom_without_a_key_is_allowed_for_servers_that_need_none():
    assert resolve("custom", "m", {"OPENSKYDIVE_API_BASE": "http://box:8000/v1"}).api_key_env is None


def test_custom_without_an_address_is_an_error_that_names_the_variable():
    with pytest.raises(MissingKey) as error:
        resolve("custom", "m", {})
    assert "OPENSKYDIVE_API_BASE" in str(error.value)


def test_an_unknown_provider_is_an_error_that_lists_the_known_ones():
    with pytest.raises(UnknownProvider) as error:
        resolve("skynet", "m", {})
    assert "openrouter" in str(error.value)


def test_provider_names_are_not_case_sensitive():
    assert resolve("Ollama", "m", {}).api_base == "http://localhost:11434/v1"


def test_the_environment_picks_the_provider_and_model():
    env = {"OPENSKYDIVE_PROVIDER": "ollama", "OPENSKYDIVE_MODEL": "qwen3"}
    assert from_env(env) == resolve("ollama", "qwen3", env)


def test_the_default_is_a_small_model_on_openrouter():
    assert from_env(KEYS) == resolve("openrouter", "anthropic/claude-haiku-5.5", KEYS)


def test_each_call_asks_for_a_bounded_number_of_output_tokens():
    # Without a limit, OpenRouter reserves the model's maximum (65536) against the balance.
    assert from_env(KEYS).max_tokens == MAX_OUTPUT_TOKENS == 8192


def test_the_output_limit_can_be_changed():
    assert from_env({**KEYS, "OPENSKYDIVE_MAX_TOKENS": "2048"}).max_tokens == 2048


@pytest.mark.parametrize("value", ["", "lots", "0", "-5"])
def test_an_unusable_output_limit_falls_back_to_the_default(value):
    assert from_env({**KEYS, "OPENSKYDIVE_MAX_TOKENS": value}).max_tokens == MAX_OUTPUT_TOKENS


def test_the_real_model_is_built_with_the_output_limit():
    pytest.importorskip("openjiuwen")
    from openskydive_bridge.real_agent import RealAgent

    env = {"OPENROUTER_API_KEY": "k", "OPENSKYDIVE_MAX_TOKENS": "900"}
    model = RealAgent(env)._model(from_env(env))
    assert model.model_config.max_tokens == 900


def test_the_agents_own_input_wait_stays_off_because_openskydive_pauses_instead():
    pytest.importorskip("openjiuwen")
    from openskydive_bridge.real_agent import RealAgent

    assert RealAgent({})._config().pause_on_user_input is False
    assert RealAgent({"OPENSKYDIVE_PAUSE_ON_INPUT": "1"})._config().pause_on_user_input is False


@pytest.mark.parametrize(
    ("provider", "model", "client"),
    [("anthropic", "claude-sonnet-5-5", "AnthropicModelClient"),
     ("openrouter", "anthropic/claude-haiku-5.5", "OpenAIModelClient"),
     ("openrouter", "openai/gpt-5.6", "OpenAIModelClient"),
     ("openai", "gpt-5.6", "OpenAIModelClient")],
)
def test_the_real_model_uses_the_client_the_settings_name(provider, model, client):
    pytest.importorskip("openjiuwen")
    from openskydive_bridge.real_agent import RealAgent

    model_obj = RealAgent(KEYS)._model(resolve(provider, model, KEYS))
    assert type(model_obj._client).__name__ == client


@pytest.mark.parametrize(("model", "checks"), [
    ("claude-sonnet-5-5", True), ("claude-opus-5-5", True), ("claude-haiku-5-5", True), ("claude-fable-5-1", True),
    ("claude-fable-5-2", True), ("claude-sonnet-6", True), ("Claude-Opus-5-5", True),
    ("claude-sonnet-5-5-20261001", True), ("claude-opus-5-5@20261001", True), ("claude-opus-5-5[1m]", True),
    ("claude-opus-5-20260501", False), ("claude-sonnet-latest", False), ("anthropic/claude-sonnet-5.5", False),
    ("claude-opus-5", False), ("claude-sonnet-5", False), ("claude-opus-4-8", False), ("claude-haiku-4-5", False),
    ("claude-sonnet-4-20250514", False), ("claude-opus-4-1-20250805", False), ("claude-3-5-sonnet-20241022", False),
    ("gpt-5.6", False), ("", False),
])
def test_which_models_refuse_thinking_sent_back_after_history_changed(model, checks):
    assert checks_thinking_history(model) is checks


@pytest.mark.parametrize(("model", "drops"), [("claude-sonnet-5-5", True), ("claude-haiku-4-5", False)])
def test_the_anthropic_client_drops_outdated_thinking_on_the_models_that_check_it(model, drops):
    pytest.importorskip("openjiuwen")
    from openskydive_bridge.real_agent import RealAgent

    model_obj = RealAgent(KEYS)._model(resolve("anthropic", model, KEYS))
    request = model_obj.model_config.model_dump()
    client = model_obj.model_client_config
    assert (request.get("thinking") == DROP_OUTDATED_THINKING) is drops
    assert ((client.custom_headers or {}).get("anthropic-beta") == THINKING_BINDING_BETA) is drops

