from slamdeck.config import Library, Settings, Sound


def test_roundtrip(tmp_path):
    lib = Library(root=tmp_path)
    lib.settings.play_mode = "restart"
    lib.settings.stop_all_hotkey = "ctrl+esc"
    lib.sounds.append(Sound(name="Airhorn", file="airhorn.opus", start=0.5, end=2.0, hotkey="ctrl+a"))
    lib.save()

    loaded = Library.load(tmp_path)
    assert loaded.settings.play_mode == "restart"
    assert loaded.sounds[0].name == "Airhorn"
    assert loaded.sounds[0].end == 2.0
    assert loaded.sounds[0].id == lib.sounds[0].id


def test_bad_values_fall_back():
    assert Settings.from_dict({"play_mode": "nonsense", "unknown": 1}).play_mode == "overlap"


def test_hotkey_owner(tmp_path):
    lib = Library(root=tmp_path)
    a = Sound(name="A", file="a.wav", hotkey="f1")
    lib.sounds.append(a)
    lib.settings.stop_all_hotkey = "f12"
    assert lib.find_hotkey_owner("f1") == "A"
    assert lib.find_hotkey_owner("f1", ignore_id=a.id) is None
    assert lib.find_hotkey_owner("f12") == "Stop all"
    assert lib.find_hotkey_owner("f12", ignore_id="__stop_all__") is None
    assert lib.find_hotkey_owner("") is None


def test_update_mode_migration():
    assert Settings.from_dict({"check_updates": False}).update_mode == "off"
    assert Settings.from_dict({"check_updates": True}).update_mode == "ask"
    assert Settings.from_dict({"update_mode": "auto"}).update_mode == "auto"
    assert Settings.from_dict({"update_mode": "bogus"}).update_mode == "ask"
