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
    assert not any(d.startswith("pytest") for d in deps)  # dev extras are separate
