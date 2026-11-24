"""记录最近一次收到消息的会话，用于下次启动时发送“启动”通知。"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger("weagent.state")


class LastChatStore:
    """把最近会话的 chat_id / context_token 持久化到本地 JSON 文件。"""

    def __init__(self, path: Path):
        self._path = path
        self._cached: Optional[dict] = None

    def load(self) -> dict:
        """读取最近会话；文件不存在或损坏时返回空字典。"""
        if self._cached is not None:
            return dict(self._cached)

        if self._path.exists():
            try:
                data = json.loads(self._path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._cached = data
                    return dict(data)
            except (OSError, json.JSONDecodeError) as exc:
                logger.warning("读取会话记录失败：%s", exc)

        self._cached = {}
        return {}

    def save(self, chat_id: str, context_token: str = "") -> None:
        """记录最近会话（内容未变化时不重复写盘）。"""
        if not chat_id:
            return

        current = self.load()
        if (
            current.get("chat_id") == chat_id
            and current.get("context_token") == context_token
        ):
            return

        data = {
            "chat_id": chat_id,
            "context_token": context_token,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(tmp, self._path)
        self._cached = data
