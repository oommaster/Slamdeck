# Slamdeck

A soundboard for Linux and Windows.

- **YouTube search and downloads**: search YouTube from inside the app (title, channel, length, views), then double-click a result to download its audio into your board. You can also paste a link; links from most other sites work too (uses yt-dlp). Videos over 20 minutes ask for confirmation first. Video thumbnails can be shown in the results. They're off by default; turn them on with the Thumbnails checkbox in the search window or in Options → YouTube.
- **Trimming**: drag start/end markers on the waveform and preview the result. Trimming is non-destructive, so the original file is kept and you can re-trim at any time.
- **Global hotkeys**: bind any key or key combo (`F5`, `Ctrl+Shift+A`, `Alt+Num1`, …) to a sound. Numpad keys count as separate keys from the number row. Hotkeys work while the app is in the background.
- **Volume boost**: each sound and the master volume go up to 5000%. Drag the slider (100% is the middle) or type an exact value in the box next to it. Over 100% clips loud sounds into distortion. Past about 1000% it mostly gets more distorted rather than louder, because digital audio has a hard ceiling.
- **Effects (per sound)**: pitch, speed, bass boost, distortion, bitcrush, echo, reverb and reverse, set in each sound's Edit window. Preview them before saving.
- **Pages**: organise sounds into tabs (memes, music, game…). Drag tabs to reorder them, right-click to rename or delete, and switch pages with hotkeys.
- **Tiles**: drag tiles to reorder them. Right-click to set a colour or emoji, turn on looping, or move a sound to another page. The search box (Ctrl+F) finds sounds across all pages.
- **Drag and drop**: drop audio files, `.slamdeck` boards or YouTube links onto the window.
- **Loop and fades**: per-sound looping (trigger it again to stop it) and fade in/out. "Fade out" (Shift+Esc, or its own global hotkey) fades everything out instead of cutting it off.
- **Record**: record a new clip from your mic or from desktop audio (Ctrl+R).
- **Share boards**: Board → Export saves a page, or all pages, as one `.slamdeck` file; Board → Import adds one, safely.
- **Push-to-talk**: Slamdeck can hold your Discord push-to-talk key while a sound plays, so sounds get through when you aren't holding it.
- **Mic passthrough**: Slamdeck can mix your mic into its output itself. This is how you get mic and sounds together on Windows with a virtual cable.
- **Tray**: a tray icon for stop, fade, random and quit. Turn on "Closing the window keeps Slamdeck running in the tray" (Options → General, off by default) to keep it running in the background with hotkeys working.
- **Queue**: right-click a sound → Add to queue, then press Play in the Queue panel (toolbar → Queue) to play them one after another.
- **Random**: plays a random sound from the page (toolbar, Ctrl+Space, or a global hotkey).
- **Favourites and recent**: star sounds from the right-click menu. The ★ and 🕘 buttons beside the search box show favourites and recently played sounds.
- **Cooldowns**: set a cooldown per sound in its Edit window so it can't be spammed.
- **Normalise** (off by default): Options → Playback evens out loud and quiet sounds.
- **Text to speech**: type something and turn it into a sound (Ctrl+T). Works offline: Windows uses its built-in voices; Linux needs `espeak-ng`.
- **MIDI and Stream Deck**: turn on MIDI in Options → Remote & MIDI, then use **Learn** in a sound's Edit window and press a pad. Stream Deck can send a hotkey, MIDI, or a request to the phone-remote address.
- **Phone remote** (off by default): turn it on in Options → Remote & MIDI and scan the QR code. Your phone (on the same Wi-Fi) gets buttons for every sound. The link contains a secret key, so keep it private. On Windows, your network must be set to Private (Settings → Network & Internet → your connection), or the firewall blocks the phone.
- **Themes**: dark, light or system, and small, medium or large tiles (Options → General).
- **Backups**: your sound list is backed up once a day, and deleted sounds go to a trash folder for 30 days. Use Board → Restore a backup to get them back.
- **Options**:
  - What happens when a sound that is already playing is triggered again:
    - **Overlap**: start another copy on top.
    - **Restart**: play it again from the beginning.
    - **Toggle**: stop it.
  - Master volume, maximum number of sounds at once, and a stop-all hotkey.
  - Output device, plus an optional second device ("Also play on") so you can send sounds to a virtual mic and still hear them yourself. **Headphone volume** sets how loud they are for you without changing what others hear (it also applies to the Linux virtual mic's "Hear the sounds").
  - The master and headphone volumes are also at the right end of the toolbar, and both change the sound while you drag them.
  - **Windows audio**: WASAPI (the default, with less delay) or MME (the most compatible). If a device won't open with WASAPI, Slamdeck uses MME for it automatically.
- **Auto-update**: Options → Updates → "When Slamdeck starts" lets you choose:
  - **Ask me before updating** (default): shows what's new and asks before installing.
  - **Update automatically**: installs the update and restarts without asking.
  - **Don't check for updates**.

  "Check now" checks right away. The YouTube downloader (yt-dlp) also updates itself once a day, and has its own toggle. Auto-update works when Slamdeck was installed from a git clone (which is what `install.sh` does) or with the Windows installer.

## Install

**Windows:** download `Slamdeck-…-setup.exe` from the [latest release](https://github.com/oommaster/Slamdeck/releases/latest) and run it. No admin rights are needed. The installer isn't code-signed, so if Windows SmartScreen warns you, click "More info" → "Run anyway". Updates install themselves.

**Linux, easiest:** download `Slamdeck-…-x86_64.AppImage` from the [latest release](https://github.com/oommaster/Slamdeck/releases/latest), then right-click it → Properties → "Allow executing as program" (or run `chmod +x` on it) and double-click it. On first run it offers to add itself to your app menu and to install the optional system tools it's missing (for the virtual mic and text to speech). It updates itself. Global hotkeys need an X11 session, or XWayland.

**Linux, from source:**

```bash
gh repo clone oommaster/Slamdeck
Slamdeck/install.sh
```

This installs the system packages, sets up the app, and adds a `slamdeck` command and an app-menu entry.

**Manual install:**

Requires Python 3.10+.

```bash
git clone <this repo> slamdeck && cd slamdeck
python -m venv .venv
# Linux:   source .venv/bin/activate
# Windows: .venv\Scripts\activate
pip install -e .
slamdeck            # or: python -m slamdeck
```

ffmpeg is used from your `PATH` if it is installed. If not, the copy bundled with `imageio-ffmpeg` is used.

### Linux notes

- Install PortAudio for sound output: `sudo apt install libportaudio2` (Debian/Ubuntu) or `sudo pacman -S portaudio` (Arch).
- `pynput` builds `evdev`, which may need headers: `sudo apt install python3-dev build-essential`.
- **Global hotkeys need an X11 session** (or XWayland apps in focus). On a pure Wayland session the compositor blocks apps from reading global key presses. Log into an X11 session, or bind hotkeys through your desktop's own shortcut settings.

### Playing into a voice chat (virtual mic)

- **Linux (built in):** go to Options → Microphone and tick **Create a virtual microphone**. Pick your real mic under "Mix in my mic". In Discord or your game, choose **Slamdeck-Microphone** as the input device. Others hear your voice and your sounds, and you hear the sounds but not yourself. Turn off Discord's noise suppression, or it may filter the sounds out. This needs `pactl`, which works with PipeWire or PulseAudio (`sudo apt install pulseaudio-utils`). The virtual devices are removed when Slamdeck closes.
- **Windows:** this needs the free virtual cable [VB-CABLE](https://vb-cable.com) by VB-Audio (donationware). On first start, Slamdeck offers to download it from vb-audio.com and open its installer. You can also do this later from Options → Microphone. Restart your PC after installing it. Slamdeck then sets itself up: it plays into `CABLE Input`, you hear the sounds on your usual speakers, and your default mic is mixed in. Pick `CABLE Output` as the mic in your chat app. To set it up by hand: Options → Playback, **Output device** `CABLE Input`, **Also play on** your headphones; Options → Microphone, **Mix my mic into the output**.

### Crackling?

Go to Options → Playback → **Audio buffer** and choose **Large**. Options also shows how many audio dropouts have happened since the last settings change.

## Where things are stored

| OS      | Folder                          |
|---------|---------------------------------|
| Linux   | `~/.local/share/slamdeck/`      |
| Windows | `%APPDATA%\Slamdeck\`           |

`library.json` holds your settings and sound list, and `sounds/` holds the audio files. Set `SLAMDECK_HOME` to use a different folder.

## Development

`tests/test_gui.py` opens the real windows offscreen; it skips itself where Qt can't draw.

Release builds: `.github/workflows/release.yml` builds the Windows installer (PyInstaller `packaging/slamdeck.spec` plus Inno Setup `packaging/slamdeck.iss`) and the Linux AppImage (the same spec plus `packaging/linux/`). To release, bump `__version__` in `slamdeck/__init__.py` and `pyproject.toml`, edit `packaging/RELEASE_NOTES.md`, then push a tag such as `v0.2.0`. The installed apps see the release and update.

```bash
pip install -e .[dev]
pytest
```

Layout:

| Module | What it does |
|---|---|
| `slamdeck/config.py` | settings and the sound library (JSON) |
| `slamdeck/media.py` | ffmpeg decoding, trimming, waveform peaks |
| `slamdeck/audio.py` | `Mixer` (voices and overlap/restart/toggle) and `AudioEngine` (output streams) |
| `slamdeck/hotkeys.py` | global key listener, combo recording and matching |
| `slamdeck/downloader.py` | yt-dlp search and download in background threads |
| `slamdeck/virtualmic.py` | Linux virtual microphone (pactl null sinks and loopbacks) |
| `slamdeck/volume.py` | the 0-5000% volume slider scale |
| `slamdeck/effects.py` | per-sound effects (ffmpeg filters plus numpy distortion) |
| `slamdeck/boardio.py` | `.slamdeck` board export and import |
| `slamdeck/recorder.py` | recording from a mic or desktop audio |
| `slamdeck/playback.py` | queue, cooldowns, random pick |
| `slamdeck/backup.py` | daily backups, trash and restore |
| `slamdeck/assets/` | app icon: `slamdeck.svg` (and `slamdeck-small.svg` for 16–32 px); `packaging/make_icons.py` renders the PNGs and `slamdeck.ico` from them |
| `slamdeck/wincable.py` | Windows: download VB-CABLE's installer, then point the settings at the cable |
| `slamdeck/tts.py` | text to speech (espeak-ng / Windows voices) |
| `slamdeck/midi.py` | MIDI triggers and learn mode |
| `slamdeck/remote.py` | the phone remote (small web server, key-protected) |
| `slamdeck/sysdeps.py` | finds missing Linux system tools and installs them |
| `slamdeck/updater.py` | self-update (git pull, or GitHub Releases for the installer and AppImage) and yt-dlp updates |
| `slamdeck/tasks.py` | helpers for running work on background threads |
| `slamdeck/ui/` | main window, dialogs, waveform and hotkey widgets |

## Ideas / TODO

- Wayland global shortcuts through the XDG GlobalShortcuts portal
