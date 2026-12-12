"""Self-update for a git checkout install or the Windows installer, plus keeping yt-dlp current.

Installed with the Windows installer (a frozen build): updates come from GitHub
Releases. The new installer is downloaded and run silently; it closes this copy,
replaces it and starts the new one.

Updating Slamdeck = `git pull --ff-only` in the folder it runs from, then installing any
new dependencies. The package is installed in editable mode (`pip install -e .`), so the
pulled code is what runs after a restart. Dependencies are installed by name rather than
by reinstalling the package, so pip never has to replace the running `slamdeck`
launcher, which Windows keeps locked.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
FROZEN = bool(getattr(sys, "frozen", False))  # a packaged build (Windows installer or AppImage)
APPIMAGE = os.environ.get("APPIMAGE", "") if sys.platform == "linux" else ""  # the running .AppImage
RELEASES_API = "https://api.github.com/repos/oommaster/Slamdeck/releases/latest"
INSTALLER_SUFFIX = "-setup.exe"
APPIMAGE_SUFFIX = "-x86_64.AppImage"


def asset_suffix(platform: str | None = None) -> str:
    return APPIMAGE_SUFFIX if (platform or sys.platform) == "linux" else INSTALLER_SUFFIX
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


class UpdateError(Exception):
    pass


@dataclass
class UpdateInfo:
    behind: int = 0
    commits: list[str] = field(default_factory=list)  # subjects of the new commits, newest first
    deps_changed: bool = False
    installer_url: str = ""  # frozen builds: the new installer to download
    version: str = ""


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


def parse_version(text: str) -> tuple[int, ...]:
    """'v1.2.3' -> (1, 2, 3); anything unparsable -> ()."""
    nums = re.findall(r"\d+", text.split("-")[0])
    return tuple(int(n) for n in nums[:3])


def release_update(release: dict, current: str, suffix: str = INSTALLER_SUFFIX) -> UpdateInfo:
    """UpdateInfo from GitHub's latest-release JSON (behind=0 when not newer).

    suffix picks the download: the Windows installer or the Linux AppImage.
    """
    tag = release.get("tag_name", "")
    if release.get("draft") or release.get("prerelease"):
        return UpdateInfo()
    if not parse_version(tag) or parse_version(tag) <= parse_version(current):
        return UpdateInfo()
    url = next((a.get("browser_download_url", "") for a in release.get("assets", [])
                if a.get("name", "").endswith(suffix)), "")
    if not url.startswith("https://github.com/oommaster/Slamdeck/releases/download/"):
        return UpdateInfo()
    notes = [ln.strip("-*• ").strip() for ln in (release.get("body") or "").splitlines()]
    notes = [n for n in notes if n and not n.startswith("#")] or [f"Slamdeck {tag}"]
    return UpdateInfo(behind=1, commits=notes, installer_url=url, version=tag)


def _check_release() -> UpdateInfo:
    from slamdeck import __version__

    req = urllib.request.Request(RELEASES_API, headers={"Accept": "application/vnd.github+json",
                                                        "User-Agent": "Slamdeck-updater"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            release = json.loads(resp.read())
    except Exception as exc:
        raise UpdateError(f"Couldn't reach GitHub ({exc}).") from exc
    return release_update(release, __version__, asset_suffix())


def _download(url: str, dest: Path) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "Slamdeck-updater"})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp, open(dest, "wb") as out:
            while chunk := resp.read(1 << 16):
                out.write(chunk)
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise UpdateError(f"Couldn't download the update ({exc}).") from exc


def replace_appimage(new_file: Path, target: Path) -> None:
    """Swap the running AppImage for the downloaded one (Linux allows replacing it)."""
    if new_file.stat().st_size < 1_000_000:
        new_file.unlink(missing_ok=True)
        raise UpdateError("The downloaded update looks broken (too small).")
    new_file.chmod(0o755)
    os.replace(new_file, target)


def _apply_release(info: UpdateInfo) -> None:
    """Windows: download the installer and run it silently (it closes and restarts
    Slamdeck). AppImage: download next to the current file and swap it in."""
    if APPIMAGE:
        target = Path(APPIMAGE)
        new = target.with_name(target.name + ".new")
        try:
            _download(info.installer_url, new)
        except OSError as exc:
            raise UpdateError(f"Can't write next to {target} ({exc}).") from exc
        replace_appimage(new, target)
        return
    dest = Path(tempfile.mkdtemp(prefix="slamdeck-update-")) / f"Slamdeck{INSTALLER_SUFFIX}"
    _download(info.installer_url, dest)
    subprocess.Popen([str(dest), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                      "/CLOSEAPPLICATIONS"], close_fds=True)


def can_update() -> bool:
    if FROZEN:
        return sys.platform == "win32" or bool(APPIMAGE)
    return is_git_checkout()


def check(repo: Path = REPO_DIR) -> UpdateInfo:
    """Fetch from the remote and report how far behind this install is."""
    if FROZEN:
        return _check_release()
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
    m = re.search(r"^dependencies\s*=\s*\[(.*?)^\]", text, re.S | re.M)  # entries may hold [extras]
    return re.findall(r"[\"']([^\"']+)[\"']", m.group(1)) if m else []


def apply(repo: Path = REPO_DIR, install_deps: bool = True, info: UpdateInfo | None = None) -> None:
    """Pull the update and install new dependencies. Takes effect after a restart.

    Frozen builds: download and start the new installer instead.
    """
    if FROZEN:
        if info is None or not info.installer_url:
            raise UpdateError("No installer found for this update.")
        _apply_release(info)
        return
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
    _run([sys.executable, "-m", "pip", "install", "--quiet", "--upgrade", "yt-dlp[default]"], timeout=300)
    return old, version()


def restart() -> None:
    """Start a fresh copy of Slamdeck; the caller should then quit this one."""
    from PySide6.QtCore import QProcess

    if APPIMAGE:
        QProcess.startDetached(APPIMAGE, [])
        return
    if FROZEN:
        return  # the Windows installer starts the new version itself
    QProcess.startDetached(sys.executable, ["-m", "slamdeck"], str(REPO_DIR))
