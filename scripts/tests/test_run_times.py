"""Runs scripts/run-times.py on small fixture run logs (bridge/openskydive_bridge/run_log.py)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "run-times.py"
SECRET = "the private task words"


def write_log(folder: Path, name: str, lines: list) -> Path:
    path = folder / name
    path.write_text("".join(line if isinstance(line, str) else json.dumps(line) + "\n" for line in lines),
                    encoding="utf-8")
    return path


class RunTimesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        # A run with a plan: preparing 2 s, model 3 + 2 s, one tool call of 4.5 s holding
        # two steps (run 2 + 1 s, check 0.5 + 0.5 s), 12 s in all. The text fields are not
        # in real run logs; they are here to prove the script never prints them.
        write_log(self.folder, "20261217-100000-42-000001.jsonl", [
            {"event": "task_received", "t_ms": 0.0, "query_len": len(SECRET), "query": SECRET},
            {"event": "agent_built", "t_ms": 1000.0, "ms": 1000.0},
            {"event": "driver_connected", "t_ms": 1500.0, "ms": 500.0},
            {"event": "model_call_started", "t_ms": 2000.0, "n": 1},
            {"event": "model_call_ended", "t_ms": 5000.0, "n": 1, "ms": 3000.0},
            {"event": "plan", "t_ms": 9000.0, "steps": [
                {"kind": "type", "text": SECRET, "execute_ms": 2000.0, "check_ms": 500.0},
                {"kind": "click", "execute_ms": 1000.0, "check_ms": 500.0}]},
            {"event": "tool_call", "t_ms": 9500.0, "name": "run_plan", "ms": 4500.0},
            {"event": "model_call_started", "t_ms": 9600.0, "n": 2},
            {"event": "model_call_ended", "t_ms": 11600.0, "n": 2, "ms": 2000.0},
            {"event": "run_ended", "t_ms": 12000.0, "result": "answered"},
        ])
        # A warm run with no plan, stopped: preparing 0.5 s, model 2 s, driver 1.5 s, 4.5 s in all.
        # One line is not JSON, as a log cut short mid-write would leave it.
        write_log(self.folder, "20261217-110000-42-000002.jsonl", [
            {"event": "task_received", "t_ms": 0.0, "query_len": 3},
            {"event": "model_call_started", "t_ms": 500.0, "n": 1},
            {"event": "model_call_ended", "t_ms": 2500.0, "n": 1, "ms": 2000.0},
            {"event": "tool_call", "t_ms": 4000.0, "name": "computer_use", "ms": 1500.0},
            "not json\n",
            {"event": "run_ended", "t_ms": 4500.0, "result": "stopped"},
        ])

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_script(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-I", str(SCRIPT), *args],
                              capture_output=True, text=True, check=False,
                              env={**os.environ, **(env or {})})

    def test_prints_each_run_and_the_medians_without_any_task_text(self) -> None:
        result = self.run_script(str(self.folder))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(SECRET, result.stdout)
        rows = {line.split()[0]: line.split() for line in result.stdout.splitlines() if line.split()}
        # run, result, preparing, model, driver, steps, total, model calls, plan steps (seconds)
        self.assertEqual(rows["20261217-100000-42-000001"],
                         ["20261217-100000-42-000001", "answered", "2.00", "5.00", "4.50", "4.00", "12.00", "2", "2"])
        self.assertEqual(rows["20261217-110000-42-000002"],
                         ["20261217-110000-42-000002", "stopped", "0.50", "2.00", "1.50", "-", "4.50", "1", "0"])
        # The steps median is over the one run that had a plan, not halved by the run without.
        self.assertEqual(rows["median"], ["median", "1.25", "3.50", "3.00", "4.00", "8.25"])

    def test_reads_the_folder_the_run_logs_variable_names_and_limits_to_the_latest(self) -> None:
        result = self.run_script("--limit", "1", env={"OPENSKYDIVE_RUN_LOGS": str(self.folder)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("20261217-110000-42-000002", result.stdout)
        self.assertNotIn("20261217-100000-42-000001", result.stdout)

    def test_an_unreadable_log_is_named_on_stderr_and_still_gets_a_row(self) -> None:
        path = write_log(self.folder, "20261217-120000-42-000003.jsonl",
                         [{"event": "run_ended", "t_ms": 1000.0, "result": "answered"}])
        path.chmod(0o000)
        try:
            try:
                path.read_bytes()
            except OSError:
                pass
            else:
                self.skipTest("this user can read a file with no read permission (root, or Windows)")
            result = self.run_script(str(self.folder))
        finally:
            path.chmod(0o600)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(path), result.stderr)
        rows = {line.split()[0]: line.split() for line in result.stdout.splitlines() if line.split()}
        # The whole row: an unreadable log reached no phase, so every phase is "-",
        # not 0.00, and none of its zeroes reaches a median.
        self.assertEqual(rows["20261217-120000-42-000003"],
                         ["20261217-120000-42-000003", "-", "-", "-", "-", "-", "-", "0", "0"])

    def test_a_run_that_ends_before_its_first_model_call_has_no_model_or_driver_time(self) -> None:
        write_log(self.folder, "20261217-130000-42-000004.jsonl", [
            {"event": "task_received", "t_ms": 0.0, "query_len": 3},
            {"event": "run_ended", "t_ms": 3000.0, "result": "driver_connect_failed"},
        ])
        result = self.run_script(str(self.folder))
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = {line.split()[0]: line.split() for line in result.stdout.splitlines() if line.split()}
        self.assertEqual(rows["20261217-130000-42-000004"],
                         ["20261217-130000-42-000004", "driver_connect_failed",
                          "-", "-", "-", "-", "3.00", "0", "0"])
        # Its missing model time does not pull the model median down from 3.50.
        self.assertEqual(rows["median"][2], "3.50")

    def test_no_logs_is_an_error_that_says_where_it_looked(self) -> None:
        empty = self.folder / "empty"
        empty.mkdir()
        result = self.run_script(str(empty))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(empty), result.stderr)
        off = self.run_script(env={"OPENSKYDIVE_RUN_LOGS": "off"})
        self.assertNotEqual(off.returncode, 0)
        self.assertIn("off", off.stderr)


if __name__ == "__main__":
    unittest.main()
