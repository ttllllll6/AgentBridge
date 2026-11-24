"""工程配置：默认值可通过环境变量覆盖。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# 启动通知默认内容，支持 {account_id} 和 {time} 占位符
DEFAULT_STARTUP_TEXT = "机器人已启动\n账号：{account_id}\n时间：{time}"


@dataclass
class Config:
    """回复重放 Bot 的运行配置。"""

    # iLink Bot 账号标识：同一个 account_id 复用同一份登录态
    account_id: str = "reply-replay"

    # 工程启动时发送的通知内容，支持 {account_id}、{time} 占位符
    startup_text: str = DEFAULT_STARTUP_TEXT

    # 启动通知的目标会话（wxid / 群 id）；不填则使用最近一次会话
    startup_chat_id: str = ""

    # 可选：直接注入 bot token（设置了就不再走扫码登录）
    token: str = ""

    # 可选：自定义 iLink API 地址
    api_base_url: str = ""

    # 固定回复规则、最近会话状态文件
    replies_file: Path = BASE_DIR / "replies.json"
    state_file: Path = BASE_DIR / "data" / "last_chat.json"

    log_level: str = "INFO"

    # 命令行动作：run / start / stop / restart / status（仅入口使用）
    command: str = "run"

    @classmethod
    def from_env(cls) -> "Config":
        data_dir = Path(os.environ.get("WEAGENT_DATA_DIR", str(BASE_DIR / "data")))
        return cls(
            account_id=os.environ.get("WECHAT_ACCOUNT_ID", "reply-replay"),
            startup_text=os.environ.get(
                "WECHAT_STARTUP_TEXT", DEFAULT_STARTUP_TEXT
            ),
            startup_chat_id=os.environ.get("WECHAT_STARTUP_CHAT_ID", ""),
            token=os.environ.get("WECHAT_BOT_TOKEN", ""),
            api_base_url=os.environ.get("WECHAT_API_BASE_URL", ""),
            replies_file=Path(
                os.environ.get("WEAGENT_REPLIES_FILE", str(BASE_DIR / "replies.json"))
            ),
            state_file=data_dir / "last_chat.json",
            log_level=os.environ.get("WEAGENT_LOG_LEVEL", "INFO"),
        )
