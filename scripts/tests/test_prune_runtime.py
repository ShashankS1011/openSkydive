"""Runs scripts/prune_runtime.py on small fake runtimes in the Windows and the POSIX layout."""

import contextlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "prune_runtime.py"
sys.path.insert(0, str(SCRIPT.parent))

from prune_runtime import Layout, PruneError, prune  # noqa: E402

SP_WINDOWS = "Lib/site-packages"
SP_POSIX = "lib/python3.12/site-packages"
# numpy/__init__.py resolves `from numpy import *` through numpy.testing, as the real numpy does.
NUMPY_INIT = "from . import testing\n__all__ = ['testing']\n"

COMMON_SITE_PACKAGES = {
    "numpy/__init__.py": NUMPY_INIT,
    "numpy/testing/__init__.py": "",
    "numpy/testing/_private/utils.py": "",
    "numpy/testing/tests/test_utils.py": "",
    "numpy/_core/tests/test_a.py": "",
    "numpy/_core/include/numpy/ndarraytypes.h": "",
    "numpy/_core/multiarray.py": "",
    "numpy/__init__.pyi": "",
    "pandas/tests/frame/test_frame.py": "",
    "pandas/core/frame.py": "",
    "pandas/_libs/lib.pyx": "",
    "pandas/_libs/lib.pxd": "",
    "sqlalchemy/testing/__init__.py": "",
    "sqlalchemy/orm/session.py": "",
    "greenlet/test/test_greenlet.py": "",
    "greenlet/greenlet.h": "",
    "greenlet/greenlet.cpp": "",
    "greenlet/greenlet_internal.hpp": "",
    "greenlet/greenlet.c": "",
    "greenlet/__init__.py": "",
    "greenlet/py.typed": "",
    "pip/__init__.py": "",
    "pip/_internal/cli/main.py": "",
    "pip-25.0.dist-info/RECORD": "",
    "pipx_like/__init__.py": "",
    "certifi/cacert.pem": "",
    "computer_use/__init__.py": "",
    "computer_use/_resources/tests/fixture.json": "",
    "computer_use/_resources/helper/bridge.h": "",
    "computer_use/_resources/helper/testing/run.py": "",
    "computer_use/_resources/helper/helper.bin": "",
    "computer_use/tests/test_paths.py": "",
    "mcp/__init__.py": "",
}
STDLIB_TOOLS = ("tkinter", "idlelib", "turtledemo", "lib2to3", "pydoc_data", "ensurepip", "venv")
STDLIB_KEPT = ("json/__init__.py", "asyncio/__init__.py", "unittest/__init__.py", "test/__init__.py")


def write_tree(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def windows_files() -> dict[str, str]:
    files = {f"{SP_WINDOWS}/{rel}": content for rel, content in COMMON_SITE_PACKAGES.items()}
    for tool in STDLIB_TOOLS:
        files[f"Lib/{tool}/__init__.py"] = ""
    for rel in STDLIB_KEPT:
        files[f"Lib/{rel}"] = ""
    pywin32 = {
        "pythonwin/pywin/__init__.py": "",
        "pythoncom.py": "",
        "win32com/__init__.py": "",
        "win32com/client/__init__.py": "",
        "win32com/client/dynamic.py": "",
        "win32com/server/policy.py": "",
        "win32com/demos/excelAddin.py": "",
        "win32com/libs/axscript.lib": "",
        "win32com/test/testall.py": "",
        "win32com/include/PythonCOM.h": "",
        "win32comext/shell/__init__.py": "",
        "adodbapi/__init__.py": "",
        "isapi/__init__.py": "",
        "PyWin32.chm": "",
        "win32/Demos/demo.py": "",
        "win32/test/test_win32api.py": "",
        "win32/scripts/setup.py": "",
        "win32/include/PyWinTypes.h": "",
        "win32/libs/pywintypes.lib": "",
        "win32/win32api.pyd": "",
        "win32/win32job.pyd": "",
        "win32/win32file.pyd": "",
        "win32/win32cred.pyd": "",
        "win32/lib/pywintypes.py": "",
        "win32/lib/win32con.py": "",
        "pywin32_system32/pywintypes312.dll": "",
    }
    files.update({f"{SP_WINDOWS}/{rel}": content for rel, content in pywin32.items()})
    files.update({
        "python.exe": "",
        "pythonw.exe": "",
        "python312.dll": "",
        "DLLs/tcl86t.dll": "",
        "DLLs/tk86t.dll": "",
        "DLLs/_tkinter.pyd": "",
        "DLLs/_ssl.pyd": "",
        "DLLs/libssl-3.dll": "",
        "tcl/tcl8.6/init.tcl": "",
        "tcl/tk8.6/tk.tcl": "",
        "include/Python.h": "",
        "libs/python312.lib": "",
        "Scripts/pip.exe": "",
        "Scripts/mcp.exe": "",
        "Scripts/f2py.exe": "",
    })
    return files


def posix_files() -> dict[str, str]:
    files = {f"{SP_POSIX}/{rel}": content for rel, content in COMMON_SITE_PACKAGES.items()}
    for tool in STDLIB_TOOLS:
        files[f"lib/python3.12/{tool}/__init__.py"] = ""
    for rel in STDLIB_KEPT:
        files[f"lib/python3.12/{rel}"] = ""
    files.update({
        "bin/python3.12": "",
        "bin/python3-config": "",
        "bin/pip": "",
        "bin/pip3.12": "",
        "bin/mcp": "",
        "bin/2to3-3.12": "",
        "lib/python3.12/lib-dynload/_tkinter.cpython-312-x86_64-linux-gnu.so": "",
        "lib/python3.12/lib-dynload/_ssl.cpython-312-x86_64-linux-gnu.so": "",
        "lib/python3.12/config-3.12-x86_64-linux-gnu/Makefile": "",
        "lib/python3.12/config-3.12-x86_64-linux-gnu/libpython3.12.a": "",
        "lib/python3.12/configparser.py": "",
        "lib/tcl9.0/init.tcl": "",
        "lib/tcl9/9.0/platform-1.0.tm": "",
        "lib/tk9.0/tk.tcl": "",
        "lib/itcl4.3.9/itcl.tcl": "",
        "lib/thread3.0.7/pkgIndex.tcl": "",
        "lib/libtcl9.0.so": "",
        "lib/libtcl9tk9.0.so": "",
        "lib/libpython3.12.so": "",
        "lib/libncursesw.so.6": "",
        "lib/pkgconfig/python-3.12.pc": "",
        "include/python3.12/Python.h": "",
        "share/man/man1/python3.12.1": "",
    })
    return files


class FakeRuntime(unittest.TestCase):
    windows = True

    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="prune-runtime-"))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.root = self.base / "runtime"
        if self.windows:
            write_tree(self.root, windows_files())
            self.sp = self.root / SP_WINDOWS
            self.layout = Layout(
                root=self.root,
                stdlib=self.root / "Lib",
                site_packages=self.sp,
                include=self.root / "include",
                scripts=self.root / "Scripts",
                python=self.root / "python.exe",
                windows=True,
            )
        else:
            write_tree(self.root, posix_files())
            self.sp = self.root / SP_POSIX
            self.layout = Layout(
                root=self.root,
                stdlib=self.root / "lib/python3.12",
                site_packages=self.sp,
                include=self.root / "include/python3.12",
                scripts=self.root / "bin",
                python=self.root / "bin/python3",
                windows=False,
            )
            self.link(self.root / "bin/python3", "python3.12")

    def link(self, path: Path, target: str) -> None:
        try:
            path.symlink_to(target)
        except OSError as error:
            self.skipTest(f"this system cannot make symlinks: {error}")

    def run_prune(self) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            prune(self.layout, Path(sys.executable))
        return out.getvalue()

    def assert_gone(self, *rels: str) -> None:
        for rel in rels:
            self.assertFalse(os.path.lexists(self.root / rel), f"{rel} should be deleted")

    def assert_kept(self, *rels: str) -> None:
        for rel in rels:
            self.assertTrue(os.path.lexists(self.root / rel), f"{rel} should stay")


class SitePackagesWindows(FakeRuntime):
    windows = True

    def sp_rel(self, rel: str) -> str:
        return (self.sp / rel).relative_to(self.root).as_posix()

    def test_test_suites_go_and_their_neighbours_stay(self) -> None:
        self.run_prune()
        self.assert_gone(*map(self.sp_rel, (
            "numpy/_core/tests", "pandas/tests", "sqlalchemy/testing", "greenlet/test", "computer_use/tests",
        )))
        self.assert_kept(*map(self.sp_rel, ("numpy/_core/multiarray.py", "pandas/core/frame.py", "sqlalchemy/orm/session.py")))

    def test_numpy_testing_stays_without_its_tests(self) -> None:
        self.run_prune()
        self.assert_kept(*map(self.sp_rel, ("numpy/testing/__init__.py", "numpy/testing/_private/utils.py")))
        self.assert_gone(self.sp_rel("numpy/testing/tests"))

    def test_stubs_and_c_sources_go_and_data_stays(self) -> None:
        self.run_prune()
        self.assert_gone(*map(self.sp_rel, (
            "numpy/__init__.pyi", "numpy/_core/include/numpy/ndarraytypes.h", "pandas/_libs/lib.pyx",
            "pandas/_libs/lib.pxd", "greenlet/greenlet.h", "greenlet/greenlet.cpp", "greenlet/greenlet_internal.hpp",
            "greenlet/greenlet.c",
        )))
        self.assert_kept(*map(self.sp_rel, ("greenlet/__init__.py", "greenlet/py.typed", "certifi/cacert.pem")))

    def test_pip_goes_and_a_package_named_like_it_stays(self) -> None:
        self.run_prune()
        self.assert_gone(*map(self.sp_rel, ("pip", "pip-25.0.dist-info")))
        self.assert_kept(self.sp_rel("pipx_like/__init__.py"))

    def test_nothing_under_the_native_helper_is_deleted(self) -> None:
        self.run_prune()
        self.assert_kept(*map(self.sp_rel, (
            "computer_use/_resources/tests/fixture.json", "computer_use/_resources/helper/bridge.h",
            "computer_use/_resources/helper/testing/run.py", "computer_use/_resources/helper/helper.bin",
        )))

    def test_it_prints_each_category_with_files_and_mib(self) -> None:
        out = self.run_prune()
        for category in ("test suites", "pip", "stubs and C sources", "standard library tools", "Tcl/Tk",
                         "headers and import libraries", "launchers", "pywin32 extras"):
            self.assertRegex(out, rf"\d+\.\d\d MiB +\d+ files +{category}\n")
        self.assertIn("before", out)
        self.assertIn("after", out)


class SystemPartsWindows(FakeRuntime):
    windows = True

    def test_stdlib_tools_go_and_the_rest_of_the_stdlib_stays(self) -> None:
        self.run_prune()
        self.assert_gone(*(f"Lib/{tool}" for tool in STDLIB_TOOLS))
        self.assert_kept(*(f"Lib/{rel}" for rel in STDLIB_KEPT))

    def test_tcl_tk_goes_and_other_dlls_stay(self) -> None:
        self.run_prune()
        self.assert_gone("tcl", "DLLs/tcl86t.dll", "DLLs/tk86t.dll", "DLLs/_tkinter.pyd")
        self.assert_kept("DLLs/_ssl.pyd", "DLLs/libssl-3.dll", "python312.dll")

    def test_headers_libs_and_launchers_go_and_the_interpreter_stays(self) -> None:
        self.run_prune()
        self.assert_gone("include", "libs", "Scripts")
        self.assert_kept("python.exe", "pythonw.exe")

    def test_unused_pywin32_parts_go_and_the_imported_modules_stay(self) -> None:
        self.run_prune()
        self.assert_gone(*(f"{SP_WINDOWS}/{rel}" for rel in (
            "pythonwin", "win32comext", "adodbapi", "isapi", "PyWin32.chm", "win32/Demos",
            "win32/test", "win32/scripts", "win32/include", "win32/libs",
        )))
        self.assert_kept(*(f"{SP_WINDOWS}/{rel}" for rel in (
            "win32/win32api.pyd", "win32/win32job.pyd", "win32/win32file.pyd", "win32/win32cred.pyd",
            "win32/lib/pywintypes.py", "win32/lib/win32con.py", "pywin32_system32/pywintypes312.dll",
        )))

    def test_win32com_stays_without_its_demos_tests_headers_and_libs_and_win32comext_goes(self) -> None:
        self.run_prune()
        self.assert_kept(*(f"{SP_WINDOWS}/{rel}" for rel in (
            "pythoncom.py", "win32com/__init__.py", "win32com/client/__init__.py", "win32com/client/dynamic.py",
            "win32com/server/policy.py",
        )))
        self.assert_gone(*(f"{SP_WINDOWS}/{rel}" for rel in (
            "win32comext", "win32com/demos", "win32com/libs", "win32com/test", "win32com/include",
        )))


class GuardsWindows(FakeRuntime):
    windows = True

    def assert_fails_naming(self, *words: str) -> None:
        with self.assertRaises(PruneError) as caught:
            self.run_prune()
        for word in words:
            self.assertIn(word, str(caught.exception))

    def test_a_rule_that_matches_nothing_fails_before_deleting_anything(self) -> None:
        shutil.rmtree(self.root / "Lib/turtledemo")
        self.assert_fails_naming("standard library turtledemo")
        self.assert_kept("Lib/tkinter", f"{SP_WINDOWS}/pip", "Scripts/mcp.exe")

    def test_a_missing_pywin32_part_is_named(self) -> None:
        (self.sp / "PyWin32.chm").unlink()
        self.assert_fails_naming("pywin32 PyWin32.chm")

    def test_a_missing_must_exist_file_fails_the_run(self) -> None:
        (self.sp / "win32/win32cred.pyd").unlink()
        self.assert_fails_naming("win32cred.pyd")

    def test_a_missing_interpreter_fails_the_run(self) -> None:
        (self.root / "python.exe").unlink()
        self.assert_fails_naming("python.exe")

    def test_a_star_import_of_numpy_that_breaks_fails_the_run(self) -> None:
        (self.sp / "numpy/__init__.py").write_text(NUMPY_INIT + "from .testing import tests\n", encoding="utf-8")
        self.assert_fails_naming("from numpy import *")

    def test_an_empty_native_helper_fails_the_run(self) -> None:
        shutil.rmtree(self.sp / "computer_use/_resources")
        self.assert_fails_naming("_resources")

    def test_a_missing_win32com_client_fails_the_run(self) -> None:
        shutil.rmtree(self.sp / "win32com/client")
        self.assert_fails_naming("client")

    def test_a_second_run_asks_whether_the_runtime_was_pruned_already(self) -> None:
        self.run_prune()
        self.assert_fails_naming("pruned already")


class Refusals(unittest.TestCase):
    """The script itself refuses a root that is not its own runtime and a virtual environment."""

    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="prune-refusal-"))
        self.addCleanup(shutil.rmtree, self.base, True)

    def run_script(self, python: Path, root: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(python), "-B", str(SCRIPT), str(root)], capture_output=True, text=True)

    def test_a_root_that_is_not_its_own_runtime_is_refused_and_left_alone(self) -> None:
        keep = self.base / "Lib/site-packages/pip/__init__.py"
        write_tree(self.base, {"Lib/site-packages/pip/__init__.py": "", "include/Python.h": ""})
        result = self.run_script(Path(sys.executable), self.base)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Run this with the python of", result.stderr)
        self.assertTrue(keep.exists())

    def test_a_virtual_environment_is_refused_and_left_alone(self) -> None:
        if importlib.util.find_spec("venv") is None:
            self.skipTest("this python has no venv module (a pruned runtime)")
        venv = self.base / "venv"
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
        scripts = venv / ("Scripts" if os.name == "nt" else "bin")
        python = scripts / ("python.exe" if os.name == "nt" else "python")
        # The launchers rule would claim this script, so it shows that nothing was deleted.
        keep = scripts / "activate"
        result = self.run_script(python, venv)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is a virtual environment", result.stderr)
        self.assertTrue(keep.exists())


class PosixLayout(FakeRuntime):
    windows = False

    def test_each_category_goes_and_its_neighbours_stay(self) -> None:
        self.run_prune()
        self.assert_gone(
            f"{SP_POSIX}/pandas/tests", f"{SP_POSIX}/numpy/testing/tests", f"{SP_POSIX}/pip",
            f"{SP_POSIX}/pip-25.0.dist-info", f"{SP_POSIX}/greenlet/greenlet.h", f"{SP_POSIX}/numpy/__init__.pyi",
            *(f"lib/python3.12/{tool}" for tool in STDLIB_TOOLS),
            "lib/python3.12/lib-dynload/_tkinter.cpython-312-x86_64-linux-gnu.so",
            "lib/tcl9.0", "lib/tcl9", "lib/tk9.0", "lib/itcl4.3.9", "lib/thread3.0.7", "lib/libtcl9.0.so",
            "lib/libtcl9tk9.0.so", "include", "lib/python3.12/config-3.12-x86_64-linux-gnu", "lib/pkgconfig",
            "bin/pip", "bin/pip3.12", "bin/mcp", "bin/2to3-3.12",
        )
        self.assert_kept(
            f"{SP_POSIX}/numpy/testing/__init__.py", f"{SP_POSIX}/computer_use/_resources/tests/fixture.json",
            f"{SP_POSIX}/computer_use/_resources/helper/bridge.h", f"{SP_POSIX}/certifi/cacert.pem",
            *(f"lib/python3.12/{rel}" for rel in STDLIB_KEPT),
            "lib/python3.12/lib-dynload/_ssl.cpython-312-x86_64-linux-gnu.so", "lib/python3.12/configparser.py",
            "lib/libpython3.12.so", "lib/libncursesw.so.6", "share/man/man1/python3.12.1", "bin/python3-config",
        )

    def test_the_interpreter_and_its_symlink_stay(self) -> None:
        self.run_prune()
        self.assertTrue((self.root / "bin/python3").is_symlink())
        self.assert_kept("bin/python3.12")
        self.assertEqual((self.root / "bin/python3").resolve(), (self.root / "bin/python3.12").resolve())

    def test_a_symlink_out_of_the_runtime_is_deleted_as_a_link_and_not_followed(self) -> None:
        outside = self.base / "outside"
        write_tree(outside, {"tests/keep.py": "", "keep.h": ""})
        self.link(self.sp / "pandas/core/tests", str(outside / "tests"))
        self.link(self.sp / "pandas/core/linked.h", str(outside / "keep.h"))
        self.link(self.sp / "pandas/core/vendor", str(outside))
        self.run_prune()
        self.assert_gone(f"{SP_POSIX}/pandas/core/tests", f"{SP_POSIX}/pandas/core/linked.h")
        self.assert_kept(f"{SP_POSIX}/pandas/core/vendor")
        self.assertTrue((outside / "tests/keep.py").exists())
        self.assertTrue((outside / "keep.h").exists())

    def test_mlx_headers_stay_while_other_headers_and_mlx_stubs_go(self) -> None:
        write_tree(self.sp, {"mlx/include/mlx/array.h": "", "mlx/include/metal_cpp/x.hpp": "", "mlx/core/__init__.pyi": ""})
        self.run_prune()
        self.assert_kept(f"{SP_POSIX}/mlx/include/mlx/array.h", f"{SP_POSIX}/mlx/include/metal_cpp/x.hpp")
        self.assert_gone(f"{SP_POSIX}/greenlet/greenlet.h", f"{SP_POSIX}/mlx/core/__init__.pyi")

    def test_a_tcl_rule_that_matches_nothing_is_named(self) -> None:
        for name in ("libtcl9.0.so", "libtcl9tk9.0.so"):
            (self.root / "lib" / name).unlink()
        with self.assertRaises(PruneError) as caught:
            self.run_prune()
        self.assertIn("Tcl/Tk libraries", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
