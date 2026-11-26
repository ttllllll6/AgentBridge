"""gitinfo.py 的提交信息读取。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import gitinfo


def test_last_commit_success(monkeypatch, tmp_path):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return SimpleNamespace(stdout="2026-01-02 03:04:05\x00  fix   the bug \n")

    monkeypatch.setattr(gitinfo.subprocess, "run", fake_run)
    when, subject = gitinfo.last_commit(tmp_path)
    assert when == "2026-01-02 03:04:05"
    assert subject == "fix the bug"
    assert calls[0][0][0] == "git"


def test_last_commit_truncates_long_subject(monkeypatch, tmp_path):
    monkeypatch.setattr(
        gitinfo.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(stdout="t\x00" + "a" * 200),
    )
    _, subject = gitinfo.last_commit(tmp_path)
    assert len(subject) == gitinfo._MAX_MESSAGE_CHARS
    assert subject.endswith("…")


def test_last_commit_empty_output(monkeypatch, tmp_path):
    monkeypatch.setattr(
        gitinfo.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="  \n")
    )
    assert gitinfo.last_commit(tmp_path) == ("", "")


def test_last_commit_oserror(monkeypatch, tmp_path):
    def boom(*args, **kwargs):
        raise OSError("no git")

    monkeypatch.setattr(gitinfo.subprocess, "run", boom)
    assert gitinfo.last_commit(tmp_path) == ("", "")


def test_last_commit_subprocess_error(monkeypatch, tmp_path):
    def boom(*args, **kwargs):
        raise subprocess.CalledProcessError(1, ["git"])

    monkeypatch.setattr(gitinfo.subprocess, "run", boom)
    assert gitinfo.last_commit(tmp_path) == ("", "")
