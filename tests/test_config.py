import pytest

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


def test_pages_roundtrip_and_fix(tmp_path):
    lib = Library(root=tmp_path)
    lib.pages = ["Memes", "Music"]
    lib.sounds = [Sound(name="a", file="a", page="Memes"), Sound(name="b", file="b", page="Lost")]
    lib.save()
    loaded = Library.load(tmp_path)
    assert loaded.pages == ["Memes", "Music", "Lost"]  # missing page recreated
    assert [s.name for s in loaded.page_sounds("Memes")] == ["a"]


def test_old_library_gets_main_page(tmp_path):
    (tmp_path / "library.json").write_text('{"sounds": [{"name": "x", "file": "x.wav"}]}')
    lib = Library.load(tmp_path)
    assert lib.pages == ["Main"] and lib.sounds[0].page == "Main"
    assert lib.sounds[0].effects == {} and lib.sounds[0].loop is False


def test_rename_delete_reorder_pages(tmp_path):
    lib = Library(root=tmp_path, pages=["A", "B"])
    s1, s2, s3 = (Sound(name=n, file=n, page=p) for n, p in (("1", "A"), ("2", "B"), ("3", "A")))
    lib.sounds = [s1, s2, s3]
    lib.reorder_page("A", [s3.id, s1.id])
    assert [s.name for s in lib.sounds] == ["3", "2", "1"]  # B's sound kept its slot
    lib.rename_page("A", "C")
    assert lib.pages == ["C", "B"] and s1.page == "C"
    with pytest.raises(ValueError):
        lib.rename_page("C", "B")
    assert lib.delete_page("B") == [s2]
    with pytest.raises(ValueError):
        lib.delete_page("C")


def test_app_hotkey_conflicts(tmp_path):
    lib = Library(root=tmp_path)
    lib.settings.fade_all_hotkey = "f9"
    assert lib.find_hotkey_owner("f9") == "Fade out all"
    assert lib.find_hotkey_owner("f9", ignore_id="__fade_all__") is None


def test_close_to_tray_off_by_default_and_migrated():
    from slamdeck.config import Settings

    assert Settings().close_to_tray is False
    assert Settings.from_dict({"close_to_tray": True}).close_to_tray is False  # old default
    s = Settings.from_dict({"close_to_tray": True, "settings_rev": 1})  # a real choice
    assert s.close_to_tray is True and s.settings_rev == 1


def test_load_survives_empty_library_file(tmp_path):
    lib = Library.load(tmp_path)
    lib.sounds.append(Sound(id="a", name="Airhorn", file="a.wav"))
    lib.save()
    lib.path.write_text("", encoding="utf-8")  # e.g. power cut mid-save
    loaded = Library.load(tmp_path)
    assert [s.name for s in loaded.sounds] == ["Airhorn"]
    assert list(tmp_path.glob("library.json.damaged-*"))


def test_load_starts_fresh_when_everything_is_damaged(tmp_path):
    (tmp_path / "library.json").write_text("", encoding="utf-8")
    loaded = Library.load(tmp_path)
    assert loaded.sounds == []
    assert not (tmp_path / "library.json").exists()


def test_load_falls_back_to_daily_backup(tmp_path):
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups" / "library-20260101-000000.json").write_text(
        '{"sounds": [{"id": "a", "name": "Old", "file": "a.wav"}]}', encoding="utf-8")
    (tmp_path / "backups" / "library-20261201-000000.json").write_text(
        '{"sounds": [{"id": "b", "name": "New", "file": "b.wav"}]}', encoding="utf-8")
    (tmp_path / "library.json").write_text("", encoding="utf-8")
    assert [s.name for s in Library.load(tmp_path).sounds] == ["New"]
