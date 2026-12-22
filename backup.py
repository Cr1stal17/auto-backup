#!/usr/bin/env python3
"""
Automatic backup / Автоматический бэкап.

  python backup.py --source ~/Documents --dest D:/Backups --every 6h
  python backup.py --source ~/Documents --dest D:/Backups --daily 03:00 --keep 14
  python backup.py --config backup_config.json
  python backup.py --config backup_config.json --once
  python backup.py --pick --every 1d             # choose folders in a window
"""
import argparse
import json
import logging
import os
import shutil
import sys
import threading
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import i18n
from i18n import _

log = logging.getLogger("backup")
FMT = logging.Formatter("%(asctime)s  %(levelname)-7s  %(message)s", "%Y-%m-%d %H:%M:%S")
STOP = threading.Event()       # set() stops the scheduler (used by the GUI)
_LOCK = threading.Lock()       # one backup at a time


class _Out:
    """Follows sys.stdout even if it is replaced later (GUI output window)."""
    def write(self, s): sys.stdout.write(s)
    def flush(self): sys.stdout.flush()


_console = logging.StreamHandler(_Out())
_console.setFormatter(FMT)
log.addHandler(_console)
log.setLevel(logging.INFO)
log.propagate = False


def parse_every(s: str) -> int:
    units = {"m": 60, "h": 3600, "d": 86400}
    s = str(s).strip().lower()
    if not s or s[-1] not in units or not s[:-1].isdigit() or int(s[:-1]) <= 0:
        raise ValueError(_("backup.bad_every"))
    return int(s[:-1]) * units[s[-1]]


# Already-compressed formats: deflating them again only costs time, so they are stored as they are
STORE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".heif", ".avif", ".mp4", ".mov", ".m4v", ".mkv",
             ".avi", ".webm", ".3gp", ".mp3", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".zip", ".rar", ".7z", ".gz",
             ".bz2", ".xz", ".zst", ".docx", ".xlsx", ".pptx", ".odt", ".ods", ".pdf", ".apk", ".jar", ".dng", ".cr2",
             ".nef", ".arw"}
PROGRESS_EVERY = 5  # seconds between progress lines in the log


def archive_prefix(src) -> str:
    """Archive name prefix: the folder name (for a whole drive like E:\\ — "E_drive")."""
    src = Path(src).expanduser().resolve()
    if src.name:
        return src.name
    drive = src.drive.rstrip(":\\/") if src.drive else ""
    return f"{drive}_drive" if drive else "root"


def collect_files(src: Path, excludes: set):
    files, total = [], 0
    for root, dirs, names in os.walk(src):
        dirs[:] = [d for d in dirs if d not in excludes]
        for name in names:
            if name in excludes or Path(name).suffix.lower() in excludes:
                continue
            p = Path(root) / name
            try:
                size = p.stat().st_size
            except OSError:
                size = 0
            files.append((p, size))
            total += size
    return files, total


def make_backup(cfg: dict):
    src = Path(cfg["source"]).expanduser().resolve()
    dest = Path(cfg["dest"]).expanduser().resolve()
    excludes = set(cfg.get("exclude") or [])
    if not src.is_dir():
        raise FileNotFoundError(_("common.no_folder", path=src))
    if dest == src or src in dest.parents:
        raise ValueError(_("backup.dest_inside"))
    dest.mkdir(parents=True, exist_ok=True)
    prefix = archive_prefix(src)

    for old in dest.glob(f"{prefix}{STAMP_GLOB}.part"):  # left over from an interrupted backup
        try:
            old.unlink()
            log.info(_("backup.removed_part", name=old.name))
        except OSError:
            pass

    files, total = collect_files(src, excludes)
    log.info(_("backup.started", files=len(files), size=i18n.human(total), src=src))
    free = shutil.disk_usage(dest).free
    if free < total * 1.02 + 50 * 1024 ** 2:  # worst case: nothing compresses
        raise OSError(_("backup.no_space", need=i18n.human(total), free=i18n.human(free), dest=dest))

    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    archive = dest / f"{prefix}_{stamp}.zip"
    tmp = archive.with_name(archive.name + ".part")
    done_files = done = skipped = 0
    started = last = time.time()
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as zf:
            for p, size in files:
                if STOP.is_set():
                    raise InterruptedError(_("common.stopped"))
                try:
                    arc = p.relative_to(src.parent) if src.name else Path(prefix) / p.relative_to(src)
                    method = zipfile.ZIP_STORED if p.suffix.lower() in STORE_EXT else zipfile.ZIP_DEFLATED
                    zf.write(p, arc, compress_type=method)
                    done_files += 1
                except OSError as e:
                    skipped += 1
                    log.warning(_("backup.skipped_file", path=p, err=e))
                done += size
                if time.time() - last >= PROGRESS_EVERY:
                    last = time.time()
                    pct = int(done * 100 / total) if total else 100
                    log.info(_("backup.progress", pct=pct, done=i18n.human(done), total=i18n.human(total)))
        tmp.replace(archive)
    except BaseException:
        try:  # never leave a half-written archive behind
            tmp.unlink()
        except OSError:
            pass
        raise
    msg = _("backup.created", name=archive.name, files=done_files, size=i18n.human(total),
            zsize=i18n.human(archive.stat().st_size), sec=round(time.time() - started))
    if skipped:
        msg += "\n" + _("backup.skipped_n", n=skipped)
    log.info(msg.replace("\n", " | "))
    rotate(dest, prefix, int(cfg.get("keep") or 10))
    return archive, msg


def same_disk(a, b) -> bool:
    """True if two paths are on the same physical disk/partition (dest may not exist yet)."""
    def existing(p):
        p = Path(p).expanduser().resolve()
        while not p.exists() and p != p.parent:
            p = p.parent
        return p
    try:
        return os.stat(existing(a)).st_dev == os.stat(existing(b)).st_dev
    except OSError:
        return False


def rotate(dest: Path, prefix: str, keep: int):
    if keep <= 0:
        return
    for f in list_backups(dest, prefix)[keep:]:
        f.unlink()
        log.info(_("backup.removed_old", name=f.name))


STAMP_GLOB = "_????-??-??_??-??-??.zip"


def list_backups(dest, prefix: str = None) -> list:
    """Backup archives in a folder, newest first. prefix = source folder name (optional)."""
    dest = Path(dest).expanduser()
    if not dest.is_dir():
        return []
    pattern = f"{prefix}{STAMP_GLOB}" if prefix else f"*{STAMP_GLOB}"
    return sorted(dest.glob(pattern), key=lambda p: p.name[-23:], reverse=True)


def backup_time(archive: Path):
    try:
        return datetime.strptime(Path(archive).name[-23:-4], "%Y-%m-%d_%H-%M-%S")
    except ValueError:
        return None


def restore(archive, target, overwrite: bool = False):
    """
    Unpacks a backup. Archives contain "<folder name>/...", so restoring into the PARENT
    of the original folder puts files back where they were; restoring into any other folder
    creates "<target>/<folder name>/...".
    Existing files are skipped unless overwrite=True. Returns (restored, skipped).
    """
    archive, target = Path(archive).expanduser(), Path(target).expanduser().resolve()
    if not archive.is_file():
        raise FileNotFoundError(_("backup.bad_archive", path=archive))
    target.mkdir(parents=True, exist_ok=True)
    restored = skipped = 0
    shown = target
    with zipfile.ZipFile(archive) as zf:
        tops = {Path(n).parts[0] for n in zf.namelist() if Path(n).parts}
        if len(tops) == 1:
            shown = target / tops.pop()  # the folder that is actually restored
        bad = zf.testzip()
        if bad:
            raise ValueError(_("backup.corrupt", name=bad))
        for info in zf.infolist():
            if info.is_dir():
                continue
            dst = (target / info.filename).resolve()
            if target not in dst.parents:  # protection against "../" paths in a damaged archive
                log.warning(_("backup.skipped_file", path=info.filename, err="unsafe path"))
                skipped += 1
                continue
            if dst.exists() and not overwrite:
                skipped += 1
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(dst, "wb") as out:
                while chunk := src.read(1 << 20):
                    out.write(chunk)
            try:  # keep the original modification time
                ts = datetime(*info.date_time).timestamp()
                os.utime(dst, (ts, ts))
            except (ValueError, OSError):
                pass
            restored += 1
    log.info(_("backup.restored", n=restored, path=shown) + (" | " + _("backup.restore_skipped", n=skipped) if skipped else ""))
    return restored, skipped


def run_once(cfg: dict):
    """Makes one backup. Returns (ok, message). Log goes to <dest>/backup.log."""
    with _LOCK:
        fh = None
        try:
            dest = Path(cfg["dest"]).expanduser().resolve()
            src = Path(cfg["source"]).expanduser().resolve()
            if dest == src or src in dest.parents:
                raise OSError  # invalid; make_backup() reports it, don't create anything
            dest.mkdir(parents=True, exist_ok=True)
            fh = logging.FileHandler(dest / "backup.log", encoding="utf-8")
            fh.setFormatter(FMT)
            log.addHandler(fh)
        except OSError:
            pass
        try:
            _arch, msg = make_backup(cfg)
            i18n.telegram(cfg.get("tg_token"), cfg.get("tg_chat"), "✅ " + _("backup.tg_ok") + "\n" + msg, log.warning)
            return True, msg
        except Exception as e:
            log.error(_("backup.error", err=e))
            i18n.telegram(cfg.get("tg_token"), cfg.get("tg_chat"),
                          "❌ " + _("backup.tg_err", src=cfg.get("source")) + f"\n{e}", log.warning)
            return False, str(e)
        finally:
            if fh:
                log.removeHandler(fh); fh.close()


def next_daily(hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    now = datetime.now()
    t = now.replace(hour=h, minute=m, second=0, microsecond=0)
    return t if t > now else t + timedelta(days=1)


def sleep_until(t: datetime) -> bool:
    """Short steps: survives sleep mode / clock changes. Returns False if stopped."""
    while (left := (t - datetime.now()).total_seconds()) > 0:
        if i18n.wait_or_stop(min(left, 30), STOP):
            return False
    return not STOP.is_set()


def scheduler(cfg: dict):
    if cfg.get("daily"):
        log.info(_("backup.sched_daily", t=cfg["daily"]))
        while not STOP.is_set():
            t = next_daily(cfg["daily"])
            log.info(_("backup.next", t=f"{t:%Y-%m-%d %H:%M}"))
            if not sleep_until(t):
                break
            run_once(cfg)
    else:
        every = cfg.get("every") or "1d"
        sec = parse_every(every)
        log.info(_("backup.sched_every", t=every))
        while not STOP.is_set():
            run_once(cfg)
            t = datetime.now() + timedelta(seconds=sec)
            log.info(_("backup.next", t=f"{t:%Y-%m-%d %H:%M}"))
            if not sleep_until(t):
                break


def pick_folders(cfg: dict):
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    s = filedialog.askdirectory(title=_("backup.pick_src"))
    d = filedialog.askdirectory(title=_("backup.pick_dest")) if s else ""
    root.destroy()
    if not s or not d:
        sys.exit(_("backup.no_pick"))
    cfg["source"], cfg["dest"] = s, d


def main():
    ap = argparse.ArgumentParser(description=_("backup.desc"))
    ap.add_argument("--config", help=_("backup.h_config"))
    ap.add_argument("--source", help=_("backup.h_source"))
    ap.add_argument("--dest", help=_("backup.h_dest"))
    ap.add_argument("--every", help=_("backup.h_every"))
    ap.add_argument("--daily", help=_("backup.h_daily"))
    ap.add_argument("--keep", type=int, help=_("backup.h_keep"))
    ap.add_argument("--exclude", nargs="*", help=_("backup.h_exclude"))
    ap.add_argument("--tg-token", help=_("common.h_tg_token"))
    ap.add_argument("--tg-chat", help=_("common.h_tg_chat"))
    ap.add_argument("--once", action="store_true", help=_("backup.h_once"))
    ap.add_argument("--pick", action="store_true", help=_("backup.h_pick"))
    ap.add_argument("--list", action="store_true", help=_("backup.h_list"))
    ap.add_argument("--restore", metavar="ZIP", help=_("backup.h_restore"))
    ap.add_argument("--to", help=_("backup.h_to"))
    ap.add_argument("--overwrite", action="store_true", help=_("backup.h_overwrite"))
    i18n.add_lang_arg(ap)
    a = ap.parse_args()

    if a.restore:
        if not a.to:
            ap.error(_("backup.need_to"))
        try:
            restore(a.restore, a.to, a.overwrite)
        except (OSError, ValueError, zipfile.BadZipFile) as e:
            log.error(str(e))
            sys.exit(1)
        return
    cfg = {}
    if a.config:
        cfg = json.loads(Path(a.config).expanduser().read_text(encoding="utf-8"))
        if cfg.get("lang") and not a.lang:
            i18n.set_lang(cfg["lang"])
    for k in ["source", "dest", "every", "daily", "keep", "exclude", "tg_token", "tg_chat"]:
        v = getattr(a, k)
        if v is not None:
            cfg[k] = v
    if a.list:
        if not cfg.get("dest"):
            ap.error(_("backup.need_src"))
        items = list_backups(cfg["dest"])
        if not items:
            print(_("backup.no_backups"))
        for z in items:
            print(f"{z.name:<55}{i18n.human(z.stat().st_size):>10}")
        return
    if a.pick:
        pick_folders(cfg)
    if not cfg.get("source") or not cfg.get("dest"):
        ap.error(_("backup.need_src"))
    if not cfg.get("daily"):
        try:
            parse_every(cfg.get("every") or "1d")
        except ValueError as e:
            ap.error(str(e))

    if a.once:
        sys.exit(0 if run_once(cfg)[0] else 1)
    print(_("common.ctrl_c"))
    try:
        scheduler(cfg)
    except KeyboardInterrupt:
        log.info(_("common.stopped"))


if __name__ == "__main__":
    i18n.setup()
    main()
