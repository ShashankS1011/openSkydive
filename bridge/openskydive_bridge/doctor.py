"""What `openskydive --doctor` asks the bridge's Python: does the agent runtime load, do the model settings
resolve and, with --ping, does the model answer. Prints one JSON line; the app turns it into the report.
"""

import argparse
import importlib
import json
import os
import pkgutil
from dataclasses import asdict, dataclass
from types import ModuleType
from typing import Callable, Mapping
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from openskydive_bridge.failure import reason_for
from openskydive_bridge.model_config import ANTHROPIC_CLIENT, CUSTOM_BASE_VARIABLE, PROVIDER_VARIABLE, ConfigError, MissingKey, ModelSettings, from_env
from openskydive_bridge.real_agent import OPENJIUWEN_LOGS
from openskydive_bridge.redact import Redactor, scrub_tree

Importer = Callable[[str], ModuleType]
Sender = Callable[[Request, float], bytes]

# Loaded first and configured as real_agent.send_openjiuwen_logs_to_root does: otherwise the modules below
# make openJiuwen write ./logs files.
LOG_CONFIG = "openjiuwen.core.common.logging.log_config"
# The code the app runs, walked module by module: a package such as computer_use_agent resolves what it exports
# only when asked, so importing it alone proves nothing. Of computer_use_native_tools the app loads only .native;
# its other modules are build-time tools that import packages the runtime does not carry.
WALKED = (
    "openskydive_bridge", "computer_use_agent", "computer_use_mcp", "computer_use", "computer_use_native_tools.native",
)
# A package's __main__ is its program: importing computer_use_mcp.__main__ starts the MCP server on stdin.
ENTRY_POINT = "__main__"
# Packages that code on an agent turn's path imports only inside a function, so the walk never loads them:
# - anthropic: openJiuwen's Anthropic client, which provider anthropic uses (model_config.ANTHROPIC_CLIENT).
# - httpcore: httpx imports it when it builds a client, for every provider.
# - trafilatura: openJiuwen's context engine imports it by name in a try when it compresses HTML; without it the
#   compression is skipped and nothing fails.
CALL_TIME_PACKAGES = ("anthropic", "httpcore", "trafilatura")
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
    """Why this Python cannot run the agent, or None; sends openJiuwen's logs to the root logger first."""
    try:
        load(LOG_CONFIG).configure_log_config(OPENJIUWEN_LOGS)
    # Without it the walk would make openJiuwen write ./logs files, so the walk does not run.
    except Exception as error:
        return _describe({LOG_CONFIG: _error_text(error)})
    failures = import_failures(WALKED, load)
    for package in CALL_TIME_PACKAGES:
        _load(package, load, failures)
    if failures:
        return _describe(failures)
    reason = load("computer_use.paths").installed_backend_unavailable_reason()
    return f"The agent's native helper is not usable: {reason}" if reason else None


def import_failures(packages: tuple[str, ...], load: Importer) -> dict[str, str]:
    """Each module of these packages and their subpackages that does not import, with its error."""
    failures: dict[str, str] = {}
    for package in packages:
        _walk(package, load, failures)
    return failures


def _walk(name: str, load: Importer, failures: dict[str, str]) -> None:
    module = _load(name, load, failures)
    # A plain module has no search locations; a package's modules are walked below it. A folder without
    # __init__.py is not listed, so it is not walked.
    folders = module.__spec__.submodule_search_locations if module is not None and module.__spec__ is not None else None
    for found in pkgutil.iter_modules(folders or [], f"{name}."):
        if found.name.rpartition(".")[2] != ENTRY_POINT:
            _walk(found.name, load, failures)


def _load(name: str, load: Importer, failures: dict[str, str]) -> ModuleType | None:
    try:
        return load(name)
    # Any error stops the module from loading; it is reported, with its type, not raised.
    except Exception as error:
        failures[name] = _error_text(error)
        return None


def _error_text(error: Exception) -> str:
    return f"{type(error).__name__}: {error}"


def _describe(failures: dict[str, str]) -> str:
    # One line for the --doctor report, the cause first: modules that fail with the same error share it.
    names_by_error: dict[str, list[str]] = {}
    for name, error in failures.items():
        names_by_error.setdefault(error, []).append(name)
    return "; ".join(
        f"{error} (in {names[0]})" if len(names) == 1 else f"{error} (in {len(names)} modules: {', '.join(names)})"
        for error, names in names_by_error.items()
    )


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
