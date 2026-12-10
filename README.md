# Slamdeck

A soundboard for Linux and Windows.

- **YouTube search and downloads**: search YouTube from inside the app (title, channel, length, views), then double-click a result to download its audio into your board. You can also paste a link; links from most other sites work too (uses yt-dlp). Videos over 20 minutes ask for confirmation first. Video thumbnails can be shown in the results. They're off by default; turn them on with the Thumbnails checkbox in the search window or in Options → YouTube.
- **Trimming**: drag start/end markers on the waveform and preview the result. Trimming is non-destructive, so the original file is kept and you can re-trim at any time.
- **Global hotkeys**: bind any key or key combo (`F5`, `Ctrl+Shift+A`, `Alt+Num1`, …) to a sound. Numpad keys count as separate keys from the number row. Hotkeys work while the app is in the background.
- **Volume boost**: each sound and the master volume go up to 5000%. Drag the slider (100% is the middle) or type an exact value in the box next to it. Over 100% clips loud sounds into distortion. Past about 1000% it mostly gets more distorted rather than louder, because digital audio has a hard ceiling.
- **Options**:
  - What happens when a sound that is already playing is triggered again:
    - **Overlap**: start another copy on top.
    - **Restart**: play it again from the beginning.
    - **Toggle**: stop it.
  - Master volume, maximum number of sounds at once, and a stop-all hotkey.
  - Output device, plus an optional second device ("Also play on") so you can send sounds to a virtual mic and still hear them yourself.
- **Auto-update**: Options → Updates → "When Slamdeck starts" lets you choose:
  - **Ask me before updating** (default): shows what's new and asks before installing.
  - **Update automatically**: installs the update and restarts without asking.
  - **Don't check for updates**.

  "Check now" checks right away. The YouTube downloader (yt-dlp) also updates itself once a day, and has its own toggle. Auto-update needs Slamdeck installed from a git clone, which is what `install.sh` does.

## Install

**Linux, quick way:**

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
- **Windows:** install a virtual cable such as VB-Audio Cable. Set **Output device** to `CABLE Input` and **Also play on** to your headphones, then pick `CABLE Output` as the mic in your chat app. To mix your real mic in, go to Sound settings → Recording → your mic → Properties → Listen, tick "Listen to this device", and choose `CABLE Input`.

### Crackling?

Go to Options → Playback → **Audio buffer** and choose **Large**. Options also shows how many audio dropouts have happened since the last settings change.

## Where things are stored

| OS      | Folder                          |
|---------|---------------------------------|
| Linux   | `~/.local/share/slamdeck/`      |
| Windows | `%APPDATA%\Slamdeck\`           |

`library.json` holds your settings and sound list, and `sounds/` holds the audio files. Set `SLAMDECK_HOME` to use a different folder.

## Development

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
| `slamdeck/updater.py` | self-update (git pull) and yt-dlp updates |
| `slamdeck/tasks.py` | helpers for running work on background threads |
| `slamdeck/ui/` | main window, dialogs, waveform and hotkey widgets |

## Ideas / TODO

- Packaged builds (PyInstaller) for Windows and Linux
- Pages or categories of sounds, and drag to reorder
- Per-sound play-mode override
- Fade in/out on trim points
- Per-sound audio effects: distortion/bitcrush (beyond today's hard clipping above 100%), pitch shift, speed, reverb, echo, bass boost
- Wayland global shortcuts through the XDG GlobalShortcuts portal
