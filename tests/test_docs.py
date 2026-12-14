"""The documentation, checked against the files and the code it describes.

- Every link to a file in this repository, and every link to a heading, leads somewhere.
- The settings tables in the README list every setting the scripts read, with the defaults the
  scripts really have.
- The README names every test file, and the number of tests it gives is the number there are.

Links to other web sites are not followed: the tests connect to nothing outside this machine.

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import pathlib
import re
import unittest
from typing import Dict, List, Set

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGES = sorted(path for path in ROOT.rglob("*.md") if ".git" not in path.parts)
README = ROOT / "README.md"
SCRIPTS = ("vnc_pointer_relay.py", "audio_web.py", "qemu_vnc_audio.py")
# A link out of the repository's folder is the address of this repository on GitHub, which is
# where "../../" leads from a page shown there. Only the page of a workflow is linked that way.
WORKFLOW_LINK = re.compile(r"\.\./\.\./actions/workflows/([\w.-]+)(/badge\.svg)?")


def anchors(page: pathlib.Path) -> Set[str]:
    """The names GitHub gives a page's headings for links to them.

    Lower case, punctuation dropped, a hyphen for each space.
    """
    headings = re.findall(r"^#{1,6} +(.*)$", page.read_text(), flags=re.MULTILINE)
    plain = (re.sub(r"[^\w\- ]", "", heading.strip().lower()) for heading in headings)
    return {heading.replace(" ", "-") for heading in plain}


def links(page: pathlib.Path) -> List[str]:
    """Every link target on a page, in Markdown or HTML form, except those to other sites."""
    text = page.read_text()
    found = re.findall(r"\]\(([^)\s]+)\)", text) + re.findall(r'(?:href|src)="([^"]+)"', text)
    return [link for link in found if not link.startswith(("http://", "https://", "mailto:"))]


def defaults_in_the_code() -> Dict[str, str]:
    """Each setting the scripts read from the environment, with its default where it is a text."""
    found = {}
    for script in SCRIPTS:
        source = (ROOT / script).read_text()
        for name, default in re.findall(r'environ\.get\(\s*"(\w+)"(?:, "([^"]*)")?', source):
            found[name] = default
    return found


def defaults_in_the_readme() -> Dict[str, str]:
    """Each setting in the README's settings tables, with what its Default column says.

    A settings row starts with a name in capitals, which no other table's rows do.
    """
    rows = re.findall(r"^\| `([A-Z][A-Z0-9_]+)` \| ([^|]*) \|", README.read_text(), re.MULTILINE)
    return {name: default.strip() for name, default in rows}


class Documentation(unittest.TestCase):
    """One test per promise the documentation makes about the repository."""

    def test_links_lead_somewhere(self):
        self.assertGreater(len(PAGES), 2)
        checked = 0
        for page in PAGES:
            for link in links(page):
                with self.subTest(page=page.name, link=link):
                    path, _, heading = link.partition("#")
                    path = path.partition("?")[0]
                    target = (page.parent / path).resolve() if path else page
                    if ROOT != target and ROOT not in target.parents:
                        match = WORKFLOW_LINK.fullmatch(path)
                        self.assertTrue(match, "leads out of the repository")
                        target = ROOT / ".github" / "workflows" / match.group(1)
                    self.assertTrue(target.exists(), "no such file")
                    if heading:
                        self.assertTrue(heading in anchors(target), "no such heading")
                    checked += 1
        self.assertGreater(checked, 20)

    def test_settings_tables_match_the_code(self):
        in_code = defaults_in_the_code()
        in_readme = defaults_in_the_readme()
        self.assertEqual(sorted(in_code), sorted(in_readme))
        numbers = 0
        for name, default in in_readme.items():
            with self.subTest(setting=name):
                try:
                    stated = float(default)
                except ValueError:
                    # Described in words ("none", "next to audio_web.py"): nothing to compare.
                    continue
                self.assertEqual(stated, float(in_code[name]))
                numbers += 1
        self.assertGreaterEqual(numbers, 9)

    def test_every_test_file_is_named_in_the_readme(self):
        readme = README.read_text()
        test_files = sorted(path.name for path in (ROOT / "tests").glob("test_*.py"))
        self.assertGreater(len(test_files), 4)
        for name in test_files:
            with self.subTest(file=name):
                self.assertTrue("`tests/%s`" % name in readme, "not in the README's table of tests")

    def test_number_of_tests_in_the_readme_is_the_number_there_are(self):
        stated = re.search(r"^(\d+) tests, standard library only", README.read_text(), re.MULTILINE)
        self.assertTrue(stated, "the README no longer says how many tests there are")
        there_are = unittest.TestLoader().discover(str(ROOT / "tests")).countTestCases()
        self.assertEqual(int(stated.group(1)), there_are)


if __name__ == "__main__":
    unittest.main()
