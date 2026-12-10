import json
import zipfile

import pytest

from slamdeck.boardio import export_board, import_board, unique_path
from slamdeck.config import Library, Sound


def make_lib(root, *sounds):
    lib = Library(root=root, pages=["Memes", "Music"])
    lib.sounds_dir.mkdir(parents=True)
    for s in sounds:
        (lib.sounds_dir / s.file).write_bytes(b"audio-" + s.file.encode())
        lib.sounds.append(s)
    return lib


def test_export_import_roundtrip(tmp_path):
    src = make_lib(tmp_path / "a",
                   Sound(name="Horn", file="horn.ogg", page="Memes", hotkey="f1",
                         effects={"pitch": 3}, color="#ff0000", emoji="📯", loop=True),
                   Sound(name="Song", file="song.ogg", page="Music"))
    board = tmp_path / "pack.slamdeck"
    assert export_board(src, board, ["Memes"]) == 1

    dst = make_lib(tmp_path / "b", Sound(name="Mine", file="horn.ogg", page="Memes", hotkey="f1"))
    res = import_board(dst, board)
    assert res.added == 1 and res.pages == ["Memes"] and res.hotkeys_cleared == 1
    new = dst.sounds[-1]
    assert new.name == "Horn" and new.hotkey == "" and new.loop and new.emoji == "📯"
    assert new.effects == {"pitch": 3.0}
    assert new.file == "horn (2).ogg"  # didn't overwrite the existing horn.ogg
    assert (dst.sounds_dir / "horn (2).ogg").read_bytes() == b"audio-horn.ogg"
    assert (dst.sounds_dir / "horn.ogg").read_bytes() == b"audio-horn.ogg"
    assert new.id != src.sounds[0].id


def test_import_rejects_non_boards(tmp_path):
    lib = make_lib(tmp_path / "x")
    bad = tmp_path / "bad.slamdeck"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("hello.txt", "hi")
    with pytest.raises(ValueError):
        import_board(lib, bad)


def test_import_is_safe_with_hostile_files(tmp_path):
    lib = make_lib(tmp_path / "x")
    evil = tmp_path / "evil.slamdeck"
    manifest = {"format": "slamdeck-board", "version": 1, "pages": ["P"], "sounds": [
        {"name": "Escape", "file": "../../evil.sh", "page": "P"},
        {"name": "Weird", "file": "ok.wav", "page": "P", "volume": "loud", "start": "nan",
         "effects": {"pitch": 999, "rm -rf": 1}, "hotkey": 5},
        {"name": "Missing", "file": "nothere.wav"},
        "not a dict",
    ]}
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("board.json", json.dumps(manifest))
        z.writestr("sounds/ok.wav", b"x")
        z.writestr("sounds/../../evil.sh", b"boom")
    res = import_board(lib, evil)
    assert res.added == 1 and res.skipped == 3
    s = lib.sounds[-1]
    assert s.volume == 1.0 and s.start == 0.0 and s.hotkey == ""
    assert s.effects == {"pitch": 12.0}
    assert not (tmp_path / "evil.sh").exists() and not (tmp_path / "x" / "evil.sh").exists()


def test_unique_path(tmp_path):
    (tmp_path / "a.wav").write_bytes(b"")
    assert unique_path(tmp_path, "a.wav").name == "a (2).wav"
    assert unique_path(tmp_path, "../b.wav") == tmp_path / "b.wav"
