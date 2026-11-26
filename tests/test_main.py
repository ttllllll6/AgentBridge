"""main.py 的配置装配、生命周期与信号处理。"""

from __future__ import annotations

import asyncio
import signal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import main
from wechat_agent_sdk.api.client import SessionExpiredError

try:  # Linux 测试环境
    from asyncio.unix_events import _UnixSelectorEventLoop as LoopClass
except ImportError:  # pragma: no cover
    from asyncio import BaseEventLoop as LoopClass


@pytest.fixture
def cfg(make_config):
    return make_config()


def test_build_config(monkeypatch, cfg):
    monkeypatch.setattr(main.Config, "load", staticmethod(lambda *a, **k: cfg))
    assert main.build_config([]).command == "run"
    assert main.build_config(["status"]).command == "status"
    with pytest.raises(SystemExit):
        main.build_config(["bogus"])


async def test_run_bot_success():
    bot = SimpleNamespace(run=AsyncMock())
    await main.run_bot(bot)
    bot.run.assert_awaited_once()


async def test_run_bot_relogin_on_session_expired():
    bot = SimpleNamespace(run=AsyncMock(side_effect=[SessionExpiredError(), None]))
    await main.run_bot(bot)
    assert bot.run.await_count == 2


async def test_run_bot_retries_qr_login(monkeypatch):
    bot = SimpleNamespace(
        run=AsyncMock(side_effect=[RuntimeError("qr"), None]),
        transport=SimpleNamespace(needs_login=True),
    )
    sleep = AsyncMock()
    monkeypatch.setattr(main.asyncio, "sleep", sleep)
    await main.run_bot(bot)
    assert bot.run.await_count == 2
    sleep.assert_awaited_once()


async def test_run_bot_runtime_error_when_not_login():
    bot = SimpleNamespace(
        run=AsyncMock(side_effect=RuntimeError("boom")),
        transport=SimpleNamespace(needs_login=False),
    )
    with pytest.raises(RuntimeError):
        await main.run_bot(bot)


async def test_supervise_bot_completes():
    bot = SimpleNamespace(run=AsyncMock())
    await main.supervise(bot, asyncio.Event())


async def test_supervise_stop_event_cancels_bot():
    async def never(*args, **kwargs):
        await asyncio.Event().wait()

    bot = SimpleNamespace(run=never)
    stop_event = asyncio.Event()
    stop_event.set()
    await main.supervise(bot, stop_event)


async def test_supervise_propagates_error():
    async def boom(*args, **kwargs):
        raise ValueError("boom")

    bot = SimpleNamespace(run=boom)
    with pytest.raises(ValueError):
        await main.supervise(bot, asyncio.Event())


def test_run_wires_bot_and_signal_handler(monkeypatch, cfg):
    created = {}

    class FakeBot:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.transport = object()
            created["bot"] = self

    class FakeAgent:
        def __init__(self, config, store):
            self.config = config
            self.store = store
            self.bound = None
            self.aborts = 0
            created["agent"] = self

        def bind(self, transport):
            self.bound = transport

        def abort_cc(self):
            self.aborts += 1

    class FakeStore:
        def __init__(self, path):
            self.path = path

    monkeypatch.setattr(main, "WeChatBot", FakeBot)
    monkeypatch.setattr(main, "ReplyReplayAgent", FakeAgent)
    monkeypatch.setattr(main, "LastChatStore", FakeStore)

    handlers = {}

    def fake_add_signal_handler(self, sig, callback):
        handlers[sig] = callback

    monkeypatch.setattr(
        LoopClass, "add_signal_handler", fake_add_signal_handler
    )

    captured = {}

    async def fake_supervise(bot, stop_event):
        captured["bot"] = bot
        captured["event"] = stop_event
        handlers[signal.SIGTERM]()

    monkeypatch.setattr(main, "supervise", fake_supervise)

    asyncio.run(main.run(cfg))

    bot = created["bot"]
    agent = created["agent"]
    assert bot.kwargs["account_id"] == cfg.account_id
    assert bot.kwargs["token"] == cfg.token
    assert agent.bound is bot.transport
    assert agent.aborts == 1
    assert captured["event"].is_set()


def test_run_tolerates_missing_signal_handlers(monkeypatch, cfg):
    class FakeBot:
        def __init__(self, **kwargs):
            self.transport = object()

    class FakeAgent:
        def __init__(self, config, store):
            pass

        def bind(self, transport):
            pass

        def abort_cc(self):
            pass

    monkeypatch.setattr(main, "WeChatBot", FakeBot)
    monkeypatch.setattr(main, "ReplyReplayAgent", FakeAgent)
    monkeypatch.setattr(main, "LastChatStore", lambda path: object())

    def raise_not_implemented(self, sig, callback):
        raise NotImplementedError

    monkeypatch.setattr(
        LoopClass, "add_signal_handler", raise_not_implemented
    )
    monkeypatch.setattr(main, "supervise", AsyncMock())

    asyncio.run(main.run(cfg))


def test_run_foreground_claim_fails(monkeypatch, cfg):
    monkeypatch.setattr(main.daemon, "claim_pid", lambda config: False)
    assert main.run_foreground(cfg) == 1


def test_run_foreground_keyboard_interrupt(monkeypatch, cfg):
    released = []
    monkeypatch.setattr(main.daemon, "claim_pid", lambda config: True)
    monkeypatch.setattr(
        main.daemon, "release_pid", lambda config: released.append(True)
    )

    def fake_run(coro):
        coro.close()
        raise KeyboardInterrupt

    monkeypatch.setattr(main.asyncio, "run", fake_run)
    assert main.run_foreground(cfg) == 0
    assert released == [True]


def test_run_foreground_normal(monkeypatch, cfg):
    released = []
    monkeypatch.setattr(main.daemon, "claim_pid", lambda config: True)
    monkeypatch.setattr(
        main.daemon, "release_pid", lambda config: released.append(True)
    )
    monkeypatch.setattr(main.asyncio, "run", lambda coro: coro.close())
    assert main.run_foreground(cfg) == 0
    assert released == [True]


def test_main_dispatches_action(monkeypatch, cfg):
    cfg.command = "status"
    monkeypatch.setattr(main, "build_config", lambda argv: cfg)
    monkeypatch.setattr(main.daemon, "show_status", lambda config: 3)
    with pytest.raises(SystemExit) as exc:
        main.main(["status"])
    assert exc.value.code == 3
