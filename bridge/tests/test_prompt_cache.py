"""The body each agent's model sends, caught before it leaves: OpenRouter's carries cache_control marks."""

import json

import pytest

pytest.importorskip("openjiuwen")
httpx = pytest.importorskip("httpx")

from openskydive_bridge.jiuwen_agent import JiuwenAgent  # noqa: E402
from openskydive_bridge.model_config import from_env  # noqa: E402
from openskydive_bridge.real_agent import RealAgent  # noqa: E402

EPHEMERAL = {"type": "ephemeral"}
TOOL = {"type": "function", "function": {"name": "computer_use", "description": "Act on the desktop.",
                                         "parameters": {"type": "object", "properties": {"code": {"type": "string"}}}}}
CHUNK = {"id": "c1", "object": "chat.completion.chunk", "created": 0, "model": "m",
         "choices": [{"index": 0, "delta": {"role": "assistant", "content": "done"}, "finish_reason": "stop"}]}
OPENAI_REPLY = (f"data: {json.dumps(CHUNK)}\n\ndata: [DONE]\n\n").encode()
ANTHROPIC_REPLY = {"id": "msg_1", "type": "message", "role": "assistant", "model": "m",
                   "content": [{"type": "text", "text": "done"}], "stop_reason": "end_turn",
                   "usage": {"input_tokens": 1, "output_tokens": 1}}


def _messages():
    return [{"role": "system", "content": "You use the desktop."}, {"role": "user", "content": "Open Notes."}]


def _catching(sent: list, http=httpx):
    """An HTTP client that keeps each request's body and answers it; ``http`` is the SDK's own httpx package."""
    def handle(request):
        sent.append(json.loads(request.content))
        if request.url.path.endswith("/messages"):
            return http.Response(200, json=ANTHROPIC_REPLY)
        return http.Response(200, content=OPENAI_REPLY, headers={"content-type": "text/event-stream"})

    return http.AsyncClient(transport=http.MockTransport(handle))


async def _openai_body(agent_type, env: dict) -> dict:
    import openai

    model = agent_type(env)._model(from_env(env))
    sent: list = []
    client = openai.AsyncOpenAI(api_key="test", base_url=model.model_client_config.api_base,
                                http_client=_catching(sent), max_retries=0)
    model._client._create_async_openai_client = lambda timeout=None: client
    # The agents read the model through stream (computer-use wraps it with install_stream_retry).
    async for _ in model.stream(_messages(), tools=[TOOL]):
        pass
    assert len(sent) == 1
    return sent[0]


def _marks(body: dict) -> list:
    found = []

    def walk(value, where):
        if isinstance(value, dict):
            if "cache_control" in value:
                found.append((where, value["cache_control"]))
            for key, item in value.items():
                walk(item, f"{where}.{key}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{where}[{index}]")

    walk(body, "")
    return found


@pytest.mark.parametrize("agent_type", [RealAgent, JiuwenAgent])
async def test_openrouter_marks_the_tools_and_the_conversation_for_anthropics_prompt_cache(agent_type):
    body = await _openai_body(agent_type, {"OPENROUTER_API_KEY": "k", "OPENSKYDIVE_MODEL": "anthropic/claude-haiku-5.5"})
    system, user = body["messages"]
    assert body["tools"][-1]["cache_control"] == EPHEMERAL
    assert system["content"] == [{"type": "text", "text": "You use the desktop.", "cache_control": EPHEMERAL}]
    assert user["content"] == [{"type": "text", "text": "Open Notes.", "cache_control": EPHEMERAL}]
    # Anthropic allows four marks in one request.
    assert len(_marks(body)) <= 4


@pytest.mark.parametrize("agent_type", [RealAgent, JiuwenAgent])
async def test_openrouter_sends_no_marks_and_logs_no_warning_for_a_model_that_does_not_take_them(agent_type, caplog):
    import logging

    with caplog.at_level(logging.WARNING):
        body = await _openai_body(agent_type, {"OPENROUTER_API_KEY": "k", "OPENSKYDIVE_MODEL": "openai/gpt-5.6"})
    assert _marks(body) == []
    assert body["messages"] == _messages()
    assert not [r for r in caplog.records if "prompt caching" in r.getMessage()]


async def test_another_openai_compatible_provider_sends_its_body_as_before():
    env = {"OPENSKYDIVE_PROVIDER": "openai", "OPENAI_API_KEY": "k", "OPENSKYDIVE_MODEL": "gpt-5.6"}
    body = await _openai_body(RealAgent, env)
    assert _marks(body) == []
    assert body["messages"] == _messages()


async def test_the_direct_anthropic_path_keeps_its_own_client_and_marks():
    import anthropic

    http = pytest.importorskip("httpx2")  # the Anthropic SDK's own copy of httpx
    env = {"OPENSKYDIVE_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "k", "OPENSKYDIVE_MODEL": "claude-haiku-5-5"}
    model = RealAgent(env)._model(from_env(env))
    assert model.model_client_config.endpoint_profile is None
    sent: list = []
    client = anthropic.AsyncAnthropic(api_key="test", base_url=model.model_client_config.api_base,
                                      http_client=_catching(sent, http), max_retries=0)
    model._client._create_async_anthropic_client = lambda timeout=None: client
    await model.invoke(_messages(), tools=[TOOL])
    assert len(sent) == 1
    body = sent[0]
    # The Messages API's own marks, set by openJiuwen's Anthropic client as before.
    assert body["tools"][-1]["cache_control"] == EPHEMERAL
    assert body["system"][-1]["cache_control"]["type"] == "ephemeral"
