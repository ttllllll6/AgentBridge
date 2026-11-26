"""聊天历史：按 ISO 周把记录写入独立的 JSON 文件。"""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

logger = logging.getLogger("weagent.history")


def week_key(day: Optional[date] = None) -> str:
    """返回日期所属的 ISO 周标识，如 ``2026-W48``。"""
    day = day or date.today()
    iso = day.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def week_range(week: str) -> tuple[str, str]:
    """由 ISO 周标识反推周一 / 周日日期，写入文件头便于阅读。"""
    year, number = week.split("-W")
    monday = date.fromisocalendar(int(year), int(number), 1)
    return monday.isoformat(), (monday + timedelta(days=6)).isoformat()


class ChatHistoryStore:
    """按周持久化聊天记录。

    - 每个 ISO 周（周一至周日）一个文件：``<dir>/2026-W48.json``；
    - 文件结构：``{"week", "start", "end", "messages": [...]}``；
    - 写入采用“临时文件 + 原子替换”，进程中断不会留下半个文件；
    - 无法解析的周文件会改名备份为 ``<name>.corrupt-<时间戳>``，随后以
      空文件重新开始记录，避免坏文件永久关停该周；
    - 读写失败只记录日志并跳过本条，不影响 Bot 正常回复。
    """

    def __init__(self, directory: Path, enabled: bool = True):
        self._dir = Path(directory)
        self._enabled = enabled
        self._week: Optional[str] = None
        self._data: Optional[dict] = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    def path_for(self, day: Optional[date] = None) -> Path:
        """返回指定日期所属周的历史文件路径。"""
        return self._dir / f"{week_key(day)}.json"

    def record(
        self,
        role: str,
        text: str,
        *,
        chat_id: str = "",
        sender_id: str = "",
        group_id: str = "",
        when: Optional[datetime] = None,
    ) -> bool:
        """追加一条聊天记录，返回是否成功写入。"""
        if not self._enabled:
            return False

        when = when or datetime.now().astimezone()
        entry = {
            "time": when.isoformat(timespec="seconds"),
            "role": role,
            "chat_id": chat_id,
            "sender_id": sender_id,
            "group_id": group_id,
            "text": text,
        }

        try:
            data = self._load(week_key(when.date()))
        except (OSError, ValueError, TypeError) as exc:
            logger.warning("读取聊天历史失败（%s），本条记录已跳过", exc)
            return False

        data["messages"].append(entry)
        try:
            self._save(data)
        except (OSError, ValueError, TypeError) as exc:
            # 回滚内存中的条目，避免下次写盘时混入已宣告失败的记录
            data["messages"].pop()
            logger.warning("写入聊天历史失败（%s），本条记录已跳过", exc)
            return False
        return True

    # ── 内部实现 ──

    def _load(self, week: str) -> dict:
        """读取（并缓存）某一周的历史文件；跨周时自动切换。"""
        if self._data is not None and self._week == week:
            return self._data

        path = self._dir / f"{week}.json"
        data = None
        if path.exists():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except OSError as exc:
                # 读不了（权限等）时保留原文件，等下次再试
                raise ValueError(f"读取 {path.name} 失败：{exc}") from exc
            except json.JSONDecodeError as exc:
                self._quarantine(path, f"JSON 解析失败：{exc}")
                data = None

            if data is not None and (
                not isinstance(data, dict)
                or not isinstance(data.get("messages"), list)
            ):
                self._quarantine(path, "结构不正确")
                data = None

        if data is None:
            start, end = week_range(week)
            data = {"week": week, "start": start, "end": end, "messages": []}
        data.setdefault("week", week)

        self._week = week
        self._data = data
        return data

    def _quarantine(self, path: Path, reason: str) -> None:
        """把无法解析的周文件改名备份，之后由调用方以空文件重新开始。"""
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = path.with_name(f"{path.name}.corrupt-{stamp}")
        try:
            os.replace(path, backup)
        except OSError as exc:
            raise ValueError(
                f"{path.name} 无法解析（{reason}），备份失败：{exc}"
            ) from exc
        logger.warning(
            "聊天历史 %s 无法解析（%s），已备份为 %s，本周重新开始记录",
            path.name,
            reason,
            backup.name,
        )

    def _save(self, data: dict) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        path = self._dir / f"{data['week']}.json"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(tmp, path)
