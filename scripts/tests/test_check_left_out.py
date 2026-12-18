"""Runs scripts/check_left_out.py on a small fake site-packages folder, with the bridge's walked and call-time packages."""

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
SCRIPT = SCRIPTS / "check_left_out.py"
BRIDGE = SCRIPTS.parent / "bridge"


def install(site: Path, name: str, requires: list[str], files: list[str], deleted: list[str]) -> None:
    """Writes a distribution's files and the dist-info a wheel installer leaves: METADATA and RECORD."""
    info = site / f"{name.replace('-', '_')}-1.0.dist-info"
    info.mkdir(parents=True)
    lines = ["Metadata-Version: 2.1", f"Name: {name}", "Version: 1.0"] + [f"Requires-Dist: {r}" for r in requires]
    (info / "METADATA").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for file in files:
        (site / file).parent.mkdir(parents=True, exist_ok=True)
        (site / file).touch()
    # RECORD still names the deleted files, as it does after the bundle's prune step removed them.
    record = files + deleted + [f"{info.name}/METADATA", f"{info.name}/RECORD"]
    (info / "RECORD").write_text("".join(f"{file},,\n" for file in record), encoding="utf-8")


def uninstall(site: Path, name: str) -> None:
    shutil.rmtree(site / f"{name}-1.0.dist-info")


class CheckLeftOut(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.site = self.root / "site-packages"
        # The app's own distribution, as computer-use installs it, and the call-time packages' distributions.
        install(self.site, "openjiuwen-computeruse", ["mcp<2,>=1.30; extra == \"agent\"", "prompt-toolkit<4,>=3.0.51; extra == \"agent\""],
                ["computer_use/__init__.py", "computer_use_agent/__init__.py", "computer_use_mcp/__init__.py",
                 "computer_use_native_tools/native.py"], ["../../Scripts/computer-use.exe"])
        install(self.site, "anthropic", [], ["anthropic/__init__.py"], ["anthropic/tests/test_client.py"])
        install(self.site, "httpcore", [], ["httpcore/__init__.py"], [])
        install(self.site, "trafilatura", [], ["trafilatura/__init__.py"], [])
        install(self.site, "mcp", ["pyjwt[crypto]>=2.10.1"], ["mcp/__init__.py"], [])

    def check(self, listed: str) -> subprocess.CompletedProcess[str]:
        return self.check_lists([listed])

    def check_lists(self, lists: list[str]) -> subprocess.CompletedProcess[str]:
        listings = [self.root / f"left-out-{number}.txt" for number in range(len(lists))]
        for listing, listed in zip(listings, lists):
            listing.write_text(textwrap.dedent(listed).lstrip(), encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=str(BRIDGE))
        return subprocess.run([sys.executable, "-B", "-s", str(SCRIPT), *map(str, listings), str(self.site)],
                              capture_output=True, text=True, env=env)

    def test_a_clean_tree_passes(self) -> None:
        result = self.check("""
            # Plotting.
            matplotlib
            jeepney  # Linux only: never installed here.
            """)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("2 distributions", result.stdout)

    def test_a_listed_distribution_still_installed_fails_and_is_named(self) -> None:
        install(self.site, "matplotlib", [], ["matplotlib/__init__.py"], [])
        result = self.check("matplotlib\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("matplotlib", result.stderr)

    def test_a_distribution_named_unlike_its_import_is_found_by_its_distribution_name(self) -> None:
        # PyJWT installs the module jwt; the list names distributions, spelled any way pip accepts.
        install(self.site, "PyJWT", [], ["jwt/__init__.py"], [])
        result = self.check("pyjwt\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("PyJWT", result.stderr)

    def test_a_requirement_of_the_apps_own_distribution_fails(self) -> None:
        result = self.check("prompt_toolkit\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("prompt_toolkit", result.stderr)
        self.assertIn("openjiuwen-computeruse", result.stderr)

    def test_a_call_time_package_left_out_fails(self) -> None:
        # After the uninstall the listed distribution is gone, so the import has no distribution left.
        uninstall(self.site, "anthropic")
        result = self.check("anthropic\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("anthropic", result.stderr)

    def test_trafilatura_left_out_fails(self) -> None:
        # openJiuwen's HTML compression imports it in a try, so nothing but this check notices it is gone.
        uninstall(self.site, "trafilatura")
        result = self.check("trafilatura\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("trafilatura", result.stderr)

    def test_a_call_time_package_is_found_by_its_import_name(self) -> None:
        # The module httpcore installed by a distribution of another name still counts as provided.
        uninstall(self.site, "httpcore")
        install(self.site, "httpcore-fork", [], ["httpcore/__init__.py"], [])
        result = self.check("matplotlib\n")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_call_time_package_whose_files_were_deleted_has_no_provider(self) -> None:
        # Its RECORD still names httpcore/__init__.py, as after a prune that deleted the folder.
        uninstall(self.site, "httpcore")
        shutil.rmtree(self.site / "httpcore")
        install(self.site, "httpcore", [], [], ["httpcore/__init__.py"])
        result = self.check("matplotlib\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no installed distribution provides httpcore", result.stderr)

    def test_a_call_time_package_provider_on_the_list_fails_before_it_is_removed(self) -> None:
        uninstall(self.site, "httpcore")
        install(self.site, "httpcore-fork", [], ["httpcore/__init__.py"], [])
        result = self.check("httpcore-fork\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("httpcore-fork provides httpcore", result.stderr)

    def test_a_requirement_of_an_installed_mlx_vlm_fails(self) -> None:
        # On Apple silicon the runtime bundles the local model's MLX backend.
        install(self.site, "mlx-vlm", ["mlx>=0.30", "transformers>=5.0"], ["mlx_vlm/__init__.py"], [])
        result = self.check("transformers\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("transformers is a requirement of mlx-vlm", result.stderr)

    def test_the_same_list_without_mlx_vlm_installed_passes(self) -> None:
        # openjiuwen requires transformers too, but only the app's and the local model's requirements count.
        install(self.site, "openjiuwen", ["transformers>=4"], ["openjiuwen/__init__.py"], [])
        result = self.check("transformers\n")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_name_in_both_lists_fails(self) -> None:
        result = self.check_lists(["matplotlib\n", "Matplotlib  # spelled another way\n"])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Matplotlib is on more than one list", result.stderr)

    def test_two_lists_are_read_as_one_set(self) -> None:
        install(self.site, "PyJWT", [], ["jwt/__init__.py"], [])
        result = self.check_lists(["matplotlib\n", "pyjwt\n"])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("PyJWT is on the list and still installed", result.stderr)
        uninstall(self.site, "PyJWT")
        result = self.check_lists(["matplotlib\n", "pyjwt\n"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("None of the 2 distributions", result.stdout)


if __name__ == "__main__":
    unittest.main()
