"""CCSessionManager 的纯函数、参数构造与结果解析。"""

from __future__ import annotations

import asyncio
import json
import os
import signal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import cc as cc_mod
from cc import CCSession, CCSessionManager


@pytest.fixture
def manager(make_config):
    return CCSessionManager(make_config())


@pytest.fixture
def session():
    return CCSession(
        key="wxid_a", chat_id="wxid_a", uuid="uuid-1", created_at=0.0, last_active=0.0
    )


class FakeProc:
    def __init__(self, returncode=0, pid=1234):
        self.returncode = returncode
        self.pid = pid


def test_session_key(manager, make_request):
    assert manager._session_key(make_request("x")) == "wxid_a"
    group = make_request("x", conversation_id="g1", sender_id="u1", group_id="g1")
    assert manager._session_key(group) == "g1:u1"
    group_no_sender = make_request("x", conversation_id="g1", group_id="g1")
    assert manager._session_key(group_no_sender) == "g1:"


def test_scope_error_workdir_missing(make_config, make_request):
    manager = CCSessionManager(
        make_config(cc_workdir=Path("/definitely-not-here-xyz"))
    )
    assert "工作目录不存在" in manager._scope_error(make_request("/cc"))


def test_scope_error_group_disabled(manager, make_request):
    request = make_request("/cc", group_id="g1", sender_id="u1")
    assert "群聊" in manager._scope_error(request)


def test_scope_error_allowlist(make_config, make_request):
    manager = CCSessionManager(make_config(cc_allowed_users=("allowed",)))
    denied = manager._scope_error(
        make_request("/cc", conversation_id="other", sender_id="other")
    )
    assert "无权使用" in denied
    assert "cc.allowed_users" in denied

    allowed = make_request("/cc", sender_id="allowed")
    assert manager._scope_error(allowed) is None


def test_scope_error_allowlist_uses_conversation_for_dm(make_config, make_request):
    manager = CCSessionManager(make_config(cc_allowed_users=("wxid_a",)))
    assert manager._scope_error(make_request("/cc")) is None


def test_scope_error_group_allowed(make_config, make_request):
    manager = CCSessionManager(make_config(cc_allow_groups=True))
    assert manager._scope_error(make_request("/cc", group_id="g1")) is None


def test_expired(manager, session, monkeypatch):
    manager._config.cc_idle_timeout = 0
    assert manager._expired(session) is False

    manager._config.cc_idle_timeout = 10
    session.busy = True
    assert manager._expired(session) is False

    session.busy = False
    session.last_active = 0.0
    monkeypatch.setattr(cc_mod.time, "monotonic", lambda: 100.0)
    assert manager._expired(session) is True
    session.last_active = 95.0
    assert manager._expired(session) is False


def test_resolve_settings_explicit(make_config, tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text("{}", encoding="utf-8")
    manager = CCSessionManager(make_config(cc_settings=str(settings)))
    assert manager._settings_path == settings

    manager = CCSessionManager(make_config(cc_settings=str(tmp_path / "no.json")))
    assert manager._settings_path is None


def test_resolve_settings_from_env(make_config, tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    settings = tmp_path / "settings.json"
    settings.write_text("{}", encoding="utf-8")
    assert CCSessionManager(make_config())._settings_path == settings
    settings.unlink()
    assert CCSessionManager(make_config())._settings_path is None


def test_cli_path_absolute(make_config, tmp_path):
    exe = tmp_path / "claude"
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    exe.chmod(0o755)
    manager = CCSessionManager(make_config(cc_cli=str(exe)))
    assert manager._cli_path() == str(exe)

    plain = tmp_path / "plain"
    plain.write_text("x", encoding="utf-8")
    plain.chmod(0o644)
    manager = CCSessionManager(make_config(cc_cli=str(plain)))
    assert manager._cli_path() is None

    manager = CCSessionManager(make_config(cc_cli=str(tmp_path / "missing")))
    assert manager._cli_path() is None
    manager = CCSessionManager(make_config(cc_cli=""))
    assert manager._cli_path() is None


def test_cli_path_from_path(make_config, monkeypatch):
    manager = CCSessionManager(make_config(cc_cli="mycli"))
    monkeypatch.setattr(cc_mod.shutil, "which", lambda name: "/usr/bin/mycli")
    assert manager._cli_path() == "/usr/bin/mycli"
    monkeypatch.setattr(cc_mod.shutil, "which", lambda name: None)
    assert manager._cli_path() is None


def test_build_argv_first_turn(make_config, tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text("{}", encoding="utf-8")
    manager = CCSessionManager(
        make_config(
            cc_model=" m ",
            cc_max_budget_usd=10,
            cc_system_prompt="sys",
            cc_extra_args=("--extra",),
            cc_settings=str(settings),
        )
    )
    session = CCSession("k", "c", "uuid-1", 0.0, 0.0)
    argv = manager._build_argv("claude", session)
    assert argv == [
        "claude",
        "-p",
        "--output-format",
        "json",
        "--permission-mode",
        "acceptEdits",
        "--restricted",
        "--model",
        "m",
        "--max-budget-usd",
        "10",
        "--settings",
        str(settings),
        "--session-id",
        "uuid-1",
        "--append-system-prompt",
        "sys",
        "--extra",
    ]


def test_build_argv_resume_and_no_optional_flags(make_config):
    manager = CCSessionManager(
        make_config(
            cc_restricted=False,
            cc_max_budget_usd=0,
            cc_system_prompt="",
            cc_settings="",
        )
    )
    manager._settings_path = None
    session = CCSession("k", "c", "uuid-1", 0.0, 0.0, session_created=True)
    argv = manager._build_argv("claude", session)
    assert "--restricted" not in argv
    assert "--model" not in argv
    assert "--max-budget-usd" not in argv
    assert "--settings" not in argv
    assert "--append-system-prompt" not in argv
    assert argv[-2:] == ["--resume", "uuid-1"]


def test_build_argv_settings_without_restricted(make_config, tmp_path):
    settings = tmp_path / "settings.json"
    settings.write_text("{}", encoding="utf-8")
    manager = CCSessionManager(
        make_config(cc_restricted=False, cc_settings=str(settings))
    )
    session = CCSession("k", "c", "uuid-1", 0.0, 0.0)
    argv = manager._build_argv("claude", session)
    assert "--settings" in argv


def test_truncate(make_config):
    manager = CCSessionManager(make_config(cc_max_output_chars=5))
    assert manager._truncate("abc") == "abc"
    assert manager._truncate("  abc  ") == "abc"
    assert manager._truncate("abcdef") == "abcde\n…（已截断）"
    assert manager._truncate("abcdef", limit=2) == "ab\n…（已截断）"
    assert manager._truncate("abcdef", limit=0) == "a\n…（已截断）"


def test_parse_json():
    parse = CCSessionManager._parse_json
    assert parse("") is None
    assert parse('{"a": 1}') == {"a": 1}
    assert parse('prefix {"a": 1} suffix') == {"a": 1}
    assert parse("not json") is None
    assert parse("x {bad} y") is None


def make_proc(returncode=0):
    return SimpleNamespace(returncode=returncode, pid=1234)


def test_format_result_success(manager, session):
    stdout = json.dumps(
        {"result": "hello", "session_id": "cli-session", "total_cost_usd": 0.1}
    ).encode()
    reply = manager._format_result(session, make_proc(0), stdout, b"")
    assert reply == "hello"
    assert session.uuid == "cli-session"
    assert session.session_created is True
    assert session.last_ok is True


def test_format_result_non_string_result(manager, session):
    stdout = json.dumps({"result": {"a": 1}}).encode()
    assert manager._format_result(session, make_proc(0), stdout, b"") == '{"a": 1}'


def test_format_result_plain_output(manager, session):
    assert manager._format_result(session, make_proc(0), b"plain", b"") == "plain"
    assert session.last_ok is True


def test_format_result_empty_output(manager, session):
    reply = manager._format_result(session, make_proc(0), b"", b"")
    assert reply == "（Claude 没有返回内容）"


def test_format_result_strips_ansi(manager, session):
    reply = manager._format_result(session, make_proc(0), b"\x1b[31mred\x1b[0m", b"")
    assert reply == "red"


def test_format_result_error_plain(manager, session):
    reply = manager._format_result(session, make_proc(1), b"boom", b"")
    assert reply == "⚠️ Claude 调用失败：boom"


def test_format_result_budget(manager, session):
    stdout = json.dumps(
        {
            "is_error": True,
            "subtype": "error_max_budget_usd",
            "errors": ["Reached maximum budget ($1)"],
        }
    ).encode()
    reply = manager._format_result(session, make_proc(1), stdout, b"")
    assert "本轮预算已用尽（上限 $10）" in reply
    assert "cc.max_budget_usd" in reply


def test_format_result_errors_list(manager, session):
    stdout = json.dumps({"is_error": True, "errors": ["e1", "e2"]}).encode()
    reply = manager._format_result(session, make_proc(1), stdout, b"")
    assert reply.endswith("e1; e2")


def test_format_result_filters_benign_stderr(manager, session):
    warning = b'[claude-code:unrecognized_model] {"model": "x"}\n'
    reply = manager._format_result(
        session, make_proc(1), b'{"is_error": true}', warning
    )
    assert reply.endswith("未知错误")


def test_format_result_uses_real_stderr(manager, session):
    reply = manager._format_result(
        session, make_proc(1), b'{"is_error": true}', b"real failure"
    )
    assert reply.endswith("real failure")


def test_format_result_timeout(manager, session):
    session.timed_out = True
    reply = manager._format_result(
        session, make_proc(1), b'{"result": "x"}', b""
    )
    assert "推理超时" in reply


def test_signal_swallows_errors(monkeypatch):
    proc = make_proc()
    calls = []

    def killpg(pid, sig):
        calls.append((pid, sig))

    monkeypatch.setattr(cc_mod.os, "killpg", killpg)
    CCSessionManager._signal(proc, signal.SIGTERM)
    assert calls == [(1234, signal.SIGTERM)]

    for exc in (ProcessLookupError(), PermissionError()):
        def boom(pid, sig, exc=exc):
            raise exc

        monkeypatch.setattr(cc_mod.os, "killpg", boom)
        CCSessionManager._signal(proc, signal.SIGTERM)


def test_track_adds_and_removes(manager):
    callbacks = []

    class Task:
        def add_done_callback(self, cb):
            callbacks.append(cb)

    task = Task()
    manager._track(task)
    assert task in manager._bg_tasks
    callbacks[0](task)
    assert task not in manager._bg_tasks


async def test_timeout_proc_kills(manager, session, monkeypatch):
    manager._config.cc_timeout = 1
    signals = []
    monkeypatch.setattr(manager, "_signal", lambda p, s: signals.append(s))
    monkeypatch.setattr(cc_mod.asyncio, "sleep", AsyncMock())

    class Proc:
        pid = 1
        returncode = None

        async def wait(self):
            raise asyncio.TimeoutError

    await manager._timeout_proc(session, Proc())
    assert session.timed_out is True
    assert signals == [signal.SIGTERM, signal.SIGKILL]


async def test_timeout_proc_exit_after_term(manager, session, monkeypatch):
    signals = []
    monkeypatch.setattr(manager, "_signal", lambda p, s: signals.append(s))
    monkeypatch.setattr(cc_mod.asyncio, "sleep", AsyncMock())

    class Proc:
        pid = 1
        returncode = None

        async def wait(self):
            return 0

    await manager._timeout_proc(session, Proc())
    assert signals == [signal.SIGTERM]


async def test_timeout_proc_already_exited(manager, session, monkeypatch):
    signals = []
    monkeypatch.setattr(manager, "_signal", lambda p, s: signals.append(s))
    monkeypatch.setattr(cc_mod.asyncio, "sleep", AsyncMock())
    proc = SimpleNamespace(pid=1, returncode=0)
    await manager._timeout_proc(session, proc)
    assert session.timed_out is False
    assert signals == []


async def test_kill_later(manager, monkeypatch):
    signals = []
    monkeypatch.setattr(manager, "_signal", lambda p, s: signals.append(s))
    monkeypatch.setattr(cc_mod.asyncio, "sleep", AsyncMock())

    await manager._kill_later(SimpleNamespace(pid=1, returncode=None))
    assert signals == [signal.SIGKILL]
    signals.clear()
    await manager._kill_later(SimpleNamespace(pid=1, returncode=0))
    assert signals == []


async def test_cancel(manager, monkeypatch):
    signals = []
    monkeypatch.setattr(manager, "_signal", lambda p, s: signals.append(s))

    session = CCSession("k", "c", "u", 0, 0)
    session.proc = SimpleNamespace(pid=1, returncode=None)
    manager._cancel(session)
    assert session.cancelled is True
    assert signals == [signal.SIGTERM]
    for task in list(manager._bg_tasks):
        task.cancel()
    await asyncio.gather(*manager._bg_tasks, return_exceptions=True)

    session.proc = SimpleNamespace(pid=1, returncode=0)
    manager._cancel(session)
    assert signals == [signal.SIGTERM]

    session.proc = None
    manager._cancel(session)


def test_abort_all(manager, monkeypatch):
    signals = []
    monkeypatch.setattr(manager, "_signal", lambda p, s: signals.append(s))
    running = CCSession("a", "a", "u", 0, 0)
    running.proc = SimpleNamespace(pid=1, returncode=None)
    exited = CCSession("b", "b", "u", 0, 0)
    exited.proc = SimpleNamespace(pid=2, returncode=0)
    idle = CCSession("c", "c", "u", 0, 0)
    manager._sessions = {"a": running, "b": exited, "c": idle}

    manager.abort_all()
    assert signals == [signal.SIGKILL]
    assert running.cancelled and exited.cancelled and idle.cancelled
    assert manager._sessions == {}


async def test_shutdown(manager, monkeypatch):
    called = []
    monkeypatch.setattr(manager, "abort_all", lambda: called.append(True))

    async def bg():
        return 1

    manager._track(asyncio.create_task(bg()))
    await manager.shutdown()
    for _ in range(3):  # 让 done callback 执行
        await asyncio.sleep(0)
    assert called == [True]
    assert not manager._bg_tasks
