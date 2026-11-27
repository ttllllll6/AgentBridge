"""回复重放 Agent：原样回复消息，并在启动时发送启动通知。"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Optional

from wechat_agent_sdk import Agent, ChatRequest, ChatResponse
from wechat_agent_sdk.transport import WeChatTransport

import gitinfo
from cc import CCSessionManager
from config import BASE_DIR, Config
from history import ChatHistoryStore
from state import LastChatStore

logger = logging.getLogger("weagent.agent")

# replies.json 缺省/缺失时使用的固定回复
DEFAULT_RULES = {
    "ping": "pong",
    "帮助": "发送任意文字，我会原样重放；/cc <prompt> 调用 Claude 多轮推理，"
    "/ccd 结束 CC 会话，/q 查看挂起会话，/r [序号] 恢复会话，"
    "/path <目录>, <问题> 在指定目录开新会话。",
}


class ReplyReplayAgent(Agent):
    """
    简易“回复重放”Agent：

    - 收到消息后原样回复；命中 ``replies.json`` 的规则则回复固定内容；
    - 收到的消息和回复按 ISO 周记录到 ``history_dir``；
    - ``/cc <prompt>`` 调用本地 Claude CLI 推理，之后的消息继续多轮，
      ``/ccd`` 结束会话；
    - 工程启动时发送“机器人已启动 / 账号 / 时间 / 最近提交”通知；
    - 目标会话优先取配置的 ``startup_chat_id``，否则取最近一次会话；
    - 没有可用目标时，在收到下一条消息时补发启动通知。
    """

    def __init__(self, config: Config, store: LastChatStore):
        self._config = config
        self._store = store
        self._history = ChatHistoryStore(
            config.history_dir, enabled=config.history_enabled
        )
        self._transport: Optional[WeChatTransport] = None
        self._rules = self._load_rules(config.replies_file)
        self._announce_pending = False
        self._startup_message = self._render_startup_text()
        self._cc = CCSessionManager(config)

    def bind(self, transport: WeChatTransport) -> None:
        """注入 transport，用于启动时主动发送消息。"""
        self._transport = transport

    # ── 生命周期 ──

    async def on_start(self) -> None:
        """Bot 连接成功后调用，发送启动通知。"""
        # 每次启动（含重新登录）都刷新通知里的时间
        self._startup_message = self._render_startup_text()

        last = self._store.load()
        last_chat_id = str(last.get("chat_id", ""))
        target = self._config.startup_chat_id or last_chat_id

        if not target:
            self._announce_pending = True
            logger.warning(
                "没有启动通知目标：可在 config.yaml 设置 startup.chat_id，"
                "或先给机器人发一条消息（下一条消息将收到启动通知）。"
            )
            return

        context_token = (
            str(last.get("context_token", "")) if target == last_chat_id else ""
        )
        if not await self._send_startup(target, context_token):
            self._announce_pending = True

    async def chat(self, request: ChatRequest) -> ChatResponse:
        """处理一条消息：记录会话 / 聊天历史 -> （必要时补发启动） -> 重放回复。"""
        raw = request.raw or {}
        context_token = str(raw.get("context_token", ""))
        self._store.save(request.conversation_id, context_token)
        self._record_history("user", self._describe_message(request), request)

        prefix: Optional[str] = None
        if self._announce_pending:
            # 先清除标记，避免并发消息重复补发
            self._announce_pending = False
            if not await self._send_startup(request.conversation_id, context_token):
                # 主动发送失败时，拼到本次回复里兜底
                prefix = self._startup_message

        try:
            cc_reply = await self._cc.handle(request)
        except Exception as exc:  # CC 异常不能拖垮整个 Bot
            logger.exception("CC 处理失败：%s", exc)
            cc_reply = f"⚠️ CC 处理失败：{exc}"

        if cc_reply is None:
            reply = self._replay_text(request.text or "")
        else:
            reply = cc_reply

        if prefix and reply:
            reply = f"{prefix}\n\n{reply}"
        elif prefix:
            reply = prefix
        if reply:
            self._record_history("bot", reply, request)
        return ChatResponse(text=reply)

    async def on_stop(self) -> None:
        """Bot 停止时清理所有 Claude 子进程。"""
        await self._cc.shutdown()

    def abort_cc(self) -> None:
        """立即终止所有正在运行的 Claude 子进程（用于 SIGTERM/Ctrl+C）。"""
        self._cc.abort_all()

    # ── 内部实现 ──

    async def _send_startup(self, chat_id: str, context_token: str) -> bool:
        """主动发送启动通知，返回是否发送成功。"""
        if self._transport is None:
            logger.warning("未绑定 transport，启动通知将在下一条消息时补发")
            return False

        try:
            await self._transport.send_text(
                chat_id, self._startup_message, context_token
            )
        except Exception as exc:  # 网络/鉴权失败都不应中断 Bot
            logger.warning("启动通知发送失败（%s），将在下一条消息时补发", exc)
            return False

        logger.info("已尝试向 %s 发送启动通知", chat_id)
        return True

    def _record_history(self, role: str, text: str, request: ChatRequest) -> None:
        """把一条消息写入按周保存的聊天历史；失败不影响正常回复。"""
        self._history.record(
            role,
            text,
            chat_id=request.conversation_id,
            sender_id=request.sender_id or "",
            group_id=request.group_id or "",
        )

    @staticmethod
    def _describe_message(request: ChatRequest) -> str:
        """历史记录用的消息文本：非文本消息用类型占位，避免出现空记录。"""
        text = request.text or ""
        if text.strip():
            return text
        if request.media is not None:
            return f"[{request.media.type}]"
        return "[非文本消息]"

    def _render_startup_text(self) -> str:
        """渲染启动通知的账号 / 时间 / 最近提交占位符。"""
        template = self._config.startup_text
        git_time = git_message = ""
        if "{git_time}" in template or "{git_message}" in template:
            git_time, git_message = gitinfo.last_commit(BASE_DIR)
        return (
            template
            .replace("{account_id}", self._config.account_id)
            .replace("{time}", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
            .replace("{git_time}", git_time or "未知")
            .replace("{git_message}", git_message or "未知")
        )

    def _replay_text(self, text: str) -> str:
        """重放逻辑：规则命中返回固定回复，否则原样返回。"""
        stripped = text.strip()
        if not stripped:
            return "（收到一条非文本消息）"

        rule = self._rules.get(stripped)
        if rule is not None:
            logger.info("命中固定回复规则：%r", stripped)
            return rule
        return text

    @staticmethod
    def _load_rules(path) -> dict[str, str]:
        """加载固定回复规则，失败时退回内置默认规则。"""
        rules = dict(DEFAULT_RULES)
        if not path.exists():
            return rules

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("顶层必须是 JSON 对象")
            rules.update({str(k): str(v) for k, v in data.items()})
        except (OSError, ValueError) as exc:
            logger.warning("读取回复规则失败（%s），使用默认规则", exc)
        return rules
