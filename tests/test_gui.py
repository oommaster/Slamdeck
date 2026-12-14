"""Opens the real windows offscreen and drives the main features.

Skipped where Qt can't draw (e.g. no libEGL); there's no sound card needed: the audio
engine is a mixer that the test advances by hand.
"""
import json
import sys
import time
import urllib.request
import wave

import numpy as np
import pytest

try:
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QApplication, QInputDialog, QMenu, QMessageBox
    import slamdeck.ui.main_window as mw
except ImportError as exc:  # pragma: no cover
    pytest.skip(f"Qt GUI unavailable: {exc}", allow_module_level=True)

from slamdeck.audio import AudioEngine, Mixer
from slamdeck.config import Library, Sound
from slamdeck.hotkeys import HotkeyManager


class FakeEngine(AudioEngine):
    def configure(self, devices, max_voices, master, buffer="normal", mic_device=None,
                  monitor=1.0):
        self.close()
        self.errors = []
        m = Mixer(max_voices)
        m.master = master
        self._outputs = [(m, None)]

    def advance(self, seconds):
        for m in self.mixers:
            m.render(int(48000 * seconds))


menus = []


class FakeMenu(QMenu):
    def exec(self, *a, **k):
        menus.append([x.text() for x in self.actions()])


def test_main_window_features(tmp_path, monkeypatch):
    monkeypatch.setattr(mw, "QMenu", FakeMenu)
    for name in ("warning", "critical", "information"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: None))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    monkeypatch.setattr(mw.updater, "is_git_checkout", lambda *a: False)
    MainWindow = mw.MainWindow
    app = QApplication.instance() or QApplication([])
    root = tmp_path
    lib = Library(root=root)
    lib.sounds_dir.mkdir(parents=True)
    for i, name in enumerate(["horn", "bruh", "wow"]):
        p = lib.sounds_dir / f"{name}.wav"
        with wave.open(str(p), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(48000)
            w.writeframes((np.sin(np.arange(24000) / 10) * 8000 * (i + 1) / 3).astype(np.int16).tobytes())
        lib.sounds.append(Sound(name=name, file=p.name))
    lib.settings.deps_dont_ask = True  # no startup pop-up
    lib.save()

    engine, hk = FakeEngine(), HotkeyManager()
    win = MainWindow(lib, engine, hk)
    win.show(); app.processEvents()
    ids = [s.id for s in lib.sounds]
    assert win.grid.ids() == ids and len(list((root / "backups").glob("*"))) == 1

    # cooldown + recent
    lib.sounds[0].cooldown = 5
    assert win.trigger(ids[0]) and not win.trigger(ids[0]), "cooldown"
    engine.stop()
    win.trigger(ids[1])
    assert [s.name for s in lib.recent_sounds()] == ["bruh", "horn"]
    engine.stop()

    # queue: three in a row
    for sid in ids: win.add_to_queue(sid)
    win.cooldowns = type(win.cooldowns)()
    win.toggle_queue()
    played = []
    for _ in range(40):
        engine.advance(0.25); win._tick(); app.processEvents()
        cur = win.queue.current
        if cur and (not played or played[-1] != cur): played.append(cur)
    assert played == ids and not win.queue.running and win.queue_list.count() == 0

    # random
    win.play_random(); assert engine.playing_keys(); win.stop_all()

    # "Repeat fast": held hotkey keeps restarting the sound until let go
    lib.sounds[2].rapid = True
    win._on_hotkey(ids[2])
    assert ids[2] in win._rapid
    engine.advance(0.1)  # partway in
    win._rapid_tick(ids[2])
    assert engine.mixers[0].position(ids[2]) == 0.0, "restarted"
    win._on_hotkey_released(ids[2])
    win._on_hotkey(ids[2])  # X11 key repeat: release+press while still held
    assert not win._rapid[ids[2]][1].isActive()
    win._on_hotkey_released(ids[2])
    win._rapid[ids[2]][1].timeout.emit()  # the release wait runs out
    assert ids[2] not in win._rapid
    lib.sounds[2].rapid = False
    win.stop_all()

    # favourites/recent views
    win._set_favorite(ids[2], True)
    btns = win.view_buttons.buttons()
    btns[0].setChecked(True); app.processEvents(); assert win.grid.ids() == [ids[2]]
    btns[1].setChecked(True); app.processEvents(); assert not btns[0].isChecked() and len(win.grid.ids()) == 3
    btns[1].setChecked(False); app.processEvents(); assert win._view == "page"

    # context menus
    win._context_menu(win.grid.visualItemRect(win.grid.item(0)).center())
    win._context_menu(QPoint(5000, 5000))
    assert "Add to queue" in menus[0] and "Text to speech…" in menus[1]

    # normalise + theme + tile size + remote
    s = lib.settings
    s.normalize = True; s.theme = "dark"; s.tile_size = "large"; s.remote_enabled = True; s.remote_port = 0  # any free port
    win.apply_settings()
    assert app.style().name().lower() == "fusion"
    port = win.remote.port
    url = f"http://127.0.0.1:{port}/api/sounds?key={s.remote_token}"
    data = json.loads(urllib.request.urlopen(url, timeout=5).read())
    assert [x["name"] for x in data["sounds"]] == ["horn", "bruh", "wow"]
    urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/api/play/{ids[2]}?key={s.remote_token}", method="POST", data=b""), timeout=5)
    for _ in range(20): app.processEvents(); time.sleep(0.01)
    assert ids[2] in engine.playing_keys()
    s.theme = "system"; win.apply_settings()

    # dialogs open and close
    from slamdeck.ui.dialogs import SettingsDialog, SoundDialog
    from slamdeck.ui.tts_dialog import TTSDialog
    from slamdeck.ui.record import RecordDialog
    from slamdeck.ui.youtube import YouTubeDialog
    d = SoundDialog(lib.sounds[0], win._full[ids[0]], lib, engine, hk, win, midi=win.midi)
    d.show(); app.processEvents()
    d.cooldown.setValue(2.5); d._set_midi("note:60"); d._save() if hasattr(d, "_save") else d.accept()
    assert (lib.sounds[0].cooldown, lib.sounds[0].midi) == (2.5, "note:60")
    # waveform playhead stays when trimming
    d = SoundDialog(lib.sounds[1], win._full[ids[1]], lib, engine, hk, win)
    d.show(); app.processEvents()
    d.wave.cursor = 0.3; d.wave.set_range(0.1, 0.4); assert d.wave.play_from() == 0.3; d.reject()
    sd = SettingsDialog(lib.settings, lib, hk, win, on_check_updates=lambda: None)
    sd.show(); app.processEvents(); assert "key=" in sd.remote_link.text(); sd.reject()
    for cls in (lambda: TTSDialog(lib, engine, win), lambda: RecordDialog(lib, win), lambda: YouTubeDialog(lib, win)):
        x = cls(); x.show(); app.processEvents(); x.reject()

    # midi trigger routing
    win.stop_all(); win.cooldowns = type(win.cooldowns)(); win._on_midi("note:60"); assert ids[0] in engine.playing_keys()

    # delete -> trash, restore backup
    win.stop_all()
    win.delete_sound(ids[2]); assert (root / "trash" / "wow.wav").exists() and len(lib.sounds) == 2
    monkeypatch.setattr(QInputDialog, "getItem", staticmethod(lambda *a, **k: (a[3][-1], True)))
    win.restore_backup(); assert [x.name for x in lib.sounds] == ["horn", "bruh", "wow"] and (lib.sounds_dir / "wow.wav").exists()

    from slamdeck import sysdeps
    from slamdeck.ui.deps_dialog import DepsDialog
    x = DepsDialog(list(sysdeps.COMPONENTS), win); x.show(); app.processEvents(); x.reject()
    # Quick volume controls: change the engine right away and the saved settings.
    win.quick_master.set_gain(0.5); win.quick_master.changed.emit(0.5)
    assert lib.settings.master_volume == 0.5 and engine.mixers[0].master == 0.5
    assert not win.quick_monitor.isEnabled()  # no "Also play on" device
    sd = SettingsDialog(lib.settings, lib, hk, win, on_check_updates=lambda: None)
    sd.master.set_gain(0.2); sd.master.changed.emit(0.2)
    assert engine.mixers[0].master == 0.2 and lib.settings.master_volume == 0.5  # preview only
    sd.reject()
    win.preview_volume(lib.settings.master_volume, lib.settings.monitor_volume)
    assert engine.mixers[0].master == 0.5
    win.set_master_volume(1.0)
    from slamdeck.ui.deps_dialog import CableDialog
    x = CableDialog(win); x.show(); app.processEvents(); x.reject()
    # Windows: once VB-CABLE shows up, Slamdeck plays into it and you hear it on the speakers.
    from slamdeck import audio
    with monkeypatch.context() as m:
        m.setattr(sys, "platform", "win32")
        m.setattr(audio, "output_devices", lambda: ["Speakers", "CABLE Input (VB-Audio Virtual C"])
        from slamdeck import wincable
        m.setattr(wincable, "_all_output_names", lambda: ["Speakers", "CABLE Input (VB-Audio Virtual C"])
        m.setattr(audio, "input_devices", lambda: ["Mic", "CABLE Output (VB-Audio Virtual "])
        m.setattr(audio, "default_device_name", lambda kind: "Speakers" if kind == "output" else "Mic")
        win._setup_vbcable()
    s = lib.settings
    assert (s.output_device, s.monitor_device, s.mic_passthrough_device) == \
        ("CABLE Input (VB-Audio Virtual C", "Speakers", "Mic") and s.cable_configured
    s.output_device = s.monitor_device = s.mic_passthrough_device = None
    # AppImage menu: the settings button adds and removes the entry.
    monkeypatch.setenv("APPIMAGE", str(tmp_path / "Slamdeck.AppImage"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    from slamdeck import desktop
    if sys.platform == "linux":
        sd = SettingsDialog(lib.settings, lib, hk, win, on_check_updates=lambda: None)
        sd.menu_btn.click(); assert desktop.is_added()
        sd.menu_btn.click(); assert not desktop.is_added(); sd.reject()
    win.quit_app()
    win.remote.stop()
    win.deleteLater()
    app.processEvents()
