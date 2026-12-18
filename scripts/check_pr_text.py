"""Checks the title and description in a pull request event file against .github/pull_request_template.md."""

import json
import re
import sys
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[1] / ".github" / "pull_request_template.md"
TITLE = re.compile(r"\[(Fix|Feat|Docs|CI|Chore)\] \S.*")
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
# ponytail: a "## " line inside a pasted code block ends its section early; skip fenced blocks if that misfires.
HEADING = re.compile(r"^## +(.+?)[ \t]*$", re.MULTILINE)
# Every list marker that GitHub draws as a checkbox: "- [x]", "* [x]", "+ [x]", "1. [x]", indented or not.
BOX = re.compile(r"^[ \t]*(?:[-*+]|\d+[.)])[ \t]+\[([ xX])\][ \t]+(.*)$", re.MULTILINE)
READ_DIFF = "I read every line of the diff"
# How the template's two checklist lines start: under any heading, those boxes are not a section's answer.
CHECKLIST = (READ_DIFF, "`scripts/test.sh` passes")
AI_TOOLS = re.compile(r"AI tools used:[ \t]*\S")


def read_event(path: Path) -> tuple[str, str]:
    pull = json.loads(path.read_text(encoding="utf-8"))["pull_request"]
    return pull["title"], (pull["body"] or "").replace("\r\n", "\n")


def sections(markdown: str) -> dict[str, str]:
    """The text under each `## ` heading, without comments; a heading written twice has both texts."""
    parts = HEADING.split(COMMENT.sub("", markdown))
    found: dict[str, str] = {}
    for heading, text in zip(parts[1::2], parts[2::2]):
        found[heading] = found.get(heading, "") + text
    return found


def in_checklist(line: str) -> bool:
    box = BOX.match(line)
    return box is not None and box.group(2).startswith(CHECKLIST)


def own_lines(written: str, untouched: str) -> list[str]:
    """The lines an author added under a heading: not the template's lines there, and not its checklist."""
    given = {line.strip() for line in untouched.splitlines()}
    return [line for line in map(str.strip, written.splitlines())
            if line and line not in given and not in_checklist(line)]


def title_problems(title: str) -> list[str]:
    if TITLE.fullmatch(title):
        return []
    return ["Title: start with [Fix], [Feat], [Docs], [CI] or [Chore], then say what changes for the user."]


def section_problems(body: str, template: str) -> list[str]:
    written, wanted = sections(body), sections(template)
    missing = [f'Section "{heading}" is missing. Keep every heading of the template.'
               for heading in wanted if heading not in written]
    unfilled = [f'Section "{heading}" is not filled in.'
                for heading, untouched in wanted.items()
                if heading in written and not own_lines(written[heading], untouched)]
    return missing + unfilled


def checklist_problems(body: str) -> list[str]:
    plain = COMMENT.sub("", body)
    found: list[str] = []
    if not any(READ_DIFF in text and mark != " " for mark, text in BOX.findall(plain)):
        found.append('Checklist: tick "I read every line of the diff".')
    if not AI_TOOLS.search(plain):
        found.append('Checklist: after "AI tools used:" write "none", or the tool and what it did.')
    return found


def problems(title: str, body: str, template: str) -> list[str]:
    return title_problems(title) + section_problems(body, template) + checklist_problems(body)


def main(argv: list[str]) -> int:
    title, body = read_event(Path(argv[1]))
    found = problems(title, body, TEMPLATE.read_text(encoding="utf-8"))
    if not found:
        print("The title and the description follow the template.")
        return 0
    # The pull request's own words are never printed: GitHub reads a log line that starts with :: as a command.
    for number, problem in enumerate(found, 1):
        print(f"{number}. {problem}")
    print('Edit the title or the description and this check runs again. The rules are under "Pull requests" in CONTRIBUTING.md.')
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
