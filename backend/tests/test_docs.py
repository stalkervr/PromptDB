"""Documentation is part of the deliverable (spec §16): dead links and stale
commands are defects. These checks keep README and docs/ honest about the tree."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from tests.support import HOST_ONLY_VARS

ROOT = Path(__file__).resolve().parents[2]
MARKDOWN = [ROOT / "README.md", ROOT / "README.en.md"] + sorted((ROOT / "docs").glob("*.md"))


def _sources() -> list[Path]:
    """The Russian pages: the source of truth. PROMPT_LIBRARY_SPEC.md is deliberately
    absent - it is the specification the project was built from, not a guide, and it
    stayed Russian for that reason."""
    return [ROOT / "README.md"] + [
        path for path in sorted((ROOT / "docs").glob("*.md")) if not path.name.endswith(".en.md")
    ]


def _twin(page: Path) -> Path:
    return page.with_name(f"{page.name[:-3]}.en.md")


def _targets() -> set[str]:
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    declared = set(re.findall(r"^([A-Za-z][A-Za-z0-9_-]*):", makefile, re.MULTILINE))
    for line in re.findall(r"^\.PHONY: (.+)$", makefile, re.MULTILINE):
        declared.update(line.split())
    return declared


class DocumentationTests(unittest.TestCase):
    def test_markdown_files_are_present(self) -> None:
        self.assertTrue((ROOT / "README.md").is_file())
        self.assertTrue((ROOT / "LICENSE").is_file(), "a public repository ships a license")
        for name in ("PLAN.md", "ARCHITECTURE.md", "API.md", "DEPLOYMENT.md", "BACKUP.md"):
            self.assertTrue((ROOT / "docs" / name).is_file(), f"docs/{name} is missing")

    def test_every_page_has_an_english_twin(self) -> None:
        """Russian is what gets written, English is what gets mirrored. A page that lost
        its twin leaves the reader half a documentation set, and a twin whose page was
        renamed is a lie about a document that no longer exists."""
        for page in _sources():
            twin = _twin(page)
            self.assertTrue(twin.is_file(), f"{page.relative_to(ROOT)} has no {twin.name}")
        mirrors = [ROOT / "README.en.md"] + sorted((ROOT / "docs").glob("*.en.md"))
        self.assertEqual(
            sorted(path.name for path in mirrors),
            sorted(_twin(page).name for page in _sources()),
            "an English document exists without a Russian page",
        )

    def test_the_two_languages_link_to_each_other(self) -> None:
        """A reader who landed in the wrong language has to be able to switch on the page
        they are reading, not only from the README."""
        for page in _sources():
            twin = _twin(page)
            russian = page.read_text(encoding="utf-8")
            self.assertIn(f"]({twin.name})", russian, f"{page.relative_to(ROOT)} does not link {twin.name}")
            self.assertIn(f"]({page.name})", twin.read_text(encoding="utf-8"), f"{twin.name} does not link {page.name}")

    def test_relative_links_point_at_existing_files(self) -> None:
        for document in MARKDOWN:
            for link in re.findall(r"\]\(([^)\s]+)\)", document.read_text(encoding="utf-8")):
                if link.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                target = (document.parent / link.split("#")[0]).resolve()
                self.assertTrue(target.is_file(), f"{document.name} links to a missing {link}")

    def test_documented_make_targets_exist(self) -> None:
        declared = _targets()
        # The first-run window replaced the hash the operator had to generate by hand,
        # so what the docs promise is a build, a start, and a way back into a library
        # whose password was forgotten.
        for target in ("build", "up", "password", "test"):
            self.assertIn(target, declared)
        for document in MARKDOWN:
            used = set(re.findall(r"\bmake ([a-z][a-z-]+)", document.read_text(encoding="utf-8")))
            unknown = used - declared
            self.assertEqual(unknown, set(), f"{document.name} advertises unknown make targets: {sorted(unknown)}")

    def test_documented_scripts_exist(self) -> None:
        for document in MARKDOWN:
            for name in set(re.findall(r"scripts/([A-Za-z0-9_.-]+)", document.read_text(encoding="utf-8"))):
                path = ROOT / "scripts" / name
                self.assertTrue(path.is_file(), f"{document.name} mentions missing scripts/{name}")
                if name.endswith(".sh"):
                    self.assertTrue(path.stat().st_mode & 0o111, f"scripts/{name} is not executable")

    def test_documented_variables_are_actually_read(self) -> None:
        supported = set(re.findall(r'_env(?:_int|_bool|_path)?\("([A-Z_]+)"', (ROOT / "backend/app/config.py").read_text(encoding="utf-8")))
        self.assertIn("PROMPTDB_PORT", supported)
        for document in MARKDOWN:
            used = set(re.findall(r"\b(PROMPTDB_[A-Z_]+|AUTH_ENABLED)\b", document.read_text(encoding="utf-8")))
            unknown = used - supported - HOST_ONLY_VARS
            self.assertEqual(unknown, set(), f"{document.name} documents variables the app never reads: {sorted(unknown)}")

    def test_the_ui_only_points_at_existing_documents(self) -> None:
        referenced: set[str] = set()
        for script in (ROOT / "web/js").glob("*.js"):
            referenced.update(re.findall(r"(docs/[A-Za-z0-9_.-]+\.md)", script.read_text(encoding="utf-8")))
        self.assertTrue(referenced, "the settings panel is expected to link the backup guide")
        for link in referenced:
            self.assertTrue((ROOT / link).is_file(), f"the UI points at a missing {link}")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
