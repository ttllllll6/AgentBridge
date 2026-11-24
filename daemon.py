"""后台运行管理：PID 文件、启动 / 停止 / 重启 / 状态。"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

from config import Config

BASE_DIR = Path(__file__).resolve().parent
MAIN_SCRIPT = BASE_DIR / "main.py"

# 等待子进程完成初始化的时间
START_WAIT = 1.0
# 停止时等待优雅退出的时间，超时后 SIGKILL
STOP_TIMEOUT = 10.0


def pid_path(cfg: Config) -> Path:
    return cfg.state_file.parent / "weagent.pid"


def log_path(cfg: Config) -> Path:
    return cfg.state_file.parent / "weagent.log"


def read_pid(cfg: Config) -> Optional[int]:
    try:
        value = int(pid_path(cfg).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return value if value > 0 else None


def is_alive(pid: int) -> bool:
    """进程存在且不是僵尸进程。"""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True

    # 容器里 PID 1 可能不回收子进程，僵尸进程按已退出处理
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        state = stat.rsplit(")", 1)[1].split()[0]
        return state != "Z"
    except FileNotFoundError:
        return not Path("/proc").is_dir()  # Linux 下 /proc 无此进程即已退出
    except (OSError, IndexError):
        return True


def running_pid(cfg: Config) -> Optional[int]:
    pid = read_pid(cfg)
    if pid is not None and is_alive(pid):
        return pid
    return None


def claim_pid(cfg: Config) -> bool:
    """当前进程占据 PID 文件；已有实例运行时返回 False。"""
    pid = running_pid(cfg)
    if pid is not None and pid != os.getpid():
        print(f"已有实例在运行（PID {pid}）")
        return False
    _write_pid(cfg, os.getpid())
    return True


def release_pid(cfg: Config) -> None:
    if read_pid(cfg) == os.getpid():
        try:
            pid_path(cfg).unlink()
        except OSError:
            pass


def show_status(cfg: Config) -> int:
    pid = running_pid(cfg)
    if pid is None:
        _clean_stale(cfg)
        print("未运行")
        return 1
    print(f"运行中（PID {pid}）")
    print(f"日志：{log_path(cfg)}")
    return 0


def start_background(cfg: Config) -> int:
    pid = running_pid(cfg)
    if pid is not None:
        print(f"已在后台运行（PID {pid}）")
        return 1

    _clean_stale(cfg)
    path = log_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)

    command = [
        sys.executable,
        str(MAIN_SCRIPT),
        "run",
        f"--account-id={cfg.account_id}",
        f"--startup-chat-id={cfg.startup_chat_id}",
        f"--startup-text={cfg.startup_text}",
        f"--log-level={cfg.log_level}",
    ]
    env = os.environ.copy()
    env.setdefault("PYTHONUNBUFFERED", "1")

    with open(path, "ab") as log:
        proc = subprocess.Popen(
            command,
            cwd=str(BASE_DIR),
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
            env=env,
        )

    # 确认子进程已写入 PID，避免“启动成功但立刻退出”
    deadline = time.monotonic() + START_WAIT
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            print(f"启动失败（退出码 {proc.returncode}），最近日志：")
            _print_log_tail(path)
            return 1
        if read_pid(cfg) == proc.pid:
            print(f"已后台启动（PID {proc.pid}）")
            print(f"日志：{path}")
            print("状态：python3 main.py status    停止：python3 main.py stop")
            return 0
        time.sleep(0.05)

    print(f"已后台启动（PID {proc.pid}），日志：{path}")
    return 0


def stop_background(cfg: Config) -> int:
    pid = running_pid(cfg)
    if pid is None:
        _clean_stale(cfg)
        print("未运行")
        return 1

    print(f"正在停止（PID {pid}）…")
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        _clean_stale(cfg)
        print("已停止")
        return 0

    deadline = time.monotonic() + STOP_TIMEOUT
    while time.monotonic() < deadline and is_alive(pid):
        time.sleep(0.1)

    if is_alive(pid):
        print(f"等待 {STOP_TIMEOUT:.0f} 秒仍未退出，强制结束")
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        for _ in range(20):
            if not is_alive(pid):
                break
            time.sleep(0.1)

    if is_alive(pid):
        print("停止失败")
        return 1

    _clean_stale(cfg)
    print("已停止")
    return 0


def restart_background(cfg: Config) -> int:
    if running_pid(cfg) is not None:
        code = stop_background(cfg)
        if code != 0:
            print("停止失败，取消重启")
            return code
    else:
        _clean_stale(cfg)
    return start_background(cfg)


def _write_pid(cfg: Config, pid: int) -> None:
    path = pid_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{pid}\n", encoding="utf-8")


def _clean_stale(cfg: Config) -> None:
    if pid_path(cfg).exists() and running_pid(cfg) is None:
        try:
            pid_path(cfg).unlink()
        except OSError:
            pass


def _print_log_tail(path: Path, lines: int = 15) -> None:
    try:
        content = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return
    for line in content[-lines:]:
        print(f"  {line}")
