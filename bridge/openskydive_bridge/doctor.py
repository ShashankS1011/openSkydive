"""What `openskydive --doctor` asks the bridge's Python: does the agent runtime load, do the model settings
resolve and, with --ping, does the model answer. Prints one JSON line; the app turns it into the report.
"""

import argparse
import importlib
import json
import os
from dataclasses import asdict, dataclass
from types import ModuleType
from typing import Callable, Mapping
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from openskydive_bridge.failure import reason_for
from openskydive_bridge.model_config import ANTHROPIC_CLIENT, CUSTOM_BASE_VARIABLE, PROVIDER_VARIABLE, ConfigError, MissingKey, ModelSettings, from_env
from openskydive_bridge.redact import Redactor, scrub_tree

Importer = Callable[[str], ModuleType]
Sender = Callable[[Request, float], bytes]

RUNTIME_MODULES = ("computer_use_agent", "computer_use_native_tools.native", "openskydive_bridge.mcp_server")
PING_TIMEOUT = 20.0
PING_MAX_TOKENS = 16


class PingError(RuntimeError):
    """The model's endpoint answered with an error."""


@dataclass(frozen=True)
class Ping:
    ok: bool
    reason: str


@dataclass(frozen=True)
class Probe:
    runtime: str | None
    model: str | None
    ping: Ping | None


def runtime_problem(load: Importer) -> str | None:
    """Why this Python cannot run the agent, or None when it can."""
    for name in RUNTIME_MODULES:
        try:
            load(name)
        except ImportError as error:
            return f"{name} does not load: {error}"
    reason = load("computer_use.paths").installed_backend_unavailable_reason()
    return f"The agent's native helper is not usable: {reason}" if reason else None


# Provider anthropic goes through the Anthropic client (model_config.ANTHROPIC_CLIENT), whose address is the
# API's root: the ping asks its Messages API, as the agent will, not an OpenAI-style /chat/completions.
ANTHROPIC_VERSION = "2023-06-01"


def _request(settings: ModelSettings, env: Mapping[str, str]) -> Request:
    headers = {"Content-Type": "application/json"}
    key = env[settings.api_key_env].strip() if settings.api_key_env is not None else None
    body = {"model": settings.model, "messages": [{"role": "user", "content": "Reply with OK."}],
            "max_tokens": PING_MAX_TOKENS}
    base = settings.api_base.rstrip("/")
    if settings.client_provider == ANTHROPIC_CLIENT:
        headers["anthropic-version"] = ANTHROPIC_VERSION
        if key is not None:
            headers["x-api-key"] = key
        return Request(f"{base}/v1/messages", json.dumps(body).encode(), headers)
    if key is not None:
        headers["Authorization"] = f"Bearer {key}"
    return Request(f"{base}/chat/completions", json.dumps(body).encode(), headers)


def _ping(settings: ModelSettings, env: Mapping[str, str], send: Sender) -> Ping:
    request = _request(settings, env)
    try:
        answer = send(request, PING_TIMEOUT)
    except OSError as error:
        return Ping(ok=False, reason=f"Couldn't reach {settings.api_base}: {reason_for(error)}")
    except PingError as error:
        return Ping(ok=False, reason=reason_for(error))
    if not _is_chat_answer(answer, settings.client_provider == ANTHROPIC_CLIENT):
        unexpected = PingError(f"{settings.api_base} did not send a chat answer: {answer[:200].decode(errors='replace')}")
        return Ping(ok=False, reason=reason_for(unexpected))
    return Ping(ok=True, reason="")


def _is_chat_answer(answer: bytes, messages_api: bool = False) -> bool:
    try:
        reply = json.loads(answer)
    except ValueError:
        return False
    if not isinstance(reply, dict):
        return False
    if messages_api:
        return reply.get("type") == "message" and isinstance(reply.get("content"), list)
    return bool(reply.get("choices"))


def probe(ping: bool, env: Mapping[str, str], load: Importer, send: Sender) -> Probe:
    runtime = runtime_problem(load)
    # Demo is scripted: no model settings to resolve and nothing to ping.
    if (env.get(PROVIDER_VARIABLE) or "").strip().lower() == "demo":
        return Probe(runtime=runtime, model=None, ping=None)
    try:
        settings = from_env(env)
    except MissingKey as error:
        # A missing key is the app's own check; a custom endpoint's address belongs to the model settings.
        model = str(error) if error.variable == CUSTOM_BASE_VARIABLE else None
        return Probe(runtime=runtime, model=model, ping=None)
    except ConfigError as error:
        return Probe(runtime=runtime, model=str(error), ping=None)
    return Probe(runtime=runtime, model=None, ping=_ping(settings, env, send) if ping else None)


def send_request(request: Request, timeout: float) -> bytes:
    try:
        with urlopen(request, timeout=timeout) as response:
            body: bytes = response.read()
            return body
    except HTTPError as error:
        raise PingError(f"HTTP {error.code}: {error.read().decode(errors='replace')[:500]}") from error


def report(result: Probe, redactor: Redactor) -> None:
    print(json.dumps(scrub_tree(asdict(result), redactor.scrub)))


def main() -> None:
    parser = argparse.ArgumentParser(description="Reports on the agent runtime and the model, as one JSON line.")
    parser.add_argument("--ping", action="store_true", help="send the model one short request")
    report(probe(parser.parse_args().ping, os.environ, importlib.import_module, send_request), Redactor.from_env(os.environ))


if __name__ == "__main__":
    main()
