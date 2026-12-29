"""The names and licence texts NOTICES.md carries travel with every file it lists.

A release zip holding a listed file has NOTICES.md as its zip comment. A ``-full`` zip
also holds it as an entry; a default zip must not, because old game builds reject a
whole download over an entry their manifest does not list. Each listed file and any
old-version copy containing its redrawn borders also carries a ``notice`` field.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


RELEASE = _load("community_release_manifest", ROOT / "tools" / "community_release_manifest.py")
RELEASE_TESTS = _load("test_community_release_manifest", ROOT / "tests" / "test_community_release_manifest.py")


def _build(root: Path, output_dir: Path) -> None:
    RELEASE.build_release_bundle(
        output_dir=output_dir,
        release_tag="daily-2026-01-01",
        published_at="2026-01-01T00:00:00Z",
        commit_sha="test",
        download_repo=RELEASE.REPO_NAME,
        root=root,
    )


def _sections() -> list[tuple[str, list[str]]]:
    """(section text, files it lists) for every NOTICES.md section that lists files."""
    text = (ROOT / RELEASE.NOTICES_FILE_NAME).read_text(encoding="utf-8")
    sections = []
    for body in text.split("\n## "):
        files = [
            f"{folder}/{name}"
            for folder, names in re.findall(r"^- `([^`]+)`: (.+)$", body, re.MULTILINE)
            for name in names.split(", ")
        ]
        if files:
            sections.append((body, files))
    return sections


def _borders(document: dict) -> set:
    """Compare polygon edges across sector formats, regardless of winding or start point."""
    rows = document["volumes"] if "volumes" in document else document["sector_definitions"]
    borders = set()
    for row in rows:
        points = [tuple(point) for point in row["polygon"]]
        borders.add(frozenset(
            frozenset((start, end))
            for start, end in zip(points, points[1:] + points[:1])
            if start != end
        ))
    return borders


class ReleaseNoticesTest(unittest.TestCase):
    def test_every_zip_with_a_listed_file_carries_the_notices(self) -> None:
        notices = (ROOT / RELEASE.NOTICES_FILE_NAME).read_bytes()
        listed = {path for _, files in _sections() for path in files}
        self.assertTrue(listed, "NOTICES.md lists no files")

        shipped: set[str] = set()
        holders: list[str] = []
        wrong: list[str] = []
        with tempfile.TemporaryDirectory() as output_dir:
            _build(ROOT, Path(output_dir))
            zips = sorted(Path(output_dir).glob("*.zip"))
            for path in zips:
                with zipfile.ZipFile(path) as archive:
                    names = archive.namelist()
                    comment = archive.comment
                    entry = archive.read(RELEASE.NOTICES_FILE_NAME) if RELEASE.NOTICES_FILE_NAME in names else None
                held = {name.removeprefix("airac_variants/").removeprefix("feature_variants/") for name in names}
                held &= listed
                shipped |= held
                holders += [path.name] if held else []
                if comment != (notices if held else b""):
                    wrong.append(f"{path.name}: comment")
                if entry != (notices if held and path.stem.endswith("-full") else None):
                    wrong.append(f"{path.name}: entry")

        print(f"\nrelease notices: looked at {len(zips)} zips, {len(holders)} hold listed files")
        self.assertTrue(holders, f"no zip of {len(zips)} holds a listed file")
        self.assertEqual(sorted(listed), sorted(shipped), "a listed file ships in no zip")
        self.assertEqual([], wrong)

    def test_the_build_fails_without_the_notices(self) -> None:
        for case, text in (("no file", None), ("lists a file that is not there", "- `E/GONE`: gone.json\n")):
            with self.subTest(case), tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp) / "repo"
                RELEASE_TESTS.build_fixture_repo(repo)
                notices = repo / RELEASE.NOTICES_FILE_NAME
                if text is None:
                    notices.unlink()
                else:
                    notices.write_text(text, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, RELEASE.NOTICES_FILE_NAME):
                    _build(repo, Path(tmp) / "out")

    def test_every_listed_file_and_its_old_copy_says_whose_data_it_is(self) -> None:
        checked: set[str] = set()
        wrong: list[str] = []
        for body, files in _sections():
            licence_text = re.search(r"^```\n(.*?)\n```$", body, re.MULTILINE | re.DOTALL)
            links = re.findall(r"https://[^\s)]+", body)
            for path in files:
                current = ROOT / path
                documents = [(current, json.loads(current.read_text(encoding="utf-8")))]
                frozen = ROOT / "release" / "legacy_frozen" / path
                if frozen.is_file():
                    old_document = json.loads(frozen.read_text(encoding="utf-8"))
                    current_borders = _borders(documents[0][1])
                    old_borders = _borders(old_document)
                    self.assertTrue(current_borders and old_borders, path)
                    if current_borders & old_borders:
                        documents.append((frozen, old_document))
                for copy, document in documents:
                    checked.add(copy.relative_to(ROOT).as_posix())
                    notice = document.get("notice", "")
                    if licence_text:
                        ok = notice == licence_text.group(1)
                    else:
                        ok = all(link in notice for link in links) and "changed by Lainoa" in notice
                    if not ok:
                        wrong.append(copy.relative_to(ROOT).as_posix())
        print(f"\nnotice fields: looked at {len(checked)} files")
        self.assertTrue(checked, "no listed file was found")
        self.assertEqual([], sorted(set(wrong)))


if __name__ == "__main__":
    unittest.main()
