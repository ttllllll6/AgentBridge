"""工程入口：装配并启动微信回复重放 Bot。

用法::

    python3 main.py                 # 前台运行（默认）
    python3 main.py start           # 后台启动
    python3 main.py status          # 查看后台状态
    python3 main.py stop            # 停止后台进程
    python3 main.py restart         # 重启后台进程
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
from typing import Optional, Sequence

from wechat_agent_sdk import WeChatBot
from wechat_agent_sdk.api.client import SessionExpiredError

import daemon
from agent import ReplyReplayAgent
from config import Config
from state import LastChatStore

logger = logging.getLogger("weagent")

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
COMMANDS = ("run", "start", "stop", "restart", "status")

# 扫码超时/失败后，等待多久重新生成二维码
RELOGIN_DELAY = 5.0


def build_config(argv: Optional[Sequence[str]] = None) -> Config:
    """读取 config.yaml / 环境变量，并允许命令行参数覆盖。"""
    cfg = Config.load()

    parser = argparse.ArgumentParser(
        prog="weAgent",
        description="微信回复重放 Bot（基于 wechat-agent-sdk）",
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=COMMANDS,
        default="run",
        help="run=前台运行（默认），start=后台启动，stop=停止，"
        "restart=重启，status=查看状态",
    )
    parser.add_argument(
        "--account-id",
        default=cfg.account_id,
        help="账号标识，同一标识复用登录态（默认：%(default)s）",
    )
    parser.add_argument(
        "--startup-chat-id",
        default=cfg.startup_chat_id,
        help="启动通知的目标会话 id；不填则使用最近一次会话",
    )
    parser.add_argument(
        "--startup-text",
        default=cfg.startup_text,
        help="启动通知内容，支持 {account_id}、{time}、{git_time}、"
        "{git_message} 占位符",
    )
    parser.add_argument(
        "--log-level",
        type=str.upper,
        choices=LOG_LEVELS,
        default=cfg.log_level,
        help="日志级别（默认：%(default)s）",
    )
    args = parser.parse_args(argv)

    cfg.command = args.command
    cfg.account_id = args.account_id
    cfg.startup_chat_id = args.startup_chat_id
    cfg.startup_text = args.startup_text
    cfg.log_level = args.log_level
    return cfg


async def run_bot(bot: WeChatBot, retry_delay: float = RELOGIN_DELAY) -> None:
    """
    运行 Bot，并在登录态失效时自动重新扫码。

    - ``SessionExpiredError``：SDK 已清空 token，下一轮 ``bot.run()``
      会自动重新走登录流程（未安装 qrcode 时打印登录链接）；
    - 扫码超时/失败（``RuntimeError``）：稍后重新生成登录链接，不退出进程。
    """
    while True:
        try:
            await bot.run(log=print)
            return
        except SessionExpiredError:
            logger.warning("微信登录态已失效，token 已清除，自动重新登录…")
            # 下一轮 bot.run() 检测到 needs_login，会重新走 SDK 登录流程
        except RuntimeError as exc:
            if not bot.transport.needs_login:
                raise
            logger.error(
                "扫码登录失败（%s），%.0f 秒后重试…", exc, retry_delay
            )
            await asyncio.sleep(retry_delay)


async def supervise(bot: WeChatBot, stop_event: asyncio.Event) -> None:
    """同时等待 Bot 运行和停止信号；收到信号时取消 Bot 任务并优雅退出。"""
    bot_task = asyncio.create_task(run_bot(bot), name="weagent-bot")
    stop_task = asyncio.create_task(stop_event.wait(), name="weagent-stop")

    try:
        done, _ = await asyncio.wait(
            {bot_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
        )
        if bot_task in done:
            error = bot_task.exception()
            if error is not None:
                raise error
            return
        logger.info("收到停止信号，正在退出…")
    finally:
        for task in (bot_task, stop_task):
            if not task.done():
                task.cancel()
        await asyncio.gather(bot_task, stop_task, return_exceptions=True)


async def run(cfg: Config) -> None:
    """创建 Agent、装配 Bot 并运行（阻塞直到收到停止信号）。"""
    store = LastChatStore(cfg.state_file)
    agent = ReplyReplayAgent(cfg, store)

    bot = WeChatBot(
        agent=agent,
        account_id=cfg.account_id,
        token=cfg.token,
        api_base_url=cfg.api_base_url,
    )
    # on_start 里通过 transport 主动发送“启动”
    agent.bind(bot.transport)

    # SIGTERM（stop/restart）和 Ctrl+C（SIGINT）都走优雅退出
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    def request_stop() -> None:
        # 先杀掉正在跑的 Claude 子进程，避免卡住优雅退出
        agent.abort_cc()
        stop_event.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, request_stop)
        except (NotImplementedError, RuntimeError):
            pass  # Windows 等平台沿用默认 Ctrl+C 处理

    logger.info("正在启动回复重放 Bot（account=%s）…", cfg.account_id)
    await supervise(bot, stop_event)


def run_foreground(cfg: Config) -> int:
    """前台运行（也用于后台子进程），并维护 PID 文件。"""
    if not daemon.claim_pid(cfg):
        return 1

    try:
        asyncio.run(run(cfg))
    except KeyboardInterrupt:
        print("\n已退出。")
    finally:
        daemon.release_pid(cfg)
    return 0


def main(argv: Optional[Sequence[str]] = None) -> None:
    cfg = build_config(argv)
    logging.basicConfig(
        level=getattr(logging, cfg.log_level, logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    # 轮询请求日志会淹没业务日志，只在需要排查网络时打开 DEBUG
    logging.getLogger("httpx").setLevel(logging.WARNING)

    actions = {
        "run": run_foreground,
        "start": daemon.start_background,
        "stop": daemon.stop_background,
        "restart": daemon.restart_background,
        "status": daemon.show_status,
    }
    raise SystemExit(actions[cfg.command](cfg))


if __name__ == "__main__":
    main()
