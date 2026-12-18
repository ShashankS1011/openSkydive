# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""Prints where the jiuwen agent's runs spent their time, from its JSONL run logs.

  uv run scripts/run-times.py                 the latest runs in the run-log folder
  uv run scripts/run-times.py FOLDER|FILE...  the logs named instead
  uv run scripts/run-times.py --limit 5       only the latest five

The folder is the one `bridge/openskydive_bridge/run_log.py` writes to: the folder
OPENSKYDIVE_RUN_LOGS names, or `runs` beside the file the app writes for the bridge.
Times are seconds. Preparing is from the task coming in to the first model call (building
the agent and connecting the driver are in it); model is the model calls; driver is the
tool calls, which run through the driver; steps is the run and check of each `run_plan`
step, already counted in driver and shown on its own; total is the whole run. A phase a
run never reached is `-`, and each median is over the runs that reached it.

Only file names and paths, numbers and the run's result word are printed: no task text, typed
text, window title or code, whether or not a log line holds any. A log that cannot be read is
named on stderr and still gets a row.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics
import sys
from pathlib import Path

APP_ID = "dev.thinkflowlab.openskydive"  # as in bridge/openskydive_bridge/app_link.py
RESULT = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,40}")  # answered, stopped, or an exception's name
PHASES = ("preparing", "model", "driver", "steps", "total")


def default_folder(env: dict, platform: str = sys.platform, home: Path | None = None) -> Path | None:
    """Where run logs go, or None when they are turned off: run_log.folder, without the bridge."""
    chosen = (env.get("OPENSKYDIVE_RUN_LOGS") or "").strip()
    if chosen.lower() in ("off", "0", "false", "no"):
        return None
    if chosen:
        return Path(chosen).expanduser()
    if env.get("OPENSKYDIVE_MCP_FILE"):
        return Path(env["OPENSKYDIVE_MCP_FILE"]).parent / "runs"
    home = home or Path.home()
    if platform == "darwin":
        data = home / "Library" / "Application Support"
    elif platform == "win32":
        data = Path(env["APPDATA"]) if env.get("APPDATA") else home / "AppData" / "Roaming"
    else:
        data = Path(env["XDG_DATA_HOME"]) if env.get("XDG_DATA_HOME") else home / ".local" / "share"
    return data / APP_ID / "runs"


def _ms(value: object) -> float | None:
    """A duration in milliseconds from a log line, or None when it is not one."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def summarise(path: Path) -> dict:
    """One run's phase times in seconds (None for a phase it never reached), and its counts."""
    preparing = steps = total = None
    model = driver = None
    model_calls = plan_steps = 0
    result = "-"
    last = 0.0
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as error:
        print(f"Could not read {path}: {error.strerror or type(error).__name__}.", file=sys.stderr)
        lines = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # a line cut short when the run stopped
        if not isinstance(entry, dict):
            continue
        event, at, took = entry.get("event"), _ms(entry.get("t_ms")), _ms(entry.get("ms"))
        if at is not None:
            last = max(last, at)
        if event == "model_call_started":
            model_calls += 1
            if preparing is None and at is not None:
                preparing = at / 1000
        elif event == "model_call_ended" and took is not None:
            model = (model or 0.0) + took / 1000
        elif event == "tool_call" and took is not None:
            driver = (driver or 0.0) + took / 1000
        elif event == "plan" and isinstance(entry.get("steps"), list):
            for step in entry["steps"]:
                if isinstance(step, dict):
                    plan_steps += 1
                    steps = (steps or 0.0) + sum((_ms(step.get(key)) or 0.0) / 1000
                                                  for key in ("execute_ms", "check_ms"))
        elif event == "run_ended":
            total = at / 1000 if at is not None else None
            word = entry.get("result")
            result = word if isinstance(word, str) and RESULT.fullmatch(word) else "-"
    return {"run": path.stem, "result": result, "preparing": preparing, "model": model,
            "driver": driver, "steps": steps,
            "total": total if total is not None else (last / 1000 if last else None),
            "model_calls": model_calls, "plan_steps": plan_steps}


def _seconds(value: float | None) -> str:
    return "-" if value is None else f"{value:.2f}"


def table(runs: list[dict]) -> str:
    rows = [[run["run"], run["result"], *(_seconds(run[phase]) for phase in PHASES),
             str(run["model_calls"]), str(run["plan_steps"])] for run in runs]
    medians = [statistics.median([run[phase] for run in runs if run[phase] is not None])
               if any(run[phase] is not None for run in runs) else None for phase in PHASES]
    rows.append(["median", "", *(_seconds(value) for value in medians), "", ""])
    head = ["run", "result", *PHASES, "model calls", "plan steps"]
    widths = [max(len(row[i]) for row in [head, *rows]) for i in range(len(head))]
    lines = ["  ".join(cell.ljust(widths[i]) if i < 2 else cell.rjust(widths[i])
                        for i, cell in enumerate(row)).rstrip() for row in [head, *rows]]
    return "\n".join([f"{len(runs)} run(s), seconds; steps are part of driver", *lines])


def log_files(paths: list[Path], limit: int) -> list[Path]:
    """The latest `limit` run logs among the files and folders named, oldest first."""
    files = [path for named in paths
             for path in (sorted(named.glob("*.jsonl")) if named.is_dir() else [named])]
    files = sorted({path for path in files if path.is_file()},
                   key=lambda path: (path.stat().st_mtime, path.name))
    return files[-limit:] if limit > 0 else files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print a timing table from the jiuwen agent's run logs.")
    parser.add_argument("paths", nargs="*", type=Path, metavar="FOLDER|FILE",
                        help="run logs to read (default: the run-log folder)")
    parser.add_argument("--limit", type=int, default=20, help="latest runs to show (default: 20, 0 for all)")
    args = parser.parse_args(argv)
    paths = args.paths
    if not paths:
        folder = default_folder(os.environ)
        if folder is None:
            print("Run logs are off (OPENSKYDIVE_RUN_LOGS), so there is nothing to read.", file=sys.stderr)
            return 1
        paths = [folder]
    files = log_files(paths, args.limit)
    if not files:
        print(f"No run logs (*.jsonl) found in {', '.join(str(path) for path in paths)}.", file=sys.stderr)
        return 1
    print(table([summarise(path) for path in files]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
