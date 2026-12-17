import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from urllib.request import Request

import pytest

from openskydive_bridge import doctor
from openskydive_bridge.doctor import Ping, Probe, probe
from openskydive_bridge.redact import Redactor

OPENROUTER = {"OPENSKYDIVE_PROVIDER": "openrouter", "OPENSKYDIVE_MODEL": "a/b", "OPENROUTER_API_KEY": "sk-secret"}
ANSWER = json.dumps({"choices": [{"message": {"content": "OK"}}]}).encode()


def runtime(reason: str | None) -> doctor.Importer:
    paths = ModuleType("computer_use.paths")
    setattr(paths, "installed_backend_unavailable_reason", lambda: reason)
    return lambda name: paths if name == "computer_use.paths" else ModuleType(name)


READY = runtime(None)


def missing(module: str) -> doctor.Importer:
    def load(name: str) -> ModuleType:
        if name == module:
            raise ModuleNotFoundError(f"No module named '{module}'")
        return READY(name)

    return load


def answers(body: bytes) -> tuple[list[Request], doctor.Sender]:
    sent: list[Request] = []

    def send(request: Request, timeout: float) -> bytes:
        sent.append(request)
        return body

    return sent, send


def fails(error: Exception) -> doctor.Sender:
    def send(request: Request, timeout: float) -> bytes:
        raise error

    return send


def never(request: Request, timeout: float) -> bytes:
    raise AssertionError("no request was expected")


def test_everything_in_place_without_ping_reports_no_problem_and_sends_nothing() -> None:
    assert probe(False, OPENROUTER, READY, never) == Probe(runtime=None, model=None, ping=None)


def test_a_module_that_does_not_import_is_named() -> None:
    result = probe(False, OPENROUTER, missing("computer_use_agent"), never)
    assert result.runtime is not None and "computer_use_agent" in result.runtime


def test_a_helper_that_cannot_run_gives_its_reason() -> None:
    result = probe(False, OPENROUTER, runtime("the helper is not signed"), never)
    assert result.runtime == "The agent's native helper is not usable: the helper is not signed"


def test_demo_needs_no_key_and_is_never_pinged() -> None:
    env = {"OPENSKYDIVE_PROVIDER": "demo", "OPENSKYDIVE_MODEL": "scripted"}
    assert probe(True, env, READY, never) == Probe(runtime=None, model=None, ping=None)


def test_an_unknown_provider_is_a_model_problem() -> None:
    result = probe(False, {"OPENSKYDIVE_PROVIDER": "acme"}, READY, never)
    assert result.model is not None and "acme" in result.model


def test_a_custom_endpoint_without_an_address_is_a_model_problem() -> None:
    result = probe(False, {"OPENSKYDIVE_PROVIDER": "custom", "OPENSKYDIVE_MODEL": "m"}, READY, never)
    assert result.model is not None and "OPENSKYDIVE_API_BASE" in result.model


def test_a_missing_key_is_not_a_model_problem_and_skips_the_ping() -> None:
    env = {"OPENSKYDIVE_PROVIDER": "openrouter", "OPENSKYDIVE_MODEL": "a/b"}
    assert probe(True, env, READY, never) == Probe(runtime=None, model=None, ping=None)


def test_a_ping_asks_the_chosen_model_for_a_short_answer_with_the_key() -> None:
    sent, send = answers(ANSWER)
    result = probe(True, OPENROUTER, READY, send)
    assert result.ping == Ping(ok=True, reason="")
    [request] = sent
    assert request.full_url == "https://openrouter.ai/api/v1/chat/completions"
    assert request.get_header("Authorization") == "Bearer sk-secret"
    assert isinstance(request.data, bytes)
    body = json.loads(request.data)
    assert body["model"] == "a/b" and body["max_tokens"] <= 32


def test_a_local_model_is_pinged_without_a_key() -> None:
    sent, send = answers(ANSWER)
    probe(True, {"OPENSKYDIVE_PROVIDER": "ollama", "OPENSKYDIVE_MODEL": "llama3"}, READY, send)
    assert sent[0].full_url == "http://localhost:11434/v1/chat/completions"
    assert sent[0].get_header("Authorization") is None


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (doctor.PingError("HTTP 401: No auth credentials found"), "The model key was refused."),
        (doctor.PingError("HTTP 402: requires more credits"), "Your model account is out of credits."),
        (OSError("[Errno 61] Connection refused"), "Couldn't reach https://openrouter.ai/api/v1: [Errno 61]"),
    ],
)
def test_a_failed_ping_says_why_in_plain_words(error: Exception, reason: str) -> None:
    result = probe(True, OPENROUTER, READY, fails(error))
    assert result.ping is not None and not result.ping.ok
    assert result.ping.reason.startswith(reason)


def test_a_reply_that_is_not_a_chat_answer_fails_the_ping() -> None:
    _, send = answers(b"<html>proxy login</html>")
    result = probe(True, OPENROUTER, READY, send)
    assert result.ping == Ping(ok=False, reason="https://openrouter.ai/api/v1 did not send a chat answer: <html>proxy login</html>")


def test_an_answer_without_choices_fails_the_ping() -> None:
    _, send = answers(b'{"error": "nothing here"}')
    result = probe(True, OPENROUTER, READY, send)
    assert result.ping is not None and not result.ping.ok


def test_the_probe_prints_one_json_line_without_the_key(capsys: pytest.CaptureFixture[str]) -> None:
    _, send = answers(ANSWER)
    doctor.report(probe(True, OPENROUTER, READY, send), Redactor.from_env(OPENROUTER))
    line = capsys.readouterr().out
    assert json.loads(line) == {"runtime": None, "model": None, "ping": {"ok": True, "reason": ""}}
    assert "sk-secret" not in line


def run_module(model: dict[str, str], *arguments: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "OPENSKYDIVE_PROVIDER": "custom", "OPENSKYDIVE_MODEL": "m", **model}
    command = [sys.executable, "-m", "openskydive_bridge.doctor", *arguments]
    return subprocess.run(command, env=env, cwd=Path(__file__).parents[1], capture_output=True, text=True, timeout=60)


def run_probe(*arguments: str) -> subprocess.CompletedProcess[str]:
    # Port 9 on loopback refuses at once, so the ping fails without the network.
    return run_module({"OPENSKYDIVE_API_BASE": "http://127.0.0.1:9/v1"}, *arguments)


def test_the_module_pings_only_when_asked() -> None:
    assert json.loads(run_probe().stdout)["ping"] is None
    ping = json.loads(run_probe("--ping").stdout)["ping"]
    assert not ping["ok"] and ping["reason"].startswith("Couldn't reach http://127.0.0.1:9/v1")


def test_the_module_refuses_an_unknown_argument() -> None:
    result = run_probe("--pong")
    assert result.returncode == 2 and result.stdout == ""


def test_the_module_prints_a_failed_ping_without_the_key_it_echoes() -> None:
    key = "c7-41d9e8b2f06a35"  # no generic shape matches it: only its variable's value can catch it
    endpoint = {"OPENSKYDIVE_API_BASE": f"http://127.0.0.1:9/{key}/v1", "OPENSKYDIVE_API_KEY": key}
    line = run_module(endpoint, "--ping").stdout
    assert key not in line
    assert json.loads(line)["ping"]["reason"].startswith("Couldn't reach http://127.0.0.1:9/[redacted]/v1")


ANTHROPIC = {"OPENSKYDIVE_PROVIDER": "anthropic", "OPENSKYDIVE_MODEL": "claude-opus-5-5", "ANTHROPIC_API_KEY": "sk-ant"}
MESSAGE = json.dumps({"type": "message", "role": "assistant", "content": [{"type": "text", "text": "OK"}]}).encode()


def test_provider_anthropic_is_pinged_on_its_messages_api_with_its_own_key_header() -> None:
    # Its address is the Anthropic client's base (model_config), which has no /chat/completions.
    sent, send = answers(MESSAGE)
    result = probe(True, ANTHROPIC, READY, send)
    assert result.ping == Ping(ok=True, reason="")
    [request] = sent
    assert request.full_url == "https://api.anthropic.com/v1/messages"
    assert request.get_header("X-api-key") == "sk-ant"
    assert request.get_header("Anthropic-version")
    assert request.get_header("Authorization") is None
    body = json.loads(request.data)
    assert body["model"] == "claude-opus-5-5" and body["max_tokens"] <= 32


def test_a_chat_completions_answer_from_provider_anthropic_fails_the_ping() -> None:
    _, send = answers(ANSWER)
    result = probe(True, ANTHROPIC, READY, send)
    assert result.ping is not None and not result.ping.ok
