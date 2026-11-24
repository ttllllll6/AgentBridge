"""工程配置：默认值可通过环境变量覆盖。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


@dataclass
class Config:
    """回复重放 Bot 的运行配置。"""

    # iLink Bot 账号标识：同一个 account_id 复用同一份登录态
    account_id: str = "reply-replay"

    # 工程启动时发送的通知内容
    startup_text: str = "启动"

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

    @classmethod
    def from_env(cls) -> "Config":
        data_dir = Path(os.environ.get("WEAGENT_DATA_DIR", str(BASE_DIR / "data")))
        return cls(
            account_id=os.environ.get("WECHAT_ACCOUNT_ID", "reply-replay"),
            startup_text=os.environ.get("WECHAT_STARTUP_TEXT", "启动"),
            startup_chat_id=os.environ.get("WECHAT_STARTUP_CHAT_ID", ""),
            token=os.environ.get("WECHAT_BOT_TOKEN", ""),
            api_base_url=os.environ.get("WECHAT_API_BASE_URL", ""),
            replies_file=Path(
                os.environ.get("WEAGENT_REPLIES_FILE", str(BASE_DIR / "replies.json"))
            ),
            state_file=data_dir / "last_chat.json",
            log_level=os.environ.get("WEAGENT_LOG_LEVEL", "INFO"),
        )
