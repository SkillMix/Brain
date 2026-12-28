import os
from pathlib import Path

import pages
import search
import spaceyaml
import status
import tests_run
import validate
from conftest import NOW, make_space, write_page


def test_fingerprint_is_stable_across_line_endings_and_trailing_newlines():
    a = pages.fingerprint("Line one\nLine two\n")
    b = pages.fingerprint("Line one\r\nLine two")
    c = pages.fingerprint("Line one\nLine two\n\n\n")
    assert a == b == c
    assert a != pages.fingerprint("Line one\nLine 2\n")


def test_write_and_read_round_trip(tmp_path):
    path = tmp_path / "knowledge" / "projects" / "harbor" / "brief.md"
    fm = {"id": "p-0a1b2c3d", "type": "entity", "title": "Harbor", "status": "draft",
          "generated": {"by": "test", "at": "2026-10-12T09:00:00Z"}}
    pages.write(path, fm, "Body text.\r\nSecond line.")
    read_fm, body = pages.read(path)
    assert read_fm == fm
    assert body == "Body text.\nSecond line.\n"


def test_new_id_shape_and_id_links():
    assert pages.ID_RE.match(pages.new_id())
    assert pages.id_links("see [the brief](id:p-0a1b2c3d) and [x](id:p-ffffffff)") == [
        "p-0a1b2c3d", "p-ffffffff"]


def test_window_days_prefers_review_every():
    windows = {"snapshot": 7, "concept": 180}
    assert pages.window_days({"type": "concept"}, windows) == 180
    assert pages.window_days({"type": "concept", "review_every": "30d"}, windows) == 30
    assert pages.window_days({"type": "source"}, windows) is None


def test_a_desk_is_read_past_installed_packages_dot_folders_and_a_folder_that_will_not_open(tmp_path, monkeypatch):
    """Windows refuses to list a folder whose path is over its limit; one such folder in a copy of an app under
    `work/` stopped the status, the answer tests, the search and the validator."""
    root = make_space(tmp_path / ".ada")   # the space's own path may hold a dot folder
    desk = root / "work" / "topics" / "harbor" / "build"
    for rel in ("notes.md", "node_modules/pkg/usage.md", ".local/copy.md", "deep/lost.md"):
        write_page(desk, rel, body="Budget up to 40k.\n")
    real = os.scandir

    def scandir(path="."):
        if Path(path).name == "deep":
            raise FileNotFoundError(3, "The system cannot find the path specified", str(path))
        return real(path)
    monkeypatch.setattr(os, "scandir", scandir)
    notes = desk / "notes.md"
    assert pages.files(root / "work") == [notes]
    assert list(search._files(root, ["work"])) == [notes]
    assert list(tests_run._search_texts(spaceyaml.load(root))) == ["work/topics/harbor/build/notes.md"]
    assert status._mtime(desk, NOW) <= NOW
    assert status.spec_states(root, NOW) == []
    assert not [e for e in validate.validate(root) if "work/" in e]
