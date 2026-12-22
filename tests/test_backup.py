import os
import time
import zipfile
from datetime import datetime
from pathlib import Path

import pytest

import backup


@pytest.fixture
def source(tmp_path, make_files):
    return make_files(tmp_path / "Docs", {"a.txt": "v1", "sub/b.txt": "b", "node_modules/x.js": "junk", "tmp.tmp": "t"})


def cfg(src, dest, **kw):
    return {"source": str(src), "dest": str(dest), **kw}


def names(archive):
    with zipfile.ZipFile(archive) as z:
        return sorted(z.namelist())


@pytest.mark.parametrize("text,sec", [("30m", 1800), ("6h", 21600), ("1d", 86400), (" 2H ", 7200)])
def test_interval_parsing(text, sec):
    assert backup.parse_every(text) == sec


@pytest.mark.parametrize("bad", ["", "5", "h", "0h", "5x", "-1d", "1.5h"])
def test_bad_intervals(bad):
    with pytest.raises(ValueError):
        backup.parse_every(bad)


def test_backup_with_excludes(source, tmp_path):
    archive, msg = backup.make_backup(cfg(source, tmp_path / "bk", exclude=["node_modules", ".tmp"]))
    assert names(archive) == ["Docs/a.txt", "Docs/sub/b.txt"]
    assert "Files: 2" in msg
    assert not list((tmp_path / "bk").glob("*.part"))


def test_destination_inside_source_is_refused(source):
    with pytest.raises(ValueError):
        backup.make_backup(cfg(source, source / "backups"))
    ok, _msg = backup.run_once(cfg(source, source / "backups"))
    assert not ok and not (source / "backups").exists()


def test_missing_source(tmp_path):
    ok, msg = backup.run_once(cfg(tmp_path / "nope", tmp_path / "bk"))
    assert not ok and "nope" in msg


def test_rotation_keeps_newest(source, tmp_path):
    dest = tmp_path / "bk"
    for i in range(4):
        backup.make_backup(cfg(source, dest, keep=2))
        time.sleep(1.05)  # archive names have one-second resolution
    left = backup.list_backups(dest)
    assert len(left) == 2
    assert left[0].name > left[1].name  # newest first


def test_run_once_writes_log(source, tmp_path):
    ok, _msg = backup.run_once(cfg(source, tmp_path / "bk"))
    assert ok
    assert "Docs_" in (tmp_path / "bk" / "backup.log").read_text(encoding="utf-8")


def test_list_and_time(source, tmp_path):
    archive, _ = backup.make_backup(cfg(source, tmp_path / "bk"))
    assert backup.list_backups(tmp_path / "bk", "Docs") == [archive]
    assert backup.list_backups(tmp_path / "bk", "Other") == []
    assert backup.list_backups(tmp_path / "missing") == []
    assert abs((backup.backup_time(archive) - datetime.now()).total_seconds()) < 60


def test_restore_to_original_place_skips_or_overwrites(source, tmp_path):
    archive, _ = backup.make_backup(cfg(source, tmp_path / "bk"))
    ts = os.path.getmtime(source / "a.txt")
    (source / "a.txt").write_text("v2")
    (source / "sub" / "b.txt").unlink()
    restored, skipped = backup.restore(archive, source.parent)
    assert (restored, skipped) == (1, 3)
    assert (source / "a.txt").read_text() == "v2" and (source / "sub" / "b.txt").read_text() == "b"
    restored, skipped = backup.restore(archive, source.parent, overwrite=True)
    assert restored == 4 and (source / "a.txt").read_text() == "v1"
    assert abs(os.path.getmtime(source / "a.txt") - ts) < 3  # original time kept


def test_restore_into_other_folder(source, tmp_path):
    archive, _ = backup.make_backup(cfg(source, tmp_path / "bk"))
    backup.restore(archive, tmp_path / "elsewhere")
    assert (tmp_path / "elsewhere" / "Docs" / "sub" / "b.txt").read_text() == "b"


def test_restore_rejects_unsafe_paths(tmp_path):
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("../outside.txt", "x")
        z.writestr("ok/f.txt", "y")
    restored, skipped = backup.restore(evil, tmp_path / "target")
    assert (restored, skipped) == (1, 1)
    assert not (tmp_path / "outside.txt").exists()


def test_restore_bad_inputs(tmp_path):
    with pytest.raises(FileNotFoundError):
        backup.restore(tmp_path / "none.zip", tmp_path)
    (tmp_path / "broken.zip").write_bytes(b"not a zip")
    with pytest.raises(zipfile.BadZipFile):
        backup.restore(tmp_path / "broken.zip", tmp_path / "t")


def test_scheduler_stops(source, tmp_path):
    import threading
    backup.STOP.clear()
    t = threading.Thread(target=backup.scheduler, args=(cfg(source, tmp_path / "bk", every="1h"),))
    t.start()
    time.sleep(1.5)
    backup.STOP.set()
    t.join(10)
    assert not t.is_alive()
    assert len(backup.list_backups(tmp_path / "bk")) == 1
    backup.STOP.clear()


# ---------------- 1.1.1: speed, progress, free space, cleanup
def test_photos_and_videos_are_stored_without_compression(tmp_path, make_files):
    src = make_files(tmp_path / "Phone", {"a.jpg": b"\xff\xd8" + b"x" * 5000, "v.mp4": b"y" * 5000, "n.txt": "z" * 5000})
    archive, _ = backup.make_backup(cfg(src, tmp_path / "bk"))
    with zipfile.ZipFile(archive) as z:
        kinds = {Path(i.filename).name: i.compress_type for i in z.infolist()}
    assert kinds == {"a.jpg": zipfile.ZIP_STORED, "v.mp4": zipfile.ZIP_STORED, "n.txt": zipfile.ZIP_DEFLATED}


def test_progress_is_logged(source, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(backup, "PROGRESS_EVERY", 0)
    backup.make_backup(cfg(source, tmp_path / "bk"))
    out = capsys.readouterr().out
    assert "Backup started: 4 files" in out and "Done 100%" in out


def test_not_enough_space_fails_early(source, tmp_path, monkeypatch):
    import collections
    usage = collections.namedtuple("usage", "total used free")
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda p: usage(10, 10, 0))
    ok, msg = backup.run_once(cfg(source, tmp_path / "bk"))
    assert not ok and "Not enough free space" in msg
    assert not list((tmp_path / "bk").glob("*.zip*"))


def test_interrupted_backup_leaves_nothing(source, tmp_path):
    backup.STOP.set()
    try:
        with pytest.raises(InterruptedError):
            backup.make_backup(cfg(source, tmp_path / "bk"))
    finally:
        backup.STOP.clear()
    assert not list((tmp_path / "bk").glob("*.part"))


def test_leftover_part_files_are_removed(source, tmp_path):
    dest = tmp_path / "bk"
    dest.mkdir()
    stale = dest / "Docs_2020-01-01_00-00-00.zip.part"
    stale.write_bytes(b"half")
    other = dest / "Other_2020-01-01_00-00-00.zip.part"
    other.write_bytes(b"not ours")
    backup.make_backup(cfg(source, dest))
    assert not stale.exists() and other.exists()


def test_archive_prefix():
    assert backup.archive_prefix("/tmp/My Photos") == "My Photos"
    assert backup.archive_prefix(Path(Path.cwd().anchor)) in ("root", f"{Path.cwd().drive.rstrip(':')}_drive")


def test_same_disk(tmp_path):
    assert backup.same_disk(tmp_path / "a", tmp_path / "not" / "created" / "yet")
