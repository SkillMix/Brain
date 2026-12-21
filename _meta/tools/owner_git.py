"""owner_git: the owner's switch for an agent's own commits and pushes. A PreToolUse hook on Bash in the space's
own profile (`.claude/settings.json`), in place of the static deny on `git commit` and `git push`: a deny in any
settings scope cannot be lifted by an allow in another, so the owner had no switch short of editing machinery.

A `git commit` or `git push` anywhere in a command (after `;`, `&&`, `||`, `|`, `(`, `$(` or a backtick, or
inside `bash -c`) is refused unless every one of these holds:

- it is one plain command (`bash_guard.plain`): `git [-C <dir>] commit ...` or `git [-C <dir>] push ...`;
- the person's switch, `~/.spaces/owner-git.yaml`, says `on: yes` and names the repository (`repos: owner/name`);
- the target folder's origin, every fetch and push address of it, is that repository on GitHub;
- its HEAD is a named branch other than `main` or `master`;
- a push is `git push [-u] origin <the current branch>` (or `HEAD`, or `HEAD:<the current branch>`): no force,
  no `+`, no other branch, no `--all`, `--mirror`, `--tags` or `--delete`.

Only the person writes the switch (rules.md 1.4): the profile denies `Edit(~/.spaces/owner-git.yaml)` and this
hook refuses any Bash command that names it. No switch, a switch that is off or a file it cannot read means off.
Merge, rebase, reset, checkout and `gh pr merge` stay in the static deny.

    python -I owner_git.py        # the hook's JSON on stdin; exit 0 allows, exit 2 blocks

It fails closed like `bash_guard`: a request it cannot read or a fault of its own refuses, and it ends itself
within its time limit. It says why on stderr, without repeating the command.
"""
from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bash_guard import BLOCK, LIMIT_SECONDS, MAX_RAW, arm, bound, plain  # noqa: E402

SWITCH = Path.home() / ".spaces" / "owner-git.yaml"
WRITES = {"commit", "push"}
PROTECTED = {"main", "master"}
SHELLS = {"bash", "sh", "zsh", "dash"}
PREFIXES = {"env", "command", "exec", "nohup", "time", "sudo"}
VALUED = {"-C", "-c", "--git-dir", "--work-tree", "--namespace"}   # git's global options that take the next word
PUSH_FLAGS = {"-u", "--set-upstream", "-q", "--quiet", "-v", "--verbose", "-n", "--dry-run", "--porcelain"}
SEPARATORS = re.compile(r"\$\(|[;&|\n\r()`]")
ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
GITHUB = re.compile(r"(?:https://(?:[^@/]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)"
                    r"(?P<repo>[^/\s]+/[^/\s]+?)(?:\.git)?/?")

WHY = "agents commit and push only where the owner switched it on"
OFF = f"{WHY} (~/.spaces/owner-git.yaml, written by the person, never by a tool)"
SHAPE = "a commit or push runs as one plain command, git [-C <dir>] commit|push ...: no cd, pipes or chaining"
REPO = f"{WHY}: this checkout's origin is not a repository the owner's switch names"
BRANCH = "agents commit and push only on their own branch, never on main or master or a detached HEAD"
PUSH = ("a push is git push [-u] origin <the current branch>: no force, no other branch, "
        "no --all, --mirror, --tags or --delete")
SWITCH_WRITE = "only the person writes the owner's switch (rules.md 1.4)"


def _name(word: str) -> str:
    name = word.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _words(segment: str) -> list:
    try:
        return shlex.split(segment)
    except ValueError:   # a quote the split on separators cut in two
        return [w.strip("'\"") for w in segment.split()]


def _subcommand(words: list) -> tuple:
    """(git's subcommand, its index) in the words after `git`, past the global options."""
    i = 0
    while i < len(words) and words[i].startswith("-"):
        i += 2 if words[i] in VALUED else 1
    return (words[i], i) if i < len(words) else ("", i)


def _is_write(words: list) -> bool:
    while words and (ASSIGN.match(words[0]) or words[0] in PREFIXES):
        words = words[1:]
    if len(words) > 2 and _name(words[0]) in SHELLS and words[1] == "-c":
        return writes(words[2])
    return bool(words) and _name(words[0]) == "git" and _subcommand(words[1:])[0] in WRITES


def writes(command: str) -> bool:
    """True when any command in `command` is a `git commit` or `git push`. Quotes are ignored when splitting,
    so a quoted `; git push` counts too: the safe side."""
    return any(_is_write(_words(part.strip())) for part in SEPARATORS.split(command))


def switched_on(path=SWITCH) -> set:
    """The repositories (owner/name, lowercased) the person's switch names, or none when it is off."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return set()
    values = {}
    for line in text.splitlines():
        key, sep, value = line.split("#", 1)[0].partition(":")
        if sep:
            values[key.strip()] = value.strip().strip("'\"")
    if values.get("on", "").lower() not in ("yes", "true"):
        return set()
    return {r.strip("'\"").lower() for r in re.split(r"[\s,\[\]]+", values.get("repos", "")) if r.strip("'\"")}


def _git(folder: Path, *args) -> str:
    try:
        done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def origin(folder: Path) -> str | None:
    """The GitHub repository (owner/name, lowercased) every fetch and push address of origin points at."""
    urls = (_git(folder, "remote", "get-url", "--all", "origin").splitlines()
            + _git(folder, "remote", "get-url", "--push", "--all", "origin").splitlines())
    repos = {m.group("repo").lower() if (m := GITHUB.fullmatch(u.strip())) else None for u in urls}
    return repos.pop() if len(repos) == 1 and None not in repos else None


def _push_ok(args: list, branch: str) -> bool:
    rest = [a for a in args if a not in PUSH_FLAGS]
    if len(rest) != 2 or rest[0] != "origin" or rest[1].startswith("-"):
        return False
    src, _, dst = rest[1].partition(":")
    return src in (branch, "HEAD") and dst in ("", branch)


def check(event, switch=SWITCH) -> str | None:
    """None when the Bash request is no commit or push, or one the owner's switch allows; else why it is refused."""
    tool_input = event.get("tool_input") if isinstance(event, dict) else None
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return f"{WHY}: this request names no command"
    if "owner-git.yaml" in command:
        return SWITCH_WRITE
    if not writes(command):
        return None
    command = command.strip(" \t")
    words = shlex.split(command) if plain(command) else []
    if not words or _name(words[0]) != "git":
        return SHAPE
    folder, i = Path(event.get("cwd") or "."), 1
    while words[i:i + 1] == ["-C"] and i + 1 < len(words):
        folder, i = folder / words[i + 1], i + 2
    if words[i:i + 1] not in (["commit"], ["push"]):   # any other global option
        return SHAPE
    repos = switched_on(switch)
    if not repos:
        return OFF
    if origin(folder) not in repos:
        return REPO
    branch = _git(folder, "symbolic-ref", "--short", "-q", "HEAD")
    if not branch or branch in PROTECTED:
        return BRANCH
    if words[i] == "push" and not _push_ok(words[i + 1:], branch):
        return PUSH
    return None


def main(raw: bytes, switch=SWITCH) -> int:
    try:
        if len(raw) > MAX_RAW:
            raise ValueError("a request larger than any")
        reason = check(json.loads(raw.decode("utf-8")), switch)
    except BaseException:   # noqa: BLE001 - whatever went wrong, the call does not go
        reason = f"{WHY}: this request could not be read"
    if reason:
        print(reason, file=sys.stderr)
        return BLOCK
    return 0


if __name__ == "__main__":
    arm(WHY)
    bound(LIMIT_SECONDS + 2)
    sys.exit(main(sys.stdin.buffer.read(MAX_RAW + 1)))
