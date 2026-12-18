"""Entry point: wires stdin and stdout to a session. No behaviour lives here."""

import argparse
import asyncio
import os
import sys

from .driver import Desktop, Driving
from .fake_agent import DEMO_SCRIPT, DemoDesktop, FakeAgent
from .foreground import desktop_foreground
from .hands_off import HandsOff, desktop_idle
from .pointer import screen_size
from .protocol import Event, StepAnswer, encode_event, encode_reply
from .redact import Redactor, scrub_stderr
from .scope import EveryApp, OneApp, Scope
from .server import serve
from .session import Session
from .stdio import claim_stdout, stdin_reader

PAUSE_VARIABLE = "OPENSKYDIVE_PAUSE_ON_INPUT"


def _arguments(argv):
    parser = argparse.ArgumentParser(prog="openskydive-bridge", description=__doc__)
    parser.add_argument("--fake", action="store_true", help="Play a demo script instead of using a model.")
    parser.add_argument("--step-delay", type=float, default=1.0, help="Seconds each demo step takes.")
    parser.add_argument("--no-confirm", action="store_true", help="Never ask before risky steps.")
    parser.add_argument("--confirm-all", action="store_true", help="Ask before every step that clicks or types.")
    parser.add_argument("--private-app", metavar="APP", help="Private mode: see and use only this app.")
    return parser.parse_args(argv)


def _scope(args) -> Scope:
    """Private mode with no app picked shares nothing: an empty name matches no app."""
    return EveryApp() if args.private_app is None else OneApp(args.private_app)


def _agent(args):
    if args.fake:
        return FakeAgent(DEMO_SCRIPT, step_delay=args.step_delay)
    from .jiuwen_agent import JiuwenAgent, chosen

    try:
        jiuwen = chosen(os.environ)
    except ValueError as error:
        raise SystemExit(f"openSkydive bridge: {error}") from None
    if jiuwen:
        return JiuwenAgent(os.environ)
    from .real_agent import RealAgent

    return RealAgent(os.environ)


def _desktop(args) -> Desktop:
    if args.fake:
        return DemoDesktop(step_delay=args.step_delay)
    from .real_desktop import ComputerUseDesktop

    return ComputerUseDesktop()


def _hands_off(args) -> HandsOff | None:
    """Pause when you use the mouse or keyboard; on unless the app says otherwise, off for the demo."""
    if args.fake or os.environ.get(PAUSE_VARIABLE, "1").strip() == "0":
        return None
    return HandsOff(desktop_idle())


async def _run(args, redactor: Redactor) -> None:
    events = claim_stdout()

    def write(event: Event) -> None:
        print(encode_event(event, redactor.scrub), file=events, flush=True)

    def answer(step: StepAnswer) -> None:
        print(encode_reply(step, redactor.scrub), file=events, flush=True)

    agent = _agent(args)
    desktop = _desktop(args)
    session = Session(
        agent,
        write,
        confirm=not args.no_confirm,
        confirm_all=args.confirm_all,
        hands_off=_hands_off(args),
        screen=screen_size(),
        driving=Driving(desktop, answer),
        scope=_scope(args),
        foreground=None if args.fake else desktop_foreground(),
    )
    try:
        await serve(stdin_reader(), session)
    finally:
        await agent.close()
        await desktop.close()


def main(argv=None) -> int:
    redactor = Redactor.from_env(os.environ)
    scrub_stderr(redactor)
    asyncio.run(_run(_arguments(argv), redactor))
    return 0


if __name__ == "__main__":
    sys.exit(main())
