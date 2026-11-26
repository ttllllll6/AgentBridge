"""history.py 的按周记录、损坏自愈与失败回滚。"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

import history as history_mod
from history import ChatHistoryStore, week_key, week_range

TZ = timezone(timedelta(hours=8))


def dt(day: int, month: int = 11, year: int = 2026, hour: int = 10) -> datetime:
    return datetime(year, month, day, hour, tzinfo=TZ)


def test_week_helpers():
    day = date(2026, 11, 26)
    assert week_key(day) == "2026-W48"
    assert week_key() == week_key(date.today())
    assert week_range("2026-W48") == ("2026-11-23", "2026-11-29")
    with pytest.raises(ValueError):
        week_range("bad")


def test_path_for(tmp_path):
    store = ChatHistoryStore(tmp_path)
    assert store.enabled is True
    assert store.path_for(date(2026, 11, 26)) == tmp_path / "2026-W48.json"


def test_record_disabled(tmp_path):
    store = ChatHistoryStore(tmp_path, enabled=False)
    assert store.enabled is False
    assert store.record("user", "x") is False
    assert not list(tmp_path.glob("*.json"))


def test_record_and_cross_week(tmp_path):
    store = ChatHistoryStore(tmp_path)
    assert store.record(
        "user",
        "你好",
        chat_id="chat",
        sender_id="sender",
        group_id="group",
        when=dt(26),
    )
    assert store.record("bot", "回复", chat_id="chat", when=dt(1, month=12))

    first = json.loads((tmp_path / "2026-W48.json").read_text(encoding="utf-8"))
    assert first["week"] == "2026-W48"
    assert first["start"] == "2026-11-23"
    assert first["end"] == "2026-11-29"
    assert first["messages"] == [
        {
            "time": "2026-11-26T10:00:00+08:00",
            "role": "user",
            "chat_id": "chat",
            "sender_id": "sender",
            "group_id": "group",
            "text": "你好",
        }
    ]

    second = json.loads((tmp_path / "2026-W49.json").read_text(encoding="utf-8"))
    assert second["messages"][0]["text"] == "回复"


def test_record_reuses_cached_week(tmp_path):
    store = ChatHistoryStore(tmp_path)
    assert store.record("user", "one", when=dt(26, hour=9))
    assert store.record("user", "two", when=dt(26, hour=11))
    data = json.loads((tmp_path / "2026-W48.json").read_text(encoding="utf-8"))
    assert [m["text"] for m in data["messages"]] == ["one", "two"]


def test_corrupt_json_is_quarantined(tmp_path):
    store = ChatHistoryStore(tmp_path)
    path = tmp_path / "2026-W48.json"
    path.write_text("{not json", encoding="utf-8")

    assert store.record("user", "还能记录吗", when=dt(26)) is True
    backups = list(tmp_path.glob("2026-W48.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{not json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert [m["text"] for m in data["messages"]] == ["还能记录吗"]


def test_invalid_structure_is_quarantined(tmp_path):
    store = ChatHistoryStore(tmp_path)
    path = tmp_path / "2026-W48.json"
    path.write_text('{"messages": "nope"}', encoding="utf-8")

    assert store.record("user", "ok", when=dt(26)) is True
    assert list(tmp_path.glob("2026-W48.json.corrupt-*"))
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["week"] == "2026-W48"


def test_quarantine_failure_skips_record(tmp_path, monkeypatch):
    store = ChatHistoryStore(tmp_path)
    path = tmp_path / "2026-W48.json"
    path.write_text("{bad", encoding="utf-8")

    def boom(*args, **kwargs):
        raise OSError("cannot rename")

    monkeypatch.setattr(history_mod.os, "replace", boom)
    assert store.record("user", "x", when=dt(26)) is False
    assert path.read_text(encoding="utf-8") == "{bad"


def test_read_oserror_skips_record(tmp_path, monkeypatch):
    store = ChatHistoryStore(tmp_path)
    path = tmp_path / "2026-W48.json"
    path.write_text("{}", encoding="utf-8")

    def boom(self, *args, **kwargs):
        raise OSError("denied")

    monkeypatch.setattr(Path, "read_text", boom)
    assert store.record("user", "x", when=dt(26)) is False


def test_save_failure_rolls_back_cache(tmp_path, monkeypatch):
    store = ChatHistoryStore(tmp_path)
    assert store.record("user", "first", when=dt(26)) is True

    def boom(data):
        raise OSError("disk full")

    monkeypatch.setattr(store, "_save", boom)
    assert store.record("user", "second", when=dt(26)) is False
    assert [m["text"] for m in store._data["messages"]] == ["first"]


def test_serialization_failure_rolls_back(tmp_path):
    store = ChatHistoryStore(tmp_path)
    assert store.record("user", object(), when=dt(26)) is False
    assert store._data["messages"] == []
