"""config.py 的加载、插值与错误处理。"""

from __future__ import annotations

from pathlib import Path

import pytest

import config as config_mod
from config import Config, _resolve_path, _section, load_yaml

FULL_YAML = """
account_id: bot
token: tok
api_base_url: http://example
startup:
  text: "hi {account_id}"
  chat_id: chat1
paths:
  data_dir: @TMP@/data
  replies_file: @TMP@/replies.json
  state_file: ${paths.data_dir}/last_chat.json
  history_dir: ${paths.data_dir}/history
  cc_sessions_file: ${paths.data_dir}/cc_sessions.json
history:
  enabled: false
logging:
  level: DEBUG
cc:
  enabled: true
  cli: /bin/echo
  workdir: @TMP@
  allowed_users: [a, b]
  allow_groups: true
  permission_mode: plan
  restricted: false
  timeout: 12
  max_budget_usd: 3
  max_output_chars: 100
  max_concurrent: 1
  idle_timeout: 60
  model: m
  system_prompt: sp
  settings: s.json
  extra_args: ["--x", "1"]
"""

MINIMAL_YAML = """
startup: {}
paths: {}
history: {}
logging: {}
cc: {}
"""


def write_yaml(tmp_path: Path, text: str, name: str = "config.yaml") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_load_full_config(tmp_path):
    path = write_yaml(tmp_path, FULL_YAML.replace("@TMP@", str(tmp_path)))
    cfg = Config.load(path)
    data_dir = tmp_path / "data"

    assert cfg.config_file == path
    assert cfg.account_id == "bot"
    assert cfg.token == "tok"
    assert cfg.api_base_url == "http://example"
    assert cfg.startup_text == "hi {account_id}"
    assert cfg.startup_chat_id == "chat1"
    assert cfg.state_file == data_dir / "last_chat.json"
    assert cfg.replies_file == tmp_path / "replies.json"
    assert cfg.history_dir == data_dir / "history"
    assert cfg.cc_sessions_file == data_dir / "cc_sessions.json"
    assert cfg.history_enabled is False
    assert cfg.log_level == "DEBUG"
    assert cfg.cc_enabled is True
    assert cfg.cc_cli == "/bin/echo"
    assert cfg.cc_workdir == tmp_path
    assert cfg.cc_allowed_users == ("a", "b")
    assert cfg.cc_allow_groups is True
    assert cfg.cc_permission_mode == "plan"
    assert cfg.cc_restricted is False
    assert cfg.cc_timeout == 12.0
    assert cfg.cc_max_budget_usd == 3.0
    assert cfg.cc_max_output_chars == 100
    assert cfg.cc_max_concurrent == 1
    assert cfg.cc_idle_timeout == 60.0
    assert cfg.cc_model == "m"
    assert cfg.cc_system_prompt == "sp"
    assert cfg.cc_settings == "s.json"
    assert cfg.cc_extra_args == ("--x", "1")


def test_load_minimal_config_uses_defaults(tmp_path):
    path = write_yaml(tmp_path, MINIMAL_YAML)
    cfg = Config.load(path)

    assert cfg.account_id == "reply-replay"
    assert cfg.startup_chat_id == ""
    assert cfg.startup_text == config_mod.DEFAULT_STARTUP_TEXT
    assert cfg.history_enabled is True
    assert cfg.state_file == config_mod.BASE_DIR / "data" / "last_chat.json"
    assert (
        cfg.cc_sessions_file
        == config_mod.BASE_DIR / "data" / "cc_sessions.json"
    )
    assert cfg.cc_max_budget_usd == 10.0
    assert cfg.cc_allowed_users == ()
    assert cfg.cc_extra_args == ()


def test_load_uses_default_file(tmp_path, monkeypatch):
    path = write_yaml(tmp_path, MINIMAL_YAML)
    monkeypatch.setattr(config_mod, "DEFAULT_CONFIG_FILE", path)
    assert Config.load().config_file == path


def test_env_vars_are_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("WECHAT_CC_MAX_BUDGET_USD", "1")
    monkeypatch.setenv("WEAGENT_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("WECHAT_ACCOUNT_ID", "from-env")
    path = write_yaml(tmp_path, MINIMAL_YAML)
    cfg = Config.load(path)
    assert cfg.cc_max_budget_usd == 10.0
    assert cfg.log_level == "INFO"
    assert cfg.account_id == "reply-replay"


def test_missing_file_raises(tmp_path):
    with pytest.raises(ValueError, match="读取配置文件失败"):
        Config.load(tmp_path / "missing.yaml")


def test_directory_as_config_raises(tmp_path):
    with pytest.raises(ValueError, match="读取配置文件失败"):
        load_yaml(tmp_path)


def test_invalid_yaml_raises(tmp_path):
    path = write_yaml(tmp_path, "a: [1, 2\n")
    with pytest.raises(ValueError, match="解析配置文件失败"):
        load_yaml(path)


def test_non_mapping_yaml_raises(tmp_path):
    path = write_yaml(tmp_path, "- 1\n- 2\n")
    with pytest.raises(ValueError, match="顶层必须是映射"):
        load_yaml(path)


def test_scalar_yaml_raises(tmp_path):
    path = write_yaml(tmp_path, "42\n")
    with pytest.raises(ValueError, match="读取配置文件失败"):
        load_yaml(path)


def test_missing_section_raises(tmp_path):
    text = "startup: {}\npaths: {}\nlogging: {}\ncc: {}\n"
    path = write_yaml(tmp_path, text)
    with pytest.raises(ValueError, match="history"):
        Config.load(path)


def test_section_invalid_type():
    with pytest.raises(ValueError, match="x"):
        _section({"x": []}, "x")
    with pytest.raises(ValueError, match="y"):
        _section({}, "y")


def test_resolve_path_relative_absolute_and_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert _resolve_path("data") == (config_mod.BASE_DIR / "data").resolve()
    absolute = tmp_path / "abs"
    assert _resolve_path(str(absolute)) == absolute
    assert _resolve_path("~/cfg.yaml") == tmp_path / "cfg.yaml"
