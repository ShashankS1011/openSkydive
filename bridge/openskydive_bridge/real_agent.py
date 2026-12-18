"""The openJiuwen computer-use agent behind the AgentPort.

Nothing here can run without the computer-use library, so it is kept to
wiring: every decision lives in a module that is tested without it.
"""

import asyncio
import logging
from typing import Any, Mapping

from .agent_port import Authorize, OnEvent
from .model_config import (
    ANTHROPIC_CLIENT,
    DROP_OUTDATED_THINKING,
    THINKING_BINDING_BETA,
    ModelSettings,
    checks_thinking_history,
    from_env,
)
from .openjiuwen_shapes import AgentFailed, Call, answer_text, as_sent, read_call
from .restart import Refresher

GATED_TOOL = "computer_use"
KEYLESS = "not-needed"
NOT_INSTALLED = "The computer-use agent is not installed"
# With no outputs of its own, openJiuwen's records reach only the root logger and the scrubbed stderr.
OPENJIUWEN_LOGS = {"output": [], "interface_output": [], "performance_output": []}
NO_RUN = "Not run: no task is running."
UNREADABLE = "Not run: the arguments were not one JSON object with a code string. Send the call again."
CHECK_FAILED = "Not run: openSkydive could not check this step. Write it another way, or finish."

_LOG = logging.getLogger(__name__)


def _ignore(kind: str, data: dict[str, Any]) -> None:
    """No run is listening."""


async def _refuse(title: str, code: str, **options: Any) -> str | None:
    """No run is in charge, so nothing may be done, whatever the call asks with (the Authorizer's options)."""
    return NO_RUN


class RealAgent:
    """Builds the agent on first use and keeps it for the life of the bridge."""

    def __init__(self, env: Mapping[str, str]):
        self._env = env
        self._agent = None
        self._building: asyncio.Future | None = None  # the build under way in a worker thread, if any
        self._on_event: OnEvent = _ignore
        self._authorize: Authorize = _refuse
        self._refresher: Refresher | None = None
        self._runs = 0  # runs going on, waiting for the build included: a close put off to the build's end skips

    async def run(self, query: str, conversation_id: str, on_event: OnEvent, authorize: Authorize) -> str:
        self._runs += 1
        try:
            agent = await self._built()
            self._on_event, self._authorize = on_event, authorize
            if self._refresher is not None:
                self._refresher.started()
            try:
                result = await agent.invoke({"query": query, "conversation_id": conversation_id})
            finally:
                self._on_event, self._authorize = _ignore, _refuse
        finally:
            self._runs -= 1
        return answer_text(result)

    async def _built(self):
        """The agent, built on first use in a worker thread: the build takes seconds (3.2 s on the desktop),
        and on the event loop it held up everything else meanwhile, the session's watch for your mouse and
        keyboard and a pause or a stop included.

        Runs that come during the build wait for that one build, not a second one. A stop cancels only the
        run's wait: the build goes on in its thread (a thread cannot be interrupted) and the next run uses the
        agent it leaves. ``_build`` only returns the agent, so nothing can take it while it is half made: the
        future's result is kept in ``_agent``, on the event loop, once the build has ended. A run that comes in
        the same loop step as that end may be given the result through the shield while ``_agent`` is still
        None, which is the same agent. A build that fails is tried again by the next run.
        """
        if self._agent is not None:
            return self._agent
        if self._building is None:
            self._building = asyncio.ensure_future(asyncio.to_thread(self._build))
            self._building.add_done_callback(self._build_ended)
        return await asyncio.shield(self._building)

    def _build_ended(self, building: asyncio.Future) -> None:
        self._building = None
        # The error is taken here too: a run stopped during the build no longer waits for it.
        if not building.cancelled() and building.exception() is None:
            self._agent = building.result()

    def _config(self):
        from computer_use_agent import AgentConfig, RoutingConfig

        # Routing is off so that computer_use is the only tool that can act,
        # which makes it the only tool the authorize rail has to guard.
        # The agent's own wait for an idle desktop stays off: typing the task counts as input
        # to it, and nothing outside can end that wait. openSkydive pauses instead (hands_off.py).
        return AgentConfig(pause_on_user_input=False, routing=RoutingConfig(enabled=False))

    async def close(self) -> None:
        building = self._building
        if building is not None:  # an agent still being built is closed once it is
            try:
                await asyncio.gather(asyncio.shield(building), return_exceptions=True)
            except asyncio.CancelledError:  # the close itself was cancelled: close the agent when it is built
                building.add_done_callback(self._close_when_built)
                raise
        agent, self._agent = self._agent, None
        if agent is not None:
            await agent.close()

    def _close_when_built(self, building: asyncio.Future) -> None:
        """The close a cancelled ``close()`` put off: done only if the agent it built is still kept and no run
        has taken it meanwhile (a run that started during the build goes on with it)."""
        if building.cancelled() or building.exception() is not None:
            return
        if self._agent is not building.result() or self._runs:
            return
        asyncio.ensure_future(self.close()).add_done_callback(_close_failed)

    def _build(self):
        """The agent, made in a worker thread (``_built``), which keeps it."""
        settings = from_env(self._env)
        try:
            send_openjiuwen_logs_to_root()
            from computer_use_agent import create_agent
        except ModuleNotFoundError as error:
            raise AgentFailed(NOT_INSTALLED) from error
        agent = create_agent(
            self._model(settings),
            config=self._config(),
            # openJiuwen adds its own prompt sections in Chinese unless told otherwise.
            language="en",
            on_event=lambda kind, data: self._on_event(kind, data),
            rails=[_list_apps_rail(lambda: self._refresher),
                   _authorize_rail(lambda title, code: self._authorize(title, code))],
        )
        self._refresh_apps(getattr(agent, "toolkit", None))
        return agent

    def _refresh_apps(self, toolkit, mark=lambda event, **fields: None) -> None:
        """List the apps before a task's first computer_use call (the list-apps rail), and once more after
        a call meets an app that restarted (restart.py): the toolkit's computer_use goes through its ``call``."""
        if toolkit is None or not hasattr(toolkit, "call") or not hasattr(toolkit, "connection"):
            return
        authorize = lambda: self._authorize  # noqa: E731 - read at each listing: the run's own
        # The connection is looked up at each call: it is the toolkit's, which may replace it.
        self._refresher = Refresher(toolkit.call, lambda name, inputs: toolkit.connection.call(name, inputs),
                                    authorize, mark)
        toolkit.call = self._refresher.call

    def _model(self, settings: ModelSettings):
        from computer_use_agent.resilience import install_stream_retry
        from openjiuwen.core.foundation.llm import Model, ModelClientConfig, ModelRequestConfig

        key = self._env[settings.api_key_env] if settings.api_key_env else KEYLESS
        headers, thinking = None, {}
        # Only when set: the other providers' config stays as it was, whatever fields this openJiuwen accepts.
        profile = {"endpoint_profile": settings.endpoint_profile} if settings.endpoint_profile else {}
        if settings.client_provider == ANTHROPIC_CLIENT and checks_thinking_history(settings.model):
            headers, thinking = {"anthropic-beta": THINKING_BINDING_BETA}, {"thinking": DROP_OUTDATED_THINKING}
        model = Model(
            model_client_config=ModelClientConfig(
                client_provider=settings.client_provider, api_base=settings.api_base, api_key=key,
                custom_headers=headers, **profile,
            ),
            model_config=ModelRequestConfig(model=settings.model, max_tokens=settings.max_tokens, **thinking),
        )
        install_stream_retry(model)
        return model


def _close_failed(closing: asyncio.Future) -> None:
    """A close nobody awaits: its error is logged, not left for asyncio to report as never retrieved."""
    if not closing.cancelled() and closing.exception() is not None:
        _LOG.warning("Closing the agent after its build failed: %s", type(closing.exception()).__name__)


def send_openjiuwen_logs_to_root() -> None:
    """Stop openJiuwen writing ./logs files, which nothing scrubs, and a second copy of each console line."""
    from openjiuwen.core.common.logging.log_config import configure_log_config

    configure_log_config(OPENJIUWEN_LOGS)


async def screen(arguments: object, authorize: Authorize) -> Call | str:
    """The call to run, as it was checked, or the note the model is told in its place."""
    try:
        call = read_call(arguments)
        if call is None:
            return UNREADABLE
        note = await authorize(call.title, call.code)
    # openJiuwen logs a rail's error and runs the call anyway, so a check that fails must refuse it here.
    except Exception:
        _LOG.exception("The check before a computer_use call failed")
        return CHECK_FAILED
    return call if note is None else note


def _list_apps_rail(refresher):
    """A rail, placed before the authorize rail, that lists the apps before a task's first computer_use
    call (restart.Refresher.before_call): nothing then runs between a call's yes and its dispatch."""
    from openjiuwen.core.single_agent.rail.base import AgentRail, ToolCallInputs

    class ListAppsRail(AgentRail):
        async def before_tool_call(self, ctx):
            inputs = ctx.inputs
            current = refresher()
            if current is not None and isinstance(inputs, ToolCallInputs) and inputs.tool_name == GATED_TOOL:
                await current.before_call()

    return ListAppsRail()


def _authorize_rail(authorize: Authorize):
    """A rail that asks before each computer_use call and skips a refused one."""
    from openjiuwen.core.foundation.llm import ToolMessage
    from openjiuwen.core.single_agent.rail.base import AgentRail, ToolCallInputs

    class AuthorizeRail(AgentRail):
        async def before_tool_call(self, ctx):
            inputs = ctx.inputs
            if not isinstance(inputs, ToolCallInputs) or inputs.tool_name != GATED_TOOL:
                return
            outcome = await screen(inputs.tool_args, authorize)
            if isinstance(outcome, Call):
                # openJiuwen runs these in place of the arguments it was sent, which it would repair if broken.
                inputs.tool_args = as_sent(outcome, inputs.tool_args)
                return
            note = outcome
            # The shared rail contract for rejecting a call: the tool body is
            # skipped and the model is given this result in its place.
            call_id = str(getattr(inputs.tool_call, "id", "") or "")
            ctx.extra["_skip_tool"] = True
            inputs.tool_result = {"error": note}
            inputs.tool_msg = ToolMessage(content=note, tool_call_id=call_id)

    return AuthorizeRail()
