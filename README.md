# weAgent — 微信回复重放 Bot

基于 [`wechat-agent-sdk`](https://github.com/AIhubmix/wechat-agent-sdk) 的简易示例工程：

- 收到消息后**原样重放**回复（可选的固定回复规则见 `replies.json`）；
- `/cc <prompt>` 调用本地 Claude CLI 进行多轮推理，`/ccd` 结束会话；
- 工程启动时向目标会话发送 **“机器人已启动 / 账号 / 时间”** 通知；
- 首次运行自动输出登录链接（未安装 `qrcode` 时），登录态自动保存在 `~/.wechat-agent-sdk/`。

> 非官方微信接口，仅用于学习研究。请遵守平台规则，勿用于群发或骚扰。

## 目录结构

```
weAgent/
├── main.py           # 入口：命令分发、装配 Bot、启停
├── daemon.py         # 后台运行管理（PID、start/stop/restart/status）
├── config.py         # 配置（环境变量 + 命令行）
├── agent.py          # ReplyReplayAgent：重放回复 + 启动通知 + 消息路由
├── cc.py             # /cc 多轮 Claude CLI 会话管理
├── state.py          # 记录最近会话，供下次启动时发送“启动”
├── replies.json      # 固定回复规则（可选）
├── requirements.txt
└── data/             # 运行时自动生成
    ├── last_chat.json  # 最近会话
    ├── weagent.pid     # 后台进程 PID
    └── weagent.log     # 后台进程日志
```

## 安装

```bash
cd /root/project/weAgent
python3 -m pip install -r requirements.txt
```

## 运行

### 前台运行

```bash
python3 main.py
```

首次运行会打印登录链接（`requirements.txt` 不包含 `qrcode`，SDK 会自动
输出链接），用微信打开并确认即可。链接 120 秒内未确认会自动重试刷新。
之后会复用保存的登录态，不再打印链接。`Ctrl+C` 优雅退出。

### 后台运行

```bash
python3 main.py start     # 后台启动，日志追加到 data/weagent.log
python3 main.py status    # 查看状态（运行中/未运行）
python3 main.py stop      # 停止（SIGTERM，10 秒未退出则强制结束）
python3 main.py restart   # 重启
```

- PID 文件为 `data/weagent.pid`，同一数据目录只允许一个实例；
- 查看日志：`tail -f data/weagent.log`；首次后台启动时，登录链接也会
  写入该日志；
- 后台进程同样响应 `SIGTERM`，会先取消 Bot 任务、断开连接再退出；
- `start` 会把当前的 `--account-id` / `--startup-chat-id` / `--startup-text`
  / `--log-level` 传给后台进程；用 `restart` 时请带相同的参数。

### 启动通知发到哪里？

按以下顺序确定目标会话：

1. `--startup-chat-id` / 环境变量 `WECHAT_STARTUP_CHAT_ID` 指定的会话；
2. 本地 `data/last_chat.json` 记录的**最近一次会话**；
3. 都没有时：给机器人随便发一条消息，机器人会先补发启动通知，再重放你的
   消息。此后该会话会被记录，下次启动即可自动收到通知。

默认通知内容（`WECHAT_STARTUP_TEXT` 可覆盖，支持 `{account_id}`、`{time}`
占位符）：

```
机器人已启动
账号：{account_id}
时间：{time}
```

`账号` 取自 `--account-id` / `WECHAT_ACCOUNT_ID`，`时间` 为发送时的本地时间。

想手动指定会话，可先运行一次并给机器人发条消息，然后查看
`data/last_chat.json` 里的 `chat_id`，再用 `--startup-chat-id` 固定下来。

## 回复规则

`replies.json` 中键为**完整消息文本**，值为固定回复；未命中时原样重放：

```json
{
  "ping": "pong",
  "帮助": "发送任意文字，我会原样重放。"
}
```

## Claude CLI 多轮推理（/cc）

前置条件：本机已安装并登录 `claude` CLI：

```bash
claude --version
claude auth status
```

### 用法

```text
/cc 看一下 main.py 的命令分发逻辑
……之后直接发消息，继续同一会话……
/ccd
```

- `/cc <prompt>`：新建 CC 会话并立即推理；
- `/cc`：只进入 CC 模式，等待下一条消息；
- CC 模式下普通消息自动续接同一 Claude 会话（`--resume`）；
- `/ccd`：结束会话；如果正在推理，会终止子进程；
- 退出 CC 模式后恢复原来的回复重放逻辑。

### 工作目录与权限

- 默认工作目录为项目根目录，可用 `WECHAT_CC_WORKDIR` 修改；
- 默认调用参数为 `--restricted --permission-mode acceptEdits`：
  - 可以读取、修改项目内文件；
  - 不提供 Bash 等执行类工具；
  - 需要更多工具时通过 `WECHAT_CC_EXTRA_ARGS` 追加 CLI 参数；
- `--restricted` 会忽略用户 settings；如果鉴权或模型配置在
  `~/.claude/settings.json`，本工程会自动通过 `--settings` 加载它
  （可用 `WECHAT_CC_SETTINGS` 指定其他文件）；
- 微信内逐次权限审批尚未实现，计划放在 P2。

### 安全提示

- `WECHAT_CC_ALLOWED_USERS` 为空时，**所有能给 Bot 发消息的人都能使用
  `/cc`**，启动日志会告警；建议配置 wxid 白名单（多个用逗号分隔）；
- CC 能读取和修改项目文件，请在可信环境中使用；
- 群聊默认禁用。

### 会话限制

- 会话只保存在内存，重启 Bot 后需要重新 `/cc`；
- 默认 30 分钟无活动自动结束；
- 单轮默认超时 300 秒、预算 0.5 美元、全局并发 2。

修改代码后需要重启 Bot 才会生效：`python3 main.py restart`。

## 配置项

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `WECHAT_ACCOUNT_ID` | `reply-replay` | 账号标识，同一标识复用登录态 |
| `WECHAT_STARTUP_TEXT` | 见上方模板 | 启动通知内容，支持 `{account_id}`、`{time}` |
| `WECHAT_STARTUP_CHAT_ID` | 空 | 启动通知的目标会话 id |
| `WECHAT_BOT_TOKEN` | 空 | 直接注入 token，设置后跳过扫码登录 |
| `WECHAT_API_BASE_URL` | SDK 默认 | 自定义 iLink API 地址 |
| `WEAGENT_DATA_DIR` | `./data` | 状态文件目录 |
| `WEAGENT_REPLIES_FILE` | `./replies.json` | 固定回复规则文件 |
| `WEAGENT_LOG_LEVEL` | `INFO` | 日志级别 |

对应的命令行参数：`--account-id`、`--startup-chat-id`、`--startup-text`、
`--log-level`（命令行优先于环境变量）。

### `/cc` 配置项

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `WECHAT_CC_ENABLED` | `true` | 是否启用 `/cc` |
| `WECHAT_CC_CLI` | `claude` | Claude CLI 路径 |
| `WECHAT_CC_WORKDIR` | 项目根目录 | 推理工作目录 |
| `WECHAT_CC_ALLOWED_USERS` | 空（允许所有） | wxid 白名单，逗号分隔；建议配置 |
| `WECHAT_CC_ALLOW_GROUPS` | `false` | 是否允许群聊使用 |
| `WECHAT_CC_PERMISSION_MODE` | `acceptEdits` | CLI 权限模式 |
| `WECHAT_CC_RESTRICTED` | `true` | 是否加 `--restricted` |
| `WECHAT_CC_TIMEOUT` | `300` | 单轮超时（秒） |
| `WECHAT_CC_MAX_BUDGET_USD` | `0.5` | 单轮费用上限（0 表示不限制） |
| `WECHAT_CC_MAX_OUTPUT_CHARS` | `8000` | 单轮输出截断长度 |
| `WECHAT_CC_MAX_CONCURRENT` | `2` | 全局并发 Claude 进程数 |
| `WECHAT_CC_IDLE_TIMEOUT` | `1800` | 会话空闲超时（秒） |
| `WECHAT_CC_MODEL` | 空 | 指定模型 |
| `WECHAT_CC_SYSTEM_PROMPT` | 见 `config.py` | 追加的系统提示 |
| `WECHAT_CC_SETTINGS` | 自动探测 `$CLAUDE_CONFIG_DIR/settings.json` 或 `~/.claude/settings.json` | `--restricted` 下显式加载的 CLI settings（鉴权/模型配置） |
| `WECHAT_CC_EXTRA_ARGS` | 空 | 追加 CLI 参数（`shlex` 解析） |

## 常见问题

- **启动时没有收到启动通知**：确认 `data/last_chat.json` 中有记录，或通过
  `--startup-chat-id` 指定会话。主动消息依赖最近会话的 `context_token`，
  会话过期可能发送失败；此时给机器人发一条消息会触发补发。
- **登录态失效**：运行中 SDK 会清空 token 并抛出 `SessionExpiredError`，
  本工程会自动重新登录并打印新的登录链接；链接过期或获取失败会自动重试，
  不会退出进程。重新登录成功后会再次发送“启动”。如需强制重新登录，删除
  `~/.wechat-agent-sdk/accounts.json` 中对应 `account_id` 的条目后重启。
- **群聊**：收到群消息后会回复到同一会话（部分场景需 @ 机器人才能收到消息）。
- **`/cc` 提示 `Not logged in · Please run /login`**：Bot 进程通常没有
  shell 里的 `ANTHROPIC_AUTH_TOKEN` 等变量；如果鉴权配置在
  `~/.claude/settings.json`，本工程会在 `--restricted` 下自动通过
  `--settings` 加载。自定义配置路径可设置 `WECHAT_CC_SETTINGS`。
- **`/cc` 提示未找到 CLI**：确认 Bot 进程的 `PATH` 中包含 `claude`，或设置
  `WECHAT_CC_CLI` 为绝对路径；后台启动时会继承启动终端的 `PATH`。
- **`/cc` 没有执行命令权限**：默认使用 `--restricted`，不提供 Bash；本项目
  当前也不支持微信内逐次审批（计划 P2）。可使用 `WECHAT_CC_EXTRA_ARGS`
  预先放开指定工具，或修改 `WECHAT_CC_RESTRICTED`（注意安全风险）。
