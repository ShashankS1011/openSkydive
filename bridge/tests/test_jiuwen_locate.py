"""The jiuwen agent offers locate only where a local model can run, and asks the model exactly as before otherwise."""

import base64
import json
from io import BytesIO

import pytest
from PIL import Image

pytest.importorskip("computer_use_agent", reason="the jiuwen agent needs computer-use; CI installs only .[dev,mcp]")
pytest.importorskip("openjiuwen", reason="the jiuwen agent needs openJiuwen; CI installs only .[dev,mcp]")

from openskydive_bridge import jiuwen_local_tools, locate_model  # noqa: E402
from openskydive_bridge.jiuwen_agent import JiuwenAgent  # noqa: E402
from openskydive_bridge.locate import PROMPT_SECTION as LOCATE_SECTION  # noqa: E402
from openskydive_bridge.locate_model import Located, Unavailable  # noqa: E402
from openskydive_bridge.plan_steps import PROMPT_SECTION as PLAN_SECTION  # noqa: E402

from .desk_fakes import StillDesk  # noqa: E402
from .jiuwen_stand_ins import Connection, ScriptedModel, text_reply, tool_reply  # noqa: E402

FAST_PATH_TOOLS = ["computer_use", "computer_use_reset", "run_plan"]


class Model:
    name = "stand-in"

    def __init__(self):
        self.asked = []

    def locate(self, image, description):
        self.asked.append((image.size, description))
        return Located(40, 30, 0.8)


class PictureConnection(Connection):
    """A driver connection whose reads of a window come back with a picture."""

    async def call(self, name, inputs):
        from mcp.types import CallToolResult, ImageContent, TextContent

        self.calls.append((name, dict(inputs)))
        out = BytesIO()
        Image.new("RGB", (120, 80), (250, 250, 250)).save(out, "PNG")
        return CallToolResult(isError=False, content=[
            TextContent(type="text", text="Image 1.1\nImage: window 120x80 px\nonScreen=true; ownerForeground=false."),
            ImageContent(type="image", mimeType="image/png", data=base64.b64encode(out.getvalue()).decode()),
        ])


async def _first_request(env_extra: dict, backend=None, monkeypatch=None) -> dict:
    if backend is not None:
        monkeypatch.setattr(jiuwen_local_tools, "choose", lambda env: backend)
    model = ScriptedModel([text_reply("Nothing to do.")])
    agent = JiuwenAgent({**model.env, **env_extra})
    agent._agent = agent._build()
    agent._agent.toolkit.connection = Connection()
    try:
        await agent.run("Say hello", "c1", lambda kind, data: None, _allow)
    finally:
        await agent.close()
        model.close()
    return model.requests[0]


async def _allow(title, code):
    return None


def _system(request: dict) -> str:
    return "\n".join(m["content"] for m in request["messages"] if m["role"] == "system")


async def test_without_a_local_model_the_tools_and_prompt_are_the_fast_paths(monkeypatch):
    off = await _first_request({})  # the stand-in env turns locate off
    unavailable = await _first_request({"OPENSKYDIVE_LOCATE": ""}, Unavailable("no backend"), monkeypatch)
    assert [t["function"]["name"] for t in off["tools"]] == FAST_PATH_TOOLS
    assert "## locate" not in _system(off) and PLAN_SECTION.strip() in _system(off)
    assert json.dumps(unavailable["tools"]) == json.dumps(off["tools"])
    assert _system(unavailable) == _system(off)


async def test_with_a_local_model_locate_is_offered_with_its_prompt(monkeypatch):
    monkeypatch.setattr(jiuwen_local_tools, "desktop_idle", lambda: None)  # where input cannot be read
    request = await _first_request({"OPENSKYDIVE_LOCATE": ""}, Model(), monkeypatch)
    assert [t["function"]["name"] for t in request["tools"]] == [*FAST_PATH_TOOLS, "locate"]
    system = _system(request)
    assert LOCATE_SECTION.strip() in system and system.index("## locate") > system.index("## run_plan")
    assert "## watch_and_click" not in system


async def test_where_input_can_be_read_watch_and_click_is_offered_too(monkeypatch):
    from openskydive_bridge.watch_click import PROMPT_SECTION as WATCH_SECTION

    from openskydive_bridge import foreground

    monkeypatch.setattr(jiuwen_local_tools, "desktop_idle", lambda: lambda: 5.0)
    monkeypatch.setattr(jiuwen_local_tools.sys, "platform", "darwin")
    monkeypatch.setattr(foreground, "front_reader", lambda: lambda: 5)
    monkeypatch.setattr(jiuwen_local_tools, "desk_input", lambda system=None: StillDesk())
    request = await _first_request({"OPENSKYDIVE_LOCATE": ""}, Model(), monkeypatch)
    assert [t["function"]["name"] for t in request["tools"]] == [*FAST_PATH_TOOLS, "locate", "watch_and_click"]
    system = _system(request)
    assert WATCH_SECTION.strip() in system and system.index("## watch_and_click") > system.index("## locate")
    assert "region" in request["tools"][-1]["function"]["parameters"]["properties"]


async def test_where_the_pointer_and_input_by_kind_cannot_be_read_region_is_not_offered(monkeypatch):
    from openskydive_bridge import foreground

    monkeypatch.setattr(jiuwen_local_tools, "desktop_idle", lambda: lambda: 5.0)
    monkeypatch.setattr(jiuwen_local_tools.sys, "platform", "darwin")
    monkeypatch.setattr(foreground, "front_reader", lambda: lambda: 5)
    monkeypatch.setattr(jiuwen_local_tools, "desk_input", lambda system=None: None)
    request = await _first_request({"OPENSKYDIVE_LOCATE": ""}, Model(), monkeypatch)
    tool = request["tools"][-1]["function"]
    assert tool["name"] == "watch_and_click" and "region" not in tool["parameters"]["properties"]


async def test_where_the_app_in_front_cannot_be_read_region_is_not_offered(monkeypatch):
    """R5: the area mode cannot run without reading the app in front, so neither the schema nor the prompt has it."""
    from openskydive_bridge import foreground
    from openskydive_bridge.watch_click import CONTROL_DESCRIPTION, CONTROL_SECTION, REGION_SECTION

    monkeypatch.setattr(jiuwen_local_tools, "desktop_idle", lambda: lambda: 5.0)
    monkeypatch.setattr(jiuwen_local_tools.sys, "platform", "darwin")
    monkeypatch.setattr(foreground, "front_reader", lambda: None)  # as where nothing can read the app in front
    request = await _first_request({"OPENSKYDIVE_LOCATE": ""}, Model(), monkeypatch)
    tool = request["tools"][-1]["function"]
    assert tool["name"] == "watch_and_click" and "region" not in tool["parameters"]["properties"]
    assert tool["description"] == CONTROL_DESCRIPTION and "region" not in tool["description"]
    system = _system(request)
    assert CONTROL_SECTION.strip() in system and REGION_SECTION.strip() not in system


@pytest.mark.parametrize("platform, env", [("linux", {}), ("darwin", {"OPENSKYDIVE_LOCATE_DEVICE": "cpu"})])
async def test_without_text_recognition_or_on_the_cpu_watch_and_click_is_not_offered(monkeypatch, platform, env):
    monkeypatch.setattr(jiuwen_local_tools, "desktop_idle", lambda: lambda: 5.0)
    monkeypatch.setattr(jiuwen_local_tools.sys, "platform", platform)
    request = await _first_request({"OPENSKYDIVE_LOCATE": "", **env}, Model(), monkeypatch)
    assert [t["function"]["name"] for t in request["tools"]] == [*FAST_PATH_TOOLS, "locate"]
    assert "## watch_and_click" not in _system(request)


async def test_a_locate_call_reads_the_window_through_the_bridge_and_answers_a_point(monkeypatch):
    backend = Model()
    monkeypatch.setattr(jiuwen_local_tools, "choose", lambda env: backend)
    model = ScriptedModel([
        tool_reply(("locate", {"app": "Calculator", "target": "the 7 key"})),
        text_reply("Found it."),
    ])
    agent = JiuwenAgent({**model.env, "OPENSKYDIVE_LOCATE": ""})
    agent._agent = agent._build()
    connection = PictureConnection()
    agent._agent.toolkit.connection = connection
    asked = []

    async def allow(title, code):
        asked.append((title, code))

    try:
        assert await agent.run("Where is 7?", "c2", lambda kind, data: None, allow) == "Found it."
    finally:
        await agent.close()
        model.close()
    code = 'computer.app("Calculator").read(view="image")'
    keep = 'osd_locate_1 = computer.app("Calculator").point((40, 30))'
    from openskydive_bridge.point_check import MARK, check_code

    mark = asked[-1][1].split("print(")[1].split("'")[1]  # a new random marker each check
    assert mark.startswith(MARK) and len(mark) == len(MARK) + 32
    check = check_code("Calculator", mark)
    assert asked == [("Look at the app", code), ("Keep the point", keep), ("Check the point", check)]
    assert connection.calls == [("computer_use", {"title": "Look at the app", "code": code}),
                                ("computer_use", {"title": "Keep the point", "code": keep}),
                                ("computer_use", {"title": "Check the point", "code": check})]
    assert backend.asked == [((120, 80), "the 7 key")]
    tool_messages = [m for m in model.requests[1]["messages"] if m["role"] == "tool"]
    assert "(40, 30)" in tool_messages[-1]["content"] and "click(at=osd_locate_1)" in tool_messages[-1]["content"]


async def test_a_refused_read_reaches_neither_the_driver_nor_the_model(monkeypatch):
    backend = Model()
    monkeypatch.setattr(jiuwen_local_tools, "choose", lambda env: backend)
    model = ScriptedModel([tool_reply(("locate", {"app": "Mail", "target": "Send"})), text_reply("ok")])
    agent = JiuwenAgent({**model.env, "OPENSKYDIVE_LOCATE": ""})
    agent._agent = agent._build()
    connection = PictureConnection()
    agent._agent.toolkit.connection = connection

    async def refuse(title, code):
        return "Not run: Mail is not shared in Private mode."

    try:
        await agent.run("Find Send", "c3", lambda kind, data: None, refuse)
    finally:
        await agent.close()
        model.close()
    assert connection.calls == [] and backend.asked == []


def test_preload_is_off_by_default_and_loads_in_the_background_when_on():
    loads = []
    backend = locate_model.OnFirstUse("stand-in", lambda: loads.append(1) or Model())
    assert locate_model.preload({}, backend) is None and loads == []
    thread = locate_model.preload({"OPENSKYDIVE_LOCATE_PRELOAD": "1"}, backend)
    thread.join(1)
    assert loads == [1] and backend.loaded
    assert locate_model.preload({"OPENSKYDIVE_LOCATE_PRELOAD": "1"}, Model()) is None  # nothing to load


class SceneConnection(Connection):
    """A driver connection that reads a dialog with its text lines and clicks anything."""

    async def call(self, name, inputs):
        from mcp.types import CallToolResult, TextContent

        from .test_watch_click import NEXT, driver_reply

        self.calls.append((name, dict(inputs)))
        if 'visual="always"' in inputs["code"]:
            return driver_reply(NEXT, inputs["code"])
        return CallToolResult(isError=False, content=[TextContent(type="text", text="Clicked.")])


async def test_watch_and_click_clicks_through_the_toolkit_so_the_bridge_sees_its_own_input(monkeypatch):
    """The session takes the toolkit's tool_call events as the agent's input; a click outside them would pause it."""
    from .test_watch_click import NEXT

    class AtNext(Model):
        def locate(self, image, description):
            return Located(*NEXT.centres["Next"], 0.9)

    backend = AtNext()
    monkeypatch.setattr(jiuwen_local_tools, "choose", lambda env: backend)
    monkeypatch.setattr(jiuwen_local_tools, "desktop_idle", lambda: lambda: 100.0)  # no input from the user
    monkeypatch.setattr(jiuwen_local_tools.sys, "platform", "darwin")
    from openskydive_bridge import foreground

    monkeypatch.setattr(foreground, "front_reader", lambda: lambda: 5)  # the app in front, as read after a click
    model = ScriptedModel([
        tool_reply(("watch_and_click", {"app": "Wizard", "target": "the Next button", "max_clicks": 2})),
        text_reply("Done."),
    ])
    agent = JiuwenAgent({**model.env, "OPENSKYDIVE_LOCATE": ""})
    agent._agent = agent._build()
    connection = SceneConnection()
    agent._agent.toolkit.connection = connection
    asked, events = [], []

    async def allow(title, code, **options):
        asked.append((title, code, options))

    try:
        assert await agent.run("Click Next twice", "c3", lambda kind, data: events.append((kind, data)), allow) == "Done."
    finally:
        await agent.close()
        model.close()
    x, y = NEXT.centres["Next"]
    click = f'computer.click(target=computer.app("Wizard").point(({x}, {y}), window=0))'
    reported = [data["arguments"]["code"] for kind, data in events if kind == "tool_call"]
    assert reported == [click, click]  # the clicks, and not the picture reads
    clicks_asked = [o for _, code, o in asked if "computer.click(" in code]
    assert clicks_asked[0] == {"probe": True}  # Private mode or a dry run would refuse before anything is read
    token = clicks_asked[1]["repeat"]
    assert clicks_asked[1] == {"always_ask": True, "repeat": token}
    assert clicks_asked[2:] == [{"repeat": token}] * 2  # each click through the bridge, with the agreement
    assert [inputs["code"] for _, inputs in connection.calls].count(click) == 2


def test_watch_and_clicks_looks_are_asked_of_the_look_answer_not_the_step_one(monkeypatch):
    """Review: a background read during the loop's click went through Authorizer.__call__ and ended that click's
    accounting. Its looks go through ``look`` (jiuwen_agent passes ``_looked``: Authorizer.may_look)."""
    monkeypatch.setattr(jiuwen_local_tools, "desktop_idle", lambda: lambda: 5.0)
    monkeypatch.setattr(jiuwen_local_tools.sys, "platform", "darwin")
    monkeypatch.setattr(jiuwen_local_tools, "desk_input", lambda system=None: StillDesk())
    monkeypatch.setattr(jiuwen_local_tools, "choose", lambda env: Model())
    monkeypatch.setattr(jiuwen_local_tools, "area_frames", lambda: None)

    async def authorize(title, code):
        return None

    async def look(title, code):
        return None

    tools, _ = jiuwen_local_tools.local_tools({}, lambda name, arguments: None, authorize, lambda kind, data: None,
                                              step=lambda name, arguments: None, holds=lambda: 0, front=lambda: 5,
                                              look=look)
    loop = next(tool for tool in tools if isinstance(tool, jiuwen_local_tools.WatchAndClickTool))._loop
    assert loop._read._authorize is look  # noqa: SLF001


def test_with_region_the_area_way_comes_first_and_not_following_a_moving_target_is_said_of_the_control_way_alone():
    """A model that read "does not follow a target that moves" first took it for the whole tool and clicked a game's
    moving cell one computer_use step at a time; without `region` the text is as it was."""
    from openskydive_bridge import watch_click

    _, description, section = watch_click.offered(True)
    for text in (" ".join(description.split()), " ".join(section.split())):
        assert text.index("With `region`") < text.index("Without `region`"), text
        assert "lit cell" in text[:text.index("Without `region`")]
        for bare in ("so it does not follow a target that moves", "and not for a target that moves"):
            assert bare not in text, bare
    assert "without `region` it does not follow a target that moves" in " ".join(description.split())
    assert "without `region` not for a target that moves" in " ".join(section.split())
    assert section.index("## watch_and_click") < section.index("With `region`")
    _, bare_description, bare_section = watch_click.offered(False)
    assert (bare_description, bare_section) == (watch_click.CONTROL_DESCRIPTION, watch_click.CONTROL_SECTION)
    assert "region" not in bare_description + bare_section


@pytest.mark.parametrize("region, ended, said", [(True, "changed", True), (False, "changed", False),
                                                  (True, "limit_seconds", False)])
async def test_a_control_run_that_ended_on_a_moved_target_says_to_give_region_where_it_is_offered(region, ended, said):
    from openskydive_bridge import watch_click

    async def loop(inputs):
        return watch_click.Clicked("Clicked “cell” 1 times in 1.4 s; stopped: the control changed or moved.",
                                   1, ended, {})

    output = await jiuwen_local_tools.WatchAndClickTool(loop, region=region).invoke({})
    assert output.success and output.data["content"].startswith("Clicked “cell” 1 times")
    assert (watch_click.MOVED_HINT in output.data["content"]) is said


def test_with_region_the_model_is_told_to_give_the_whole_grid_not_where_the_target_is_now():
    """On the desktop a region that left out the grid's last column and rows ended the clicking 7 s in, and the cloud
    model took 10 s to call again; the schema, description and prompt all say to give the whole grid."""
    from openskydive_bridge import watch_click

    schema, description, section = watch_click.offered(True)
    for text in (schema["properties"]["region"]["description"], description, section):
        flat = " ".join(text.split())
        assert "whole" in flat and "grid" in flat and "not only where" in flat, flat
    _, bare_description, bare_section = watch_click.offered(False)
    assert "whole" not in bare_description + bare_section
