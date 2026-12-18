"""build-dmg.sh on a machine that is not a Mac names that system's own installer script."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]


@unittest.skipIf(os.name == "nt", "build-dmg.sh is the macOS build")
class NamesTheRightInstaller(unittest.TestCase):
    def run_with_uname(self, system: str) -> subprocess.CompletedProcess:
        tmp = Path(tempfile.mkdtemp(prefix="build-dmg-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        uname = tmp / "uname"
        uname.write_text(f"#!/bin/sh\necho {system}\n")
        uname.chmod(0o755)
        env = {**os.environ, "PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}"}
        return subprocess.run(
            ["bash", str(SCRIPTS / "build-dmg.sh")],
            capture_output=True,
            text=True,
            env=env,
        )

    def test_on_linux_it_names_the_linux_script(self):
        result = self.run_with_uname("Linux")
        self.assertEqual(result.returncode, 1)
        self.assertIn("scripts/build-linux.sh", result.stderr)
        self.assertNotIn("comes later", result.stderr)

    def test_elsewhere_it_names_the_windows_script(self):
        result = self.run_with_uname("MINGW64_NT-10.0")
        self.assertEqual(result.returncode, 1)
        self.assertIn(r"scripts\build-exe.ps1", result.stderr)
        self.assertIn("PowerShell", result.stderr)
        self.assertNotIn("comes later", result.stderr)

    def test_on_other_systems_it_names_no_installer(self):
        result = self.run_with_uname("FreeBSD")
        self.assertEqual(result.returncode, 1)
        self.assertIn("macOS installer only", result.stderr)
        self.assertNotIn("build-exe.ps1", result.stderr)


if __name__ == "__main__":
    unittest.main()
