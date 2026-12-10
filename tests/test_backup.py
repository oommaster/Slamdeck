import os
import time

from slamdeck import backup
from slamdeck.config import Library, Sound


def lib_with(tmp_path, *names):
    lib = Library(root=tmp_path)
    lib.sounds_dir.mkdir(parents=True, exist_ok=True)
    for n in names:
        (lib.sounds_dir / f"{n}.wav").write_bytes(n.encode())
        lib.sounds.append(Sound(name=n, file=f"{n}.wav"))
    lib.save()
    return lib


def test_daily_backup_once_a_day_and_prunes(tmp_path):
    lib = lib_with(tmp_path, "a")
    t0 = 1_800_000_000.0
    assert backup.daily_backup(lib, keep=3, now=t0) is not None
    assert backup.daily_backup(lib, keep=3, now=t0 + 3600) is None  # same day
    for day in range(1, 6):
        assert backup.daily_backup(lib, keep=3, now=t0 + day * backup.DAY) is not None
    infos = backup.list_backups(lib)
    assert len(infos) == 3 and infos[0].when > infos[-1].when and infos[0].sounds == 1


def test_trash_and_restore(tmp_path):
    lib = lib_with(tmp_path, "a", "b")
    snap = backup.backup_now(lib)
    # Delete "b": its file goes to the trash.
    gone = lib.sounds.pop()
    backup.move_to_trash(lib, gone.file)
    lib.save()
    assert not (lib.sounds_dir / "b.wav").exists()
    time.sleep(1.1)  # backups are named by the second
    restored, missing = backup.restore_backup(lib, snap)
    assert [s.name for s in restored.sounds] == ["a", "b"] and missing == 0
    assert (lib.sounds_dir / "b.wav").read_bytes() == b"b"
    # The pre-restore state was backed up too, so the restore can be undone.
    assert any(i.sounds == 1 for i in backup.list_backups(lib))


def test_purge_trash(tmp_path):
    lib = lib_with(tmp_path, "a")
    backup.move_to_trash(lib, "a.wav")
    old = backup.trash_dir(lib) / "a.wav"
    os.utime(old, (0, 0))
    assert backup.purge_trash(lib) == 1 and not old.exists()
