"""Fails if a listed name is installed, on two lists, required by the app's code, or provides a call-time package."""

# Usage: check_left_out.py <list>... <site-packages folder>, with PYTHONPATH set to the bridge folder. The lists are
# those the bundle script uninstalled on this system.

import re
import sys
from importlib.metadata import Distribution, distributions
from pathlib import Path

from openskydive_bridge.doctor import CALL_TIME_PACKAGES, WALKED

# A list line and a Requires-Dist value both start with a distribution name (PEP 508).
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
# The local model's MLX backend, which the runtime bundles on Apple silicon only: its code runs like the app's.
LOCAL_MODEL = "mlx_vlm"


def canonical(name: str) -> str:
    """The name as pip compares it: PyJWT, pyjwt and py_jwt are one distribution (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def listed_names(text: str) -> dict[str, str]:
    """Each name on the list, by its canonical form, as the list spells it; # starts a comment."""
    names: dict[str, str] = {}
    for line in text.splitlines():
        found = NAME.match(line.partition("#")[0].strip())
        if found:
            names[canonical(found.group())] = found.group()
    return names


def imports(dist: Distribution) -> set[str]:
    """The top-level modules and packages a distribution installed, from its RECORD, whose files are still there."""
    tops: set[str] = set()
    for file in dist.files or []:
        top = file.parts[0]
        # RECORD also lists launchers outside site-packages (..), the distribution's own metadata, and files the
        # prune step deleted; Python 3.12 drops the deleted ones itself, 3.11 does not.
        if top != ".." and not top.endswith(".dist-info") and top != "__pycache__" and Path(file.locate()).exists():
            tops.add(top.removesuffix(".py"))
    return tops


def problems(listed: dict[str, str], site: Path) -> list[str]:
    installed = {canonical(dist.name): dist for dist in distributions(path=[str(site)])}
    providers: dict[str, list[Distribution]] = {}
    for dist in installed.values():
        for top in imports(dist):
            providers.setdefault(top, []).append(dist)
    found = [f"{dist.name} is on the list and still installed" for name, dist in installed.items() if name in listed]
    app_dists: dict[str, Distribution] = {}
    for package in (*WALKED, LOCAL_MODEL):
        for dist in providers.get(package.partition(".")[0], []):
            app_dists[dist.name] = dist
    for app in app_dists.values():
        # Every requirement counts, whatever its marker: the guard errs towards keeping a distribution.
        for requirement in app.requires or []:
            name = NAME.match(requirement)
            if name and canonical(name.group()) in listed:
                found.append(f"{listed[canonical(name.group())]} is a requirement of {app.name}, whose code the app runs")
    for package in CALL_TIME_PACKAGES:
        if package not in providers:
            found.append(f"no installed distribution provides {package}, which the app imports only at call time")
        for dist in providers.get(package, []):
            if canonical(dist.name) in listed:
                found.append(f"{dist.name} provides {package}, which the app imports only at call time")
    return found


def main(arguments: list[str]) -> None:
    listings, site = [Path(argument) for argument in arguments[:-1]], Path(arguments[-1])
    listed: dict[str, str] = {}
    found: list[str] = []
    for listing in listings:
        for name, spelled in listed_names(listing.read_text(encoding="utf-8")).items():
            if name in listed:
                found.append(f"{spelled} is on more than one list")
            listed[name] = spelled
    found += problems(listed, site)
    names = ", ".join(listing.name for listing in listings)
    if found:
        sys.exit(f"{names}: " + "; ".join(found))
    print(f"None of the {len(listed)} distributions on {names} is installed or needed: {site}")


if __name__ == "__main__":
    main(sys.argv[1:])
