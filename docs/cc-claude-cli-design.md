# `/cc` 多轮 Claude CLI 推理功能设计

- **状态**：基础功能已实现（P0/P1）；微信内逐次权限审批延后到 P2
- **日期**：2026-11-25
- **环境**：weAgent / `wechat-agent-sdk` 0.2.1 / Claude Code CLI 2.1.331
- **目标**：在微信回复 Bot 中加入 `/cc <prompt>`，调用本机 `claude` CLI
  进行推理，并在同一微信会话内支持多轮对话，`/ccd` 结束会话。

> 实现摘要：`cc.py` 会话管理、`config.py` 配置、`agent.py` 路由与
> `main.py` 停止时清理均已落地；`/cc`、多轮 `--resume`、`/ccd` 取消、
> 白名单、群聊禁用可用。微信内逐次权限审批（`--permission-prompt-tool`
> + MCP）尚未实现，列入 P2。

## 1. 交互设计

| 输入 | 行为 |
|---|---|
| `/cc <prompt>` | 新建 CC 会话，把 prompt 交给本地 `claude` CLI 推理，进入多轮模式 |
| `/cc`（不带 prompt） | 只新建会话并进入多轮模式，等待下一条消息 |
| 多轮模式下的普通消息 | 自动转发到同一 Claude 会话（`--resume`） |
| `/ccd` | 终止正在运行的推理，结束并清除该会话 |
| 非 CC 模式的普通消息 | 保持现有“回复重放”逻辑不变 |

示例：

```text
用户: /cc 看一下 main.py 的命令分发逻辑
（微信显示“正在输入…”，完成后返回结果）
Bot:  ……结果……
用户: 再解释一下 daemon.py 的 stop 逻辑
Bot:  ……继续同一会话的回答……
用户: /ccd
Bot:  已结束 CC 会话
```

### 命令解析约定

- 命令按行首 token 匹配：`/cc`、`/ccd`，大小写敏感；
- `/cc` 后剩余全部文本作为第一轮 prompt；
- CC 模式下仅拦截 `/cc` 和 `/ccd`，其余消息（包括其他 `/` 开头文本）
  转发给 Claude；
- `/cc` 不带 prompt 时直接进入 CC 模式；
- `/ccd` 在没有活动会话时回复“当前没有进行中的 CC 会话”；
- 群聊中如消息带 `@机器人` 前缀，解析前先剥离 mention（v1 群聊默认禁用）。

## 2. 技术路线（推荐）

直接调用本机 `claude` CLI 的 print 模式，不新增 Python 依赖：

```bash
# 第一轮：创建指定 session
claude -p --output-format json \
  --session-id <uuid> \
  --permission-mode acceptEdits --restricted \
  --settings ~/.claude/settings.json \
  --max-budget-usd 0.50 \
  --append-system-prompt "你通过微信回复，答案尽量简洁，纯文本。"

# 后续轮：续接同一 session
claude -p --output-format json --resume <uuid> ...
```

要点：

- prompt 通过 **stdin** 传入，避免长参数和命令行转义问题；
- 工作目录固定为 `BASE_DIR`（当前即 `/root/project/weAgent`），
  可用 `WECHAT_CC_WORKDIR` 覆盖；
- `--output-format json` 解析 `result`、`is_error`、`session_id`；
  解析失败时回退原始 stdout；
- 每个微信会话生成独立的 UUID 和 Claude 会话，互不串上下文；
- 第一轮成功后记录 `session_id`，后续使用 `--resume`；
- 第一轮失败则清除该会话，要求重新 `/cc`；
- v1 只返回最终结果（WeChat SDK 自带“正在输入”状态）；流式进度放 P2；
- 进度消息如需直接发送，使用 `transport.send_text(chat_id, text, context_token)`，
  不要依赖 SDK 的 `_message_sender`（其 `_active_chat_id` 在多会话并发下不安全）。

> 替代方案：SDK 自带的 `AcpAgent` + `claude-agent-acp` 已有会话管理和流式输出，
> 但需要额外安装 npm/Python 包，且不是直接调用 `claude` CLI，与需求不完全一致，
> 暂不采用。

## 3. 会话模型

- 会话 key：单聊使用 `conversation_id`；v1 暂不支持群聊，避免上下文串台。
- 会话状态：

  ```text
  CCSession:
    key              # conversation_id（群聊时为 conversation_id:sender_id）
    uuid             # 第一轮 --session-id 使用
    created_at
    last_active
    session_created  # 是否可 --resume
    last_ok          # 最近一轮是否成功
    busy             # 当前是否有轮次在跑
    proc             # 当前 claude 子进程
    cancelled        # /ccd 标记
  ```

- 同一会话通过 `busy` 标记串行执行；忙碌时直接回复
  “上一条还在处理，可发送 `/ccd` 终止”，v1 不排队。
- `/ccd` 和新的 `/cc` 走控制路径，不等待正在运行的轮次。
- 全局限制同时运行的 Claude 进程数（如 2 个），避免资源耗尽。
- 空闲超时（如 30 分钟）自动清除会话。
- **`/ccd` 必须在拿锁之前处理**，否则会被正在运行的推理卡住；
  它直接标记取消并终止进程组。
- Bot 退出时（`on_stop`）终止所有 CC 子进程，防止遗留。
- 会话仅存内存，重启后需重新 `/cc`；后续可持久化到
  `data/cc_sessions.json`。

## 4. 进程、超时与错误处理

- 使用 `asyncio.create_subprocess_exec(..., cwd=workdir, stdin=PIPE,
  start_new_session=True)`；
- 默认单轮超时 300 秒；超时先 `SIGTERM` 整个进程组，5 秒后 `SIGKILL`；
- 输出上限（如 8000 字）后截断；SDK 的 `send_text` 会自动分段发送；
- 常见错误回复：
  - 找不到 `claude` → “未找到本地 claude CLI，请检查 PATH 或 WECHAT_CC_CLI”；
  - 未授权用户 → “无权使用 /cc”；
  - CLI 非零退出 / `is_error` → 返回简要错误并记录 stderr；
  - 超时 → “超时已终止，可发送 /cc 重新开始”。
- 记录会话开始/结束、耗时、退出码、费用；不额外打印完整 prompt/输出。
- 子进程环境继承 Bot 进程（`HOME`、`PATH`、Claude 凭据）；后台模式启动时
  需确保 PATH 中包含 `claude`。
- **鉴权注意**：`--restricted` 会忽略用户 settings，而鉴权/模型配置常放在
  `~/.claude/settings.json`（尤其是 `ANTHROPIC_AUTH_TOKEN` / `ANTHROPIC_BASE_URL`）。
  Bot 进程通常没有 shell 里的 `ANTHROPIC_*` 环境变量，因此必须显式加
  `--settings ~/.claude/settings.json`，否则会报
  `Not logged in · Please run /login`。实现中已自动探测
  `$CLAUDE_CONFIG_DIR/settings.json` 或 `~/.claude/settings.json`。

## 5. 安全设计（重点）

`/cc` 等于让微信消息驱动本机 Claude 执行工具，必须显式限制：

1. **用户白名单**：`WECHAT_CC_ALLOWED_USERS=wxid1,wxid2`。当前实现为
   **空 = 允许所有**（启动日志告警，方便个人 Bot 开箱即用）；建议配置。
   wxid 可从 `data/last_chat.json` 的 `chat_id` 获取。如要更严格，可改成
   空即拒绝。
2. **工作目录**：只允许项目目录，不开放 `--add-dir`，不接受消息里指定路径。
3. **权限模式**：默认 `--restricted --permission-mode acceptEdits`——
   可读写项目文件，但禁止 Bash 等执行类工具，且文件工具限制在工作目录。
   确需跑测试时再通过配置放开。
4. **成本限制**：`--max-budget-usd` 默认 0.5 美元/轮，可配置。
5. **群聊**：v1 直接禁用 `/cc`，避免多人共享上下文；后续可按
   `(群, 发送者)` 隔离。
6. **并发与限流**：全局并发上限、单轮超时、输出截断。
7. **微信内逐次审批（P2，未实现）**：通过 `--permission-prompt-tool` +
   自建 MCP 工具，把权限请求发到微信并等待“允许/拒绝”。
   当前 v1 只能预授权，未预授权的工具会被自动拒绝。

## 6. 配置项（已实现）

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `WECHAT_CC_ENABLED` | `true` | 是否启用 `/cc` |
| `WECHAT_CC_CLI` | `claude` | Claude CLI 路径 |
| `WECHAT_CC_WORKDIR` | 项目根目录 | 推理工作目录 |
| `WECHAT_CC_ALLOWED_USERS` | 空（允许所有，告警） | 允许使用 `/cc` 的 wxid，逗号分隔 |
| `WECHAT_CC_PERMISSION_MODE` | `acceptEdits` | CLI 权限模式 |
| `WECHAT_CC_RESTRICTED` | `true` | 是否加 `--restricted` |
| `WECHAT_CC_TIMEOUT` | `300` | 单轮超时（秒） |
| `WECHAT_CC_MAX_BUDGET_USD` | `0.5` | 单轮费用上限 |
| `WECHAT_CC_MAX_OUTPUT_CHARS` | `8000` | 单轮输出截断长度 |
| `WECHAT_CC_MAX_CONCURRENT` | `2` | 全局并发 Claude 进程数 |
| `WECHAT_CC_IDLE_TIMEOUT` | `1800` | 会话空闲超时（秒） |
| `WECHAT_CC_ALLOW_GROUPS` | `false` | 是否允许群聊使用 |
| `WECHAT_CC_MODEL` | 空 | 指定模型 |
| `WECHAT_CC_SYSTEM_PROMPT` | 见 `config.py` | 追加的系统提示 |
| `WECHAT_CC_SETTINGS` | 自动探测 `$CLAUDE_CONFIG_DIR/settings.json` 或 `~/.claude/settings.json` | `--restricted` 下显式加载的 settings（鉴权/模型配置） |
| `WECHAT_CC_EXTRA_ARGS` | 空 | 追加 CLI 参数（`shlex` 解析） |

## 7. 已实现改动

- 新增 `cc.py`：会话管理、命令解析、Claude 子进程调用、取消/超时。
- `config.py`：新增 `WECHAT_CC_*` 配置与解析。
- `agent.py`：在 `chat()` 中优先路由 `/cc`、`/ccd` 和 CC 多轮消息；
  `on_stop()` 清理进程；新增 `abort_cc()`。
- `main.py`：SIGTERM/Ctrl+C 时先 `abort_cc()`，避免子进程拖住退出。
- `README.md`：命令用法、安全说明、配置项。
- 不新增 Python 依赖。

## 8. 测试情况

- 假 `claude` 脚本测试已通过：首轮 `--session-id`、后续 `--resume`、
  stdin prompt、JSON 解析、非 JSON 回退、非零退出、超时、忙碌拒绝、
  `/ccd` 取消、`abort_all`、白名单、群聊禁用、空闲超时、Agent 路由。
- 真实 CLI 冒烟已通过：两轮对话（第二轮 `--resume` 成功）与 `/ccd`。
- 鉴权回归已通过：在模拟 Bot 的干净环境（无 `ANTHROPIC_*`）中，
  经 `--settings ~/.claude/settings.json` 恢复鉴权并正常返回。
- 待办：微信端手工验证，包括后台模式下 PATH/凭据继承。

## 9. 分阶段实施

| 阶段 | 内容 |
|---|---|
| P0（已完成） | 命令解析、单轮调用、会话创建、白名单、超时、错误处理 |
| P1（已完成） | 多轮 `--resume`、`/ccd` 取消、忙碌拒绝、空闲清理、输出截断 |
| P2（待做） | **微信内权限审批（`--permission-prompt-tool` + MCP）**、流式进度、会话持久化、费用/耗时统计、群聊按发送者隔离 |

## 10. 已采用的默认值

1. **权限**：`--restricted --permission-mode acceptEdits`（可读改项目、
   不能跑命令）；微信内逐次审批延后到 P2。
2. **白名单**：为空时允许所有能发消息的人，但启动日志会告警；
   建议配置 `WECHAT_CC_ALLOWED_USERS`。
3. **多轮范围**：v1 仅单聊，群聊默认禁用。
4. **会话**：仅内存、30 分钟空闲超时、重启后需重新 `/cc`。
