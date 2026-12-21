"""The owner's switch for an agent's own commits and pushes: a PreToolUse hook on Bash in the space's profile lets
`git commit` and `git push` through only when the person's switch names the checkout's repository, on a branch that
is not main, and a push goes only to that branch. Tested as a function, as a process, and as the command line the
profile carries, through the shell Claude Code uses."""
import json
import os
import subprocess
from pathlib import Path

import pytest

import owner_git
import routine

REPO = Path(__file__).resolve().parents[3]
PROFILE = REPO / ".claude" / "settings.json"


def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)


@pytest.fixture
def checkout(tmp_path) -> Path:
    """A checkout of lanternworks/brain on its own branch."""
    folder = tmp_path / "brain"
    folder.mkdir()
    git(folder, "init", "-q")
    git(folder, "remote", "add", "origin", "https://github.com/lanternworks/brain.git")
    git(folder, "symbolic-ref", "HEAD", "refs/heads/fix/tidy")
    return folder


@pytest.fixture
def switch(tmp_path) -> Path:
    path = tmp_path / "home" / ".spaces" / "owner-git.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("# mine, not a tool's\non: yes\nrepos: LanternWorks/Brain\n", encoding="utf-8")
    return path


def event(command, cwd) -> dict:
    return {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": str(cwd),
            "tool_input": {"command": command, "description": "x"}}


def why(command, cwd, switch):
    return owner_git.check(event(command, cwd), switch)


def test_on_its_own_branch_with_the_switch_on_an_agent_commits_and_pushes(checkout, switch):
    for command in ('git commit -m "fix: tidy"', "git commit --amend --no-edit", "git push -u origin fix/tidy",
                    "git push origin HEAD", "git push origin HEAD:fix/tidy", "git push --set-upstream origin fix/tidy"):
        assert why(command, checkout, switch) is None, command
    assert why(f'git -C "{checkout.as_posix()}" commit -m x', checkout.parent, switch) is None   # another folder by -C
    git(checkout, "remote", "set-url", "origin", "git@github.com:lanternworks/brain.git")
    assert why("git push -u origin fix/tidy", checkout, switch) is None


def test_on_main_or_master_or_a_detached_head_it_is_refused(checkout, switch):
    for branch in ("main", "master"):
        git(checkout, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
        assert why("git commit -m x", checkout, switch) == owner_git.BRANCH
        assert why(f"git push origin {branch}", checkout, switch) == owner_git.BRANCH
    git(checkout, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "x")
    git(checkout, "checkout", "-q", "--detach")
    assert why("git commit -m x", checkout, switch) == owner_git.BRANCH


def test_with_the_switch_off_missing_or_unreadable_it_is_refused(checkout, switch):
    for text in ("on: no\nrepos: lanternworks/brain\n", "repos: lanternworks/brain\n", "on: yes\n", ""):
        switch.write_text(text, encoding="utf-8")
        assert why("git commit -m x", checkout, switch) == owner_git.OFF, text
    switch.unlink()
    assert why("git push -u origin fix/tidy", checkout, switch) == owner_git.OFF
    assert why("git status", checkout, switch) is None and why("python _meta/tools/status.py .", checkout, switch) is None


def test_outside_a_repository_the_switch_names_it_is_refused(checkout, switch, tmp_path):
    git(checkout, "remote", "set-url", "origin", "https://github.com/lanternworks/space-ada.git")
    assert why("git commit -m x", checkout, switch) == owner_git.REPO
    git(checkout, "remote", "set-url", "origin", "https://github.com/lanternworks/brain.git")
    git(checkout, "remote", "set-url", "--push", "origin", "https://github.com/someone/else.git")   # pushes elsewhere
    assert why("git push origin fix/tidy", checkout, switch) == owner_git.REPO
    plain_folder = tmp_path / "not-git"
    plain_folder.mkdir()
    assert why("git commit -m x", plain_folder, switch) == owner_git.REPO


def test_a_force_push_or_a_push_to_another_branch_is_refused(checkout, switch):
    for command in ("git push -f origin fix/tidy", "git push --force origin fix/tidy",
                    "git push --force-with-lease origin fix/tidy", "git push origin +fix/tidy",
                    "git push origin HEAD:main", "git push origin fix/tidy:main", "git push origin main",
                    "git push origin", "git push", "git push --all origin", "git push --mirror origin",
                    "git push --tags origin", "git push --delete origin fix/tidy", "git push upstream fix/tidy",
                    "git push origin fix/tidy other"):
        assert why(command, checkout, switch) == owner_git.PUSH, command


def test_only_one_plain_git_command_goes(checkout, switch):
    for command in (f'cd "{checkout.as_posix()}" && git commit -m x', "git commit -m x; echo done",
                    "git -c user.name=x commit -m x", "git --git-dir=.git commit -m x", "env git push origin fix/tidy",
                    "bash -c 'git push origin fix/tidy'", 'echo "$(git push origin main)"', "git add . && git commit -m x",
                    "git commit -m $(cat msg)"):
        assert why(command, checkout, switch) == owner_git.SHAPE, command


def test_a_command_that_only_mentions_git_is_no_write():
    for command in ('gh pr create --title "git push guard" --body "lets git commit run"', "git log --grep push",
                    "git status", "python _meta/tools/status.py .", "echo commit", "git -C x diff push.md"):
        assert not owner_git.writes(command), command
    for command in ("git commit", "GIT_TRACE=1 git push", "x | git commit -F -", "sh -c 'git commit'", "(git push)",
                    "`git push`", "/usr/bin/git push", '"C:/Program Files/Git/cmd/git.exe" commit'):
        assert owner_git.writes(command), command


def test_no_agent_writes_the_switch(checkout, switch):
    assert why("echo 'on: yes' > ~/.spaces/owner-git.yaml", checkout, switch) == owner_git.SWITCH_WRITE
    assert why("git push origin fix/tidy", checkout, switch) is None   # a branch named owner-git is still fine
    assert "Edit(~/.spaces/owner-git.yaml)" in json.loads(PROFILE.read_text(encoding="utf-8"))["permissions"]["deny"]


def test_the_process_refuses_what_it_cannot_read_and_says_why_without_the_command(checkout, switch, capsys):
    assert owner_git.main(json.dumps(event("git push origin fix/tidy", checkout)).encode(), switch) == 0
    switch.unlink()
    assert owner_git.main(json.dumps(event("git push origin fix/tidy", checkout)).encode(), switch) == 2
    err = capsys.readouterr().err
    assert "owner switched it on" in err and "fix/tidy" not in err
    for raw in (b"not json", b"\xff", json.dumps({"tool_input": {}}).encode()):
        assert owner_git.main(raw, switch) == 2


def test_the_profile_keeps_the_rest_of_the_static_deny():
    deny = json.loads(PROFILE.read_text(encoding="utf-8"))["permissions"]["deny"]
    assert "Bash(git commit*)" not in deny and "Bash(git push*)" not in deny
    for rule in ("Bash(git merge*)", "Bash(git rebase*)", "Bash(git reset*)", "Bash(git checkout*)", "Bash(gh pr merge*)"):
        assert rule in deny


def test_the_hook_command_runs_through_the_shell_claude_code_uses(checkout, switch, tmp_path):
    shell = routine.hook_shell()
    if shell is None:
        pytest.skip("no Git Bash on this Windows")
    entry = next(e for e in json.loads(PROFILE.read_text(encoding="utf-8"))["hooks"]["PreToolUse"] if e["matcher"] == "Bash")
    command = entry["hooks"][0]["command"]
    home = switch.parents[1]
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "CLAUDE_PROJECT_DIR": str(REPO)}
    run = lambda c, **kw: subprocess.run([*shell, command], input=json.dumps(event(c, checkout)).encode(),   # noqa: E731
                                         capture_output=True, env={**env, **kw}).returncode
    assert run("git push -u origin fix/tidy") == 0
    assert run("git push origin HEAD:main") == 2
    elsewhere = str(tmp_path / "no-tools")   # a guard that cannot start blocks a git write, and nothing else
    assert run("git commit -m x", CLAUDE_PROJECT_DIR=elsewhere) == 2
    assert run("python _meta/tools/status.py .", CLAUDE_PROJECT_DIR=elsewhere) == 0


def test_the_guard_needs_nothing_but_the_standard_library_and_the_bash_guard():
    text = Path(owner_git.__file__).read_text(encoding="utf-8")
    imports = {line.split()[1].split(".")[0] for line in text.splitlines() if line.startswith(("import ", "from "))}
    assert imports <= {"__future__", "bash_guard", "json", "re", "shlex", "subprocess", "sys", "pathlib"}
