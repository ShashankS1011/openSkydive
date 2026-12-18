"""What the app showed on the elements a step acts on, for the gate to read besides the step's title.

The gate asks before a step whose title names something hard to take back. The title is the model's
words, in whatever language it chose: on the desktop (12-16) a Spanish form task's submit step was
titled "Envía el formulario" and ran unasked. The button it clicked said so in the app's own words.
So the Authorizer keeps, from every tree a run's calls and run_plan's own reads brought back, each
element's words, and hands the gate those of the elements a step's code names (``.element(5)``).

The tree is read as the driver writes it (computer-use 8f79c0b): a line may start with "+" or "~" (what
changed since the last read: "~\t\t105 [x] 切换按钮 (collapsed) Banana, ...", desktop 12-16), with a
heading ("Region: 8 HTML 内容 ...", or "Elements [button]: 5 Enviar | 6 Limpiar", whose role goes with each
element on it), and several elements on one line after " | ". Three or more like siblings the driver groups
under a heading on a line of its own, "Elements [button]:", and writes each member on a following line one
tab deeper, without its role (line_layout.rs group_leaf_headers; render/geometric.rs, an inline block, puts
them on one line joined by " | "): every line deeper than such a heading, up to the next line that is not,
takes the heading's role, and is kept as written too.

Erring towards asking: element numbers are the app's, and a run may read several apps; every label a
number had counts (the latest PER_ELEMENT), so a number some text on screen also shows does not hide a
button's label. A label the gate asks about (risky_element) is kept apart and is not pushed out by later
ordinary labels, nor by the oldest numbers being let go: up to RISKY_PER_ELEMENT of them a number, for up to
MAX_RISKY numbers, twice MAX_ELEMENTS, ordered like the ordinary ones by when the number was last seen, with
or without a risky label; one is enough for the gate to ask. So a number the ordinary table still holds keeps
its risky label (at most MAX_ELEMENTS - 1 numbers were seen since), and one it let go may still keep it. The
verdict on each label is remembered (up to MAX_VERDICTS labels), since a tree repeats its labels. The table is built in one pass over a tree and holds at
most MAX_ELEMENTS ordinary numbers, each label cut to MAX_LABEL characters: it runs on the event loop, which
must stay free to pause or stop. Nothing here makes a step run that would otherwise be asked about.
"""

import re
from collections import OrderedDict
from typing import Any

from .gate import risky_element

_ELEMENT = re.compile(r"\.element\(\s*(\d+)\s*\)")
MAX_TEXT = 2_000_000  # a result larger than this is not read for labels
MAX_LABEL = 200
MAX_ELEMENTS = 5_000
PER_ELEMENT = 4
MAX_RISKY = 2 * MAX_ELEMENTS
MAX_VERDICTS = 20_000
RISKY_PER_ELEMENT = 2
_MARK = re.compile(r"^[+~]?( ?)(\t*)[ \t]*")
_HEADING = re.compile(r"^[A-Za-z][A-Za-z ]*(?: \[([^\]\n]*)\])?: (?=\d+ )")
_HEADING_ALONE = re.compile(r"^[A-Za-z][A-Za-z ]*(?: \[([^\]\n]*)\])?:\s*$")
_SEGMENT = re.compile(r"^(\d+) (\S.*)$")


class _Labels:
    """One number's labels: the latest PER_ELEMENT ordinary ones, oldest first, and the risky ones apart."""

    __slots__ = ("ordinary", "risky")

    def __init__(self):
        self.ordinary: list[str] = []
        self.risky: list[str] = []

    def add(self, words: str) -> None:
        if words in self.risky:
            return
        if words in self.ordinary:
            self.ordinary.remove(words)
            self.ordinary.append(words)
        elif _risky(words):
            if len(self.risky) < RISKY_PER_ELEMENT:
                self.risky.append(words)
        else:
            self.ordinary.append(words)
            if len(self.ordinary) > PER_ELEMENT:
                del self.ordinary[0]

    def all(self) -> list[str]:
        return self.risky + self.ordinary


_verdicts: dict[str, bool] = {}


def _risky(words: str) -> bool:
    verdict = _verdicts.get(words)
    if verdict is None:
        if len(_verdicts) >= MAX_VERDICTS:
            _verdicts.clear()
        verdict = _verdicts[words] = risky_element(words)
    return verdict


def _tree_labels(tree: str) -> dict[int, _Labels]:
    found: dict[int, _Labels] = {}
    headings: list[tuple[int, str]] = []  # (indent, role) of the headings on lines of their own around here
    for line in tree.splitlines():
        mark = _MARK.match(line)
        indent, line = len(mark.group(2)), line[mark.end():]
        if not line:
            continue
        while headings and headings[-1][0] >= indent:
            headings.pop()
        alone = _HEADING_ALONE.match(line)
        if alone:
            headings.append((indent, (alone.group(1) or "").strip()))
            continue
        role, raw_too = "", False
        heading = _HEADING.match(line)
        if heading:
            role, line = heading.group(1) or "", line[heading.end():]
        else:
            role = next((r for _, r in reversed(headings) if r), "")
            raw_too = bool(role)
        for part in line.split(" | "):
            match = _SEGMENT.match(part)
            if match is None:
                continue
            words = match.group(2)[:MAX_LABEL]
            labels = found.get(int(match.group(1)))
            if labels is None:
                labels = found[int(match.group(1))] = _Labels()
            if role:
                labels.add(f"{role} {words}"[:MAX_LABEL])
            if raw_too or not role:
                labels.add(words)
    return found


def tree_labels(tree: str) -> dict[int, list[str]]:
    """Each element number the tree shows and its words (role first), every time it shows it: one pass."""
    return {number: labels.all() for number, labels in _tree_labels(tree).items()}


class ElementLabels:
    def __init__(self):
        self._words: OrderedDict[int, list[str]] = OrderedDict()  # ordinary labels, latest first
        self._risky: OrderedDict[int, list[str]] = OrderedDict()  # labels the gate asks about

    def saw(self, result: Any) -> None:
        """A call's or a read's result: the words of each element in the tree it holds, if any."""
        text = _text(result)
        if "Tree:" not in text or len(text) > MAX_TEXT:
            return
        for number, labels in _tree_labels(text).items():
            if labels.ordinary:
                earlier = self._words.pop(number, [])
                latest = labels.ordinary[::-1]
                self._words[number] = (latest + [w for w in earlier if w not in latest])[:PER_ELEMENT]
            elif number in self._words:
                self._words.move_to_end(number)
            if labels.risky:
                earlier = self._risky.pop(number, [])
                self._risky[number] = (earlier + [w for w in labels.risky if w not in earlier])[:RISKY_PER_ELEMENT]
            elif number in self._risky:
                self._risky.move_to_end(number)  # seen again: let go no sooner than the ordinary table would
        while len(self._words) > MAX_ELEMENTS:
            self._words.popitem(last=False)  # the numbers not seen for longest
        while len(self._risky) > MAX_RISKY:
            self._risky.popitem(last=False)

    def of(self, code: str) -> str:
        """Every label the elements this code names had in the trees seen so far, one line each."""
        numbers = [int(n) for n in dict.fromkeys(_ELEMENT.findall(code))]
        lines = [w for n in numbers for w in self._risky.get(n, []) + self._words.get(n, [])]
        return "\n".join(lines)


def _text(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, dict):
        # The raw MCP result (computer_use_agent/toolkit.py): text blocks; an image block's data is not text.
        return "\n".join(_text(value) for key, value in result.items() if key in ("content", "text"))
    if isinstance(result, (list, tuple)):
        return "\n".join(_text(value) for value in result)
    for name in ("content", "text", "data"):
        value = getattr(result, name, None)
        if value is not None:
            return _text(value)
    return ""
