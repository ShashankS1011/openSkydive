"""Deletes the files of the bundled Python runtime that nothing the app runs reads."""

# Usage: <runtime's own python> -B -s scripts/prune_runtime.py <runtime root>
# The root must be the runtime of the Python that runs this script: its folders come from sysconfig, so one rule
# set serves the Windows layout (Lib, Scripts, DLLs) and the POSIX one (lib/python3.12, bin).
# Every rule must delete at least one file and the files the app needs must exist afterwards, or the run fails.

import os
import re
import stat
import subprocess
import sys
import sysconfig
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

MIB = 1024 * 1024
Parts = tuple[str, ...]

TEST_DIRS = frozenset({"tests", "test", "testing"})
# `from numpy import *` loads numpy.testing (numpy/__init__.py __getattr__): the folder stays, its tests go.
KEPT_TEST_DIRS = frozenset({("numpy", "testing")})
SOURCE_SUFFIXES = frozenset({".pyi", ".c", ".h", ".pxd", ".pyx", ".cpp", ".hpp"})
STDLIB_TOOLS = ("tkinter", "idlelib", "turtledemo", "lib2to3", "pydoc_data", "ensurepip", "venv")
# The agent's native helper (on macOS a signed app bundle): nothing under it is deleted, whatever a rule says.
NATIVE_HELPER: Parts = ("computer_use", "_resources")
# MLX compiles kernels against these headers: nothing under them is deleted either.
MLX_HEADERS: Parts = ("mlx", "include")
# win32com stays: model-written Python drives Excel, Word and Outlook through win32com.client.
PYWIN32_UNUSED: tuple[Parts, ...] = (
    ("pythonwin",), ("win32comext",), ("adodbapi",), ("isapi",), ("PyWin32.chm",), ("win32com", "demos"),
    ("win32com", "libs"), ("win32", "Demos"), ("win32", "test"), ("win32", "scripts"), ("win32", "include"),
    ("win32", "libs"),
)
# Installed packages such as mcp and portalocker import the win32 modules; pywintypes and pythoncom also need
# pywin32_system32, which no rule names.
PYWIN32_NEEDED: tuple[Parts, ...] = (
    ("win32", "win32api.pyd"), ("win32", "win32job.pyd"), ("win32", "win32file.pyd"), ("win32", "win32cred.pyd"),
    ("win32", "lib", "pywintypes.py"), ("pythoncom.py",), ("win32com", "__init__.py"),
    ("win32com", "client", "__init__.py"),
)
# Tcl/Tk and its bundled extensions under lib/ on POSIX: tcl9.0, tcl9, tk9.0, itcl4.3.9, thread3.0.7.
POSIX_TCL_DIR = re.compile(r"(tcl|tk|itcl|thread|tdbc)\d[\w.]*")
WINDOWS_TCL_DLL = re.compile(r"(tcl|tk)\d\w*\.dll")
STAR_IMPORT = "from numpy import *"


class PruneError(RuntimeError):
    """The runtime does not look as the rules expect, or the prune broke what the app needs."""


@dataclass(frozen=True)
class Layout:
    root: Path
    stdlib: Path
    site_packages: Path
    include: Path
    scripts: Path
    python: Path
    windows: bool


@dataclass(frozen=True)
class Entry:
    """A file or a link; a link to a folder is deleted as a link, never walked into."""

    path: Path
    parts: Parts
    size: int
    folder_link: bool

    @property
    def folders(self) -> Parts:
        return self.parts if self.folder_link else self.parts[:-1]


@dataclass(frozen=True)
class Rule:
    name: str
    category: str
    matches: Callable[[Entry], bool]


def under(prefix: Parts) -> Callable[[Entry], bool]:
    return lambda entry: entry.parts[: len(prefix)] == prefix


def in_folder(folder: Parts, name: Callable[[str], bool]) -> Callable[[Entry], bool]:
    return lambda entry: entry.parts[:-1] == folder and not entry.folder_link and name(entry.parts[-1])


def folder_under(parent: Parts, name: Callable[[str], bool]) -> Callable[[Entry], bool]:
    """Entries inside a folder of `parent` whose name matches."""
    return lambda entry: (
        len(entry.folders) > len(parent) and entry.parts[: len(parent)] == parent and name(entry.parts[len(parent)])
    )


def relative(layout: Layout, path: Path) -> Parts:
    return path.relative_to(layout.root).parts


def rules_for(layout: Layout) -> list[Rule]:
    """The rules of this layout in claim order: a file belongs to the first rule that matches it."""
    sp = relative(layout, layout.site_packages)
    stdlib = relative(layout, layout.stdlib)
    scripts = relative(layout, layout.scripts)
    lib = stdlib[:-1]

    def test_suite(entry: Entry) -> bool:
        if entry.parts[: len(sp)] != sp:
            return False
        inner = entry.folders[len(sp):]
        return any(name in TEST_DIRS and inner[: i + 1] not in KEPT_TEST_DIRS for i, name in enumerate(inner))

    def pip(entry: Entry) -> bool:
        return under(sp + ("pip",))(entry) or folder_under(sp, lambda name: bool(re.fullmatch(r"pip-.+\.dist-info", name)))(entry)

    def source(entry: Entry) -> bool:
        return entry.parts[: len(sp)] == sp and not entry.folder_link and Path(entry.parts[-1]).suffix in SOURCE_SUFFIXES

    rules: list[Rule] = []
    if layout.windows:
        rules += [Rule(f"pywin32 {'/'.join(part)}", "pywin32 extras", under(sp + part)) for part in PYWIN32_UNUSED]
    rules += [
        Rule("pip", "pip", pip),
        Rule("test suites in site-packages", "test suites", test_suite),
        Rule("stubs and C sources in site-packages", "stubs and C sources", source),
    ]
    rules += [Rule(f"standard library {tool}", "standard library tools", under(stdlib + (tool,))) for tool in STDLIB_TOOLS]
    rules.append(Rule("C headers", "headers and import libraries", under(relative(layout, layout.include))))
    if layout.windows:
        rules += [
            Rule("Tcl/Tk folder", "Tcl/Tk", under(("tcl",))),
            Rule("Tcl/Tk libraries", "Tcl/Tk", in_folder(("DLLs",), lambda name: bool(WINDOWS_TCL_DLL.fullmatch(name)))),
            Rule("_tkinter module", "Tcl/Tk", in_folder(("DLLs",), lambda name: name.startswith("_tkinter."))),
            Rule("import libraries", "headers and import libraries", under(("libs",))),
            Rule("launchers", "launchers", under(scripts)),
        ]
    else:
        rules += [
            Rule("Tcl/Tk folders", "Tcl/Tk", folder_under(lib, lambda name: bool(POSIX_TCL_DIR.fullmatch(name)))),
            Rule("Tcl/Tk libraries", "Tcl/Tk", in_folder(lib, lambda name: name.startswith(("libtcl", "libtk")))),
            Rule("_tkinter module", "Tcl/Tk", in_folder(stdlib + ("lib-dynload",), lambda name: name.startswith("_tkinter."))),
            Rule("build configuration", "headers and import libraries", folder_under(stdlib, lambda name: name.startswith("config-"))),
            Rule("pkg-config files", "headers and import libraries", under(lib + ("pkgconfig",))),
            # bin/python3 is what the app starts; on macOS it is a symlink to bin/python3.12.
            Rule("launchers", "launchers", in_folder(scripts, lambda name: not name.startswith("python"))),
        ]
    return rules


def must_exist(layout: Layout) -> list[Path]:
    paths = [layout.python, layout.site_packages / "numpy" / "testing" / "__init__.py"]
    if layout.windows:
        paths += [layout.site_packages.joinpath(*part) for part in PYWIN32_NEEDED]
    return paths


def is_link(path: str) -> bool:
    """A symlink, or on Windows any reparse point such as a junction."""
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        return True
    return os.name == "nt" and bool(info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def walk(root: Path) -> list[Entry]:
    """Every file and link under root, without entering a linked folder."""
    entries: list[Entry] = []
    folders = [root]
    while folders:
        folder = folders.pop()
        with os.scandir(folder) as items:
            for item in items:
                path = Path(item.path)
                link = is_link(item.path)
                if item.is_dir(follow_symlinks=False) and not link:
                    folders.append(path)
                    continue
                size = os.lstat(item.path).st_size
                entries.append(Entry(path, path.relative_to(root).parts, size, link and os.path.isdir(item.path)))
    return sorted(entries, key=lambda entry: entry.parts)


def plan(layout: Layout, entries: list[Entry]) -> dict[Rule, list[Entry]]:
    kept = [under(relative(layout, layout.site_packages) + folder) for folder in (NATIVE_HELPER, MLX_HEADERS)]
    claimed: dict[Rule, list[Entry]] = {rule: [] for rule in rules_for(layout)}
    for entry in entries:
        if any(keeps(entry) for keeps in kept):
            continue
        rule = next((rule for rule in claimed if rule.matches(entry)), None)
        if rule is not None:
            claimed[rule].append(entry)
    unmatched = [rule.name for rule, found in claimed.items() if not found]
    if len(unmatched) == len(claimed):
        raise PruneError(f"Nothing in {layout.root} matches a rule: was this runtime pruned already?")
    if unmatched:
        raise PruneError(
            f"No file in {layout.root} matches these rules: {', '.join(unmatched)}. The runtime changed: update or drop "
            "the rule in scripts/prune_runtime.py."
        )
    return claimed


def delete(layout: Layout, entries: list[Entry]) -> None:
    parents: set[Path] = set()
    for entry in entries:
        # os.rmdir removes a Windows folder link or junction without touching its target.
        if entry.folder_link and os.name == "nt":
            os.rmdir(entry.path)
        else:
            os.unlink(entry.path)
        parents.add(entry.path.parent)
    # Folders the prune emptied go too, deepest first; the walk up stops at the first folder that still holds files.
    for folder in sorted(parents, key=lambda path: len(path.parts), reverse=True):
        while folder != layout.root and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
            folder = folder.parent


def check_star_import(layout: Layout, python: Path) -> None:
    code = f"import sys; sys.path.insert(0, {str(layout.site_packages)!r}); {STAR_IMPORT}"
    result = subprocess.run([str(python), "-I", "-B", "-c", code], capture_output=True, text=True)
    if result.returncode:
        raise PruneError(f"`{STAR_IMPORT}` fails after the prune:\n{result.stderr.strip()}")


def report(claimed: dict[Rule, list[Entry]], before: list[Entry]) -> None:
    by_category: dict[str, list[Entry]] = {}
    for rule, found in claimed.items():
        by_category.setdefault(rule.category, []).extend(found)
    for category, found in by_category.items():
        print(f"{sum(entry.size for entry in found) / MIB:8.2f} MiB {len(found):6d} files  {category}")
    total = sum(entry.size for entry in before)
    deleted = [entry for found in claimed.values() for entry in found]
    gone = sum(entry.size for entry in deleted)
    print(
        f"Pruned the runtime: before {total / MIB:.2f} MiB in {len(before)} files, deleted {gone / MIB:.2f} MiB in "
        f"{len(deleted)} files, after {(total - gone) / MIB:.2f} MiB in {len(before) - len(deleted)} files."
    )


def prune(layout: Layout, python: Path) -> None:
    """Deletes what the rules claim, prints it per category and checks what the app needs; `python` runs the import check."""
    helper = layout.site_packages.joinpath(*NATIVE_HELPER)
    helper_files = len(walk(helper)) if helper.is_dir() else 0
    if not helper_files:
        raise PruneError(f"The agent's native helper is missing: {helper} holds no file.")
    entries = walk(layout.root)
    claimed = plan(layout, entries)
    delete(layout, [entry for found in claimed.values() for entry in found])
    report(claimed, entries)
    missing = [str(path) for path in must_exist(layout) if not path.exists()]
    if missing:
        raise PruneError(f"Files the app needs are missing after the prune: {', '.join(missing)}")
    if len(walk(helper)) != helper_files:
        raise PruneError(f"The prune changed the agent's native helper in {helper}.")
    check_star_import(layout, python)


def own_layout() -> Layout:
    """The layout of the runtime that runs this script, from sysconfig."""
    # Resolved, the paths carry the names on disk: sysconfig says Include where the Windows runtime has include.
    root = Path(sys.prefix).resolve()
    paths = {name: Path(path).resolve() for name, path in sysconfig.get_paths().items()}
    windows = os.name == "nt"
    return Layout(
        root=root,
        stdlib=paths["stdlib"],
        site_packages=paths["purelib"],
        include=paths["include"],
        scripts=paths["scripts"],
        python=root / "python.exe" if windows else paths["scripts"] / "python3",
        windows=windows,
    )


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("Usage: <runtime's python> -B -s scripts/prune_runtime.py <runtime root>")
    layout = own_layout()
    asked = Path(sys.argv[1]).resolve()
    if asked != layout.root:
        sys.exit(f"Run this with the python of {asked}; this one belongs to {layout.root}.")
    if sys.prefix != sys.base_prefix:
        sys.exit(f"{layout.root} is a virtual environment, not a bundled runtime.")
    try:
        prune(layout, layout.python)
    except PruneError as error:
        sys.exit(f"Pruning the runtime failed: {error}")


if __name__ == "__main__":
    main()
