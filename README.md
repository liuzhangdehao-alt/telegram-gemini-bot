# Telegram Gemini 机器人（测试版）

一个最小的 Telegram 机器人：收到消息后调用 Google Gemini（`gemini-4-hydrogen`）生成回答，再发回群里或私聊。

用 Python + Flask 写成，只有 `flask` 和 `requests` 两个依赖，跑在任何能托管 Python 网页服务的地方（例如免费的云托管平台）。

## 它会做什么

- 私聊：每条文字消息都用 Gemini 回答。
- 群聊：只在被 `@` 或者有人回复它发的消息时才回答，不会在群里对每句话都插嘴。
- `/start`：回一段中文介绍。
- 回答用中文，尽量简短。

## 免费额度保护（重要）

Gemini 免费层每天只能调 20 次。本机器人按北京时间的自然日计数：

- 一天内第 20 次调用之后，再收到消息就回「今天的免费额度用完了，明天再来」，不再调用 API。
- 同一个群/私聊同一时间只处理一条消息，后到的直接忽略，防止重复调用烧额度。

## 需要的环境变量

部署时在托管平台的环境变量里设置，**不要写进代码、不要提交到仓库**：

| 变量 | 说明 |
| --- | --- |
| `TELEGRAM_BOT_TOKEN` | 在 Telegram 里找 `@BotFather`，`/newbot` 创建机器人后给的 token |
| `GEMINI_API_KEY` | Google AI Studio 申请的免费 Gemini API Key |
| `BOT_USERNAME` | 可选，机器人用户名（不带 `@`，例如 `my_gemini_bot`）；不填时启动会自动获取 |
| `PORT` | 可选，监听端口，默认 `5000` |

## 部署步骤

1. 把本仓库部署到一个能跑 Python 网页服务的平台，得到一个公开地址，例如 `https://xxx.example.com`。
2. 启动命令：`pip install -r requirements.txt && python bot.py`（生产环境建议用 gunicorn：`gunicorn bot:app`）。
3. 设置环境变量 `TELEGRAM_BOT_TOKEN` 和 `GEMINI_API_KEY`。
4. 打开浏览器访问下面的地址，把 webhook 指到你的服务（把 `<TOKEN>` 和 `<PUBLIC_URL>` 换成你自己的）：

   ```
   https://api.telegram.org/bot<TOKEN>/setWebhook?url=<PUBLIC_URL>/webhook
   ```

   返回 `{"ok":true}` 就是设置成功了。
5. 去 Telegram 里找到你的机器人，发 `/start` 试试。拉进群后，群里 `@` 它或者回复它的消息就能对话。

想取消 webhook（改回轮询调试）可以访问：

```
https://api.telegram.org/bot<TOKEN>/deleteWebhook
```

## 本地测试

```bash
pip install -r requirements.txt
TELEGRAM_BOT_TOKEN=xxx GEMINI_API_KEY=yyy python bot.py
curl http://127.0.0.1:5000/health   # 应返回 {"status":"ok"}
```

## 注意

- 机器人 token 和 API Key 是 secret，只能放在环境变量里，绝不要发给别人、不要贴到群里。
- 免费额度每天 20 次，群里人一多很快就用完，这是测试版的上限。
- 日志里只记 chat id、消息长度和处理结果，不记任何 token / key。
