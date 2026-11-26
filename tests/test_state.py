"""state.py 的最近会话持久化。"""

from __future__ import annotations

import json
from pathlib import Path

from state import LastChatStore


def test_load_missing(tmp_path):
    assert LastChatStore(tmp_path / "missing.json").load() == {}


def test_save_and_load_roundtrip(tmp_path):
    store = LastChatStore(tmp_path / "nested" / "last.json")
    store.save("chat-id", "token")
    data = store.load()
    assert data["chat_id"] == "chat-id"
    assert data["context_token"] == "token"
    assert "updated_at" in data

    # 返回的是副本，外部修改不影响缓存
    data["chat_id"] = "other"
    assert store.load()["chat_id"] == "chat-id"


def test_save_unchanged_and_empty(tmp_path):
    path = tmp_path / "last.json"
    store = LastChatStore(path)
    store.save("chat-id", "token")
    mtime = path.stat().st_mtime_ns

    store.save("chat-id", "token")
    assert path.stat().st_mtime_ns == mtime

    store.save("", "token")
    assert json.loads(path.read_text(encoding="utf-8"))["chat_id"] == "chat-id"


def test_load_reads_existing_file(tmp_path):
    path = tmp_path / "last.json"
    path.write_text(
        '{"chat_id": "c", "context_token": "t"}', encoding="utf-8"
    )
    assert LastChatStore(path).load() == {"chat_id": "c", "context_token": "t"}


def test_load_corrupt_json(tmp_path):
    path = tmp_path / "last.json"
    path.write_text("{bad", encoding="utf-8")
    assert LastChatStore(path).load() == {}


def test_load_non_dict_json(tmp_path):
    path = tmp_path / "last.json"
    path.write_text("[1, 2]", encoding="utf-8")
    assert LastChatStore(path).load() == {}


def test_load_oserror(tmp_path, monkeypatch):
    path = tmp_path / "last.json"
    path.write_text("{}", encoding="utf-8")

    def boom(self, *args, **kwargs):
        raise OSError("denied")

    monkeypatch.setattr(Path, "read_text", boom)
    assert LastChatStore(path).load() == {}
