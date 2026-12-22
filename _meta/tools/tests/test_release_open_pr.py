"""release.publish on an open release pull request (fixed in 0.3.3)."""
import subprocess

import pytest

import release


def test_publish_builds_on_an_open_release_pull_request_and_never_resets_it(tmp_path, monkeypatch):
    # Seen live: a run reset the branch of an open, failed release pull request to main and
    # force-pushed, so the pages it carried were lost when it later merged.
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    seen = []

    def fake_run(args, **kwargs):
        seen.append(list(args))
        if args[:3] == ["gh", "pr", "list"]:
            return subprocess.CompletedProcess(args, 0, stdout='[{"number": 7}]\n', stderr="")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    monkeypatch.setattr(release.subprocess, "run", fake_run)
    release.publish(checkout, "ada", "ada", lambda: None)
    flat = [" ".join(a) for a in seen]
    assert f"git -C {checkout} checkout -q -B release/ada origin/release/ada" in flat
    assert not any("origin/main" in line for line in flat)
    assert not any(a[:3] == ["gh", "pr", "create"] for a in seen)


@pytest.mark.parametrize("code", [1, 0])   # gh failed, or it ended well and listed nothing at all
def test_publish_stops_when_github_does_not_say_what_is_open(tmp_path, monkeypatch, code):
    # No answer was read as "none open": the run reset the branch to main and pushed over an open release.
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    seen = []

    def fake_run(args, **kwargs):
        seen.append(list(args))
        failed = code if args[:3] == ["gh", "pr", "list"] else 0
        if failed and kwargs.get("check"):
            raise subprocess.CalledProcessError(failed, args)
        return subprocess.CompletedProcess(args, failed, stdout="", stderr="")

    monkeypatch.setattr(release.subprocess, "run", fake_run)
    with pytest.raises((subprocess.CalledProcessError, OSError)):   # ship catches both: the items stay queued
        release.publish(checkout, "ada", "ada", lambda: None)
    assert not any("push" in a for a in seen)
