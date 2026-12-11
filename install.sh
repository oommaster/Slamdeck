#!/usr/bin/env bash
# Install Slamdeck on Linux: system packages, a virtualenv, a `slamdeck` command and a menu entry.
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")"
APP_DIR="$PWD"

echo "==> Installing system packages (needs sudo)"
if command -v apt-get >/dev/null; then
    sudo apt-get install -y python3-venv python3-dev build-essential libportaudio2 pulseaudio-utils espeak-ng
elif command -v pacman >/dev/null; then
    sudo pacman -S --needed --noconfirm python portaudio base-devel libpulse espeak-ng
elif command -v dnf >/dev/null; then
    sudo dnf install -y python3-devel gcc portaudio pulseaudio-utils espeak-ng
else
    echo "Unknown package manager: install Python 3 (with venv), its headers, gcc and PortAudio yourself."
fi

echo "==> Creating virtualenv and installing Python packages"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip -q
.venv/bin/pip install -e . -q
# MIDI controller support is optional: carry on if it won't install.
.venv/bin/pip install -q -e '.[midi]' || echo "(MIDI support not installed; the rest works)"

# Lets the auto-updater fetch from GitHub without asking for a password (needed while
# the repo is private).
if command -v gh >/dev/null && gh auth status >/dev/null 2>&1; then
    gh auth setup-git
fi

echo "==> Adding the 'slamdeck' command"
mkdir -p ~/.local/bin
ln -sf "$APP_DIR/.venv/bin/slamdeck" ~/.local/bin/slamdeck

mkdir -p ~/.local/share/applications ~/.local/share/icons/hicolor/scalable/apps
cp "$APP_DIR/slamdeck/assets/slamdeck.svg" ~/.local/share/icons/hicolor/scalable/apps/slamdeck.svg
cat > ~/.local/share/applications/slamdeck.desktop <<EOF
[Desktop Entry]
Type=Application
Name=Slamdeck
Comment=Soundboard
Exec=$APP_DIR/.venv/bin/slamdeck
Icon=slamdeck
Categories=AudioVideo;Audio;
Terminal=false
EOF

echo
echo "Done. Start it from your app menu, or run: slamdeck"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "(Log out and back in first if 'slamdeck' isn't found.)";; esac
if [ "${XDG_SESSION_TYPE:-}" = "wayland" ]; then
    echo "Note: you're on Wayland - global hotkeys need an X11 session."
fi
