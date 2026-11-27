"""工程配置：全部来自 config.yaml（OmegaConf 解析）。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from omegaconf import DictConfig, OmegaConf

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_FILE = BASE_DIR / "config.yaml"

# 以下两个常量仅在 config.yaml 缺少对应配置时兜底
DEFAULT_STARTUP_TEXT = (
    "机器人已启动\n"
    "账号：{account_id}\n"
    "时间：{time}\n"
    "最近提交：{git_time}\n"
    "提交信息：{git_message}"
)
DEFAULT_CC_SYSTEM_PROMPT = (
    "你正在通过微信与用户对话。回答尽量简洁、使用纯文本，"
    "避免 Markdown 表格和冗长的代码块。"
)


def load_yaml(path: Path) -> DictConfig:
    """用 OmegaConf 读取 YAML，``${...}`` 插值在取值时解析。"""
    try:
        cfg = OmegaConf.load(path)
    except OSError as exc:
        raise ValueError(f"读取配置文件失败：{path}（{exc}）") from exc
    except Exception as exc:  # PyYAML / OmegaConf 的解析异常类型不统一
        raise ValueError(f"解析配置文件失败：{path}（{exc}）") from exc
    if not isinstance(cfg, DictConfig):
        raise ValueError(f"配置文件顶层必须是映射：{path}")
    return cfg


def _resolve_path(value: str | Path) -> Path:
    """相对路径统一以工程目录为基准。"""
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = (BASE_DIR / path).resolve()
    return path


def _section(data: dict, name: str) -> dict:
    value = data.get(name)
    if not isinstance(value, dict):
        raise ValueError(f"配置项 {name} 必须是映射（mapping）")
    return value


@dataclass
class Config:
    """回复重放 Bot 的运行配置（由 config.yaml 映射而来）。"""

    # YAML 配置文件路径
    config_file: Path = DEFAULT_CONFIG_FILE

    # iLink Bot 账号标识：同一个 account_id 复用同一份登录态
    account_id: str = "reply-replay"

    # 工程启动时发送的通知内容，支持 {account_id}、{time}、
    # {git_time}（最后一次提交时间）、{git_message}（提交信息）占位符
    startup_text: str = DEFAULT_STARTUP_TEXT
    # 启动通知的目标会话（wxid / 群 id）；不填则使用最近一次会话
    startup_chat_id: str = ""
    # 可选：直接注入 bot token（设置了就不再走扫码登录）
    token: str = ""
    # 可选：自定义 iLink API 地址
    api_base_url: str = ""

    # 固定回复规则、最近会话状态文件、聊天历史
    replies_file: Path = BASE_DIR / "replies.json"
    state_file: Path = BASE_DIR / "data" / "last_chat.json"
    history_enabled: bool = True
    history_dir: Path = BASE_DIR / "data" / "history"
    # 挂起（可恢复）的 CC 会话记录，供 /q、/r 使用
    cc_sessions_file: Path = BASE_DIR / "data" / "cc_sessions.json"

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
    cc_max_budget_usd: float = 10.0
    cc_max_output_chars: int = 8000
    cc_max_concurrent: int = 2
    cc_idle_timeout: float = 1800.0
    cc_model: str = ""
    cc_system_prompt: str = DEFAULT_CC_SYSTEM_PROMPT
    # --restricted 下显式传给 CLI 的 settings 文件；空则自动探测
    cc_settings: str = ""
    cc_extra_args: tuple[str, ...] = ()

    @classmethod
    def load(cls, config_file: Optional[str | Path] = None) -> "Config":
        """读取并解析 config.yaml。"""
        path = _resolve_path(config_file or DEFAULT_CONFIG_FILE)
        cfg = load_yaml(path)
        data = OmegaConf.to_container(cfg, resolve=True)
        if not isinstance(data, dict):
            raise ValueError(f"配置文件顶层必须是映射：{path}")

        startup = _section(data, "startup")
        paths = _section(data, "paths")
        history = _section(data, "history")
        log_conf = _section(data, "logging")
        cc = _section(data, "cc")

        data_dir = _resolve_path(paths.get("data_dir", "data"))
        return cls(
            config_file=path,
            account_id=str(data.get("account_id", "reply-replay")),
            startup_text=str(
                startup.get("text", DEFAULT_STARTUP_TEXT)
            ),
            startup_chat_id=str(startup.get("chat_id", "")),
            token=str(data.get("token", "")),
            api_base_url=str(data.get("api_base_url", "")),
            replies_file=_resolve_path(
                paths.get("replies_file", "replies.json")
            ),
            state_file=_resolve_path(
                paths.get("state_file", data_dir / "last_chat.json")
            ),
            history_enabled=bool(history.get("enabled", True)),
            history_dir=_resolve_path(
                paths.get("history_dir", data_dir / "history")
            ),
            cc_sessions_file=_resolve_path(
                paths.get("cc_sessions_file", data_dir / "cc_sessions.json")
            ),
            log_level=str(log_conf.get("level", "INFO")),
            cc_enabled=bool(cc.get("enabled", True)),
            cc_cli=str(cc.get("cli", "claude")),
            cc_workdir=_resolve_path(cc.get("workdir", ".")),
            cc_allowed_users=tuple(
                str(user) for user in (cc.get("allowed_users") or [])
            ),
            cc_allow_groups=bool(cc.get("allow_groups", False)),
            cc_permission_mode=str(
                cc.get("permission_mode", "acceptEdits")
            ),
            cc_restricted=bool(cc.get("restricted", True)),
            cc_timeout=float(cc.get("timeout", 300.0)),
            cc_max_budget_usd=float(cc.get("max_budget_usd", 10.0)),
            cc_max_output_chars=int(cc.get("max_output_chars", 8000)),
            cc_max_concurrent=int(cc.get("max_concurrent", 2)),
            cc_idle_timeout=float(cc.get("idle_timeout", 1800.0)),
            cc_model=str(cc.get("model", "")),
            cc_system_prompt=str(
                cc.get("system_prompt", DEFAULT_CC_SYSTEM_PROMPT)
            ),
            cc_settings=str(cc.get("settings", "")),
            cc_extra_args=tuple(
                str(arg) for arg in (cc.get("extra_args") or [])
            ),
        )
