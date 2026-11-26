"""daemon.py 的 PID、状态与启停流程。"""

from __future__ import annotations

import os
import signal
from pathlib import Path
from unittest.mock import Mock

import pytest

import daemon
from config import Config


@pytest.fixture
def dcfg(tmp_path):
    return Config(state_file=tmp_path / "data" / "last_chat.json")


def test_paths(dcfg, tmp_path):
    assert daemon.pid_path(dcfg) == tmp_path / "data" / "weagent.pid"
    assert daemon.log_path(dcfg) == tmp_path / "data" / "weagent.log"


def test_read_pid_variants(dcfg):
    assert daemon.read_pid(dcfg) is None

    path = daemon.pid_path(dcfg)
    path.parent.mkdir(parents=True)

    for text in ("abc", "0", "-3", ""):
        path.write_text(text, encoding="utf-8")
        assert daemon.read_pid(dcfg) is None

    path.write_text("42\n", encoding="utf-8")
    assert daemon.read_pid(dcfg) == 42


def test_is_alive_not_found(monkeypatch):
    def boom(pid, sig):
        raise ProcessLookupError

    monkeypatch.setattr(daemon.os, "kill", boom)
    assert daemon.is_alive(123) is False


def test_is_alive_permission_error(monkeypatch):
    def boom(pid, sig):
        raise PermissionError

    monkeypatch.setattr(daemon.os, "kill", boom)
    assert daemon.is_alive(123) is True


def test_is_alive_states(monkeypatch):
    monkeypatch.setattr(daemon.os, "kill", lambda pid, sig: None)
    monkeypatch.setattr(
        Path,
        "read_text",
        lambda self, encoding=None, errors=None: "42 (python) S 1 2 3",
    )
    assert daemon.is_alive(42) is True

    monkeypatch.setattr(
        Path,
        "read_text",
        lambda self, encoding=None, errors=None: "42 (python) Z 1 2 3",
    )
    assert daemon.is_alive(42) is False


def test_is_alive_missing_proc_entry(monkeypatch):
    monkeypatch.setattr(daemon.os, "kill", lambda pid, sig: None)
    monkeypatch.setattr(
        Path,
        "read_text",
        lambda self, encoding=None, errors=None: (_ for _ in ()).throw(
            FileNotFoundError
        ),
    )
    monkeypatch.setattr(Path, "is_dir", lambda self: False)
    assert daemon.is_alive(42) is True

    monkeypatch.setattr(Path, "is_dir", lambda self: True)
    assert daemon.is_alive(42) is False


def test_is_alive_oserror_and_bad_stat(monkeypatch):
    monkeypatch.setattr(daemon.os, "kill", lambda pid, sig: None)
    monkeypatch.setattr(
        Path,
        "read_text",
        lambda self, encoding=None, errors=None: (_ for _ in ()).throw(
            NotADirectoryError
        ),
    )
    assert daemon.is_alive(42) is True

    monkeypatch.setattr(
        Path, "read_text", lambda self, encoding=None, errors=None: ")"
    )
    assert daemon.is_alive(42) is True


def test_running_pid(dcfg, monkeypatch):
    monkeypatch.setattr(daemon, "read_pid", lambda cfg: None)
    assert daemon.running_pid(dcfg) is None

    monkeypatch.setattr(daemon, "read_pid", lambda cfg: 42)
    monkeypatch.setattr(daemon, "is_alive", lambda pid: False)
    assert daemon.running_pid(dcfg) is None

    monkeypatch.setattr(daemon, "is_alive", lambda pid: True)
    assert daemon.running_pid(dcfg) == 42


def test_claim_pid_conflict(dcfg, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: os.getpid() + 1)
    assert daemon.claim_pid(dcfg) is False
    assert "已有实例在运行" in capsys.readouterr().out


def test_claim_pid_writes_own_pid(dcfg, monkeypatch):
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: None)
    assert daemon.claim_pid(dcfg) is True
    assert daemon.read_pid(dcfg) == os.getpid()

    monkeypatch.setattr(daemon, "running_pid", lambda cfg: os.getpid())
    assert daemon.claim_pid(dcfg) is True


def test_release_pid(dcfg):
    daemon._write_pid(dcfg, os.getpid())
    daemon.release_pid(dcfg)
    assert daemon.pid_path(dcfg).exists() is False

    daemon._write_pid(dcfg, 999999)
    daemon.release_pid(dcfg)
    assert daemon.pid_path(dcfg).exists() is True


def test_release_pid_unlink_error(dcfg, monkeypatch):
    daemon._write_pid(dcfg, os.getpid())

    def boom(self, *args, **kwargs):
        raise OSError("denied")

    monkeypatch.setattr(Path, "unlink", boom)
    daemon.release_pid(dcfg)


def test_show_status(dcfg, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: None)
    assert daemon.show_status(dcfg) == 1
    assert "未运行" in capsys.readouterr().out

    monkeypatch.setattr(daemon, "running_pid", lambda cfg: 42)
    assert daemon.show_status(dcfg) == 0
    assert "运行中（PID 42）" in capsys.readouterr().out


class FakePopen:
    def __init__(self, pid=123, poll_value=None):
        self.pid = pid
        self.returncode = poll_value
        self._poll = poll_value

    def poll(self):
        return self._poll


def test_start_background_already_running(dcfg, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: 7)
    assert daemon.start_background(dcfg) == 1
    assert "已在后台运行（PID 7）" in capsys.readouterr().out


def test_start_background_success(dcfg, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: None)
    monkeypatch.setattr(daemon, "read_pid", lambda cfg: 123)
    monkeypatch.setattr(daemon.subprocess, "Popen", lambda *a, **k: FakePopen())
    assert daemon.start_background(dcfg) == 0
    assert "已后台启动（PID 123）" in capsys.readouterr().out


def test_start_background_child_exits(dcfg, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: None)
    monkeypatch.setattr(daemon, "read_pid", lambda cfg: None)
    monkeypatch.setattr(
        daemon.subprocess, "Popen", lambda *a, **k: FakePopen(poll_value=2)
    )
    assert daemon.start_background(dcfg) == 1
    assert "启动失败（退出码 2）" in capsys.readouterr().out


def test_start_background_timeout(dcfg, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: None)
    monkeypatch.setattr(daemon, "read_pid", lambda cfg: 999)
    monkeypatch.setattr(daemon, "START_WAIT", 0)
    monkeypatch.setattr(daemon.subprocess, "Popen", lambda *a, **k: FakePopen())
    assert daemon.start_background(dcfg) == 0
    assert "已后台启动（PID 123）" in capsys.readouterr().out


def test_start_background_waits_for_pid(dcfg, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: None)
    pids = iter([None, 123])
    monkeypatch.setattr(daemon, "read_pid", lambda cfg: next(pids))
    monkeypatch.setattr(daemon.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(daemon.subprocess, "Popen", lambda *a, **k: FakePopen())
    assert daemon.start_background(dcfg) == 0
    assert "已后台启动（PID 123）" in capsys.readouterr().out


def test_stop_background_not_running(dcfg, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: None)
    assert daemon.stop_background(dcfg) == 1
    assert "未运行" in capsys.readouterr().out


def test_stop_background_process_gone(dcfg, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: 42)

    def boom(pid, sig):
        raise ProcessLookupError

    monkeypatch.setattr(daemon.os, "kill", boom)
    assert daemon.stop_background(dcfg) == 0
    assert "已停止" in capsys.readouterr().out


def test_stop_background_normal(dcfg, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: 42)
    kills = []
    monkeypatch.setattr(daemon.os, "kill", lambda pid, sig: kills.append(sig))
    monkeypatch.setattr(daemon, "is_alive", lambda pid: False)
    assert daemon.stop_background(dcfg) == 0
    assert kills == [signal.SIGTERM]
    assert "已停止" in capsys.readouterr().out


def test_stop_background_force_kill(dcfg, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: 42)
    monkeypatch.setattr(daemon, "STOP_TIMEOUT", 0)
    monkeypatch.setattr(daemon.time, "sleep", lambda seconds: None)
    kills = []
    monkeypatch.setattr(daemon.os, "kill", lambda pid, sig: kills.append(sig))
    calls = iter([True, False, False])
    monkeypatch.setattr(daemon, "is_alive", lambda pid: next(calls))
    assert daemon.stop_background(dcfg) == 0
    assert kills == [signal.SIGTERM, signal.SIGKILL]
    assert "强制结束" in capsys.readouterr().out


def test_stop_background_failure(dcfg, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: 42)
    monkeypatch.setattr(daemon, "STOP_TIMEOUT", 0)
    monkeypatch.setattr(daemon.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(daemon.os, "kill", lambda pid, sig: None)
    monkeypatch.setattr(daemon, "is_alive", lambda pid: True)
    assert daemon.stop_background(dcfg) == 1
    assert "停止失败" in capsys.readouterr().out


def test_stop_background_waits_until_exit(dcfg, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: 42)
    monkeypatch.setattr(daemon, "STOP_TIMEOUT", 10)
    monkeypatch.setattr(daemon.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(daemon.os, "kill", lambda pid, sig: None)
    calls = iter([True, False, False, False])
    monkeypatch.setattr(daemon, "is_alive", lambda pid: next(calls))
    assert daemon.stop_background(dcfg) == 0
    assert "已停止" in capsys.readouterr().out


def test_stop_background_force_kill_process_gone(dcfg, monkeypatch, capsys):
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: 42)
    monkeypatch.setattr(daemon, "STOP_TIMEOUT", 0)
    monkeypatch.setattr(daemon.time, "sleep", lambda seconds: None)
    kills = []

    def kill(pid, sig):
        kills.append(sig)
        if sig == signal.SIGKILL:
            raise ProcessLookupError

    monkeypatch.setattr(daemon.os, "kill", kill)
    calls = iter([True, False, False])
    monkeypatch.setattr(daemon, "is_alive", lambda pid: next(calls))
    assert daemon.stop_background(dcfg) == 0
    assert kills == [signal.SIGTERM, signal.SIGKILL]


def test_restart_background(dcfg, monkeypatch):
    calls = []
    monkeypatch.setattr(daemon, "start_background", lambda cfg: calls.append("start") or 0)

    monkeypatch.setattr(daemon, "running_pid", lambda cfg: None)
    assert daemon.restart_background(dcfg) == 0
    assert calls == ["start"]

    calls.clear()
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: 5)
    monkeypatch.setattr(daemon, "stop_background", lambda cfg: 0)
    assert daemon.restart_background(dcfg) == 0
    assert calls == ["start"]

    calls.clear()
    monkeypatch.setattr(daemon, "stop_background", lambda cfg: 1)
    assert daemon.restart_background(dcfg) == 1
    assert calls == []


def test_clean_stale(dcfg, monkeypatch):
    daemon._write_pid(dcfg, 42)
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: None)
    daemon._clean_stale(dcfg)
    assert not daemon.pid_path(dcfg).exists()

    daemon._write_pid(dcfg, 42)
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: 42)
    daemon._clean_stale(dcfg)
    assert daemon.pid_path(dcfg).exists()


def test_clean_stale_unlink_error(dcfg, monkeypatch):
    daemon._write_pid(dcfg, 42)
    monkeypatch.setattr(daemon, "running_pid", lambda cfg: None)

    def boom(self, *args, **kwargs):
        raise OSError("denied")

    monkeypatch.setattr(Path, "unlink", boom)
    daemon._clean_stale(dcfg)


def test_print_log_tail(tmp_path, capsys):
    path = tmp_path / "weagent.log"
    path.write_text("\n".join(f"line{i}" for i in range(20)) + "\n", encoding="utf-8")
    daemon._print_log_tail(path)
    out = capsys.readouterr().out
    assert "line19" in out
    assert "line4" not in out
    assert "  line5" in out

    daemon._print_log_tail(tmp_path / "missing.log")
