# weAgent — 微信回复重放 Bot

基于 [`wechat-agent-sdk`](https://github.com/AIhubmix/wechat-agent-sdk) 的简易示例工程：

- 收到消息后**原样重放**回复（可选的固定回复规则见 `replies.json`）；
- `/cc <prompt>` 调用本地 Claude CLI 进行多轮推理，`/ccd` 结束会话；
- `/q` 查询挂起的 CC 会话，`/r [序号]` 恢复到指定会话（默认最近一次）；
- `/path <目录>, <问题>` 在指定工作目录新建 CC 会话；
- 工程启动时向目标会话发送 **“机器人已启动 / 账号 / 时间 / 最近提交”** 通知；
- 首次运行自动输出登录链接（未安装 `qrcode` 时），登录态自动保存在 `~/.wechat-agent-sdk/`。

> 非官方微信接口，仅用于学习研究。请遵守平台规则，勿用于群发或骚扰。

## 目录结构

```
weAgent/
├── main.py           # 入口：命令分发、装配 Bot、启停
├── daemon.py         # 后台运行管理（PID、start/stop/restart/status）
├── config.py         # 配置加载：读取并校验 config.yaml
├── config.yaml       # 运行配置（OmegaConf，支持 ${...} 插值）
├── agent.py          # ReplyReplayAgent：重放回复 + 启动通知 + 消息路由
├── cc.py             # /cc 多轮 Claude CLI 会话管理（含 /q、/r）
├── cc_sessions.py    # 挂起会话持久化，供 /q 查询、/r 恢复
├── state.py          # 记录最近会话，供下次启动时发送“启动”
├── history.py        # 聊天历史，按 ISO 周写入 data/history/
├── gitinfo.py        # 读取最后一次 Git 提交（时间 + 信息）
├── replies.json      # 固定回复规则（可选）
├── requirements.txt
└── data/             # 运行时自动生成
    ├── last_chat.json  # 最近会话
    ├── cc_sessions.json # 挂起（可恢复）的 CC 会话
    ├── history/        # 按周保存的聊天记录（2026-W48.json …）
    ├── weagent.pid     # 后台进程 PID
    └── weagent.log     # 后台进程日志
```

## 安装

```bash
cd /root/project/weAgent
python3 -m pip install -r requirements.txt
```

## 测试

```bash
python3 -m pip install -r requirements-dev.txt
python3 -m pytest
```

测试覆盖 `config` / `history` / `state` / `gitinfo` / `agent` / `cc` /
`cc_sessions` / `daemon` / `main`，
通过 `pytest.ini` 与 `.coveragerc` 强制要求覆盖率不低于 90%。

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
- `start` / `restart` 直接读取同一份 `config.yaml`，无需传配置参数。

### 启动通知发到哪里？

按以下顺序确定目标会话：

1. `config.yaml` 中 `startup.chat_id` 指定的会话；
2. 本地 `data/last_chat.json` 记录的**最近一次会话**；
3. 都没有时：给机器人随便发一条消息，机器人会先补发启动通知，再重放你的
   消息。此后该会话会被记录，下次启动即可自动收到通知。

默认通知内容（`config.yaml` 的 `startup.text` 可修改，支持 `{account_id}`、
`{time}`、`{git_time}`、`{git_message}` 占位符）：

```
机器人已启动
账号：{account_id}
时间：{time}
最近提交：{git_time}
提交信息：{git_message}
```

`账号` 取自 `config.yaml` 的 `account_id`，`时间` 为发送时的本地时间；
`最近提交` / `提交信息` 读取工程目录最后一次 Git 提交的时间和标题，
读取失败（如未安装 Git、非 Git 仓库）时显示“未知”。

想手动指定会话，可先运行一次并给机器人发条消息，然后查看
`data/last_chat.json` 里的 `chat_id`，再填入 `config.yaml` 的 `startup.chat_id`。

## 回复规则

`replies.json` 中键为**完整消息文本**，值为固定回复；未命中时原样重放：

```json
{
  "ping": "pong",
  "帮助": "发送任意文字，我会原样重放。"
}
```

## 聊天历史

收到的消息和 Bot 的回复会按 ISO 周记录到 `data/history/2026-W48.json`：

```json
{
  "week": "2026-W48",
  "start": "2026-11-23",
  "end": "2026-11-29",
  "messages": [
    {
      "time": "2026-11-26T14:19:10+08:00",
      "role": "user",
      "chat_id": "wxid_xxx",
      "sender_id": "",
      "group_id": "",
      "text": "你好"
    }
  ]
}
```

- 每收到一条消息就重写当周文件；消息量大时可自行清理旧的周文件；
- 写入失败只记日志，不影响正常回复；
- 无法解析的周文件会备份为 `2026-W48.json.corrupt-<时间戳>`，然后重新开始记录；
- 图片 / 语音等非文本消息以 `[image]`、`[audio]` 等占位记录；
- 主动发送的启动通知不经过消息回调，暂不记录；
- 在 `config.yaml` 中设置 `history.enabled: false` 关闭，`paths.history_dir` 修改目录。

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
/q              # 列出挂起的会话（序号 + 第一次提问）
/r              # 恢复最近一次挂起的会话
/r 2            # 恢复列表中第 2 个会话
/path /root/project/other, 看一下这个工程   # 在指定目录开新会话
```

- `/cc <prompt>`：新建 CC 会话并立即推理；
- `/cc`：只进入 CC 模式，等待下一条消息；
- CC 模式下普通消息自动续接同一 Claude 会话（`--resume`）；
- `/ccd`：结束会话；如果正在推理，会终止子进程；
- `/q`：列出当前会话挂起的记录，显示序号和第一次提问；
- `/r [序号]`：恢复指定会话（不传序号时恢复最近一次）；恢复后直接发消息即可
  续接原上下文，无需重新 `/cc`；
- `/path <目录>, <问题>`：在指定目录新建会话并立即推理；中英文逗号均可，
  以第一个逗号分隔目录和问题（目录本身可以含空格）。不写问题则只进入该目录
  的 CC 模式；相对路径以 `cc.workdir` 为基准。目录不存在或不是目录会返回错误；
- 每个会话记住自己的工作目录，`/q`、`/r` 恢复时会回到原目录执行（Claude
  会话按工作目录隔离）；
- 会话结束（`/ccd`）、空闲超时、被新的 `/cc` 替换或 Bot 正常退出 / 重启时，
  会话会挂起并写入 `data/cc_sessions.json`；挂起记录按会话隔离，每个会话
  最多保留 20 条；
- 退出 CC 模式后恢复原来的回复重放逻辑。

### 工作目录与权限

- 默认工作目录为项目根目录，可用 `cc.workdir` 修改；
- `/cc` 始终使用 `cc.workdir`；`/path` 只影响本次新建的会话，恢复时沿用
  会话原来的工作目录；
- 默认调用参数为 `--restricted --permission-mode acceptEdits`：
  - 可以读取、修改项目内文件；
  - 不提供 Bash 等执行类工具；
  - 需要更多工具时通过 `cc.extra_args` 追加 CLI 参数；
- `--restricted` 会忽略用户 settings；如果鉴权或模型配置在
  `~/.claude/settings.json`，本工程会自动通过 `--settings` 加载它
  （可用 `cc.settings` 指定其他文件）；
- 微信内逐次权限审批尚未实现，计划放在 P2。

### 安全提示

- `cc.allowed_users` 为空时，**所有能给 Bot 发消息的人都能使用
  `/cc`**，启动日志会告警；建议在 `config.yaml` 中配置 wxid 白名单；
- `/path` 允许用消息指定任意已存在目录作为 CC 工作目录，请只对可信用户开放；
- CC 能读取和修改工作目录中的文件，请在可信环境中使用；
- 群聊默认禁用。

### 会话限制

- 活动会话只保存在内存；结束 / 超时 / 重启时会转为挂起记录（`/q` 可查），
  用 `/r` 恢复后继续使用；
- 默认 30 分钟无活动自动结束（下次消息到达时判定并挂起）；
- 挂起记录最多保留 20 条/会话，超出后丢弃最旧的记录；
- 单轮默认超时 300 秒、预算 10 美元、全局并发 2。

修改代码或 `config.yaml` 后需要重启 Bot 才会生效：`python3 main.py restart`。

## 配置项

所有配置集中在工程根目录的 `config.yaml`（OmegaConf 解析，支持 `${...}` 插值），
修改后重启 Bot 生效。常用键如下，完整列表见文件内注释。

| 配置键 | 默认值 | 说明 |
|---|---|---|
| `account_id` | `reply-replay` | 账号标识，同一标识复用登录态 |
| `startup.text` | 见上方模板 | 启动通知内容，支持 `{account_id}`、`{time}`、`{git_time}`、`{git_message}` |
| `startup.chat_id` | 空 | 启动通知的目标会话 id |
| `token` | 空 | 直接注入 token，设置后跳过扫码登录 |
| `api_base_url` | SDK 默认 | 自定义 iLink API 地址 |
| `paths.data_dir` | `data` | 数据目录（状态、日志、聊天历史） |
| `paths.replies_file` | `replies.json` | 固定回复规则文件 |
| `paths.history_dir` | `${paths.data_dir}/history` | 聊天历史目录 |
| `paths.cc_sessions_file` | `${paths.data_dir}/cc_sessions.json` | 挂起会话记录文件 |
| `history.enabled` | `true` | 是否记录聊天历史 |
| `logging.level` | `INFO` | 日志级别 |

### `/cc` 配置项

| 配置键 | 默认值 | 说明 |
|---|---|---|
| `cc.enabled` | `true` | 是否启用 `/cc` |
| `cc.cli` | `claude` | Claude CLI 路径 |
| `cc.workdir` | `.` | 推理工作目录（相对工程目录） |
| `cc.allowed_users` | `[]`（允许所有） | wxid 白名单，建议配置 |
| `cc.allow_groups` | `false` | 是否允许群聊使用 |
| `cc.permission_mode` | `acceptEdits` | CLI 权限模式 |
| `cc.restricted` | `true` | 是否加 `--restricted` |
| `cc.timeout` | `300` | 单轮超时（秒） |
| `cc.max_budget_usd` | `10` | 单轮费用上限（0 表示不限制） |
| `cc.max_output_chars` | `8000` | 单轮输出截断长度 |
| `cc.max_concurrent` | `2` | 全局并发 Claude 进程数 |
| `cc.idle_timeout` | `1800` | 会话空闲超时（秒） |
| `cc.model` | 空 | 指定模型 |
| `cc.system_prompt` | 见 `config.yaml` | 追加的系统提示 |
| `cc.settings` | 自动探测 `$CLAUDE_CONFIG_DIR/settings.json` 或 `~/.claude/settings.json` | `--restricted` 下显式加载的 CLI settings（鉴权/模型配置） |
| `cc.extra_args` | `[]` | 追加 CLI 参数 |

## 常见问题

- **启动时没有收到启动通知**：确认 `data/last_chat.json` 中有记录，或在
  `config.yaml` 中设置 `startup.chat_id`。主动消息依赖最近会话的
  `context_token`，会话过期可能发送失败；此时给机器人发一条消息会触发补发。
- **登录态失效**：运行中 SDK 会清空 token 并抛出 `SessionExpiredError`，
  本工程会自动重新登录并打印新的登录链接；链接过期或获取失败会自动重试，
  不会退出进程。重新登录成功后会再次发送“启动”。如需强制重新登录，删除
  `~/.wechat-agent-sdk/accounts.json` 中对应 `account_id` 的条目后重启。
- **群聊**：收到群消息后会回复到同一会话（部分场景需 @ 机器人才能收到消息）。
- **`/cc` 提示 `Not logged in · Please run /login`**：Bot 进程通常没有
  shell 里的 `ANTHROPIC_AUTH_TOKEN` 等变量；如果鉴权配置在
  `~/.claude/settings.json`，本工程会在 `--restricted` 下自动通过
  `--settings` 加载。自定义配置路径可设置 `cc.settings`。
- **`/cc` 提示未找到 CLI**：确认 Bot 进程的 `PATH` 中包含 `claude`，或将
  `cc.cli` 配置为绝对路径；后台启动时会继承启动终端的 `PATH`。
- **`/cc` 没有执行命令权限**：默认使用 `--restricted`，不提供 Bash；本项目
  当前也不支持微信内逐次审批（计划 P2）。可使用 `cc.extra_args`
  预先放开指定工具，或修改 `cc.restricted`（注意安全风险）。
