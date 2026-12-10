# PyInstaller build (one folder, no console window). Run from the repo root:
#   pyinstaller packaging/slamdeck.spec
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

datas = collect_data_files("imageio_ffmpeg")  # the bundled ffmpeg.exe
datas += collect_data_files("_sounddevice_data")  # PortAudio DLL
hidden = (
    collect_submodules("yt_dlp")
    + collect_submodules("pynput")
    + ["mido.backends.rtmidi", "rtmidi", "segno"]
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
)
coll = COLLECT(exe, a.binaries, a.datas, name="Slamdeck", upx=False)
