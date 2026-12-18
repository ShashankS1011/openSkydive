"""What the Authorizer keeps of each element's labels (review 7, items 1-3).

The grouped lines are as the driver's source writes them (computer-use 8f79c0b: line_layout.rs
group_leaf_headers, render/geometric.rs's inline blocks); not read from a running driver.
"""

import random
import re
import time
from collections import OrderedDict

import pytest

from openskydive_bridge.element_labels import (
    MAX_ELEMENTS, MAX_RISKY, PER_ELEMENT, RISKY_PER_ELEMENT, ElementLabels, tree_labels,
)
from openskydive_bridge.gate import needs_confirmation, risky_element

# Three like buttons in a dialog: a heading on a line of its own, its members one tab deeper, without a role.
GROUPED = ("Tree: full\n0 standard window Dialog\n\t\tElements [button]:\n\t\t\t5 Delete\n\t\t\t6 Cancel\n"
           "\t\t\t7 Keep\n\t\t8 text Delete\n\t9 Delete\n")
INLINE = "Tree: full\n\tElements [button]:\n\t\t5 Delete | 6 Cancel | 7 Keep\n\t\t\t5:\n\t\t\tValue: x\n\t8 Delete\n"


def asks(tree: str | list[str], number: int, title: str = "Press it") -> bool:
    labels = ElementLabels()
    for one in [tree] if isinstance(tree, str) else tree:
        labels.saw(one)
    code = f"app.element({number}).click()"
    return needs_confirmation(title, code, label=labels.of(code))


@pytest.mark.parametrize("tree", [
    GROUPED, INLINE,
    GROUPED.replace("\t\tElements", "~\t\tElements").replace("\t\t\t5", "+\t\t\t5"),  # an incremental read's marks
    "Tree: full\n\tElements [push button]:\n\t\t4 OK\n\t\t5 Delete\n",  # a role of two words
])
def test_a_member_of_a_group_takes_the_heading_s_role(tree):
    assert asks(tree, 5)
    assert not asks(tree, 6) and not asks(tree, 7)


def test_the_heading_s_role_ends_where_the_indent_returns():
    assert not asks(GROUPED, 8)  # text after the group, at the heading's indent
    assert not asks(GROUPED, 9)  # no role, shallower than the heading
    assert not asks(INLINE, 8)
    assert "button Delete" in tree_labels(GROUPED)[5] and "Delete" in tree_labels(GROUPED)[5]


def test_a_roleless_heading_inside_a_group_keeps_the_outer_role():
    tree = "Tree: full\n\tElements [button]:\n\t\tVisual row:\n\t\t\t5 Delete\n"
    assert asks(tree, 5)


def test_a_risky_label_is_not_pushed_out_by_later_labels_in_one_tree():
    tree = "Tree: full\n\t5 button Delete\n" + "".join(f"\t5 text note {i}\n" for i in range(10))
    assert asks(tree, 5)
    assert tree_labels(tree)[5][0] == "button Delete"


def test_the_latest_ordinary_labels_are_kept():
    labels = ElementLabels()
    for i in range(PER_ELEMENT + 3):
        labels.saw(f"Tree: full\n\t5 text note {i}\n")
    assert labels.of("app.element(5)").splitlines() == [f"text note {i}" for i in range(6, 2, -1)]
    assert tree_labels("Tree: full\n" + "".join(f"\t5 text n{i}\n" for i in range(9)))[5] == \
        [f"text n{i}" for i in range(5, 9)]


def test_a_risky_label_is_not_pushed_out_by_later_reads():
    later = [f"Tree: full\n\t5 text other {i}\n" for i in range(PER_ELEMENT + 2)]
    assert asks(["Tree: full\n\t5 button Delete\n"] + later, 5)


def test_a_risky_label_is_not_let_go_with_the_oldest_numbers():
    flood = "Tree: full\n" + "".join(f"\t{n} button Key {n}\n" for n in range(10, 10 + MAX_ELEMENTS + 100))
    labels = ElementLabels()
    labels.saw("Tree: full\n\t5 button Delete\n")
    labels.saw(flood)
    assert len(labels._words) == MAX_ELEMENTS
    assert needs_confirmation("Press it", "app.element(5).click()", label=labels.of("app.element(5).click()"))


def test_the_risky_labels_are_bounded_too():
    labels = ElementLabels()
    labels.saw("Tree: full\n" + "".join(f"\t{n} button Delete {i}\n" for n in range(MAX_RISKY + 50)
                                        for i in range(RISKY_PER_ELEMENT + 2)))
    assert len(labels._risky) == MAX_RISKY
    assert all(len(ws) == RISKY_PER_ELEMENT for ws in labels._risky.values())


# The table as it was before review 7 (origin/main d034ec9), to check nothing it asked about is asked less.
_OLD_MARK = re.compile(r"^[+~]?[ \t]*")
_OLD_HEADING = re.compile(r"^[A-Za-z][A-Za-z ]*(?: \[([^\]\n]*)\])?: (?=\d+ )")
_OLD_SEGMENT = re.compile(r"^(\d+) (\S.*)$")


def _old_tree_labels(tree):
    found = {}
    for line in tree.splitlines():
        line = _OLD_MARK.sub("", line, count=1)
        role = ""
        heading = _OLD_HEADING.match(line)
        if heading:
            role, line = heading.group(1) or "", line[heading.end():]
        for part in line.split(" | "):
            match = _OLD_SEGMENT.match(part)
            if match is None:
                continue
            words = match.group(2)[:200]
            if role:
                words = f"{role} {words}"[:200]
            seen = found.setdefault(int(match.group(1)), [])
            if words not in seen and len(seen) < 4:
                seen.append(words)
    return found


def _old_table(trees):
    table = OrderedDict()
    for tree in trees:
        for n, words in _old_tree_labels(tree).items():
            earlier = table.pop(n, [])
            table[n] = (words + [w for w in earlier if w not in words])[:4]
        while len(table) > 5000:
            table.popitem(last=False)
    return table


def _old_of(trees, number):
    return "\n".join(_old_table(trees).get(number, []))


_LABELS = ["Delete", "Cancel", "Keep", "Enviar", "Yes delete", "Send now", "OK", "7", "Read the blog post",
           "Forgot password?", "提交", "Submit your form", "Confirm", "Post"]
_ROLES = ["button", "text", "link", "row", "text field", ""]


def _random_tree(rng):
    lines = ["Tree: full"]
    for _ in range(rng.randint(1, 12)):
        indent = "\t" * rng.randint(0, 3)
        mark = rng.choice(["", "", "+", "~"])
        kind = rng.random()
        if kind < 0.15:
            lines.append(f"{mark}{indent}Elements [{rng.choice(['button', 'link', 'text'])}]:")
        elif kind < 0.25:
            cells = " | ".join(f"{rng.randint(1, 8)} {rng.choice(_LABELS)}" for _ in range(rng.randint(1, 3)))
            lines.append(f"{mark}{indent}Elements [{rng.choice(['button', 'text'])}]: {cells}")
        else:
            cells = " | ".join(f"{rng.randint(1, 8)} {rng.choice(_ROLES)} {rng.choice(_LABELS)}".replace("  ", " ")
                               for _ in range(rng.randint(1, 3)))
            lines.append(f"{mark}{indent}{cells}")
    return "\n".join(lines) + "\n"


def test_whatever_the_old_table_asked_about_is_still_asked_about():
    rng = random.Random(7)
    asked_before = 0
    for _ in range(3000):
        trees = [_random_tree(rng) for _ in range(rng.randint(1, 3))]
        number = rng.randint(1, 8)
        if risky_element(_old_of(trees, number)):
            asked_before += 1
            assert asks(trees, number), trees
    assert asked_before > 300  # the check saw enough cases the old table asked about


# Review 7's follow-up: the caps. Trees built from what they show, so the test knows each number's labels.
_RISKY_WORDS = ["Delete", "Yes delete", "Send now", "Remove", "Enviar", "提交", "Confirm"]
_PLAIN_WORDS = ["Cancel", "Keep", "OK", "7", "Read the blog post", "Inbox", "Forgot password?"]


def _shown(rng, numbers, risky_share):
    """Lines of a tree over these numbers, and each (number, label as the gate reads it) the tree shows."""
    lines, shown = ["Tree: full"], []
    numbers = list(numbers)
    while numbers:
        kind = rng.random()
        words = lambda: rng.choice(_RISKY_WORDS if rng.random() < risky_share else _PLAIN_WORDS)  # noqa: E731
        if kind < 0.1 and len(numbers) >= 3:  # a group: the heading alone, then its members without a role
            role, members, numbers = rng.choice(["button", "text"]), numbers[:3], numbers[3:]
            lines.append(f"{rng.choice(['', '~'])}\t\tElements [{role}]:")
            for n in members:
                label = words()
                lines.append(f"\t\t\t{n} {label}")
                shown.append((n, f"{role} {label}"))
        elif kind < 0.2 and len(numbers) >= 2:  # a heading on the members' line
            role, members, numbers = rng.choice(["button", "text"]), numbers[:2], numbers[2:]
            cells = [(n, words()) for n in members]
            lines.append(f"\tElements [{role}]: " + " | ".join(f"{n} {w}" for n, w in cells))
            shown += [(n, f"{role} {w}") for n, w in cells]
        else:
            n, numbers = numbers[0], numbers[1:]
            role, label = rng.choice(["button", "row", "text", "link"]), words()
            lines.append(f"{rng.choice(['', '+', '~'])}\t{n} {role} {label}")
            shown.append((n, f"{role} {label}"))
    return "\n".join(lines) + "\n", shown


def _scenario(rng, reads, spread, per_read, risky_share, repeats=0):
    trees, shown = [], []
    for _ in range(reads):
        numbers = [rng.randrange(1, spread) for _ in range(per_read)]
        numbers += [rng.choice(numbers) for _ in range(repeats)]  # a number shown again in the same tree
        rng.shuffle(numbers)
        tree, seen = _shown(rng, numbers, risky_share)
        trees.append(tree)
        shown.append(seen)
    return trees, shown


def _check(trees, shown, rng, queries):
    """Old table asks -> new asks; and a number a tree showed with a risky label asks while fewer than
    MAX_ELEMENTS other numbers were shown in that tree and the later ones, however many labels it had since."""
    labels = ElementLabels()
    for tree in trees:
        labels.saw(tree)
    old = _old_table(trees)
    must_ask, since = set(), set()
    for seen in reversed(shown):
        since |= {n for n, _ in seen}
        must_ask |= {n for n, label in seen if risky_element(label) and len(since - {n}) < MAX_ELEMENTS}
    numbers = rng.sample(sorted(must_ask), min(len(must_ask), queries // 2))
    numbers += rng.sample(sorted(old), min(len(old), queries // 2))
    numbers += [n for n, _ in shown[-1][:queries // 4]]
    old_asked = must = 0
    for n in dict.fromkeys(numbers):
        code = f"app.element({n}).click()"
        new_asks = needs_confirmation("Press it", code, label=labels.of(code))
        if risky_element("\n".join(old.get(n, []))):
            old_asked += 1
            assert new_asks, ("old asked", n)
        if n in must_ask:
            must += 1
            assert new_asks, ("risky label dropped", n)
    return old_asked, must


@pytest.mark.parametrize("seed", range(6))
def test_near_the_caps_nothing_risky_is_dropped_and_nothing_old_asked_is_not(seed):
    rng = random.Random(seed)
    trees, shown = _scenario(rng, reads=rng.randint(3, 8), spread=2 * MAX_ELEMENTS, per_read=rng.randint(500, 3000),
                             risky_share=rng.choice([0.05, 0.3, 0.8]), repeats=rng.randint(0, 300))
    old_asked, must = _check(trees, shown, rng, queries=400)
    assert old_asked > 20 and must > 20


def test_more_risky_numbers_than_the_risky_table_holds():
    rng = random.Random(99)
    trees, shown = _scenario(rng, reads=6, spread=6 * MAX_ELEMENTS, per_read=4000, risky_share=0.9)
    assert len({n for seen in shown for n, label in seen if risky_element(label)}) > MAX_RISKY
    old_asked, must = _check(trees, shown, rng, queries=600)
    assert old_asked > 100 and must > 100


def _clicks_first(trees, number):
    labels = ElementLabels()
    for tree in trees:
        labels.saw(tree)
    code = f"app.element({number}).click()"
    return needs_confirmation("Press it", code, label=labels.of(code))


@pytest.mark.parametrize("trees, number", [
    # the review's counterexamples: more than 1000 risky numbers, read at once or across reads
    (["Tree: full\n" + "".join(f"\t{n} button Delete\n" for n in range(1, 4999))], 1),
    ([("Tree: full\n" + "".join(f"\t{n} row Mail {n}\n\t{n + 1} button Delete\n" for n in range(r * 600, (r + 1) * 600, 2)))
      for r in range(4)], 1),
    (["Tree: full\n\t1 button Delete\n", "Tree: full\n" + "".join(f"\t{n} button Remove\n" for n in range(2, 1100)),
      "Tree: full\n\t1 text Delete\n", "Tree: full\n" + "".join(f"\t{n} button Remove\n" for n in range(2000, 5900))], 1),
])
def test_a_risky_label_outlives_many_risky_numbers(trees, number):
    assert _clicks_first(trees, number)


def test_a_large_tree_is_read_quickly():
    """It runs on the event loop: a tree near MAX_TEXT, every label different, in well under a second or two."""
    tree = "Tree: full\n" + "".join(f"\t{n} button Key {n} some words here, Actions: AXPress\n" for n in range(34000))
    assert len(tree) < 2_000_000
    started = time.monotonic()
    ElementLabels().saw(tree)
    assert time.monotonic() - started < 2.0


def test_a_risky_label_outlives_max_elements_minus_one_risky_numbers():
    """The risky table holds at least as many numbers as the ordinary one: n, then 4999 other risky numbers."""
    others = "Tree: full\n" + "".join(f"\t{n} button Delete\n" for n in range(2, MAX_ELEMENTS + 1))
    assert _clicks_first(["Tree: full\n\t1 button Delete\n", others], 1)


def test_a_plain_sighting_keeps_a_risky_label():
    """n seen once as a button Delete, then in three reads of 4000 new risky numbers only as text: each
    sighting counts, as it did for the old table, so n is never the oldest."""
    reads = ["Tree: full\n\t1 button Delete\n"]
    for r in range(3):
        start = 2 + r * 4000
        reads.append("Tree: full\n\t1 text note\n" + "".join(f"\t{n} button Remove\n" for n in range(start, start + 4000)))
    assert _clicks_first(reads, 1)
