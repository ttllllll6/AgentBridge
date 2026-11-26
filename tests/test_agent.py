"""ReplyReplayAgent 的路由、启动通知与历史记录。"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

import agent as agent_mod
from agent import DEFAULT_RULES, ReplyReplayAgent
from state import LastChatStore
from wechat_agent_sdk.types import MediaInfo


class FakeTransport:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.calls = []

    async def send_text(self, chat_id, text, context_token):
        if self.fail:
            raise RuntimeError("send failed")
        self.calls.append((chat_id, text, context_token))


def make_agent(make_config, **overrides):
    cfg = make_config(**overrides)
    store = LastChatStore(cfg.state_file)
    return ReplyReplayAgent(cfg, store), store


def history_messages(cfg) -> list[dict]:
    files = sorted(cfg.history_dir.glob("*.json"))
    if not files:
        return []
    return json.loads(files[-1].read_text(encoding="utf-8"))["messages"]


def test_load_rules_defaults_when_missing(make_config):
    agent, _ = make_agent(make_config)
    assert agent._rules["ping"] == DEFAULT_RULES["ping"]


def test_load_rules_custom_and_coerced(make_config, tmp_path):
    replies = tmp_path / "replies.json"
    replies.write_text(json.dumps({"ping": "pong2", "x": 1}), encoding="utf-8")
    agent, _ = make_agent(make_config, replies_file=replies)
    assert agent._rules["ping"] == "pong2"
    assert agent._rules["x"] == "1"


def test_load_rules_invalid_json(make_config, tmp_path):
    replies = tmp_path / "replies.json"
    replies.write_text("{bad", encoding="utf-8")
    agent, _ = make_agent(make_config, replies_file=replies)
    assert agent._rules["ping"] == DEFAULT_RULES["ping"]


def test_load_rules_non_object(make_config, tmp_path):
    replies = tmp_path / "replies.json"
    replies.write_text("[1, 2]", encoding="utf-8")
    agent, _ = make_agent(make_config, replies_file=replies)
    assert agent._rules["ping"] == DEFAULT_RULES["ping"]


def test_render_startup_without_git(make_config, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("gitinfo should not be called")

    monkeypatch.setattr(agent_mod.gitinfo, "last_commit", fail)
    agent, _ = make_agent(make_config)
    text = agent._render_startup_text()
    assert "test-bot" in text
    assert "{time}" not in text


def test_render_startup_with_git(make_config, monkeypatch):
    monkeypatch.setattr(
        agent_mod.gitinfo, "last_commit", lambda *a, **k: ("t1", "msg")
    )
    agent, _ = make_agent(
        make_config,
        startup_text="账号:{account_id} 提交:{git_time} {git_message}",
    )
    assert agent._render_startup_text() == "账号:test-bot 提交:t1 msg"


def test_render_startup_with_missing_git(make_config, monkeypatch):
    monkeypatch.setattr(agent_mod.gitinfo, "last_commit", lambda *a, **k: ("", ""))
    agent, _ = make_agent(
        make_config,
        startup_text="提交:{git_time}/{git_message}",
    )
    assert agent._render_startup_text() == "提交:未知/未知"


def test_describe_message(make_request):
    assert ReplyReplayAgent._describe_message(make_request(" hi ")) == " hi "
    assert (
        ReplyReplayAgent._describe_message(
            make_request("", media=MediaInfo(type="image"))
        )
        == "[image]"
    )
    assert ReplyReplayAgent._describe_message(make_request("")) == "[非文本消息]"


def test_replay_text(make_config):
    agent, _ = make_agent(make_config)
    assert agent._replay_text("  ") == "（收到一条非文本消息）"
    assert agent._replay_text("ping") == DEFAULT_RULES["ping"]
    assert agent._replay_text(" hello ") == " hello "


async def test_send_startup_paths(make_config):
    agent, _ = make_agent(make_config)
    assert await agent._send_startup("chat", "tok") is False

    transport = FakeTransport()
    agent.bind(transport)
    assert await agent._send_startup("chat", "tok") is True
    assert transport.calls[0][0] == "chat"

    agent.bind(FakeTransport(fail=True))
    assert await agent._send_startup("chat", "tok") is False


async def test_on_start_without_target(make_config):
    agent, _ = make_agent(make_config, startup_chat_id="")
    await agent.on_start()
    assert agent._announce_pending is True


async def test_on_start_uses_configured_target(make_config):
    agent, _ = make_agent(make_config, startup_chat_id="forced")
    transport = FakeTransport()
    agent.bind(transport)
    await agent.on_start()
    assert agent._announce_pending is False
    assert transport.calls[0][0] == "forced"
    assert transport.calls[0][2] == ""


async def test_on_start_uses_last_chat_and_token(make_config):
    agent, store = make_agent(make_config)
    store.save("last-chat", "token")
    transport = FakeTransport()
    agent.bind(transport)
    await agent.on_start()
    assert transport.calls[0] == ("last-chat", agent._startup_message, "token")


async def test_on_start_configured_target_ignores_token(make_config):
    agent, store = make_agent(make_config, startup_chat_id="forced")
    store.save("last-chat", "token")
    transport = FakeTransport()
    agent.bind(transport)
    await agent.on_start()
    assert transport.calls[0][2] == ""


async def test_on_start_transport_failure_sets_pending(make_config):
    agent, _ = make_agent(make_config, startup_chat_id="forced")
    agent.bind(FakeTransport(fail=True))
    await agent.on_start()
    assert agent._announce_pending is True


async def test_chat_replays_and_records(make_config, make_request):
    agent, store = make_agent(make_config)
    agent._cc.handle = AsyncMock(return_value=None)

    reply = await agent.chat(make_request("你好", raw={"context_token": "tok"}))
    assert reply.text == "你好"
    assert store.load()["chat_id"] == "wxid_a"
    assert store.load()["context_token"] == "tok"

    messages = history_messages(agent._config)
    assert [(m["role"], m["text"]) for m in messages] == [
        ("user", "你好"),
        ("bot", "你好"),
    ]


async def test_chat_rule_hit(make_config, make_request):
    agent, _ = make_agent(make_config)
    agent._cc.handle = AsyncMock(return_value=None)
    reply = await agent.chat(make_request("ping"))
    assert reply.text == DEFAULT_RULES["ping"]


async def test_chat_empty_and_media(make_config, make_request):
    agent, _ = make_agent(make_config)
    agent._cc.handle = AsyncMock(return_value=None)

    assert (await agent.chat(make_request(""))).text == "（收到一条非文本消息）"
    assert (
        await agent.chat(
            make_request(
                "",
                conversation_id="g1",
                sender_id="u1",
                group_id="g1",
                media=MediaInfo(type="image"),
            )
        )
    ).text == "（收到一条非文本消息）"

    messages = history_messages(agent._config)
    assert [m["text"] for m in messages if m["role"] == "user"] == [
        "[非文本消息]",
        "[image]",
    ]


async def test_chat_cc_reply(make_config, make_request):
    agent, _ = make_agent(make_config)
    agent._cc.handle = AsyncMock(return_value="CC ok")
    reply = await agent.chat(make_request("do it"))
    assert reply.text == "CC ok"
    messages = history_messages(agent._config)
    assert messages[-1] == {
        "time": messages[-1]["time"],
        "role": "bot",
        "chat_id": "wxid_a",
        "sender_id": "",
        "group_id": "",
        "text": "CC ok",
    }


async def test_chat_cc_exception_is_caught(make_config, make_request):
    agent, _ = make_agent(make_config)
    agent._cc.handle = AsyncMock(side_effect=RuntimeError("boom"))
    reply = await agent.chat(make_request("do it"))
    assert "CC 处理失败" in reply.text
    assert "boom" in reply.text


async def test_chat_empty_reply_not_recorded(make_config, make_request):
    agent, _ = make_agent(make_config)
    agent._cc.handle = AsyncMock(return_value="")
    reply = await agent.chat(make_request("do it"))
    assert reply.text == ""
    messages = history_messages(agent._config)
    assert [m["role"] for m in messages] == ["user"]


async def test_chat_announce_success(make_config, make_request):
    agent, _ = make_agent(make_config)
    agent._announce_pending = True
    transport = FakeTransport()
    agent.bind(transport)
    agent._cc.handle = AsyncMock(return_value=None)

    reply = await agent.chat(make_request("hi", raw={"context_token": "tok"}))
    assert reply.text == "hi"
    assert agent._announce_pending is False
    assert transport.calls[0][0] == "wxid_a"


async def test_chat_announce_failure_prefixes_reply(make_config, make_request):
    agent, _ = make_agent(make_config)
    agent._announce_pending = True
    agent.bind(FakeTransport(fail=True))
    agent._cc.handle = AsyncMock(return_value="answer")

    reply = await agent.chat(make_request("hi"))
    assert reply.text == f"{agent._startup_message}\n\nanswer"


async def test_chat_announce_failure_with_empty_reply(make_config, make_request):
    agent, _ = make_agent(make_config)
    agent._announce_pending = True
    agent.bind(FakeTransport(fail=True))
    agent._cc.handle = AsyncMock(return_value="")

    reply = await agent.chat(make_request("hi"))
    assert reply.text == agent._startup_message
    messages = history_messages(agent._config)
    assert messages[-1]["role"] == "bot"


async def test_chat_history_disabled(make_config, make_request):
    agent, _ = make_agent(make_config, history_enabled=False)
    agent._cc.handle = AsyncMock(return_value=None)
    await agent.chat(make_request("hi"))
    assert not agent._config.history_dir.exists()


async def test_on_stop_and_abort(make_config):
    agent, _ = make_agent(make_config)
    agent._cc.shutdown = AsyncMock()
    await agent.on_stop()
    agent._cc.shutdown.assert_awaited_once()

    agent._cc.abort_all = lambda: None
    agent.abort_cc()
