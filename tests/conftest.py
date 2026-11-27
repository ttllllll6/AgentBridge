"""公共测试夹具。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

from config import Config
from wechat_agent_sdk import ChatRequest


@pytest.fixture
def make_config(tmp_path):
    """构造一个所有路径都落在临时目录里的 Config。"""

    def _make(**overrides):
        base = dict(
            account_id="test-bot",
            startup_text="机器人已启动\n账号：{account_id}\n时间：{time}",
            startup_chat_id="",
            state_file=tmp_path / "data" / "last_chat.json",
            replies_file=tmp_path / "replies.json",
            history_enabled=True,
            history_dir=tmp_path / "data" / "history",
            cc_sessions_file=tmp_path / "data" / "cc_sessions.json",
            log_level="INFO",
            cc_enabled=True,
            cc_cli="claude",
            cc_workdir=tmp_path,
            cc_allowed_users=(),
            cc_allow_groups=False,
            cc_timeout=0.0,
            cc_max_budget_usd=10.0,
            cc_max_output_chars=8000,
            cc_max_concurrent=2,
            cc_idle_timeout=1800.0,
            cc_model="",
            cc_system_prompt="sys",
            cc_settings="",
            cc_extra_args=(),
        )
        base.update(overrides)
        return Config(**base)

    return _make


@pytest.fixture
def make_request():
    """构造 ChatRequest 的小工厂。"""

    def _make(text="hello", conversation_id="wxid_a", **kwargs):
        return ChatRequest(conversation_id=conversation_id, text=text, **kwargs)

    return _make
