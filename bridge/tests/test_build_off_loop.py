"""The agent is built off the event loop: a pause, a stop and the watch for your input are heard during it.

On the desktop the first build took 3.2 s, and on the loop it held up everything else: a pause pressed
0.73 s into it took effect at 3.50 s. These builds are a blocking sleep, as long as the tests can afford.
"""

import asyncio
import gc
import threading
import time

import pytest

from openskydive_bridge.jiuwen_agent import JiuwenAgent
from openskydive_bridge.real_agent import RealAgent
from openskydive_bridge.run_log import VARIABLE as RUN_LOGS

from .test_session import Hands, Overlay, event

BUILD = 0.6  # seconds the stand-in build blocks its thread
TICK = 0.02


class Built:
    """What a build leaves: an agent whose run answers at once."""

    def __init__(self, close_fails=False):
        self.invoked = 0
        self.queries = []
        self.closed = False
        self.happened = []
        self._close_fails = close_fails

    async def invoke(self, inputs):
        self.invoked += 1
        self.queries.append(inputs["query"])
        self.happened.append("acted")
        return {"output": "Done."}

    async def close(self):
        self.closed = True
        self.happened.append("closed")
        if self._close_fails:
            raise OSError("driver gone")


def slow(cls):
    """``cls`` with a build that blocks for ``BUILD`` seconds, counting its builds and where they ran."""

    class Slow(cls):
        def __init__(self, env=None):
            super().__init__(env or {RUN_LOGS: "off"})
            self.builds = 0
            self.threads = []
            self.fail_next = False
            self.close_fails = False

        def _build(self):
            self.builds += 1
            self.threads.append(threading.current_thread())
            time.sleep(BUILD)
            if self.fail_next:
                self.fail_next = False
                raise RuntimeError("build failed")
            return Built(self.close_fails)

    return Slow


AGENTS = [slow(RealAgent), slow(JiuwenAgent)]


async def _allow(title, code):
    return None


def _run(agent, conversation="c"):
    return asyncio.create_task(agent.run("Do it", conversation, lambda kind, data: None, _allow))


@pytest.mark.parametrize("cls", AGENTS)
async def test_the_loop_keeps_running_while_the_agent_is_built(cls):
    agent = cls()
    ticks = 0

    async def tick():
        nonlocal ticks
        while True:
            await asyncio.sleep(TICK)
            ticks += 1

    ticker = asyncio.create_task(tick())
    try:
        assert await _run(agent) == "Done."
    finally:
        ticker.cancel()
    assert agent.threads[0] is not threading.main_thread()
    assert ticks >= BUILD / TICK / 2  # the loop went on ticking through the build


@pytest.mark.parametrize("cls", AGENTS)
async def test_runs_during_and_after_the_build_share_one_agent(cls):
    agent = cls()
    first, second = _run(agent, "c1"), _run(agent, "c2")
    assert await asyncio.gather(first, second) == ["Done.", "Done."]
    assert await _run(agent, "c3") == "Done."
    assert agent.builds == 1 and agent._agent.invoked == 3


@pytest.mark.parametrize("cls", AGENTS)
async def test_a_stop_during_the_build_returns_at_once_and_the_next_run_uses_that_build(cls):
    agent = cls()
    run = _run(agent)
    await asyncio.sleep(BUILD / 4)
    stopped = time.monotonic()
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    assert time.monotonic() - stopped < BUILD / 4
    assert agent._agent is None  # kept only once the build has ended
    assert await _run(agent) == "Done."
    assert agent.builds == 1 and agent._agent.invoked == 1  # the stopped run never reached the agent


@pytest.mark.parametrize("cls", AGENTS)
async def test_a_build_that_fails_is_tried_again_by_the_next_run(cls):
    agent = cls()
    agent.fail_next = True
    with pytest.raises(RuntimeError, match="build failed"):
        await _run(agent)
    assert agent._agent is None and agent._building is None
    assert await _run(agent) == "Done."
    assert agent.builds == 2


@pytest.mark.parametrize("cls", AGENTS)
async def test_closing_during_the_build_closes_what_it_builds(cls):
    agent = cls()
    run = _run(agent)
    await asyncio.sleep(BUILD / 4)
    run.cancel()
    building = agent._building
    await agent.close()
    assert agent._agent is None and agent._building is None
    assert building.result().closed


@pytest.mark.parametrize("cls", AGENTS)
async def test_a_close_cancelled_during_the_build_still_closes_what_it_builds(cls):
    agent = cls()
    run = _run(agent)
    await asyncio.sleep(BUILD / 4)
    building = agent._building
    closing = asyncio.create_task(agent.close())
    await asyncio.sleep(0)
    run.cancel()
    closing.cancel()
    await asyncio.gather(run, closing, return_exceptions=True)
    built = await building
    for _ in range(5):
        await asyncio.sleep(0)
    assert built.closed and agent._agent is None


async def _close_cancelled_during_the_build(agent):
    """A run stopped during the build, then a close of the agent cancelled while it waits for that build."""
    run = _run(agent)
    await asyncio.sleep(BUILD / 4)
    building = agent._building
    closing = asyncio.create_task(agent.close())
    await asyncio.sleep(0)
    run.cancel()
    closing.cancel()
    await asyncio.gather(run, closing, return_exceptions=True)
    return building


@pytest.mark.parametrize("cls", AGENTS)
async def test_a_run_that_starts_during_the_build_keeps_the_agent_a_cancelled_close_put_off(cls):
    agent = cls()
    building = await _close_cancelled_during_the_build(agent)
    assert await _run(agent, "c2") == "Done."
    built = await building
    for _ in range(5):
        await asyncio.sleep(0)
    assert built.happened == ["acted"] and agent._agent is built


@pytest.mark.parametrize("cls", AGENTS)
async def test_a_put_off_close_that_fails_is_logged_not_left_unretrieved(cls, caplog):
    loop = asyncio.get_running_loop()
    reported = []
    loop.set_exception_handler(lambda loop, context: reported.append(context))
    try:
        agent = cls()
        agent.close_fails = True
        built = await (await _close_cancelled_during_the_build(agent))
        for _ in range(5):
            await asyncio.sleep(0)
        gc.collect()
        await asyncio.sleep(0)
        assert built.happened == ["closed"] and reported == []
        assert "Closing the agent after its build failed: OSError" in caplog.text
    finally:
        loop.set_exception_handler(None)


@pytest.mark.parametrize("cls", AGENTS)
async def test_the_error_of_a_build_no_run_waits_for_any_more_is_taken(cls):
    """A run stopped during a build that then fails: its error is not left for asyncio to report as never
    retrieved, and the next run builds again."""
    loop = asyncio.get_running_loop()
    reported = []
    loop.set_exception_handler(lambda loop, context: reported.append(context))
    try:
        agent = cls()
        agent.fail_next = True
        run = _run(agent)
        await asyncio.sleep(BUILD / 4)
        run.cancel()
        await asyncio.gather(run, return_exceptions=True)
        async with asyncio.timeout(BUILD * 3):  # a failed build is not kept: it ends, it does not hang
            while agent._building is not None:
                await asyncio.sleep(TICK)
        gc.collect()
        await asyncio.sleep(0)
        assert reported == []
        assert await _run(agent) == "Done."
        assert agent.builds == 2
    finally:
        loop.set_exception_handler(None)


async def test_a_follow_up_during_the_jiuwen_build_carries_on_the_same_task():
    agent = slow(JiuwenAgent)()
    overlay = Overlay(agent, confirm=False)
    await overlay.start()
    await asyncio.sleep(BUILD / 4)
    await overlay.send("follow_up", task="t1", text="Now email it")
    await overlay.until("done")
    queries = agent._agent.queries
    assert len(queries) == 2 and "Export this report" in queries[0] and "Now email it" in queries[1]
    assert overlay.of("stopped") == [] and agent.builds == 1


async def test_your_input_during_the_build_pauses_within_a_watch_tick():
    hands = Hands()
    overlay = Overlay(slow(RealAgent)(), confirm=False, hands_off=hands, watch_every=TICK)
    await overlay.start()
    await asyncio.sleep(BUILD / 4)
    hands.active = True
    moved = time.monotonic()
    await overlay.until("paused")
    assert time.monotonic() - moved < BUILD / 4
    assert overlay.of("paused") == [event("paused", reason="Paused: you used the mouse or keyboard", resumable=True)]
    await overlay.send("stop", task="t1")


async def test_pause_and_stop_during_the_build_take_effect_at_once():
    overlay = Overlay(slow(RealAgent)(), confirm=False)
    await overlay.start()
    await asyncio.sleep(BUILD / 4)
    pressed = time.monotonic()
    await overlay.send("pause", task="t1")
    assert overlay.of("paused") == [event("paused", reason="Paused", resumable=True)]
    await overlay.send("stop", task="t1")
    assert time.monotonic() - pressed < BUILD / 4
    assert overlay.of("stopped") and not overlay.of("done")
