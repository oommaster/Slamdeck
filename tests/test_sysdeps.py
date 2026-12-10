from slamdeck import sysdeps


def fake_which(present):
    return lambda name: f"/usr/bin/{name}" if name in present else None


def test_missing_and_command():
    which = fake_which({"apt-get", "espeak"})
    gone = sysdeps.missing(which, "linux")
    assert [c.key for c in gone] == ["pactl"]  # espeak counts as text-to-speech
    pm = sysdeps.package_manager(which)
    assert pm == "apt"
    cmd = sysdeps.install_command(gone, pm)
    assert cmd == ["apt-get", "install", "-y", "pulseaudio-utils"]
    assert sysdeps.shell_text(cmd) == "sudo apt-get install -y pulseaudio-utils"


def test_all_missing_on_arch():
    which = fake_which({"pacman"})
    gone = sysdeps.missing(which, "linux")
    cmd = sysdeps.install_command(gone, sysdeps.package_manager(which))
    assert cmd == ["pacman", "-S", "--needed", "--noconfirm", "libpulse", "espeak-ng"]


def test_not_linux_or_unknown_distro():
    assert sysdeps.missing(fake_which(set()), "win32") == []
    assert sysdeps.install_command(list(sysdeps.COMPONENTS), None) is None
