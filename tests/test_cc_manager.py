"""CCSessionManager 的命令路由与单轮执行。"""

from __future__ import annotations

import asyncio
import json
import signal
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

import cc as cc_mod
from cc import (
    CCSession,
    CCSessionManager,
    _BUSY_REPLY,
    _ENTERED_REPLY,
    _NO_SESSION_REPLY,
    _NO_SUSPENDED_REPLY,
)


@pytest.fixture
def manager(make_config):
    return CCSessionManager(make_config())


def new_session(key="wxid_a"):
    return CCSession(key=key, chat_id=key, uuid="uuid", created_at=0.0, last_active=0.0)


def created_session(key="wxid_a", uuid="uuid", first_prompt="q1"):
    session = new_session(key)
    session.uuid = uuid
    session.session_created = True
    session.last_ok = True
    session.first_prompt = first_prompt
    session.started_at = "2026-11-26T00:00:00+00:00"
    return session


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


# ── 挂起会话查询与恢复（/q、/r） ──


async def test_handle_q_without_suspended(manager, make_request):
    assert await manager.handle(make_request("/q")) == _NO_SUSPENDED_REPLY


async def test_handle_q_and_r_disabled(make_config, make_request):
    manager = CCSessionManager(make_config(cc_enabled=False))
    assert await manager.handle(make_request("/q")) == "CC 功能已禁用。"
    assert await manager.handle(make_request("/r")) == "CC 功能已禁用。"


async def test_handle_q_and_r_scope_error(make_config, make_request):
    manager = CCSessionManager(
        make_config(cc_workdir=Path("/definitely-not-here-xyz"))
    )
    assert "工作目录不存在" in await manager.handle(make_request("/q"))
    assert "工作目录不存在" in await manager.handle(make_request("/r"))


async def test_end_suspends_and_q_lists(manager, make_request):
    manager._sessions["wxid_a"] = created_session(
        first_prompt="第一次提问\n第二行"
    )
    assert await manager.handle(make_request("/ccd")) == "已结束 CC 会话。"

    reply = await manager.handle(make_request("/q"))
    assert reply.splitlines() == [
        "挂起的会话（发送 /r <序号> 恢复，默认最近一次）：",
        "1. 第一次提问 第二行",
    ]


async def test_end_uncreated_session_not_suspended(manager, make_request):
    manager._sessions["wxid_a"] = new_session()
    await manager.handle(make_request("/ccd"))
    assert await manager.handle(make_request("/q")) == _NO_SUSPENDED_REPLY


def test_suspend_skips_uncreated_sessions(manager):
    session = new_session()
    manager._suspend(session)
    assert manager._suspended.list("wxid_a") == []

    session.session_created = True
    session.uuid = ""
    manager._suspend(session)
    assert manager._suspended.list("wxid_a") == []


async def test_restore_default_latest(manager, make_request):
    manager._suspended.add("wxid_a", uuid="u1", first_prompt="q1", created_at="t1")
    manager._suspended.add("wxid_a", uuid="u2", first_prompt="q2", created_at="t2")

    reply = await manager.handle(make_request("/r"))
    assert reply.splitlines() == [
        "已恢复会话 #1：q2",
        "发送消息继续对话，/ccd 结束。",
    ]
    session = manager._sessions["wxid_a"]
    assert session.uuid == "u2"
    assert session.session_created is True
    assert session.first_prompt == "q2"
    assert session.started_at == "t2"
    # 恢复后该记录从挂起列表移除
    assert [item["uuid"] for item in manager._suspended.list("wxid_a")] == ["u1"]

    # 恢复后普通消息直接续接对应 Claude 会话
    async def fake_run(session_, prompt):
        assert session_ is session
        assert prompt == "继续"
        session_.last_ok = True
        return "ok"

    manager._run_turn = fake_run
    assert await manager.handle(make_request("继续")) == "ok"


async def test_restore_with_index(manager, make_request):
    manager._suspended.add("wxid_a", uuid="u1", first_prompt="q1")
    manager._suspended.add("wxid_a", uuid="u2", first_prompt="q2")

    reply = await manager.handle(make_request("/r 2"))
    assert "已恢复会话 #2：q1" in reply
    assert manager._sessions["wxid_a"].uuid == "u1"


async def test_restore_invalid_arguments(manager, make_request):
    manager._suspended.add("wxid_a", uuid="u1", first_prompt="q1")

    for argument in ("0", "9", "abc", "-1"):
        reply = await manager.handle(make_request(f"/r {argument}"))
        assert "序号无效" in reply

    assert "wxid_a" not in manager._sessions
    assert [item["uuid"] for item in manager._suspended.list("wxid_a")] == ["u1"]


async def test_restore_without_suspended(manager, make_request):
    assert await manager.handle(make_request("/r 1")) == _NO_SUSPENDED_REPLY


async def test_restore_preserves_existing_active_session(manager, make_request):
    active = created_session(uuid="u-active", first_prompt="当前会话")
    manager._sessions["wxid_a"] = active
    manager._cancel = Mock()
    manager._suspended.add("wxid_a", uuid="u-old", first_prompt="旧会话")

    reply = await manager.handle(make_request("/r"))
    assert "已恢复会话 #1：旧会话" in reply
    manager._cancel.assert_called_once_with(active)
    assert manager._sessions["wxid_a"].uuid == "u-old"

    listed = manager._suspended.list("wxid_a")
    assert [item["uuid"] for item in listed] == ["u-active"]
    assert listed[0]["first_prompt"] == "当前会话"


async def test_restore_record_without_uuid(make_config, make_request):
    path = make_config().cc_sessions_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"wxid_a": [{"first_prompt": "坏记录"}]}), encoding="utf-8"
    )
    manager = CCSessionManager(make_config())

    assert (
        await manager.handle(make_request("/r"))
        == "该会话记录缺少 uuid，无法恢复。"
    )


async def test_restore_then_end_keeps_original_created_at(manager, make_request):
    manager._suspended.add(
        "wxid_a", uuid="u1", first_prompt="q1", created_at="t1"
    )
    await manager.handle(make_request("/r"))
    assert manager._suspended.list("wxid_a") == []

    await manager.handle(make_request("/ccd"))
    records = manager._suspended.list("wxid_a")
    assert [item["uuid"] for item in records] == ["u1"]
    assert records[0]["created_at"] == "t1"


async def test_cc_replacement_suspends_old_session(manager, make_request):
    old = created_session(uuid="u-old", first_prompt="旧会话")
    manager._sessions["wxid_a"] = old
    manager._cancel = Mock()

    async def fake_run(session, prompt):
        session.session_created = True
        session.last_ok = True
        return "ok"

    manager._run_turn = fake_run
    assert await manager.handle(make_request("/cc 新问题")) == "ok"

    manager._cancel.assert_called_once_with(old)
    assert [item["uuid"] for item in manager._suspended.list("wxid_a")] == [
        "u-old"
    ]


async def test_cc_init_failure_not_suspended(manager, make_request):
    async def fake_run(session, prompt):
        session.session_created = True
        session.last_ok = False
        return "failed"

    manager._run_turn = fake_run
    assert await manager.handle(make_request("/cc 失败")) == "failed"
    assert manager._suspended.list("wxid_a") == []


async def test_expired_session_is_suspended(manager, make_request, monkeypatch):
    session = created_session(uuid="u1", first_prompt="q1")
    manager._sessions["wxid_a"] = session
    monkeypatch.setattr(manager, "_expired", lambda _session: True)

    reply = await manager.handle(make_request("hello"))
    assert "超时" in reply
    assert [item["uuid"] for item in manager._suspended.list("wxid_a")] == ["u1"]


async def test_first_message_becomes_first_prompt(manager, make_request):
    assert await manager.handle(make_request("/cc")) == _ENTERED_REPLY

    async def fake_run(session, prompt):
        session.session_created = True
        session.last_ok = True
        return "ok"

    manager._run_turn = fake_run
    await manager.handle(make_request("第一个问题"))
    await manager.handle(make_request("/ccd"))

    records = manager._suspended.list("wxid_a")
    assert [item["first_prompt"] for item in records] == ["第一个问题"]


def test_abort_all_suspends_created_sessions(manager, monkeypatch):
    monkeypatch.setattr(manager, "_signal", lambda proc, sig: None)
    session = created_session(uuid="u1", first_prompt="q1")
    session.proc = None
    manager._sessions = {"wxid_a": session}

    manager.abort_all()
    assert [item["uuid"] for item in manager._suspended.list("wxid_a")] == ["u1"]
    assert manager._sessions == {}


async def test_suspended_sessions_persist_across_managers(make_config, make_request):
    first = CCSessionManager(make_config())
    first._suspended.add("wxid_a", uuid="u1", first_prompt="旧对话")

    # 新实例（相当于 Bot 重启）从同一文件读取
    second = CCSessionManager(make_config())
    reply = await second.handle(make_request("/q"))
    assert "1. 旧对话" in reply

    assert "已恢复会话 #1：旧对话" in await second.handle(make_request("/r"))
    assert second._sessions["wxid_a"].uuid == "u1"


def test_summarize(manager):
    assert manager._summarize("a\n b   c") == "a b c"
    assert manager._summarize("") == "（无首次提问）"
    assert manager._summarize(None) == "（无首次提问）"
    assert manager._summarize("x" * 80) == "x" * 60 + "…"
    assert manager._summarize("x" * 80).endswith("…")
    assert len(manager._summarize("x" * 80)) == 61


# ── 指定工作目录（/path） ──


def test_split_path_command(manager):
    assert manager._split_path_command("/a/b, 问题") == ("/a/b", "问题")
    assert manager._split_path_command("/a/b，问题") == ("/a/b", "问题")
    assert manager._split_path_command("/a/b") == ("/a/b", "")
    assert manager._split_path_command(" /a/b , a, b ") == ("/a/b", "a, b")
    assert manager._split_path_command("") == ("", "")


async def test_path_starts_session_in_directory(manager, make_request, tmp_path):
    workdir = tmp_path / "proj"
    workdir.mkdir()

    async def fake_run(session, prompt):
        assert prompt == "看一下"
        assert session.workdir == str(workdir.resolve())
        session.session_created = True
        session.last_ok = True
        return "ok"

    manager._run_turn = fake_run
    reply = await manager.handle(make_request(f"/path {workdir}, 看一下"))
    assert reply == "ok"
    assert manager._sessions["wxid_a"].workdir == str(workdir.resolve())


async def test_path_supports_chinese_comma(manager, make_request, tmp_path):
    workdir = tmp_path / "proj"
    workdir.mkdir()

    async def fake_run(session, prompt):
        assert prompt == "第一行, 第二行"
        session.session_created = True
        session.last_ok = True
        return "ok"

    manager._run_turn = fake_run
    reply = await manager.handle(
        make_request(f"/path {workdir}， 第一行, 第二行")
    )
    assert reply == "ok"


async def test_path_without_prompt_enters_mode(manager, make_request, tmp_path):
    workdir = tmp_path / "proj"
    workdir.mkdir()

    reply = await manager.handle(make_request(f"/path {workdir}"))
    assert "已进入 CC 模式（工作目录：" in reply
    assert str(workdir.resolve()) in reply

    session = manager._sessions["wxid_a"]
    assert session.workdir == str(workdir.resolve())
    assert session.first_prompt == ""


async def test_path_relative_to_cc_workdir(manager, make_request, tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()

    async def fake_run(session, prompt):
        session.session_created = True
        session.last_ok = True
        return "ok"

    manager._run_turn = fake_run
    assert await manager.handle(make_request("/path sub, 问题")) == "ok"
    assert manager._sessions["wxid_a"].workdir == str(sub.resolve())


async def test_path_empty_returns_usage(manager, make_request):
    assert "用法" in await manager.handle(make_request("/path"))
    assert "用法" in await manager.handle(make_request("/path , 问题"))
    assert "wxid_a" not in manager._sessions


async def test_path_missing_directory(manager, make_request, tmp_path):
    missing = tmp_path / "missing"

    reply = await manager.handle(make_request(f"/path {missing}, 问题"))
    assert "工作目录不存在" in reply
    assert "用法" in reply
    assert "wxid_a" not in manager._sessions


async def test_path_not_a_directory(manager, make_request, tmp_path):
    file = tmp_path / "file.txt"
    file.write_text("x", encoding="utf-8")

    reply = await manager.handle(make_request(f"/path {file}, 问题"))
    assert "不是目录" in reply
    assert "wxid_a" not in manager._sessions


async def test_path_resolution_error(manager, make_request, monkeypatch):
    def boom(self, *args, **kwargs):
        raise OSError("bad path")

    monkeypatch.setattr(Path, "resolve", boom)
    reply = await manager.handle(make_request("/path /tmp, q"))
    assert "无法解析路径" in reply
    assert "wxid_a" not in manager._sessions


async def test_path_disabled_and_scope(make_config, make_request):
    manager = CCSessionManager(make_config(cc_enabled=False))
    assert (
        await manager.handle(make_request("/path /tmp, q"))
        == "CC 功能已禁用。"
    )

    manager = CCSessionManager(
        make_config(cc_workdir=Path("/definitely-not-here-xyz"))
    )
    assert "CC 工作目录不存在" in await manager.handle(
        make_request("/path /tmp, q")
    )


async def test_path_replaces_active_session(manager, make_request, tmp_path):
    old = created_session(uuid="u-old", first_prompt="旧会话")
    manager._sessions["wxid_a"] = old
    manager._cancel = Mock()

    workdir = tmp_path / "proj"
    workdir.mkdir()

    async def fake_run(session, prompt):
        session.session_created = True
        session.last_ok = True
        return "ok"

    manager._run_turn = fake_run
    assert await manager.handle(make_request(f"/path {workdir}, 新问题")) == "ok"

    manager._cancel.assert_called_once_with(old)
    assert [item["uuid"] for item in manager._suspended.list("wxid_a")] == [
        "u-old"
    ]


async def test_path_session_restores_workdir(manager, make_request, tmp_path):
    workdir = tmp_path / "proj"
    workdir.mkdir()

    async def fake_run(session, prompt):
        session.session_created = True
        session.last_ok = True
        return "ok"

    manager._run_turn = fake_run
    await manager.handle(make_request(f"/path {workdir}, 问题"))
    await manager.handle(make_request("/ccd"))

    records = manager._suspended.list("wxid_a")
    assert records[0]["workdir"] == str(workdir.resolve())

    await manager.handle(make_request("/r"))
    assert manager._sessions["wxid_a"].workdir == str(workdir.resolve())


async def test_restore_missing_workdir_keeps_record(
    make_config, make_request, tmp_path
):
    cfg = make_config()
    missing = tmp_path / "gone"
    cfg.cc_sessions_file.parent.mkdir(parents=True, exist_ok=True)
    cfg.cc_sessions_file.write_text(
        json.dumps(
            {
                "wxid_a": [
                    {
                        "uuid": "u1",
                        "first_prompt": "q1",
                        "workdir": str(missing),
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    manager = CCSessionManager(cfg)

    reply = await manager.handle(make_request("/r"))
    assert "工作目录不存在" in reply
    assert "该会话无法恢复" in reply
    assert "wxid_a" not in manager._sessions
    assert [item["uuid"] for item in manager._suspended.list("wxid_a")] == ["u1"]


async def test_restore_legacy_record_uses_config_workdir(manager, make_request):
    # 旧记录没有 workdir 字段，回退到配置的工作目录
    manager._suspended.add("wxid_a", uuid="u1", first_prompt="q1")

    await manager.handle(make_request("/r"))
    assert manager._sessions["wxid_a"].workdir == str(
        manager._config.cc_workdir
    )


async def test_run_turn_uses_session_workdir(manager, monkeypatch, tmp_path):
    workdir = tmp_path / "proj"
    workdir.mkdir()
    manager._cli_path = lambda: "claude"
    proc = FakeProc(stdout=json.dumps({"result": "ok"}).encode())
    exec_mock = AsyncMock(return_value=proc)
    monkeypatch.setattr(
        cc_mod.asyncio, "create_subprocess_exec", exec_mock
    )

    session = new_session()
    session.workdir = str(workdir)
    assert await manager._run_turn(session, "hi") == "ok"
    assert exec_mock.call_args.kwargs["cwd"] == str(workdir)


async def test_run_turn_default_workdir(manager, monkeypatch):
    manager._cli_path = lambda: "claude"
    proc = FakeProc(stdout=json.dumps({"result": "ok"}).encode())
    exec_mock = AsyncMock(return_value=proc)
    monkeypatch.setattr(
        cc_mod.asyncio, "create_subprocess_exec", exec_mock
    )

    session = new_session()  # workdir 为空，使用配置目录
    assert await manager._run_turn(session, "hi") == "ok"
    assert exec_mock.call_args.kwargs["cwd"] == str(
        manager._config.cc_workdir
    )
