"""CCSessionManager 的命令路由与单轮执行。"""

from __future__ import annotations

import asyncio
import json
import signal
from unittest.mock import AsyncMock, Mock

import pytest

import cc as cc_mod
from cc import (
    CCSession,
    CCSessionManager,
    _BUSY_REPLY,
    _ENTERED_REPLY,
    _NO_SESSION_REPLY,
)


@pytest.fixture
def manager(make_config):
    return CCSessionManager(make_config())


def new_session(key="wxid_a"):
    return CCSession(key=key, chat_id=key, uuid="uuid", created_at=0.0, last_active=0.0)


async def test_handle_empty_text(manager, make_request):
    assert await manager.handle(make_request("")) is None


async def test_handle_ccd_disabled(make_config, make_request):
    manager = CCSessionManager(make_config(cc_enabled=False))
    assert await manager.handle(make_request("/ccd")) == "CC 功能已禁用。"


async def test_handle_cc_disabled(make_config, make_request):
    manager = CCSessionManager(make_config(cc_enabled=False))
    assert await manager.handle(make_request("/cc hi")) == "CC 功能已禁用。"


async def test_handle_scope_error(make_config, make_request):
    manager = CCSessionManager(
        make_config(cc_workdir=cc_mod.Path("/definitely-not-here-xyz"))
    )
    assert "工作目录不存在" in await manager.handle(make_request("/cc hi"))
    assert "工作目录不存在" in await manager.handle(make_request("/ccd"))


async def test_handle_ccd_without_session(manager, make_request):
    assert await manager.handle(make_request("/ccd")) == _NO_SESSION_REPLY


async def test_handle_ccd_ends_session(manager, make_request):
    manager._sessions["wxid_a"] = new_session()
    assert await manager.handle(make_request("/ccd")) == "已结束 CC 会话。"
    assert manager._sessions == {}


async def test_handle_cc_enter_mode(manager, make_request):
    assert await manager.handle(make_request("/cc")) == _ENTERED_REPLY
    assert "wxid_a" in manager._sessions


async def test_handle_cc_success(manager, make_request):
    async def fake_run(session, prompt):
        assert prompt == "do it"
        session.last_ok = True
        return "ok"

    manager._run_turn = fake_run
    assert await manager.handle(make_request("/cc do it")) == "ok"
    assert "wxid_a" in manager._sessions


async def test_handle_cc_init_failure(manager, make_request):
    async def fake_run(session, prompt):
        session.last_ok = False
        return "failed"

    manager._run_turn = fake_run
    assert await manager.handle(make_request("/cc do it")) == "failed"
    assert manager._sessions == {}


async def test_handle_cc_init_failure_empty_reply(manager, make_request):
    async def fake_run(session, prompt):
        session.last_ok = False
        return ""

    manager._run_turn = fake_run
    reply = await manager.handle(make_request("/cc do it"))
    assert "CC 会话创建失败" in reply
    assert manager._sessions == {}


async def test_handle_cc_replaces_old_session(manager, make_request):
    old = new_session()
    manager._sessions["wxid_a"] = old
    manager._cancel = Mock()

    async def fake_run(session, prompt):
        session.last_ok = True
        return "ok"

    manager._run_turn = fake_run
    await manager.handle(make_request("/cc do it"))
    manager._cancel.assert_called_once_with(old)


async def test_handle_cc_session_replaced_during_run(manager, make_request):
    replacement = new_session("wxid_a")

    async def fake_run(session, prompt):
        manager._sessions["wxid_a"] = replacement
        return "partial"

    manager._run_turn = fake_run
    assert await manager.handle(make_request("/cc do it")) == "partial"
    assert manager._sessions["wxid_a"] is replacement


async def test_handle_non_command_without_session(manager, make_request):
    assert await manager.handle(make_request("hello")) is None


async def test_handle_busy_session(manager, make_request):
    session = new_session()
    session.busy = True
    manager._sessions["wxid_a"] = session
    assert await manager.handle(make_request("hello")) == _BUSY_REPLY


async def test_handle_expired_session(manager, make_request, monkeypatch):
    manager._sessions["wxid_a"] = new_session()
    monkeypatch.setattr(manager, "_expired", lambda _session: True)
    reply = await manager.handle(make_request("hello"))
    assert "超时" in reply
    assert manager._sessions == {}


async def test_handle_continuation(manager, make_request):
    manager._config.cc_idle_timeout = 0
    manager._sessions["wxid_a"] = new_session()

    async def fake_run(session, prompt):
        session.last_ok = True
        return f"echo:{prompt}"

    manager._run_turn = fake_run
    assert await manager.handle(make_request("hello")) == "echo:hello"


class FakeProc:
    def __init__(self, stdout=b"", stderr=b"", returncode=0, on_communicate=None):
        self.pid = 1234
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.on_communicate = on_communicate
        self.cancelled = False

    async def communicate(self, input=None):
        if self.cancelled:
            raise asyncio.CancelledError
        if self.on_communicate:
            self.on_communicate()
        return self.stdout, self.stderr

    async def wait(self):
        return self.returncode


async def test_run_turn_missing_cli(manager):
    manager._cli_path = lambda: None
    session = new_session()
    reply = await manager._run_turn(session, "hi")
    assert "未找到本地 Claude CLI" in reply
    assert session.busy is False


async def test_run_turn_spawn_oserror(manager, monkeypatch):
    manager._cli_path = lambda: "claude"
    monkeypatch.setattr(
        cc_mod.asyncio,
        "create_subprocess_exec",
        AsyncMock(side_effect=OSError("nope")),
    )
    session = new_session()
    reply = await manager._run_turn(session, "hi")
    assert "启动 Claude CLI 失败" in reply


async def test_run_turn_success(manager, monkeypatch):
    manager._cli_path = lambda: "claude"
    proc = FakeProc(stdout=json.dumps({"result": "ok"}).encode())
    monkeypatch.setattr(
        cc_mod.asyncio, "create_subprocess_exec", AsyncMock(return_value=proc)
    )
    session = new_session()
    reply = await manager._run_turn(session, "hi")
    assert reply == "ok"
    assert session.busy is False
    assert session.last_ok is True


async def test_run_turn_with_timeout_timer(manager, monkeypatch):
    manager._config.cc_timeout = 1
    manager._cli_path = lambda: "claude"
    proc = FakeProc(stdout=json.dumps({"result": "ok"}).encode())
    monkeypatch.setattr(
        cc_mod.asyncio, "create_subprocess_exec", AsyncMock(return_value=proc)
    )
    session = new_session()
    assert await manager._run_turn(session, "hi") == "ok"


async def test_run_turn_cancelled_during_communicate(manager, monkeypatch):
    manager._cli_path = lambda: "claude"
    proc = FakeProc()
    proc.cancelled = True
    monkeypatch.setattr(
        cc_mod.asyncio, "create_subprocess_exec", AsyncMock(return_value=proc)
    )
    signals = []
    monkeypatch.setattr(manager, "_signal", lambda p, s: signals.append(s))

    session = new_session()
    with pytest.raises(asyncio.CancelledError):
        await manager._run_turn(session, "hi")
    assert signals == [signal.SIGTERM]
    assert session.busy is False


async def test_run_turn_cancelled_after_communicate(manager, monkeypatch):
    manager._cli_path = lambda: "claude"
    session = new_session()

    def mark_cancelled():
        session.cancelled = True

    proc = FakeProc(on_communicate=mark_cancelled)
    monkeypatch.setattr(
        cc_mod.asyncio, "create_subprocess_exec", AsyncMock(return_value=proc)
    )
    assert await manager._run_turn(session, "hi") == ""
    assert session.busy is False


async def test_run_turn_cancelled_while_waiting_for_slot(manager):
    session = new_session()

    class CancelledSemaphore:
        async def __aenter__(self):
            session.cancelled = True
            return self

        async def __aexit__(self, *args):
            return False

    manager._semaphore = CancelledSemaphore()
    assert await manager._run_turn(session, "hi") == ""
    assert session.busy is False
