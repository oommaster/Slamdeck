"""Self-update for a git checkout install, plus keeping yt-dlp current.

Updating Slamdeck = `git pull --ff-only` in the folder it runs from, then installing any
new dependencies. The package is installed in editable mode (`pip install -e .`), so the
pulled code is what runs after a restart. Dependencies are installed by name rather than
by reinstalling the package, so pip never has to replace the running `slamdeck`
launcher, which Windows keeps locked.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


class UpdateError(Exception):
    pass


@dataclass
class UpdateInfo:
    behind: int = 0
    commits: list[str] = field(default_factory=list)  # subjects of the new commits, newest first
    deps_changed: bool = False


def _run(cmd: list[str], cwd: Path | None = None, timeout: int = 120) -> str:
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    try:
        proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                              env=env, creationflags=_NO_WINDOW)
    except FileNotFoundError as exc:
        raise UpdateError(f"{cmd[0]} is not installed") from exc
    except subprocess.TimeoutExpired as exc:
        raise UpdateError(f"{' '.join(cmd[:3])} timed out") from exc
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout).strip().splitlines()
        raise UpdateError(msg[-1] if msg else f"{cmd[0]} failed")
    return proc.stdout.strip()


def _git(repo: Path, *args: str, timeout: int = 120) -> str:
    return _run(["git", *args], cwd=repo, timeout=timeout)


def is_git_checkout(repo: Path = REPO_DIR) -> bool:
    return (repo / ".git").exists()


def current_version(repo: Path = REPO_DIR) -> str:
    from slamdeck import __version__

    if not is_git_checkout(repo):
        return __version__
    try:
        return f"{__version__} ({_git(repo, 'log', '-1', '--format=%h, %cs')})"
    except UpdateError:
        return __version__


def check(repo: Path = REPO_DIR) -> UpdateInfo:
    """Fetch from the remote and report how far behind this install is."""
    if not is_git_checkout(repo):
        raise UpdateError("Auto-update needs Slamdeck installed from a git clone.")
    try:
        _git(repo, "fetch", "--quiet", timeout=60)
    except UpdateError as exc:
        raise UpdateError(
            f"Couldn't reach the update server ({exc}). For a private GitHub repo, "
            "run `gh auth setup-git` once."
        ) from exc
    try:
        _git(repo, "rev-parse", "--abbrev-ref", "@{u}")
    except UpdateError as exc:
        raise UpdateError("This branch doesn't track a remote branch.") from exc
    base = _base(repo)
    behind = int(_git(repo, "rev-list", "--count", f"{base}..@{{u}}") or 0)
    info = UpdateInfo(behind=behind)
    if behind:
        info.commits = _git(repo, "log", "--format=%s", f"{base}..@{{u}}").splitlines()
        changed = _git(repo, "diff", "--name-only", "HEAD", "@{u}").splitlines()
        info.deps_changed = "pyproject.toml" in changed
    return info


def _base(repo: Path) -> str:
    """The upstream commit this install is equivalent to.

    Normally that's HEAD. If the online history was rewritten (same files, new commit
    ids), it's the upstream commit with exactly the same files as HEAD. Anything else
    means there are local commits, which the updater won't overwrite.
    """
    head = _git(repo, "rev-parse", "HEAD")
    try:
        _git(repo, "merge-base", "--is-ancestor", "HEAD", "@{u}")
        return head
    except UpdateError:
        pass
    tree = _git(repo, "rev-parse", "HEAD^{tree}")
    for line in _git(repo, "log", "--format=%H %T", "@{u}").splitlines():
        commit, commit_tree = line.split()
        if commit_tree == tree:
            return commit
    raise UpdateError(
        f"The copy in {repo} has its own commits that aren't online, so it can't be "
        "updated automatically. Update it with git yourself."
    )


def read_dependencies(pyproject: Path) -> list[str]:
    """The [project] dependencies list from pyproject.toml (no TOML library on Python 3.10)."""
    text = pyproject.read_text(encoding="utf-8")
    m = re.search(r"^dependencies\s*=\s*\[(.*?)\]", text, re.S | re.M)
    return re.findall(r"[\"']([^\"']+)[\"']", m.group(1)) if m else []


def apply(repo: Path = REPO_DIR, install_deps: bool = True) -> None:
    """Pull the update and install new dependencies. Takes effect after a restart."""
    if _git(repo, "status", "--porcelain", "--untracked-files=no"):
        raise UpdateError(
            f"The files in {repo} have local changes, so the update was skipped. "
            "Commit or discard them and try again."
        )
    _git(repo, "fetch", "--quiet", timeout=60)
    if _base(repo) == _git(repo, "rev-parse", "HEAD"):
        _git(repo, "merge", "--ff-only", "--quiet", "@{u}")
    else:
        # History was rewritten online, but the files here match an online version.
        _git(repo, "reset", "--hard", "--quiet", "@{u}")
    if install_deps:
        deps = read_dependencies(repo / "pyproject.toml")
        if deps:
            _run([sys.executable, "-m", "pip", "install", "--quiet", *deps], timeout=600)


def update_ytdlp() -> tuple[str, str]:
    """Upgrade yt-dlp with pip. Returns (old version, new version)."""
    def version() -> str:
        out = _run([sys.executable, "-m", "pip", "show", "yt-dlp"], timeout=60)
        m = re.search(r"^Version:\s*(\S+)", out, re.M)
        return m.group(1) if m else "?"

    old = version()
    _run([sys.executable, "-m", "pip", "install", "--quiet", "--upgrade", "yt-dlp"], timeout=300)
    return old, version()


def restart() -> None:
    """Start a fresh copy of Slamdeck; the caller should then quit this one."""
    from PySide6.QtCore import QProcess

    QProcess.startDetached(sys.executable, ["-m", "slamdeck"], str(REPO_DIR))
