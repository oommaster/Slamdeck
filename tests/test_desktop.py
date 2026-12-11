import sys

import pytest

from slamdeck import desktop

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Linux app menus only")


def test_add_remove_and_follow_moves(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    exe = str(tmp_path / "My Apps" / "Slamdeck-0.2.1-x86_64.AppImage")
    assert not desktop.is_added(exe)
    desktop.add(exe)
    assert desktop.is_added(exe)
    text = desktop.entry_path().read_text()
    assert f'Exec="{exe}"' in text and desktop.icon_path().exists()

    moved = str(tmp_path / "Slamdeck.AppImage")
    assert desktop.refresh_if_moved(moved) and desktop.is_added(moved)
    assert not desktop.refresh_if_moved(moved)  # already right

    desktop.remove()
    assert not desktop.entry_path().exists() and not desktop.is_added(moved)


def test_leaves_install_sh_entry_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    desktop.entry_path().parent.mkdir(parents=True)
    desktop.entry_path().write_text("[Desktop Entry]\nExec=/home/x/slamdeck/.venv/bin/slamdeck\n")
    assert not desktop.refresh_if_moved("/tmp/Slamdeck.AppImage")


def test_quotes_special_characters():
    assert desktop._quote('/a b/"x"$y') == '"/a b/\\"x\\"\\$y"'


def test_refresh_icon_upgrades_old_install_sh_entry(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    assert not desktop.refresh_icon()  # no menu entry: nothing to do
    desktop.entry_path().parent.mkdir(parents=True)
    desktop.entry_path().write_text("[Desktop Entry]\nExec=/x/slamdeck\nIcon=audio-x-generic\n")
    assert desktop.refresh_icon()
    assert "Icon=slamdeck" in desktop.entry_path().read_text()
    assert desktop.icon_path().read_text() == desktop.icon_svg()
    assert not desktop.refresh_icon()  # already current
    desktop.icon_path().write_text("<svg>old</svg>")
    assert desktop.refresh_icon() and desktop.icon_path().read_text() == desktop.icon_svg()


def test_icon_files_exist():
    from slamdeck import ASSETS

    for size in (16, 24, 32, 48, 64, 128, 256):
        assert (ASSETS / f"icon-{size}.png").is_file()
    assert (ASSETS / "slamdeck.ico").is_file() and "<svg" in desktop.icon_svg()
