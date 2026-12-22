"""Schedule logic and start-up settings of the window app (no window is opened)."""
import sys
from datetime import datetime

import pytest

pytest.importorskip("customtkinter")
import autostart  # noqa: E402
import app as backup_app  # noqa: E402  (app.py of AutoBackup)

NOW = datetime(2026, 5, 10, 12, 0, 0)


def job(stype, schedule, last=None):
    return {"schedule_type": stype, "schedule": schedule, "last_run": last}


def test_every_new_job_runs_now():
    assert backup_app.next_run(job("every", "6h"), NOW) == NOW


def test_every_after_last_run():
    assert backup_app.next_run(job("every", "6h", "2026-05-10 09:00:00"), NOW) == datetime(2026, 5, 10, 15, 0)


def test_overdue_job_is_due():
    assert backup_app.next_run(job("every", "1h", "2026-05-09 08:00:00"), NOW) <= NOW


def test_daily_later_today():
    assert backup_app.next_run(job("daily", "18:30", "2026-05-09 18:30:00"), NOW) == datetime(2026, 5, 10, 18, 30)


def test_daily_missed_today_runs_now():
    assert backup_app.next_run(job("daily", "03:00", "2026-05-09 03:00:05"), NOW) == datetime(2026, 5, 10, 3, 0)


def test_daily_done_today_waits_for_tomorrow():
    assert backup_app.next_run(job("daily", "03:00", "2026-05-10 03:00:05"), NOW) == datetime(2026, 5, 11, 3, 0)


def test_bad_schedule_returns_none():
    assert backup_app.next_run(job("every", "oops"), NOW) is None
    assert backup_app.next_run(job("daily", "25"), NOW) is None


def test_autostart_command_uses_minimized():
    cmd = autostart.command()
    assert cmd[-1] == "--minimized"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="writes the Linux autostart file")
def test_autostart_linux(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert not autostart.is_enabled("AutoBackupTest")
    autostart.enable("AutoBackupTest")
    text = (tmp_path / "autostart" / "autobackuptest.desktop").read_text()
    assert "--minimized" in text and autostart.is_enabled("AutoBackupTest")
    autostart.disable("AutoBackupTest")
    assert not autostart.is_enabled("AutoBackupTest")


def test_single_instance():
    import queue
    import types
    import gui_common
    name = "AutoBackupTestInstance"
    srv = gui_common.claim_single_instance(name)
    if srv is False:
        pytest.skip("port busy on this machine")
    shown = queue.Queue()
    fake = types.SimpleNamespace(app_name=name, ui_calls=shown, show_window=lambda: None)
    gui_common._listen_instances(fake, srv)
    try:
        assert gui_common.claim_single_instance(name) is None  # second copy is told to quit
        assert shown.get(timeout=3) is not None                 # first copy was asked to show its window
    finally:
        gui_common.release_instance(srv)
