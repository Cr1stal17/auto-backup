#!/usr/bin/env python3
"""
AutoBackup — window app with backup jobs stored in SQLite.
Keeps working in the background: tray icon on Windows/Linux, Dock on macOS.
Command-line version: backup.py
"""
import queue
import sys
import threading
import tkinter as tk
from datetime import datetime, timedelta
from pathlib import Path
from tkinter import filedialog, ttk

import customtkinter as ctk

import background
import backup
import i18n
from gui_common import MUTED, ROUTER, SECONDARY, SECONDARY_HOVER, ToolPage, run_app
from i18n import _

UPDATE_REPO = "Cr1stal17/auto-backup"  # where new versions are published (GitHub Releases)
APP_NAME, VERSION = "AutoBackup", "1.6.0"
IS_MAC = sys.platform == "darwin"

JOBS_SCHEMA = """
CREATE TABLE IF NOT EXISTS backup_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL, dest TEXT NOT NULL,
    schedule_type TEXT NOT NULL DEFAULT 'every',   -- 'every' | 'daily'
    schedule TEXT NOT NULL DEFAULT '1d',            -- '6h' | '03:00'
    keep INTEGER NOT NULL DEFAULT 10,
    exclude TEXT DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    last_run TEXT, last_status TEXT);
"""


class Jobs:
    def __init__(self, db):
        self.db = db

    def all(self):
        return self.db.q("SELECT * FROM backup_jobs ORDER BY id", fetch=True)

    def get(self, jid):
        r = self.db.q("SELECT * FROM backup_jobs WHERE id=?", (jid,), True)
        return r[0] if r else None

    def add(self, source, dest, stype, schedule, keep, exclude):
        return self.db.q("INSERT INTO backup_jobs(source, dest, schedule_type, schedule, keep, exclude) "
                         "VALUES(?,?,?,?,?,?)", (source, dest, stype, schedule, keep, exclude))

    def update(self, jid, **fields):
        cols = ", ".join(f"{k}=?" for k in fields)
        self.db.q(f"UPDATE backup_jobs SET {cols} WHERE id=?", (*fields.values(), jid))

    def delete(self, jid):
        self.db.q("DELETE FROM backup_jobs WHERE id=?", (jid,))


def next_run(j, now=None):
    """When a job is due. A run missed while the computer was off is due immediately."""
    def dt(s):
        try:
            return datetime.strptime(s, "%Y-%m-%d %H:%M:%S") if s else None
        except ValueError:
            return None
    last, now = dt(j["last_run"]), now or datetime.now()
    if j["schedule_type"] == "every":
        try:
            sec = backup.parse_every(j["schedule"])
        except ValueError:
            return None
        return last + timedelta(seconds=sec) if last else now
    try:
        h, m = map(int, j["schedule"].split(":"))
    except ValueError:
        return None
    today = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if now >= today and (last is None or last < today):
        return today  # today's run was missed
    return today if now < today else today + timedelta(days=1)


class Scheduler:
    def __init__(self, app):
        self.app = app
        self.jobs = Jobs(app.db)
        self.stop = threading.Event()
        self.q = queue.Queue()
        self.lock = threading.Lock()
        self.running = set()  # ids of jobs being backed up right now
        app.pumps.append((self.q, "backup"))
        app.stop_events += [self.stop, backup.STOP]
        threading.Thread(target=self.loop, daemon=True).start()

    next_run = staticmethod(next_run)

    def execute(self, j):
        self.running.add(j["id"])
        self.q.put(None)  # show "running" in the list
        try:
            return self._execute(j)
        finally:
            self.running.discard(j["id"])
            self.q.put(None)

    def _execute(self, j):
        with self.lock:
            tok, chat = self.app.tg()
            cfg = {"source": j["source"], "dest": j["dest"], "keep": j["keep"], "tg_token": tok, "tg_chat": chat,
                   "exclude": [x.strip() for x in (j["exclude"] or "").split(",") if x.strip()]}
            ok, msg = backup.run_once(cfg)
            self.jobs.update(j["id"], last_run=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                             last_status="ok" if ok else "error")
            if not ok:
                self.app.tray.notify(_("gui.backup_failed_notify", src=j["source"]) + f"\n{msg}")
            return ok

    def run_jobs(self, jobs, action):
        for j in jobs:
            if self.stop.is_set():
                break
            print(f"\n▶ {action}: {j['source']}  [{datetime.now():%H:%M:%S}]")
            ok = self.execute(j)
            self.app.db.add_history(_("gui.nav_backup"), action, "ok" if ok else "error", j["source"])
        self.q.put(None)  # ask the UI to refresh the job list

    def run_all_background(self):
        def work():
            ROUTER.register(self.q)
            try:
                self.run_jobs([j for j in self.jobs.all() if j["enabled"]], _("gui.tray_backup_all"))
            finally:
                ROUTER.unregister()
        threading.Thread(target=work, daemon=True).start()

    def loop(self):
        while not self.stop.wait(5):
            due = [j for j in self.jobs.all() if j["enabled"] and (n := next_run(j)) and datetime.now() >= n]
            if due:
                ROUTER.register(self.q)
                try:
                    self.run_jobs(due, _("gui.auto_backup"))
                except Exception as e:
                    print(f"✗ {e}")
                finally:
                    ROUTER.unregister()
            self.stop.wait(25)


# ---------------------------------------------------------------- background mode
def settings_extra(page):
    background.settings_section(page)


def setup(app):
    app.scheduler = None
    background.setup(app, items=[(lambda: _("gui.tray_backup_all"), lambda: app.scheduler.run_all_background())])
    app.scheduler = Scheduler(app)


# ---------------------------------------------------------------- restore dialog
class RestoreDialog(ctk.CTkToplevel):
    def __init__(self, page, job, archives):
        super().__init__(page)
        self.page, self.job, self.archives = page, job, archives
        self.title(_("gui.restore_title"))
        self.geometry("760x520")
        self.transient(page.winfo_toplevel())
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(self, text=_("gui.restore_choose", src=job["source"]), anchor="w", justify="left",
                     wraplength=700).grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))
        tf = ctk.CTkFrame(self)
        tf.grid(row=1, column=0, sticky="nsew", padx=16)
        tf.grid_columnconfigure(0, weight=1)
        tf.grid_rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(tf, columns=("date", "name", "size"), show="headings", height=8, selectmode="browse")
        for c, t, w in (("date", _("gui.h_time"), 160), ("name", _("gui.archive"), 380), ("size", _("gui.size"), 100)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        for i, z in enumerate(archives):
            t = backup.backup_time(z)
            self.tree.insert("", "end", iid=str(i), values=(f"{t:%Y-%m-%d %H:%M:%S}" if t else "—", z.name,
                                                             i18n.human(z.stat().st_size)))
        self.tree.selection_set("0")
        self.tree.grid(row=0, column=0, sticky="nsew", padx=2, pady=2)
        sb = ctk.CTkScrollbar(tf, command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.grid(row=0, column=1, sticky="ns")

        opt = ctk.CTkFrame(self, fg_color="transparent")
        opt.grid(row=2, column=0, sticky="ew", padx=16, pady=8)
        opt.grid_columnconfigure(1, weight=1)
        self.mode = tk.StringVar(value="original")
        rb = ctk.CTkRadioButton(opt, text=_("gui.restore_original", path=job["source"]), variable=self.mode,
                                value="original")
        rb.grid(row=0, column=0, columnspan=3, sticky="w", pady=3)
        if not Path(job["source"]).expanduser().resolve().name:  # a whole drive: only "into another folder"
            rb.configure(state="disabled")
            self.mode.set("other")
        ctk.CTkRadioButton(opt, text=_("gui.restore_other"), variable=self.mode, value="other").grid(
            row=1, column=0, sticky="w", pady=3)
        self.other = tk.StringVar()
        ctk.CTkEntry(opt, textvariable=self.other).grid(row=1, column=1, sticky="ew", padx=8)
        ctk.CTkButton(opt, text=_("gui.browse"), width=90, command=self.browse).grid(row=1, column=2)
        self.overwrite = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(opt, text=_("gui.overwrite"), variable=self.overwrite).grid(row=2, column=0, columnspan=3,
                                                                                    sticky="w", pady=(8, 0))
        bf = ctk.CTkFrame(self, fg_color="transparent")
        bf.grid(row=3, column=0, sticky="e", padx=16, pady=(4, 14))
        ctk.CTkButton(bf, text=_("gui.restore"), command=self.go).pack(side="left", padx=6)
        ctk.CTkButton(bf, text=_("gui.cancel"), fg_color=SECONDARY, hover_color=SECONDARY_HOVER, command=self.destroy).pack(side="left")
        self.after(150, self._grab)

    def _grab(self):
        try:
            self.grab_set()
            self.focus_force()
        except tk.TclError:
            pass

    def browse(self):
        p = filedialog.askdirectory(parent=self)
        if p:
            self.other.set(p)
            self.mode.set("other")

    def go(self):
        sel = self.tree.selection()
        if not sel:
            return
        archive = self.archives[int(sel[0])]
        if self.mode.get() == "original":
            target = Path(self.job["source"]).expanduser().resolve().parent
        else:
            if not self.other.get().strip():
                return self.page.error(_("gui.need_folder"))
            target = Path(self.other.get()).expanduser()
        overwrite = self.overwrite.get()
        if self.mode.get() == "original" and overwrite and not self.page.ask(_("gui.restore_confirm_overwrite")):
            return
        self.destroy()
        self.page.run(lambda: backup.restore(archive, target, overwrite), _("gui.restore"))


# ---------------------------------------------------------------- main page
class BackupPage(ToolPage):
    nav_key = "nav_backup"

    def build(self):
        self.sched = self.app.scheduler
        self.src = self.path_row(_("gui.folder_source"))
        self.dest = self.path_row(_("gui.backup_dest"))
        self.stype = self.options_row(_("gui.schedule"), {"every": _("gui.every"), "daily": _("gui.daily_at")}, "every")
        self.value = self.entry_row(_("gui.schedule_value"), "1d", width=120)
        self.hint_row(_("gui.schedule_hint"))
        self.keep = self.entry_row(_("gui.keep"), "10", width=120)
        self.excl = self.entry_row(_("gui.exclude"), "node_modules, .git, __pycache__, .tmp")
        self.button(_("gui.add_job"), self.add_job)
        self.button(_("gui.run_now"), self.run_now)
        self.button(_("gui.restore") + "…", self.restore)
        self.button(_("gui.toggle_job"), self.toggle, color="secondary")
        self.button(_("gui.delete_job"), self.delete_job, color="danger")
        self.tree = self.make_tree({"src": (_("gui.folder_source"), 190), "dest": (_("gui.backup_dest"), 170),
                                    "sched": (_("gui.schedule"), 95), "keep": (_("gui.keep_short"), 55),
                                    "last": (_("gui.last_run"), 135), "next": (_("gui.next_run"), 135),
                                    "status": (_("gui.status"), 60)}, height=5)
        self.tree.bind("<Double-1>", lambda e: self.restore())
        self._hint = self.glass_text(self.extra, _("gui.scheduler_note2"))
        self._hint.grid(row=1, column=0, sticky="ew")
        self.refresh()

    def on_show(self):
        self.refresh()

    def refresh(self):
        sel = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for j in self.sched.jobs.all():
            sched = f"{_('gui.every')} {j['schedule']}" if j["schedule_type"] == "every" else f"{_('gui.daily_at')} {j['schedule']}"
            nxt = next_run(j)
            if j["id"] in self.sched.running:
                status = "⏳"
            elif not j["enabled"]:
                status = _("gui.disabled")
            else:
                status = {"ok": "✓", "error": "✗"}.get(j["last_status"] or "", "—")
            self.tree.insert("", "end", iid=str(j["id"]), values=(
                j["source"], j["dest"], sched, j["keep"], j["last_run"] or _("gui.never"),
                f"{nxt:%Y-%m-%d %H:%M}" if nxt and j["enabled"] else "—", status))
        self.resort(self.tree)
        for s in sel:
            if self.tree.exists(s):
                self.tree.selection_add(s)

    def add_job(self):
        src, dest = self.src.get().strip(), self.dest.get().strip()
        if not self.need_dir(src):
            return
        if not dest:
            return self.error(_("gui.need_folder"))
        s, d = Path(src).expanduser().resolve(), Path(dest).expanduser().resolve()
        if d == s or s in d.parents:
            return self.error(_("backup.dest_inside"))
        if backup.same_disk(s, d) and not self.ask(_("gui.same_disk")):
            return
        stype, value = self.stype(), self.value.get().strip()
        try:
            if stype == "every":
                backup.parse_every(value)
            else:
                datetime.strptime(value, "%H:%M")
            keep = int(self.keep.get())
        except ValueError:
            return self.error(_("gui.bad_schedule"))
        self.sched.jobs.add(src, dest, stype, value, keep, self.excl.get())
        self.write(_("gui.job_added", src=src, dest=dest) + "\n")
        self.refresh()

    def selected(self):
        sel = self.tree.selection()
        if not sel:
            self.info(_("gui.select_job"))
            return None
        return self.sched.jobs.get(int(sel[0]))

    def run_now(self):
        job = self.selected()
        if job:
            if job["id"] in self.sched.running:
                return self.info(_("gui.backup_running"))
            self.run(lambda: self.sched.execute(job) or sys.exit(1), _("gui.run_now"), done=lambda r: self.refresh())

    def restore(self):
        job = self.selected()
        if not job:
            return
        if job["id"] in self.sched.running:
            return self.info(_("gui.backup_running"))
        archives = backup.list_backups(job["dest"], backup.archive_prefix(job["source"]))
        if not archives:
            return self.info(_("gui.no_archives", path=job["dest"]))
        RestoreDialog(self, job, archives)

    def toggle(self):
        job = self.selected()
        if job:
            self.sched.jobs.update(job["id"], enabled=0 if job["enabled"] else 1)
            self.refresh()

    def delete_job(self):  # not "delete": the page is a canvas, and Canvas.delete draws its background
        job = self.selected()
        if job and self.ask(_("gui.confirm_delete_job")):
            self.sched.jobs.delete(job["id"])
            self.refresh()


KW = dict(app_name=APP_NAME, version=VERSION, update_repo=UPDATE_REPO, accent=("#4f6bff", "#3f58e0", "#ffffff"), pages=[("backup", BackupPage, "💾")], telegram=True,
          extra_schema=JOBS_SCHEMA, setup=setup, close_hook=background.close_hook, settings_extra=settings_extra,
          size="1100x800")


if __name__ == "__main__":
    run_app(single_instance=True, **KW)
