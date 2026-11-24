# weAgent — 微信回复重放 Bot

基于 [`wechat-agent-sdk`](https://github.com/AIhubmix/wechat-agent-sdk) 的简易示例工程：

- 收到消息后**原样重放**回复（可选的固定回复规则见 `replies.json`）；
- 工程启动时向目标会话发送 **“启动”** 字样；
- 首次运行在终端扫码登录，登录态自动保存在 `~/.wechat-agent-sdk/`。

> 非官方微信接口，仅用于学习研究。请遵守平台规则，勿用于群发或骚扰。

## 目录结构

```
weAgent/
├── main.py           # 入口：解析参数、装配 Bot、启动
├── config.py         # 配置（环境变量 + 命令行）
├── agent.py          # ReplyReplayAgent：重放回复 + 启动通知
├── state.py          # 记录最近会话，供下次启动时发送“启动”
├── replies.json      # 固定回复规则（可选）
├── requirements.txt
└── data/last_chat.json  # 运行时自动生成，记录最近会话
```

## 安装

```bash
cd /root/project/weAgent
python3 -m pip install -r requirements.txt
```

## 运行

```bash
python3 main.py
```

首次运行会显示二维码链接（安装 `qrcode[pil]` 后直接显示二维码），
使用微信扫码并确认即可。之后会复用保存的登录态。

### “启动”通知发到哪里？

按以下顺序确定目标会话：

1. `--startup-chat-id` / 环境变量 `WECHAT_STARTUP_CHAT_ID` 指定的会话；
2. 本地 `data/last_chat.json` 记录的**最近一次会话**；
3. 都没有时：给机器人随便发一条消息，机器人会先补发“启动”，再重放你的消息。
   此后该会话会被记录，下次启动即可自动收到“启动”。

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

## 配置项

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `WECHAT_ACCOUNT_ID` | `reply-replay` | 账号标识，同一标识复用登录态 |
| `WECHAT_STARTUP_TEXT` | `启动` | 启动通知内容 |
| `WECHAT_STARTUP_CHAT_ID` | 空 | 启动通知的目标会话 id |
| `WECHAT_BOT_TOKEN` | 空 | 直接注入 token，设置后跳过扫码登录 |
| `WECHAT_API_BASE_URL` | SDK 默认 | 自定义 iLink API 地址 |
| `WEAGENT_DATA_DIR` | `./data` | 状态文件目录 |
| `WEAGENT_REPLIES_FILE` | `./replies.json` | 固定回复规则文件 |
| `WEAGENT_LOG_LEVEL` | `INFO` | 日志级别 |

对应的命令行参数：`--account-id`、`--startup-chat-id`、`--startup-text`、
`--log-level`（命令行优先于环境变量）。

## 常见问题

- **启动时没有收到“启动”**：确认 `data/last_chat.json` 中有记录，或通过
  `--startup-chat-id` 指定会话。主动消息依赖最近会话的 `context_token`，
  会话过期可能发送失败；此时给机器人发一条消息会触发补发。
- **登录态失效**：删除 `~/.wechat-agent-sdk/accounts.json`（或其中对应
  `account_id` 的条目）后重新运行扫码。
- **群聊**：收到群消息后会回复到同一会话（部分场景需 @ 机器人才能收到消息）。
