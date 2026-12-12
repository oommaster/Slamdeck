import sys
import subprocess
from pathlib import Path

import pytest

from slamdeck import updater


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def commit(repo: Path, name: str, content: str, msg: str):
    (repo / name).write_text(content)
    git(repo, "add", name)
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg)


@pytest.fixture
def repos(tmp_path):
    """origin (bare), dev (pushes changes), install (what the user runs)."""
    origin, dev, install = tmp_path / "origin.git", tmp_path / "dev", tmp_path / "install"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp_path, "clone", "-q", str(origin), str(dev))
    git(dev, "checkout", "-qb", "main")
    commit(dev, "pyproject.toml", 'dependencies = [\n    "numpy>=1",\n]\n', "first")
    git(dev, "push", "-q", "-u", "origin", "main")
    git(tmp_path, "clone", "-q", str(origin), str(install))
    return dev, install


def test_up_to_date(repos):
    _, install = repos
    assert updater.check(install).behind == 0


def test_detects_and_applies_update(repos):
    dev, install = repos
    commit(dev, "a.py", "x = 1\n", "Add a")
    commit(dev, "b.py", "y = 2\n", "Add b")
    git(dev, "push", "-q")

    info = updater.check(install)
    assert info.behind == 2
    assert info.commits == ["Add b", "Add a"]
    assert info.deps_changed is False

    updater.apply(install, install_deps=False)
    assert (install / "b.py").exists()
    assert updater.check(install).behind == 0


def test_dependency_change_is_flagged(repos):
    dev, install = repos
    commit(dev, "pyproject.toml", 'dependencies = [\n    "numpy>=2",\n]\n', "Bump numpy")
    git(dev, "push", "-q")
    assert updater.check(install).deps_changed is True


def test_local_changes_block_update(repos):
    dev, install = repos
    commit(dev, "a.py", "x = 1\n", "Add a")
    git(dev, "push", "-q")
    (install / "pyproject.toml").write_text("edited locally\n")
    with pytest.raises(updater.UpdateError, match="local changes"):
        updater.apply(install, install_deps=False)


def test_not_a_checkout(tmp_path):
    with pytest.raises(updater.UpdateError, match="git clone"):
        updater.check(tmp_path)


def test_read_dependencies():
    deps = updater.read_dependencies(Path(__file__).resolve().parent.parent / "pyproject.toml")
    assert any(d.startswith("PySide6") for d in deps)
    assert any(d.startswith("yt-dlp") for d in deps)
    assert "segno>=1.5" in deps  # not cut short by the [extras] brackets
    assert not any(d.startswith("pytest") for d in deps)  # dev extras are separate


def test_rewritten_history_updates_cleanly(repos):
    """Online history rewritten (e.g. new author email), same files: update anyway."""
    dev, install = repos
    commit(dev, "a.py", "x = 1\n", "Add a")
    git(dev, "push", "-q")
    updater.apply(install, install_deps=False)
    # Rewrite every commit online with a different author, then add a new commit.
    git(dev, "-c", "user.name=t", "-c", "user.email=t@t", "rebase", "-q", "--root",
        "--exec", "git -c user.name=n -c user.email=n@n commit -q --amend --no-edit --reset-author")
    commit(dev, "b.py", "y = 2\n", "Add b")
    git(dev, "push", "-q", "--force")

    info = updater.check(install)
    assert info.behind == 1 and info.commits == ["Add b"]
    updater.apply(install, install_deps=False)
    assert (install / "b.py").exists()
    assert updater.check(install).behind == 0


def test_real_local_commits_are_not_overwritten(repos):
    dev, install = repos
    commit(install, "mine.py", "z = 3\n", "My local work")
    commit(dev, "a.py", "x = 1\n", "Add a")
    git(dev, "push", "-q")
    with pytest.raises(updater.UpdateError, match="own commits"):
        updater.check(install)
    assert (install / "mine.py").exists()


def test_release_update():
    from slamdeck.updater import parse_version, release_update

    assert parse_version("v1.2.3") == (1, 2, 3) and parse_version("x") == ()
    url = "https://github.com/oommaster/Slamdeck/releases/download/v0.3.0/Slamdeck-0.3.0-setup.exe"
    rel = {"tag_name": "v0.3.0", "body": "## What's new\n- Thing one\n- Thing two",
           "assets": [{"name": "Slamdeck-0.3.0-setup.exe", "browser_download_url": url}]}
    info = release_update(rel, "0.2.0")
    assert info.behind == 1 and info.installer_url == url and info.commits == ["Thing one", "Thing two"]
    assert release_update(rel, "0.3.0").behind == 0  # same version
    assert release_update(dict(rel, prerelease=True), "0.2.0").behind == 0
    bad = dict(rel, assets=[{"name": "x-setup.exe", "browser_download_url": "https://evil.example/x-setup.exe"}])
    assert release_update(bad, "0.2.0").behind == 0  # only installers from this repo


def test_release_update_picks_appimage(tmp_path):
    from slamdeck.updater import APPIMAGE_SUFFIX, UpdateError, release_update, replace_appimage

    base = "https://github.com/oommaster/Slamdeck/releases/download/v0.3.0/"
    rel = {"tag_name": "v0.3.0", "assets": [
        {"name": "Slamdeck-0.3.0-setup.exe", "browser_download_url": base + "Slamdeck-0.3.0-setup.exe"},
        {"name": "Slamdeck-0.3.0-x86_64.AppImage", "browser_download_url": base + "Slamdeck-0.3.0-x86_64.AppImage"}]}
    assert release_update(rel, "0.2.0", APPIMAGE_SUFFIX).installer_url.endswith(".AppImage")
    assert release_update(rel, "0.2.0").installer_url.endswith("setup.exe")

    target, new = tmp_path / "Slamdeck.AppImage", tmp_path / "Slamdeck.AppImage.new"
    target.write_bytes(b"old")
    new.write_bytes(b"x" * 10)
    import pytest
    with pytest.raises(UpdateError):
        replace_appimage(new, target)  # too small: refused, old one kept
    assert target.read_bytes() == b"old" and not new.exists()
    new.write_bytes(b"x" * 2_000_000)
    replace_appimage(new, target)
    assert target.stat().st_size == 2_000_000
    if sys.platform != "win32":  # no executable bit on Windows
        assert target.stat().st_mode & 0o111
