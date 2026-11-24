"""工程入口：装配并启动微信回复重放 Bot。

用法::

    python3 main.py
    python3 main.py --startup-chat-id wxid_xxx --startup-text 启动
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from typing import Optional, Sequence

from wechat_agent_sdk import WeChatBot
from wechat_agent_sdk.api.client import SessionExpiredError

from agent import ReplyReplayAgent
from config import Config
from state import LastChatStore

logger = logging.getLogger("weagent")

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")

# 扫码超时/失败后，等待多久重新生成二维码
RELOGIN_DELAY = 5.0


def build_config(argv: Optional[Sequence[str]] = None) -> Config:
    """读取环境变量，并允许命令行参数覆盖。"""
    cfg = Config.from_env()

    parser = argparse.ArgumentParser(
        prog="weAgent",
        description="微信回复重放 Bot（基于 wechat-agent-sdk）",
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
        help="启动通知内容（默认：%(default)s）",
    )
    parser.add_argument(
        "--log-level",
        type=str.upper,
        choices=LOG_LEVELS,
        default=cfg.log_level,
        help="日志级别（默认：%(default)s）",
    )
    args = parser.parse_args(argv)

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


async def run(cfg: Config) -> None:
    """创建 Agent、装配 Bot 并运行（阻塞直到退出）。"""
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

    logger.info("正在启动回复重放 Bot（account=%s）…", cfg.account_id)
    await run_bot(bot)


def main(argv: Optional[Sequence[str]] = None) -> None:
    cfg = build_config(argv)
    logging.basicConfig(
        level=getattr(logging, cfg.log_level, logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    try:
        asyncio.run(run(cfg))
    except KeyboardInterrupt:
        print("\n已退出。")


if __name__ == "__main__":
    main()
