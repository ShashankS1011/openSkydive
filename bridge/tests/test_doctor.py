import importlib
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from importlib.machinery import ModuleSpec
from pathlib import Path
from types import ModuleType
from urllib.request import Request

import pytest

from openskydive_bridge import doctor
from openskydive_bridge.doctor import Ping, Probe, probe
from openskydive_bridge.real_agent import OPENJIUWEN_LOGS
from openskydive_bridge.redact import Redactor

OPENROUTER = {"OPENSKYDIVE_PROVIDER": "openrouter", "OPENSKYDIVE_MODEL": "a/b", "OPENROUTER_API_KEY": "sk-secret"}
BRIDGE = Path(__file__).parents[1]
ANSWER = json.dumps({"choices": [{"message": {"content": "OK"}}]}).encode()


def runtime(reason: str | None) -> doctor.Importer:
    paths = ModuleType("computer_use.paths")
    setattr(paths, "installed_backend_unavailable_reason", lambda: reason)
    log_config = ModuleType("openjiuwen.core.common.logging.log_config")
    setattr(log_config, "configure_log_config", lambda config: None)
    modules = {"computer_use.paths": paths, log_config.__name__: log_config}
    return lambda name: modules[name] if name in modules else ModuleType(name)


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
    result = probe(False, OPENROUTER, missing("computer_use_native_tools.native"), never)
    assert result.runtime is not None and "computer_use_native_tools.native" in result.runtime


def package(name: str, folder: Path) -> ModuleType:
    module = ModuleType(name)
    module.__spec__ = ModuleSpec(name, None, is_package=True)
    module.__spec__.submodule_search_locations = [str(folder)]
    return module


def test_the_module_that_builds_the_agent_is_named_when_only_its_package_imports(tmp_path: Path) -> None:
    # computer_use_agent resolves create_agent from .agent only when asked, so its package imports either way.
    (tmp_path / "agent.py").write_text("", encoding="utf-8")
    cua = package("computer_use_agent", tmp_path)

    def load(name: str) -> ModuleType:
        return cua if name == cua.__name__ else missing("computer_use_agent.agent")(name)

    result = probe(False, OPENROUTER, load, never)
    assert result.runtime == "ModuleNotFoundError: No module named 'computer_use_agent.agent' (in computer_use_agent.agent)"


def test_modules_that_fail_alike_share_one_error_and_each_error_is_named_once(tmp_path: Path) -> None:
    for module in ("agent", "toolkit", "fine", "cli"):
        (tmp_path / f"{module}.py").write_text("", encoding="utf-8")
    cua = package("computer_use_agent", tmp_path)
    errors = {"computer_use_agent.agent": ModuleNotFoundError("No module named 'tqdm'"),
              "computer_use_agent.toolkit": ModuleNotFoundError("No module named 'tqdm'"),
              "computer_use_agent.cli": SyntaxError("invalid syntax")}

    def load(name: str) -> ModuleType:
        if name in errors:
            raise errors[name]
        return cua if name == cua.__name__ else READY(name)

    assert doctor.runtime_problem(load) == (
        "ModuleNotFoundError: No module named 'tqdm' (in 2 modules: computer_use_agent.agent, computer_use_agent.toolkit); "
        "SyntaxError: invalid syntax (in computer_use_agent.cli)"
    )


# The walk never loads these: openJiuwen's Anthropic client imports anthropic, httpx imports httpcore, and openJiuwen's
# HTML compression imports trafilatura, inside the functions an agent turn runs.
@pytest.mark.parametrize("package", ["anthropic", "httpcore", "trafilatura"])
def test_a_package_imported_only_when_the_model_is_called_is_named(package: str) -> None:
    assert doctor.runtime_problem(missing(package)) == f"ModuleNotFoundError: No module named '{package}' (in {package})"


def test_openjiuwen_logs_go_to_the_root_logger_before_the_agent_loads() -> None:
    loaded: list[str] = []
    configured: list[object] = []

    def load(name: str) -> ModuleType:
        loaded.append(name)
        module = READY(name)
        if name == "openjiuwen.core.common.logging.log_config":
            setattr(module, "configure_log_config", lambda config: configured.append((config, list(loaded))))
        return module

    doctor.runtime_problem(load)
    assert configured == [(OPENJIUWEN_LOGS, ["openjiuwen.core.common.logging.log_config"])]


def test_a_log_config_that_fails_in_any_way_is_named_before_the_walk_runs() -> None:
    loaded: list[str] = []

    def configure(config: object) -> None:
        raise AttributeError("module has no attribute 'LogConfig'")

    def load(name: str) -> ModuleType:
        loaded.append(name)
        module = ModuleType(name)
        setattr(module, "configure_log_config", configure)
        return module

    assert doctor.runtime_problem(load) == (
        "AttributeError: module has no attribute 'LogConfig' (in openjiuwen.core.common.logging.log_config)"
    )
    assert loaded == ["openjiuwen.core.common.logging.log_config"]


TREE = {
    "__init__.py": "",
    "good.py": "VALUE = 1\n",
    "broken.py": "import a_module_this_runtime_lacks\n",
    "__main__.py": "raise SystemExit('the entry point ran')\n",
    "sub/__init__.py": "",
    "sub/deep.py": "raise ImportError('deep needs a library this runtime lacks')\n",
    "sub/fine.py": "",
    "lost/__init__.py": "raise ModuleNotFoundError(\"No module named 'gone'\")\n",
    "lost/child.py": "",
}


@pytest.fixture
def walked_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    for name, text in TREE.items():
        path = tmp_path / "walked_tree" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    yield "walked_tree"
    for name in [name for name in sys.modules if name.split(".")[0] == "walked_tree"]:
        del sys.modules[name]


def test_the_walk_names_each_module_that_does_not_import_with_its_error(walked_tree: str) -> None:
    assert doctor.import_failures((walked_tree,), importlib.import_module) == {
        "walked_tree.broken": "ModuleNotFoundError: No module named 'a_module_this_runtime_lacks'",
        "walked_tree.sub.deep": "ImportError: deep needs a library this runtime lacks",
        "walked_tree.lost": "ModuleNotFoundError: No module named 'gone'",
    }


def test_the_walk_loads_the_modules_that_import(walked_tree: str) -> None:
    doctor.import_failures((walked_tree,), importlib.import_module)
    assert {"walked_tree.good", "walked_tree.sub.fine"} <= sys.modules.keys()


def test_the_walk_names_a_package_that_is_not_there() -> None:
    assert doctor.import_failures(("walked_tree_absent",), importlib.import_module) == {
        "walked_tree_absent": "ModuleNotFoundError: No module named 'walked_tree_absent'"
    }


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
    # PYTHONPATH makes the probe this checkout's, whatever copy of the bridge the environment has installed.
    env = {**os.environ, "PYTHONPATH": str(BRIDGE), "OPENSKYDIVE_PROVIDER": "custom", "OPENSKYDIVE_MODEL": "m", **model}
    command = [sys.executable, "-m", "openskydive_bridge.doctor", *arguments]
    # The probe runs from a folder of its own, which it must leave empty: openJiuwen writes ./logs unless told not to.
    with tempfile.TemporaryDirectory() as folder:
        result = subprocess.run(command, env=env, cwd=folder, capture_output=True, text=True, timeout=60)
        assert os.listdir(folder) == []
    return result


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
