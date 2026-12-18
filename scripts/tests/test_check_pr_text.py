"""Runs scripts/check_pr_text.py on pull request events, as the pr-text job does."""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_pr_text.py"
TEMPLATE = (ROOT / ".github" / "pull_request_template.md").read_text(encoding="utf-8")
TITLE = "[Fix] Grey out the mic and say so when voice is not available"
HEADINGS = re.findall(r"(?m)^## (.+)$", TEMPLATE)
ANSWER = "It does one thing."
READ_LINE = "- [x] I read every line of the diff, including lines an AI tool wrote. AI tools used: none"
TESTS_LINE = "- [ ] `scripts/test.sh` passes on my machine."
HOW = "## How I checked it"


def filled() -> str:
    """The repository's own template with every section answered, as a careful author leaves it."""
    text = re.sub(r"(?s)<!--.*?-->", "", TEMPLATE)
    text = re.sub(r"(?m)^(## .+)$", rf"\1\n\n{ANSWER}", text)
    text = text.replace("- [ ] I read", "- [x] I read")
    return re.sub(r"(?m)(AI tools used:)\s*$", r"\1 none", text)


def with_how(section: str) -> str:
    """A filled description whose "How I checked it" section is `section`."""
    return re.sub(rf"(?s){HOW}.*?(?=\n## )", lambda _: section, filled())


class Checked(unittest.TestCase):
    def check(self, title: str, body: object) -> subprocess.CompletedProcess:
        folder = tempfile.TemporaryDirectory(prefix="pr-text-")
        self.addCleanup(folder.cleanup)
        event = Path(folder.name) / "event.json"
        pull = {"title": title, "body": body, "draft": False, "user": {"login": "someone", "type": "User"}}
        event.write_text(json.dumps({"action": "opened", "pull_request": pull}), encoding="utf-8")
        return subprocess.run([sys.executable, "-I", str(SCRIPT), str(event)], capture_output=True, text=True)

    def problems(self, title: str, body: object) -> list[str]:
        result = self.check(title, body)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        return [line for line in result.stdout.splitlines() if re.match(r"\d+\. ", line)]

    def one_problem(self, title: str, body: object, words: str) -> None:
        found = self.problems(title, body)
        self.assertEqual(len(found), 1, found)
        self.assertIn(words, found[0])

    def passes(self, title: str, body: object) -> None:
        result = self.check(title, body)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class AFilledTemplate(Checked):
    def test_passes_with_the_tests_box_left_open(self):
        self.assertIn(TESTS_LINE, filled())
        self.assertIn(READ_LINE, filled())
        self.passes(TITLE, filled())

    def test_passes_with_windows_line_endings(self):
        self.passes(TITLE, filled().replace("\n", "\r\n"))

    def test_passes_without_the_tests_line_and_with_a_tool_named(self):
        body = filled().replace(TESTS_LINE, "").replace("used: none", "used: Muse, for the test")
        self.passes(TITLE, body)

    def test_every_title_prefix_passes(self):
        for prefix in ("[Fix]", "[Feat]", "[Docs]", "[CI]", "[Chore]"):
            self.passes(f"{prefix} Say what changes", filled())


class TheTitle(Checked):
    def test_another_grammar_is_one_problem_that_names_the_prefixes(self):
        for title in ("fix: grey out the mic", "Grey out the mic", "[Fix]", "[Fix]Grey out the mic",
                      "[Bug] Grey out the mic", "[fix] Grey out the mic", "Re: [Fix] Grey out the mic"):
            self.one_problem(title, filled(), "[Fix], [Feat], [Docs], [CI] or [Chore]")

    def test_the_pull_request_s_own_words_are_never_printed(self):
        body = filled() + "\n## ::error::in a heading\n\n::error::in a section\n"
        result = self.check("::error::in the title", body.replace(READ_LINE, "::error::in the checklist"))
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("::error::", result.stdout + result.stderr)


class TheSections(Checked):
    def test_a_heading_that_was_removed_is_named(self):
        self.one_problem(TITLE, filled().replace(f"## Not in this PR\n\n{ANSWER}", ""), '"Not in this PR" is missing')

    def test_the_untouched_template_names_every_section_and_the_checklist(self):
        found = self.problems(TITLE, TEMPLATE)
        for heading in HEADINGS:
            self.assertTrue(any(f'"{heading}" is not filled in' in line for line in found), (heading, found))
        self.assertEqual(len(found), len(HEADINGS) + 2, found)

    def test_a_section_left_with_only_the_template_s_own_bullets_is_not_filled_in(self):
        self.one_problem(TITLE, filled().replace(f"{HOW}\n\n{ANSWER}", HOW), '"How I checked it" is not filled in')

    def test_one_of_the_template_s_bullets_left_empty_is_not_an_answer(self):
        self.one_problem(TITLE, with_how(f"{HOW}\n\n- Not checked:\n"), '"How I checked it" is not filled in')

    def test_a_section_with_nothing_under_it_is_not_filled_in(self):
        self.one_problem(TITLE, with_how(f"{HOW}\n"), '"How I checked it" is not filled in')

    def test_a_section_answered_as_a_task_list_is_filled_in(self):
        self.passes(TITLE, with_how(f"{HOW}\n\n- [x] ran scripts/test.sh, 65 tests OK\n- [ ] Windows\n"))

    def test_a_bullet_of_the_template_with_an_answer_is_filled_in(self):
        self.passes(TITLE, with_how(f"{HOW}\n\n- Tried on: macOS 15\n- Not checked:\n"))

    def test_a_checklist_under_the_last_heading_is_not_its_answer(self):
        last = HEADINGS[-1]
        self.one_problem(TITLE, filled().replace(f"## {last}\n\n{ANSWER}", f"## {last}"), f'"{last}" is not filled in')

    def test_a_heading_written_twice_is_filled_in_when_either_has_an_answer(self):
        empty_first = filled().replace(f"## Why\n\n{ANSWER}", "## Why")
        self.passes(TITLE, filled() + "\n## Why\n")
        self.passes(TITLE, empty_first + f"\n## Why\n\n{ANSWER}\n")
        self.one_problem(TITLE, empty_first + "\n## Why\n", '"Why" is not filled in')

    def test_a_task_list_answer_under_the_last_heading_is_filled_in(self):
        last = HEADINGS[-1]
        self.passes(TITLE, filled().replace(f"## {last}\n\n{ANSWER}", f"## {last}\n\n- [x] No, nothing changes"))

    def test_an_answer_that_uses_the_checklist_s_words_is_filled_in(self):
        for answer in ("`scripts/test.sh` passes: 65 tests OK", "- `scripts/test.sh` passes on macOS 15"):
            self.passes(TITLE, with_how(f"{HOW}\n\n{answer}\n"))

    def test_a_box_answer_with_the_checklist_s_words_inside_it_is_filled_in(self):
        self.passes(TITLE, with_how(f"{HOW}\n\n- [x] macOS 15: `scripts/test.sh` passes\n"))

    def test_a_checklist_line_cut_short_is_not_the_last_heading_s_answer(self):
        last = HEADINGS[-1]
        body = filled().replace(f"## {last}\n\n{ANSWER}", f"## {last}").replace(TESTS_LINE, "- [ ] `scripts/test.sh` passes")
        self.one_problem(TITLE, body, f'"{last}" is not filled in')

    def test_the_checklist_moved_under_another_heading_is_not_its_answer(self):
        body = with_how("").replace(TESTS_LINE, "").replace(READ_LINE, "") + f"\n{HOW}\n\n{TESTS_LINE}\n{READ_LINE}\n"
        self.one_problem(TITLE, body, '"How I checked it" is not filled in')

    def test_no_description_at_all_is_reported_and_does_not_crash(self):
        for body in (None, ""):
            found = self.problems(TITLE, body)
            self.assertEqual(len(found), len(HEADINGS) + 2, found)
            self.assertIn("is missing", found[0])


class TheChecklist(Checked):
    def test_the_ai_tools_part_cut_from_the_line_is_asked_for(self):
        self.one_problem(TITLE, filled().replace(READ_LINE, "- [x] I read every line of the diff."), "AI tools used:")

    def test_ai_tools_answered_only_by_the_template_s_comment_is_asked_for(self):
        body = filled().replace("used: none", "used: <!-- none, or which and for what -->")
        self.one_problem(TITLE, body, "AI tools used:")

    def test_ai_tools_is_answered_on_its_own_line(self):
        self.one_problem(TITLE, filled().replace("used: none", "used:\n\nSome other words."), "AI tools used:")

    def test_the_read_line_must_be_ticked(self):
        self.one_problem(TITLE, filled().replace("- [x] I read", "- [ ] I read"), 'tick "I read every line of the diff"')

    def test_another_ticked_box_is_not_the_read_line(self):
        body = filled().replace("- [x] I read", "- [ ] I read").replace("- [ ] `scripts", "- [x] `scripts")
        self.one_problem(TITLE, body, 'tick "I read every line of the diff"')

    def test_every_list_marker_github_draws_as_a_box_is_a_tick(self):
        for box in ("- [X]", "* [x]", "+ [x]", "  - [x]", "-  [x]", "1. [x]", "1) [x]", "- [x] "):
            self.passes(TITLE, filled().replace("- [x] I read", f"{box} I read"))

    def test_both_lines_deleted_are_two_problems(self):
        found = self.problems(TITLE, filled().replace(READ_LINE, "").replace(TESTS_LINE, ""))
        self.assertEqual(len(found), 2, found)
        self.assertIn("I read every line of the diff", found[0])
        self.assertIn("AI tools used:", found[1])

    def test_the_read_line_written_without_a_list_marker_or_a_space_is_not_a_tick(self):
        for line in (READ_LINE[6:], READ_LINE[2:], READ_LINE.replace("] I", "]I")):
            self.one_problem(TITLE, filled().replace(READ_LINE, line), 'tick "I read every line of the diff"')

    def test_a_read_line_inside_a_comment_is_not_a_tick(self):
        self.one_problem(TITLE, filled().replace(READ_LINE, f"<!--\n{READ_LINE}\n-->\nAI tools used: none"),
                         'tick "I read every line of the diff"')


class TheReport(Checked):
    def test_problems_are_numbered_and_followed_by_where_the_rules_are(self):
        result = self.check("wip", TEMPLATE)
        numbered = [line for line in result.stdout.splitlines() if re.match(r"\d+\. ", line)]
        self.assertEqual([line.split(".")[0] for line in numbered], [str(n) for n in range(1, len(numbered) + 1)])
        self.assertIn("Title:", numbered[0])
        self.assertIn(f'"{HEADINGS[0]}"', numbered[1])
        self.assertIn("CONTRIBUTING.md", result.stdout.splitlines()[-1])

    def test_a_good_pull_request_says_so(self):
        result = self.check(TITLE, filled())
        self.assertIn("follow the template", result.stdout)
        self.assertNotIn("CONTRIBUTING.md", result.stdout)


if __name__ == "__main__":
    unittest.main()
