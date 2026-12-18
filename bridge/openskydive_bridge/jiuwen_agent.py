"""An agent assembled here on openJiuwen's DeepAgent, chosen with OPENSKYDIVE_AGENT=jiuwen.

The default agent (``real_agent.RealAgent``) is computer-use's ``ComputerUseAgent``. That agent
always installs ``ComputerUseRail``, whose ``before_model_call`` rewrites earlier tool replies
before every model call (older screenshots dropped, repeated trees and long text cut). A rewrite
in the middle of a task changes what an Anthropic thinking block was signed over and moves the
start of the cached prefix, and callers can add rails but not remove that one.

So this agent assembles the same parts itself: computer-use's toolkit (its ``computer_use`` tool,
one MCP connection to the driver, its system prompt), the model and the authorize rail of the
default agent, and tools and rails of our own: ``run_plan`` carries out several steps of one app
in one call, each asked about like a ``computer_use`` call, run through the same connection and
checked on the app's tree (``plan_runner``). A new instruction while the task runs (``steer``)
goes to openJiuwen's steering queue and is read at the next model call, in the same run
(``steering``); a plan stops at its next step for it. Within a turn the conversation is only appended to; earlier
replies are compacted at most once per turn, before its first model call, when nothing signed in
that turn can be affected.

Nothing here can run without the computer-use library, so it is kept to wiring; the decisions
are in rails that are tested with stand-ins.
"""

import asyncio
import logging
from typing import Any

from .model_config import from_env
from .openjiuwen_shapes import AgentFailed
from .plan_runner import HELD, Held, PlanState, Reply
from .plan_steps import PROMPT_SECTION
from .real_agent import NOT_INSTALLED, RealAgent, _authorize_rail, send_openjiuwen_logs_to_root
from .run_log import RunLog, folder
from .steering import Steering
from .window_frames import DeliveredFrames

AGENT_VARIABLE = "OPENSKYDIVE_AGENT"
CHOICE = "jiuwen"
NAME = "openskydive_agent"
DESCRIPTION = "Operates desktop applications for the user through their user interfaces."
# How long a stop waits for the framework to wind its loop down before the cancellation alone ends it.
ABORT_WAIT = 0.5
# What a computer_use call of a reply gets in place of running once the user gave a new instruction.
STEERED_NOTE = "Not run: the user gave a new instruction, which comes next. Read it before acting again."
# How long one driver call of a plan may take; the bridge's question before it is not counted.
DRIVER_TIMEOUT = 120.0

_LOG = logging.getLogger(__name__)


DEFAULT_CHOICES = ("", "default")


def chosen(env) -> bool:
    """Whether the bridge's settings choose this agent instead of the default one.

    Any other value is refused, not taken for the default: a misspelt choice would otherwise run the
    agent the user did not pick without a word (PR #6 coverage review).
    """
    value = (env.get(AGENT_VARIABLE) or "").strip().lower()
    if value == CHOICE:
        return True
    if value in DEFAULT_CHOICES:
        return False
    raise ValueError(f"{AGENT_VARIABLE}={value!r} is not an agent: set it to {CHOICE!r}, or to 'default' or "
                     "nothing for the default agent")


# What this agent reads off the run's authorize besides calling it. The bridge's Authorizer has every one, read
# directly from it; test_jiuwen_agent checks that it does, so a renamed part fails a test rather than turning into
# a fallback here. Only an authorize that is not the Authorizer may lack them, and then gets the fallback given
# with the part: between runs it is real_agent's ``_refuse``, and tests use stand-in functions that carry some.
AUTHORIZER_PARTS = ("revoke", "revoke_all", "user_moved", "hands_busy", "hands_free", "holds", "saw", "may_look")


POINTER = "COMPUTER_USE_POINTER"  # the driver's switch for its agent cursor (SHOW-02), read once when it starts


def driver_env(env, area_possible: bool) -> dict[str, str]:
    """What the bridge adds to the driver's launch environment: its agent cursor off where watch_and_click's area
    mode can run, unless ``COMPUTER_USE_POINTER`` is set (the driver then gets that value, as it always has).

    The cursor is drawn by the driver around each click and roughly triples a click's time (QA, the area loop:
    362 ms with it, 108 ms without), which leaves no room in ``watch_area.MAX_AGE``. The driver reads the switch
    once, when it starts, and one driver serves the whole run, so it cannot be off for the area loop alone: where
    the local model can run, it is off for the run. What shows the agent at work instead: the overlay's own step
    titles and questions (the area mode's with its picture of the area and the target), and the pill while the
    area loop clicks. Nothing that stops a run reads the cursor (``desk_input`` reads the real pointer).
    """
    if POINTER in env or not area_possible:
        return {}
    return {POINTER: "0"}


def with_driver_env(config, extra: dict[str, str]):
    """``config`` (computer-use's ``AgentConfig``) with ``extra`` in its driver's launch environment."""
    if not extra:
        return config
    import dataclasses

    mcp = config.mcp_config()
    return dataclasses.replace(config, mcp=dataclasses.replace(mcp, env={**mcp.env, **extra}))


def area_possible(env, system: str | None = None) -> bool:
    """Where watch_and_click's area mode may be offered, as far as can be told before the driver starts: a local
    model that is not on the CPU, on macOS or Windows (``jiuwen_local_tools.local_tools`` checks the rest)."""
    import sys

    from .locate_model import Unavailable, choose, cpu_named

    if (system or sys.platform) not in ("darwin", "win32") or cpu_named(env):
        return False
    return not isinstance(choose(env), Unavailable)


class JiuwenAgent(RealAgent):
    """The default agent's port, model, configuration and authorize rail, around a loop assembled here."""

    def __init__(self, env):
        super().__init__(env)
        self._plans = PlanState()
        self._log_folder = folder(env)
        self._run_log = RunLog.off()
        self._steering = Steering()

    def steer(self, text: str) -> bool:
        """A new instruction for the run going on: read at its next model call. False when none is going."""
        taken = self._steering.push(text)
        if taken:
            self._run_log.mark("steered", text_len=len(text))
            revoke = self._part("revoke_all", None)
            if revoke is not None:  # repeated clicking agreed to before ends now, not at the loop's next check
                revoke()
        return taken

    def steered(self) -> bool:
        return self._steering.pending()

    def holds(self) -> int:
        return self._part("holds", 0)

    def _part(self, name: str, fallback: Any) -> Any:
        """One of ``AUTHORIZER_PARTS``: the Authorizer's own, or ``fallback`` for an authorize without it."""
        if name not in AUTHORIZER_PARTS:
            raise ValueError(f"{name!r} is not one of AUTHORIZER_PARTS")
        from .authorizer import Authorizer

        if isinstance(self._authorize, Authorizer):
            return getattr(self._authorize, name)  # never the fallback: a part it lacks fails here
        return getattr(self._authorize, name, fallback)

    def _agreement_hooks(self) -> dict:
        """watch_and_click's ways to the run's Authorizer, each read when it is called (the run's own)."""
        from .hands import no_overlay

        return {
            "revoke": lambda agreement: self._part("revoke", lambda _: None)(agreement),
            "user_moved": lambda: self._part("user_moved", lambda: None)(),
            "hands_busy": lambda agreement, seconds: self._part("hands_busy", no_overlay)(agreement, seconds),
            "hands_free": lambda agreement: self._part("hands_free", lambda _: None)(agreement),
        }

    async def run(self, query: str, conversation_id: str, on_event, authorize) -> str:
        """As the default agent's run, with the run's timings written to the run log."""
        log = self._run_log = RunLog.start(self._log_folder)
        log.mark("task_received", query_len=len(query))
        result = "failed"
        self._runs += 1  # from the start, waiting for the build included (RealAgent._close_when_built)
        try:
            # Taken from the start: a follow-up during the build is this run's next instruction, not a new task.
            self._steering.started()
            if self._agent is None:
                started = log.now()
                await self._built()  # off the event loop: a pause or a stop during it is heard (RealAgent._built)
                log.mark("agent_built", ms=log.ms_since(started))
            answer = await super().run(query, conversation_id, on_event, authorize)
            # Instructions that came after the last model call: the next turn of the same run.
            while left := self._steering.take():
                answer = await super().run("\n\n".join(left), conversation_id, on_event, authorize)
            result = "answered"
            return answer
        except asyncio.CancelledError:
            result = "stopped"
            raise
        except Exception as error:
            result = type(error).__name__
            raise
        finally:
            self._runs -= 1
            self._steering.ended()
            log.mark("run_ended", result=result)
            self._run_log = RunLog.off()

    def _config(self):
        return with_driver_env(super()._config(), driver_env(self._env, area_possible(self._env)))

    def _record_plan(self, outcome) -> None:
        self._run_log.mark("plan", before=outcome.before, steps=outcome.records, complete=outcome.complete,
                           finished=outcome.finished, refused=outcome.refused, cut=outcome.cut)

    def _record_local(self, tool: str, record: dict) -> None:
        self._run_log.mark(tool, **record)

    def _build(self):
        settings = from_env(self._env)
        try:
            send_openjiuwen_logs_to_root()
            from computer_use_agent.toolkit import ComputerUseToolkit
            from openjiuwen.core.context_engine.schema.config import ContextEngineConfig
            from openjiuwen.core.single_agent import AgentCard
            from openjiuwen.harness import DeepAgent
            from openjiuwen.harness.factory import apply_deep_agent_parts, resolve_deep_agent_parts
        except ModuleNotFoundError as error:
            raise AgentFailed(NOT_INSTALLED) from error
        model = self._model(settings)
        config = self._config()
        toolkit = ComputerUseToolkit(config, on_event=lambda kind, data: self._on_event(kind, data))
        plain_call = toolkit.call  # run_plan's steps: its own reads already handle an app that restarted
        self._refresh_apps(toolkit, lambda event, **fields: self._run_log.mark(event, **fields))
        card = AgentCard(name=NAME, description=DESCRIPTION)
        deep = DeepAgent(card)
        from .jiuwen_local_tools import local_tools
        from .jiuwen_tools import RunPlanTool

        desktop = ToolkitDesktop(toolkit, self._gated, self.holds, self.steered, call=plain_call, saw=self._saw)
        call = lambda name, arguments: toolkit.connection.call(name, arguments)  # noqa: E731
        # Pictures of the window, for region_change: the bridge's own looks, between a step's yes and its end,
        # so asked through may_look, which leaves the step's accounting alone (review 4, N4).
        frames = DeliveredFrames(call, self._looked)
        # The local model's tools, only where this machine can run it; otherwise nothing is added.
        # A watch_and_click click goes through the toolkit, as a run_plan step does: it reports the call, so
        # the bridge takes its input as the agent's own and does not pause the run for it.
        step = lambda name, arguments: toolkit.call(name, arguments)  # noqa: E731
        from .foreground import front_reader

        local, local_prompt = local_tools(
            self._env, call, self._gated, self._record_local, step=step, holds=self.holds, front=front_reader(),
            look=self._looked, **self._agreement_hooks())
        options = {
            "card": card,
            "tools": [*toolkit.tools,
                      RunPlanTool(lambda: desktop, self._plans, self._record_plan, lambda: self, lambda: frames),
                      *local],
            "system_prompt": toolkit.system_prompt + PROMPT_SECTION + local_prompt,
            "rails": self._rails(toolkit),
            "max_iterations": config.max_iterations,
            "context_engine_config": ContextEngineConfig(context_window_tokens=config.context_window),
            # openJiuwen adds its own prompt sections in Chinese unless told otherwise.
            "language": "en",
            "prompt_mode": "minimal",
            "enable_sys_operation": False,
            "auto_create_workspace": False,
            "enable_read_image_multimodal": True,
            # One driver session: the tools of a reply run one after another, in order.
            "parallel_tool_calls": False,
            "enable_tool_resilience_rail": False,
            "enable_model_anomaly_detection_rail": False,
        }
        apply_deep_agent_parts(deep, resolve_deep_agent_parts(model, **options))
        return Assembled(deep, toolkit, lambda: self._run_log)

    def _rails(self, toolkit) -> list:
        from .jiuwen_rails import HintRail, SteeringRail, TimingRail
        from .jiuwen_tools import PlanRail
        from .real_agent import _list_apps_rail

        return [SteeringRail(self._steering), PlanRail(self._plans), _list_apps_rail(lambda: self._refresher),
                _authorize_rail(self._gated), HintRail(toolkit),
                TimingRail(lambda: self._run_log)]

    def _saw(self, text: str) -> None:
        """run_plan's own read: the Authorizer keeps its tree's labels, as it does a call's (gate.risky_element)."""
        saw = self._part("saw", None)
        if saw is not None:
            saw(text)

    async def _gated(self, title: str, code: str, *, risky: bool = False, always_ask: bool = False,
                     repeat: object | None = None, probe: bool = False, preview: str | None = None,
                     screen_text: list[str] | None = None, target: str | None = None) -> str | None:
        """The bridge's answer for one call; a call after a plan that ended the reply or the task is not asked about.

        ``risky`` (a run_plan step marked or found risky), ``always_ask`` and ``repeat``
        (watch_and_click's one question, asked even with confirmations off, and its later clicks),
        ``probe`` (whether the code could run at all, asking nothing), and ``preview``, ``screen_text``
        and ``target`` (what the area mode shows with its question) are passed on only when set, to the
        bridge's Authorizer, with the Authorizer's own names; a computer_use call is judged by the gate as before.
        """
        blocked = self._plans.blocked()
        if blocked is not None:
            return blocked
        if self.steered():
            return STEERED_NOTE
        options: dict = {name: True for name, value in
                         (("risky", risky), ("always_ask", always_ask), ("probe", probe)) if value}
        options |= {name: value for name, value in
                    (("repeat", repeat), ("preview", preview), ("screen_text", screen_text), ("target", target))
                    if value is not None}
        note = await self._authorize(title, code, **options)
        # An instruction that came while the call was asked about is read before the call runs.
        return STEERED_NOTE if note is None and self.steered() else note


    async def _looked(self, title: str, code: str) -> str | None:
        """The bridge's answer for a look of its own (run_plan's pictures for region_change).

        As ``_gated``, but asked of the Authorizer's ``may_look``: the picture before a step is read after
        the user's yes and before the step runs, and ``Authorizer.__call__`` there would end that step's
        accounting (its global input then "not recognised", the front app not given back). An authorize
        without ``may_look`` (no bridge run, or a stand-in) keeps no such accounting and is asked as before.
        """
        blocked = self._plans.blocked()
        if blocked is not None:
            return blocked
        if self.steered():
            return STEERED_NOTE
        may_look = self._part("may_look", None)
        note = await may_look(code) if may_look is not None else await self._authorize(title, code)
        return STEERED_NOTE if note is None and self.steered() else note


class ToolkitDesktop:
    """``run_plan``'s way to the desktop: the bridge's yes first, then the toolkit's one driver connection.

    A step runs as a ``computer_use`` call of the toolkit, which reports it to the bridge as one:
    the overlay shows it, and its input counts as the agent's own. A read for a check goes to the
    connection directly, so the overlay does not show it as a step.
    """

    def __init__(self, toolkit: Any, authorize, holds=lambda: 0, steered=lambda: False, call=None, saw=None):
        self._toolkit = toolkit
        self._call = call or toolkit.call
        self._authorize = authorize
        self._holds = holds  # the run's pauses so far
        self._steered = steered  # a new instruction the model has not read yet
        self._saw = saw or (lambda text: None)  # the labels in what a read shows, for the bridge's gate

    async def act(self, title: str, code: str, *, risky: bool = False, ready=None) -> Reply | str | Held:
        holds = self._holds()
        note = await self._authorize(title, code, risky=risky)
        if self._steered():
            return HELD  # a new instruction came while asked about: the plan stops at this boundary
        if note is not None:
            return note
        if self._holds() != holds:
            return HELD  # paused while asked about: the plan looks again before it runs the step
        if ready is not None:
            await ready()  # after the yes, just before the step: run_plan's picture for region_change
            # That read is asked about too and may wait out a pause: the window may have changed meanwhile.
            if self._steered() or self._holds() != holds:
                return HELD
        output = await asyncio.wait_for(self._call("computer_use", {"title": title, "code": code}),
                                        DRIVER_TIMEOUT)
        data = output.data if isinstance(output.data, dict) else {}
        return Reply(bool(output.success), str(data.get("content") or output.error or ""))

    async def read(self, code: str) -> Reply | str:
        title = "Check the app"
        note = await self._authorize(title, code)
        if note is not None:
            return note
        result = await asyncio.wait_for(self._toolkit.connection.call("computer_use", {"title": title, "code": code}),
                                        DRIVER_TIMEOUT)
        text = "\n".join(block.text for block in result.content if getattr(block, "type", "") == "text")
        if not result.isError:
            self._saw(text)
        return Reply(not result.isError, text)


class Assembled:
    """The DeepAgent and the toolkit it uses, invoked and closed as ``ComputerUseAgent`` is."""

    def __init__(self, deep: Any, toolkit: Any, log=RunLog.off):
        self.deep = deep
        self.toolkit = toolkit
        self._log = log

    async def invoke(self, inputs: dict) -> Any:
        await self._connect()
        # As ComputerUseAgent.invoke: the driver session belongs to this turn while it runs.
        try:
            async with self.toolkit.connection.activity_turn() as turn:
                return await turn.run(self.deep.invoke(inputs))
        except asyncio.CancelledError:
            await self._abort()
            raise

    async def _connect(self) -> None:
        """Start the driver connection now, to time it; it starts on the first call otherwise.

        A failure is left to that first call, which reports it to the model as before.
        """
        log = self._log()
        started = log.now()
        try:
            await self.toolkit.connection.start()
        except Exception as error:  # noqa: BLE001 - the first tool call meets it again and reports it
            log.mark("driver_connect_failed", ms=log.ms_since(started), error=type(error).__name__)
        else:
            log.mark("driver_connected", ms=log.ms_since(started))

    async def _abort(self) -> None:
        """A stop: tell the framework's loop to end too, not only the task that awaited it."""
        try:
            await asyncio.wait_for(asyncio.shield(self.deep.abort()), ABORT_WAIT)
        except Exception as error:  # noqa: BLE001 - the cancellation already ends the run
            _LOG.info("DeepAgent.abort did not finish: %s", type(error).__name__)

    async def close(self) -> None:
        await self.toolkit.close()
