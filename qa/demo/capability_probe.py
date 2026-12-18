"""What one configuration's bridge would offer, read without the desktop or a model call.

Run by run_demo.py with the bridge's python, in the checkout's bridge/ folder and with the configuration's
environment, so it asks the same functions the bridge asks when it builds its agent:
  agent      jiuwen_agent.chosen(env): "jiuwen" or "default" (a bridge without the module: "default")
  run_plan   the jiuwen tools' run_plan tool is there (jiuwen_tools.TOOL)
  locate     locate_model.choose(env): the backend it would load, or why there is none (weights included)
  watch      run_demo.WATCH["probe"] (argv[1], Python source that sets `offered`): the continuous-click tool
Prints one JSON line, last.
"""
from __future__ import annotations

import json
import os
import sys

out = {"agent": None, "run_plan": None, "locate": None, "locate_reason": None, "watch": None, "watch_region": None,
       "watch_said": [], "errors": []}
try:
    from openskydive_bridge import jiuwen_agent
    out["agent"] = "jiuwen" if jiuwen_agent.chosen(os.environ) else "default"
except ImportError:
    out["agent"] = "jiuwen" if (os.environ.get("OPENSKYDIVE_AGENT") or "").strip() else "default"
    if out["agent"] == "jiuwen":
        out["errors"].append("no jiuwen_agent in this bridge")
except ValueError as e:
    out["errors"].append(str(e))
if out["agent"] == "jiuwen":
    try:
        from openskydive_bridge import jiuwen_tools
        out["run_plan"] = getattr(jiuwen_tools, "TOOL", None) == "run_plan" and hasattr(jiuwen_tools, "RunPlanTool")
    except ImportError as e:
        out["run_plan"] = False
        out["errors"].append(f"jiuwen_tools: {e}")
    try:
        from openskydive_bridge import locate_model
        backend = locate_model.choose(os.environ)
        if isinstance(backend, locate_model.Unavailable):
            out["locate_reason"] = backend.reason
        else:
            out["locate"] = str(getattr(backend, "name", backend))
    except ImportError as e:
        out["locate_reason"] = f"no locate_model: {e}"
    probe = sys.argv[1] if len(sys.argv) > 1 else ""
    if probe:
        try:
            ns: dict = {}
            exec(probe, ns)  # run_demo.py's WATCH["probe"], written by us, not read from anywhere else
            out["watch"] = bool(ns.get("offered"))
            out["watch_region"] = bool(ns.get("region"))
            out["watch_said"] = list(ns.get("said") or [])
        except Exception as e:  # report it, the runner decides
            out["watch"] = False
            out["errors"].append(f"watch probe: {e!r}"[:300])
print(json.dumps(out))
