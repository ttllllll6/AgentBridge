"""Claude CLI 多轮推理：/cc 启动，继续发消息即多轮，/ccd 结束。"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import signal
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from wechat_agent_sdk import ChatRequest

from cc_sessions import SuspendedSessionStore, now_iso
from config import Config

logger = logging.getLogger("weagent.cc")

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")

_NO_SESSION_REPLY = "当前没有进行中的 CC 会话。"
_NO_SUSPENDED_REPLY = "当前没有挂起的会话。"
_BUSY_REPLY = "上一条 CC 推理还在处理中，请稍候；发送 /ccd 可终止。"
_ENTERED_REPLY = "已进入 CC 模式，请直接发送内容；发送 /ccd 结束。"
_PATH_USAGE_REPLY = (
    "用法：/path <目录>, <问题>（中英文逗号均可）。"
    "例如：/path /root/project, 看一下这个工程。"
)
_PATH_ENTERED_REPLY = (
    "已进入 CC 模式（工作目录：{workdir}），"
    "请直接发送内容；发送 /ccd 结束。"
)


@dataclass
class CCSession:
    key: str
    chat_id: str
    uuid: str
    created_at: float
    last_active: float
    session_created: bool = False
    last_ok: bool = False
    busy: bool = False
    cancelled: bool = False
    timed_out: bool = False
    proc: Optional[asyncio.subprocess.Process] = None
    # 第一次提问与挂起时间，用于 /q 展示和 /r 恢复
    first_prompt: str = ""
    started_at: str = ""
    # 本会话的 Claude CLI 工作目录（/path 可为每个会话单独指定）
    workdir: str = ""


class CCSessionManager:
    """管理每个微信会话对应的 Claude CLI 多轮会话。"""

    def __init__(self, config: Config):
        self._config = config
        self._sessions: dict[str, CCSession] = {}
        self._suspended = SuspendedSessionStore(config.cc_sessions_file)
        self._semaphore = asyncio.Semaphore(max(1, config.cc_max_concurrent))
        self._allowed = {u for u in config.cc_allowed_users if u}
        self._bg_tasks: set[asyncio.Task] = set()
        self._settings_path = self._resolve_settings_path()

        if config.cc_enabled and not self._allowed:
            logger.warning(
                "cc.allowed_users 未配置：/cc 对所有能给 Bot 发消息的用户开放；"
                "建议在 config.yaml 中配置 wxid 白名单"
            )

    # ── 路由 ──

    async def handle(self, request: ChatRequest) -> Optional[str]:
        """
        处理一条消息。

        返回 ``None`` 表示不是 CC 消息，交回回复重放逻辑；
        返回字符串表示 CC 的回复（空字符串表示处理了但不回复）。
        """
        text = (request.text or "").strip()
        if not text:
            return None

        parts = text.split(maxsplit=1)
        cmd = parts[0]
        key = self._session_key(request)

        if cmd == "/ccd":
            if not self._config.cc_enabled:
                return "CC 功能已禁用。"
            error = self._scope_error(request)
            if error:
                return error
            return await self._end(key)

        if cmd == "/cc":
            if not self._config.cc_enabled:
                return "CC 功能已禁用。"
            error = self._scope_error(request)
            if error:
                return error
            prompt = parts[1].strip() if len(parts) > 1 else ""
            return await self._start(key, request, prompt)

        if cmd == "/path":
            if not self._config.cc_enabled:
                return "CC 功能已禁用。"
            error = self._scope_error(request)
            if error:
                return error
            argument = parts[1].strip() if len(parts) > 1 else ""
            return await self._start_in_path(key, request, argument)

        if cmd == "/q":
            if not self._config.cc_enabled:
                return "CC 功能已禁用。"
            error = self._scope_error(request)
            if error:
                return error
            return self._list_suspended(key)

        if cmd == "/r":
            if not self._config.cc_enabled:
                return "CC 功能已禁用。"
            error = self._scope_error(request)
            if error:
                return error
            argument = parts[1].strip() if len(parts) > 1 else ""
            return self._restore(key, request, argument)

        session = self._sessions.get(key)
        if session is None:
            return None

        if session.busy:
            return _BUSY_REPLY
        if self._expired(session):
            self._sessions.pop(key, None)
            self._suspend(session)
            return "CC 会话已超时结束，请重新发送 /cc <prompt>。"

        if not session.first_prompt:
            session.first_prompt = text
        return await self._run_turn(session, text)

    # ── 命令处理 ──

    async def _start_in_path(
        self, key: str, request: ChatRequest, argument: str
    ) -> str:
        """``/path <目录>, <问题>``：在指定目录新建会话。"""
        path_text, prompt = self._split_path_command(argument)
        if not path_text:
            return _PATH_USAGE_REPLY

        try:
            workdir = Path(path_text).expanduser()
            if not workdir.is_absolute():
                workdir = self._config.cc_workdir / workdir
            workdir = workdir.resolve()
        except (OSError, RuntimeError) as exc:
            return f"⚠️ 无法解析路径：{path_text}（{exc}）"

        if not workdir.exists():
            return f"⚠️ 工作目录不存在：{workdir}\n{_PATH_USAGE_REPLY}"
        if not workdir.is_dir():
            return f"⚠️ 不是目录：{workdir}"

        reply = await self._start(key, request, prompt, workdir=workdir)
        if not prompt:
            return _PATH_ENTERED_REPLY.format(workdir=workdir)
        return reply

    @staticmethod
    def _split_path_command(argument: str) -> tuple[str, str]:
        """把 /path 后的内容拆成（目录, 问题），中英文逗号均可。"""
        parts = re.split(r"[,，]", argument, maxsplit=1)
        path_text = parts[0].strip()
        prompt = parts[1].strip() if len(parts) > 1 else ""
        return path_text, prompt

    async def _start(
        self,
        key: str,
        request: ChatRequest,
        prompt: str,
        workdir: Optional[Path] = None,
    ) -> str:
        old = self._sessions.pop(key, None)
        if old is not None:
            self._cancel(old)
            self._suspend(old)
            logger.info("CC session replaced: chat=%s old=%s", key, old.uuid)

        now = time.monotonic()
        session = CCSession(
            key=key,
            chat_id=request.conversation_id,
            uuid=str(uuid.uuid4()),
            created_at=now,
            last_active=now,
            first_prompt=prompt,
            started_at=now_iso(),
            workdir=str(workdir or self._config.cc_workdir),
        )
        self._sessions[key] = session
        logger.info("CC session started: chat=%s uuid=%s", key, session.uuid)

        if not prompt:
            return _ENTERED_REPLY

        reply = await self._run_turn(session, prompt)

        # 被 /ccd 或新的 /cc 替换掉时不重复回复
        if self._sessions.get(key) is not session:
            return reply

        if not session.last_ok:
            self._sessions.pop(key, None)
            logger.warning("CC session init failed: chat=%s", key)
            if not reply:
                return "⚠️ CC 会话创建失败，请重新发送 /cc 或 /path。"
        return reply

    async def _end(self, key: str) -> str:
        session = self._sessions.pop(key, None)
        if session is None:
            return _NO_SESSION_REPLY

        self._cancel(session)
        self._suspend(session)
        logger.info("CC session ended: chat=%s uuid=%s", key, session.uuid)
        return "已结束 CC 会话。"

    def _list_suspended(self, key: str) -> str:
        """列出当前会话挂起的记录：序号 + 第一次提问。"""
        records = self._suspended.list(key)
        if not records:
            return _NO_SUSPENDED_REPLY

        lines = ["挂起的会话（发送 /r <序号> 恢复，默认最近一次）："]
        for index, record in enumerate(records, 1):
            lines.append(
                f"{index}. {self._summarize(record.get('first_prompt', ''))}"
            )
        return "\n".join(lines)

    def _restore(self, key: str, request: ChatRequest, argument: str) -> str:
        """恢复指定序号的挂起会话；不传序号时恢复最近一次。"""
        records = self._suspended.list(key)
        if not records:
            return _NO_SUSPENDED_REPLY

        index = 1
        if argument:
            try:
                index = int(argument)
            except ValueError:
                index = 0
        if index < 1 or index > len(records):
            return f"会话序号无效：{argument}\n发送 /q 查看挂起的会话列表。"

        record = records[index - 1]
        target_uuid = str(record.get("uuid") or "")
        if not target_uuid:
            return "该会话记录缺少 uuid，无法恢复。"

        # Claude 会话按工作目录隔离，恢复时必须回到原目录
        workdir_text = str(record.get("workdir") or "")
        workdir = (
            Path(workdir_text) if workdir_text else self._config.cc_workdir
        )
        if not workdir.is_dir():
            return f"⚠️ 工作目录不存在：{workdir}\n该会话无法恢复。"

        # 当前活动会话转为挂起，再切换到目标会话
        old = self._sessions.pop(key, None)
        if old is not None:
            self._cancel(old)
            self._suspend(old)

        self._suspended.remove(key, target_uuid)
        now = time.monotonic()
        session = CCSession(
            key=key,
            chat_id=request.conversation_id,
            uuid=target_uuid,
            created_at=now,
            last_active=now,
            session_created=True,
            first_prompt=str(record.get("first_prompt") or ""),
            started_at=str(record.get("created_at") or ""),
            workdir=str(workdir),
        )
        self._sessions[key] = session
        logger.info(
            "CC session restored: chat=%s uuid=%s index=%s",
            key,
            target_uuid,
            index,
        )
        return (
            f"已恢复会话 #{index}：{self._summarize(session.first_prompt)}\n"
            "发送消息继续对话，/ccd 结束。"
        )

    def _suspend(self, session: CCSession) -> None:
        """把会话记入挂起列表；未成功创建的会话无法恢复，不记录。"""
        if not session.session_created or not session.uuid:
            return
        self._suspended.add(
            session.key,
            uuid=session.uuid,
            first_prompt=session.first_prompt,
            workdir=session.workdir,
            created_at=session.started_at,
            last_active=now_iso(),
        )

    @staticmethod
    def _summarize(text: object, limit: int = 60) -> str:
        """把首次提问压成一行，供 /q 展示。"""
        compact = " ".join(str(text or "").split()) or "（无首次提问）"
        if len(compact) <= limit:
            return compact
        return compact[:limit].rstrip() + "…"

    # ── 单轮执行 ──

    async def _run_turn(self, session: CCSession, prompt: str) -> str:
        session.busy = True
        session.cancelled = False
        session.timed_out = False
        session.last_active = time.monotonic()
        started = time.monotonic()

        try:
            async with self._semaphore:
                if session.cancelled:
                    return ""

                cli = self._cli_path()
                if cli is None:
                    return (
                        f"⚠️ 未找到本地 Claude CLI（{self._config.cc_cli}），"
                        "请检查 PATH 或 config.yaml 的 cc.cli。"
                    )

                argv = self._build_argv(cli, session)
                try:
                    proc = await asyncio.create_subprocess_exec(
                        *argv,
                        cwd=session.workdir or str(self._config.cc_workdir),
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                        start_new_session=True,
                    )
                except OSError as exc:
                    return f"⚠️ 启动 Claude CLI 失败：{exc}"

                session.proc = proc
                timer: Optional[asyncio.Task] = None
                if self._config.cc_timeout > 0:
                    timer = asyncio.create_task(self._timeout_proc(session, proc))
                    self._track(timer)

                try:
                    stdout, stderr = await proc.communicate(
                        input=prompt.encode("utf-8")
                    )
                except asyncio.CancelledError:
                    self._signal(proc, signal.SIGTERM)
                    raise
                finally:
                    if timer is not None:
                        timer.cancel()
                    session.proc = None

                if session.cancelled:
                    return ""
                return self._format_result(session, proc, stdout, stderr)
        finally:
            session.busy = False
            session.last_active = time.monotonic()
            logger.info(
                "CC turn done: chat=%s uuid=%s elapsed=%.1fs cancelled=%s timed_out=%s",
                session.key,
                session.uuid,
                time.monotonic() - started,
                session.cancelled,
                session.timed_out,
            )

    def _build_argv(self, cli: str, session: CCSession) -> list[str]:
        cfg = self._config
        argv = [
            cli,
            "-p",
            "--output-format",
            "json",
            "--permission-mode",
            cfg.cc_permission_mode,
        ]
        if cfg.cc_restricted:
            argv.append("--restricted")
        if cfg.cc_model.strip():
            argv += ["--model", cfg.cc_model.strip()]
        if cfg.cc_max_budget_usd > 0:
            argv += ["--max-budget-usd", f"{cfg.cc_max_budget_usd:g}"]

        # --restricted 会忽略用户 settings；鉴权/模型等配置常在其中，
        # 因此显式通过 --settings 加载（已验证可恢复 Not logged in 问题）。
        if self._settings_path is not None and (
            cfg.cc_restricted or cfg.cc_settings.strip()
        ):
            argv += ["--settings", str(self._settings_path)]

        if session.session_created:
            argv += ["--resume", session.uuid]
        else:
            argv += ["--session-id", session.uuid]
            if cfg.cc_system_prompt.strip():
                argv += ["--append-system-prompt", cfg.cc_system_prompt.strip()]

        argv += list(cfg.cc_extra_args)
        return argv

    def _format_result(
        self,
        session: CCSession,
        proc: asyncio.subprocess.Process,
        stdout: bytes,
        stderr: bytes,
    ) -> str:
        raw_out = _ANSI_RE.sub("", stdout.decode("utf-8", "replace")).strip()
        # 自定义模型名（如 deepseek-*）不在 CLI 内置模型表里，CLI 每个进程都会
        # 往 stderr 打一条告警；它与真实失败无关，兜底展示时过滤掉。
        raw_err = "\n".join(
            line
            for line in _ANSI_RE.sub(
                "", stderr.decode("utf-8", "replace")
            ).splitlines()
            if not line.startswith("[claude-code:unrecognized_model]")
        ).strip()
        data = self._parse_json(raw_out)

        result = ""
        is_error = proc.returncode != 0
        session.last_ok = False

        if isinstance(data, dict):
            session_id = data.get("session_id")
            if session_id:
                session.uuid = str(session_id)
                session.session_created = True

            value = data.get("result")
            if isinstance(value, str):
                result = value
            elif value is not None:
                result = json.dumps(value, ensure_ascii=False)

            is_error = bool(data.get("is_error")) or is_error

            cost = data.get("total_cost_usd")
            if isinstance(cost, (int, float)):
                logger.info(
                    "CC cost: chat=%s uuid=%s usd=%.4f",
                    session.key,
                    session.uuid,
                    cost,
                )
        else:
            result = raw_out

        if session.timed_out:
            return (
                f"⚠️ Claude 推理超时（{self._config.cc_timeout:.0f} 秒），"
                "已终止本轮。"
            )

        if is_error:
            detail = self._error_detail(data, result, raw_err)
            detail = self._truncate(detail, 1500)
            logger.warning(
                "CC turn error: chat=%s rc=%s subtype=%s detail=%s",
                session.key,
                proc.returncode,
                data.get("subtype") if isinstance(data, dict) else None,
                detail,
            )
            reply = f"⚠️ Claude 调用失败：{detail}"
            logger.info("CC reply sent: chat=%s text=%s", session.key, reply)
            return reply

        if proc.returncode == 0:
            session.session_created = True
        session.last_ok = True

        if not result:
            result = raw_out or "（Claude 没有返回内容）"
        return self._truncate(result)

    def _error_detail(self, data, result: str, raw_err: str) -> str:
        """提取失败原因：优先使用 CLI 的结构化错误字段。"""
        subtype = data.get("subtype") if isinstance(data, dict) else None
        if subtype == "error_max_budget_usd":
            return (
                f"本轮预算已用尽（上限 ${self._config.cc_max_budget_usd:g}）。"
                "可调大 config.yaml 的 cc.max_budget_usd 后重试。"
            )

        errors = data.get("errors") if isinstance(data, dict) else None
        if isinstance(errors, list) and errors:
            return "; ".join(str(item) for item in errors)
        return result or raw_err or "未知错误"

    # ── 进程管理 ──

    async def _timeout_proc(
        self, session: CCSession, proc: asyncio.subprocess.Process
    ) -> None:
        await asyncio.sleep(self._config.cc_timeout)
        if proc.returncode is None:
            session.timed_out = True
            logger.warning(
                "CC turn timed out: chat=%s uuid=%s", session.key, session.uuid
            )
            self._signal(proc, signal.SIGTERM)
            try:
                await asyncio.wait_for(proc.wait(), 5)
            except asyncio.TimeoutError:
                self._signal(proc, signal.SIGKILL)

    def _cancel(self, session: CCSession) -> None:
        session.cancelled = True
        proc = session.proc
        if proc is not None and proc.returncode is None:
            self._signal(proc, signal.SIGTERM)
            task = asyncio.create_task(self._kill_later(proc))
            self._track(task)

    async def _kill_later(self, proc: asyncio.subprocess.Process) -> None:
        await asyncio.sleep(2.0)
        if proc.returncode is None:
            self._signal(proc, signal.SIGKILL)

    @staticmethod
    def _signal(proc: asyncio.subprocess.Process, sig: int) -> None:
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    def _track(self, task: asyncio.Task) -> None:
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def abort_all(self) -> None:
        """Bot 停止时立即终止所有 Claude 子进程，并保存为挂起会话。"""
        for session in self._sessions.values():
            session.cancelled = True
            self._suspend(session)
            proc = session.proc
            if proc is not None and proc.returncode is None:
                self._signal(proc, signal.SIGKILL)
        self._sessions.clear()

    async def shutdown(self) -> None:
        self.abort_all()
        if self._bg_tasks:
            await asyncio.gather(*list(self._bg_tasks), return_exceptions=True)

    # ── 工具方法 ──

    @staticmethod
    def _session_key(request: ChatRequest) -> str:
        if request.group_id:
            return f"{request.conversation_id}:{request.sender_id or ''}"
        return request.conversation_id

    def _scope_error(self, request: ChatRequest) -> Optional[str]:
        if not self._config.cc_workdir.is_dir():
            return f"⚠️ CC 工作目录不存在：{self._config.cc_workdir}"
        if request.group_id and not self._config.cc_allow_groups:
            return "暂不支持在群聊中使用 /cc。"
        if self._allowed:
            user_id = request.sender_id or request.conversation_id
            if user_id not in self._allowed:
                return (
                    "无权使用 /cc。\n"
                    f"请将以下 ID 加入 config.yaml 的 cc.allowed_users：{user_id}"
                )
        return None

    def _expired(self, session: CCSession) -> bool:
        if self._config.cc_idle_timeout <= 0 or session.busy:
            return False
        return (
            time.monotonic() - session.last_active
            > self._config.cc_idle_timeout
        )

    def _resolve_settings_path(self) -> Optional[Path]:
        """定位要显式传给 CLI 的 settings 文件。"""
        raw = self._config.cc_settings.strip()
        if raw:
            path = Path(raw).expanduser()
            if path.is_file():
                return path
            logger.warning("CC settings 文件不存在：%s", path)
            return None

        config_dir = Path(
            os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude"))
        ).expanduser()
        default = config_dir / "settings.json"
        return default if default.is_file() else None

    def _cli_path(self) -> Optional[str]:
        cli = self._config.cc_cli.strip()
        if not cli:
            return None
        if os.sep in cli or (os.altsep and os.altsep in cli):
            path = Path(cli).expanduser()
            return str(path) if path.is_file() and os.access(path, os.X_OK) else None
        return shutil.which(cli)

    def _truncate(self, text: str, limit: Optional[int] = None) -> str:
        limit = limit if limit is not None else self._config.cc_max_output_chars
        limit = max(1, limit)
        text = text.strip()
        if len(text) <= limit:
            return text
        return text[:limit].rstrip() + "\n…（已截断）"

    @staticmethod
    def _parse_json(raw: str):
        if not raw:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            start = raw.find("{")
            end = raw.rfind("}")
            if start != -1 and end > start:
                try:
                    return json.loads(raw[start : end + 1])
                except json.JSONDecodeError:
                    return None
        return None
