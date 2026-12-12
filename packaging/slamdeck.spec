# PyInstaller build (one folder, no console window), for Windows and Linux.
# Run from packaging/:  pyinstaller slamdeck.spec
# On Linux run it under a display (e.g. xvfb-run) so pynput's backends can be found.
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = collect_data_files("imageio_ffmpeg")  # the bundled ffmpeg.exe
datas += collect_data_files("_sounddevice_data")  # PortAudio DLL
datas += collect_data_files("yt_dlp_ejs")  # YouTube JS solver scripts (run in Deno)
datas += [("../slamdeck/assets", "slamdeck/assets")]  # app icon (window, tray, menu entry)
hidden = (
    collect_submodules("yt_dlp")
    + collect_submodules("yt_dlp_ejs")
    + collect_submodules("pynput")
    + ["mido.backends.rtmidi", "rtmidi", "segno"]
    # pynput picks its backend at runtime; name them in case importing it failed above.
    + ["pynput.keyboard._win32", "pynput.mouse._win32", "pynput.keyboard._xorg",
       "pynput.mouse._xorg", "pynput._util.xorg", "pynput._util.win32"]
)

a = Analysis(
    ["launch.py"],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "pytest"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Slamdeck",
    console=False,
    upx=False,
    icon="../slamdeck/assets/slamdeck.ico",
)
coll = COLLECT(exe, a.binaries, a.datas, name="Slamdeck", upx=False)
