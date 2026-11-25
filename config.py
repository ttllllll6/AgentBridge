"""工程配置：默认值可通过环境变量覆盖。"""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# 启动通知默认内容，支持 {account_id} 和 {time} 占位符
DEFAULT_STARTUP_TEXT = "机器人已启动\n账号：{account_id}\n时间：{time}"

# Claude CLI 推理的默认系统提示
DEFAULT_CC_SYSTEM_PROMPT = (
    "你正在通过微信与用户对话。回答尽量简洁、使用纯文本，"
    "避免 Markdown 表格和冗长的代码块。"
)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_tuple(name: str) -> tuple[str, ...]:
    raw = os.environ.get(name, "")
    return tuple(
        part.strip() for part in raw.replace(",", " ").split() if part.strip()
    )


def _env_args(name: str) -> tuple[str, ...]:
    raw = os.environ.get(name, "").strip()
    return tuple(shlex.split(raw)) if raw else ()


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

    # ── Claude CLI 多轮推理（/cc、/ccd）──
    cc_enabled: bool = True
    cc_cli: str = "claude"
    cc_workdir: Path = BASE_DIR
    # 为空表示不限制用户（会在日志中告警）；建议配置 wxid 白名单
    cc_allowed_users: tuple[str, ...] = ()
    cc_allow_groups: bool = False
    cc_permission_mode: str = "acceptEdits"
    cc_restricted: bool = True
    cc_timeout: float = 300.0
    cc_max_budget_usd: float = 0.5
    cc_max_output_chars: int = 8000
    cc_max_concurrent: int = 2
    cc_idle_timeout: float = 1800.0
    cc_model: str = ""
    cc_system_prompt: str = DEFAULT_CC_SYSTEM_PROMPT
    # --restricted 下显式传给 CLI 的 settings 文件；空则自动探测
    cc_settings: str = ""
    cc_extra_args: tuple[str, ...] = ()

    @classmethod
    def from_env(cls) -> "Config":
        data_dir = Path(os.environ.get("WEAGENT_DATA_DIR", str(BASE_DIR / "data")))
        workdir = Path(
            os.environ.get("WECHAT_CC_WORKDIR", str(BASE_DIR))
        ).expanduser()
        if not workdir.is_absolute():
            workdir = (BASE_DIR / workdir).resolve()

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
            cc_enabled=_env_bool("WECHAT_CC_ENABLED", True),
            cc_cli=os.environ.get("WECHAT_CC_CLI", "claude"),
            cc_workdir=workdir,
            cc_allowed_users=_env_tuple("WECHAT_CC_ALLOWED_USERS"),
            cc_allow_groups=_env_bool("WECHAT_CC_ALLOW_GROUPS", False),
            cc_permission_mode=os.environ.get(
                "WECHAT_CC_PERMISSION_MODE", "acceptEdits"
            ),
            cc_restricted=_env_bool("WECHAT_CC_RESTRICTED", True),
            cc_timeout=_env_float("WECHAT_CC_TIMEOUT", 300.0),
            cc_max_budget_usd=_env_float("WECHAT_CC_MAX_BUDGET_USD", 0.5),
            cc_max_output_chars=_env_int("WECHAT_CC_MAX_OUTPUT_CHARS", 8000),
            cc_max_concurrent=_env_int("WECHAT_CC_MAX_CONCURRENT", 2),
            cc_idle_timeout=_env_float("WECHAT_CC_IDLE_TIMEOUT", 1800.0),
            cc_model=os.environ.get("WECHAT_CC_MODEL", ""),
            cc_system_prompt=os.environ.get(
                "WECHAT_CC_SYSTEM_PROMPT", DEFAULT_CC_SYSTEM_PROMPT
            ),
            cc_settings=os.environ.get("WECHAT_CC_SETTINGS", ""),
            cc_extra_args=_env_args("WECHAT_CC_EXTRA_ARGS"),
        )
