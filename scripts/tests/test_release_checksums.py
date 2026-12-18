"""Each release carries SHA256SUMS for the three installers, and the README links it."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BUILD = ROOT / ".github" / "workflows" / "build.yml"
README = ROOT / "README.md"
INSTALLERS = ("openSkydive-macOS.dmg", "openSkydive-Windows-setup.exe", "openSkydive-Linux.deb")


def release_job() -> str:
    text = BUILD.read_text()
    return text[text.index("\n  release:"):]


class ReleaseChecksums(unittest.TestCase):
    def test_the_release_job_writes_sha256sums_for_the_three_installers(self):
        job = release_job()
        match = re.search(r"sha256sum ([^\n]+) > SHA256SUMS", job)
        self.assertIsNotNone(match, "release job does not write SHA256SUMS with sha256sum")
        self.assertEqual(match.group(1).split(), list(INSTALLERS))

    def test_sha256sums_is_attached_to_the_release(self):
        job = release_job()
        create = job[job.index("gh release create"):]
        self.assertIn("SHA256SUMS", create)

    def test_the_readme_download_section_links_sha256sums(self):
        text = README.read_text()
        download = text[text.index("## Download"):text.index("\n## ", text.index("## Download") + 1)]
        self.assertIn("https://github.com/ThinkFlowLab/openSkydive/releases/latest/download/SHA256SUMS", download)

    def test_the_readme_check_works_with_one_installer_downloaded(self):
        text = README.read_text()
        download = text[text.index("## Download"):text.index("\n## ", text.index("## Download") + 1)]
        # Without --ignore-missing, checking one downloaded installer fails on the other two files.
        self.assertIn("sha256sum -c --ignore-missing SHA256SUMS", download)
        self.assertIn("shasum -a 256 -c --ignore-missing SHA256SUMS", download)

    def test_the_readme_gives_a_windows_check(self):
        text = README.read_text()
        download = text[text.index("## Download"):text.index("\n## ", text.index("## Download") + 1)]
        self.assertIn("Get-FileHash openSkydive-Windows-setup.exe -Algorithm SHA256", download)
        # Get-FileHash prints capitals, SHA256SUMS has small letters.
        self.assertIn("comparison ignores case", download)


if __name__ == "__main__":
    unittest.main()
