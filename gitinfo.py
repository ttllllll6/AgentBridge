"""读取工程所在 Git 仓库的最后一次提交，用于启动通知。"""

from __future__ import annotations

import subprocess
from pathlib import Path

_GIT_TIMEOUT = 3.0
# 提交信息过长会刷屏，超出部分截断
_MAX_MESSAGE_CHARS = 120


def last_commit(repo_dir: Path, timeout: float = _GIT_TIMEOUT) -> tuple[str, str]:
    """
    返回最后一次提交的 ``(时间, 信息)``。

    时间格式为 ``YYYY-MM-DD HH:MM:SS``。不在 Git 仓库、未安装 Git 或
    命令执行失败时返回两个空字符串，由调用方决定如何展示。
    """
    try:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(repo_dir),
                "log",
                "-1",
                "--date=format:%Y-%m-%d %H:%M:%S",
                "--format=%cd%x00%s",
            ],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return "", ""

    output = result.stdout.strip()
    if not output:
        return "", ""

    commit_time, _, subject = output.partition("\0")
    subject = " ".join(subject.split())  # 折叠多余空白/换行
    if len(subject) > _MAX_MESSAGE_CHARS:
        subject = subject[: _MAX_MESSAGE_CHARS - 1] + "…"
    return commit_time.strip(), subject
