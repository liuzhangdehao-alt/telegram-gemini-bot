#!/usr/bin/env python3
"""Telegram 机器人：用免费 Gemini（gemini-4-hydrogen）回答消息。

部署方式：Webhook 服务。Telegram 把消息 POST 到 /webhook，本程序调用
Gemini 生成回答，再通过 Telegram Bot API 发回群里 / 私聊。

环境变量（部署时在托管平台上设置，不要写进代码或仓库）：
    TELEGRAM_BOT_TOKEN  Telegram 机器人 token（@BotFather 创建机器人后给的）
    GEMINI_API_KEY      Google AI Studio 的免费 Gemini API Key
    BOT_USERNAME        机器人用户名（可选，例如 my_gemini_bot，不带 @；
                        不填时启动会自动调用 getMe 获取）
    PORT                监听端口（可选，默认 5000）

免费额度保护：Gemini 免费层每天 20 次调用。本程序按北京时间
（Asia/Shanghai）的自然日计数，满 20 次后不再调用 API，直接回
“今天的免费额度用完了，明天再来”。

群聊规则：只在被 @ 或者有人回复机器人自己的消息时才回答，避免
在群里对每句话都插嘴。私聊则每条文字消息都回答。

日志里只记 chat id、消息长度和处理结果，绝不记录 token / key。
"""

import logging
import os
import threading
from datetime import datetime, timedelta, timezone

import requests
from flask import Flask, jsonify, request

# ---------------------------------------------------------------- 配置

TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"
GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "gemini-4-hydrogen:generateContent"
)
DAILY_LIMIT = 20  # Gemini 免费层每天最多 20 次调用
SHANGHAI = timezone(timedelta(hours=8))  # 额度按北京时间的自然日计算

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
BOT_USERNAME = os.environ.get("BOT_USERNAME", "")

START_TEXT = (
    "你好，我是由 Gemini 驱动的测试机器人。\n\n"
    "直接发消息给我，我会用 Gemini 回答你。\n"
    "在群里请 @我，或者回复我发过的消息。\n\n"
    "免费额度每天 20 次，用完要等明天。"
)
QUOTA_OUT_TEXT = "今天的免费额度用完了，明天再来"
ERROR_TEXT = "刚才出了一点小问题，稍后再试一次。"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("telegram-gemini-bot")

app = Flask(__name__)

# ---------------------------------------------------------------- 额度计数

_counter_lock = threading.Lock()
_counter_day = None  # 当前计数的日期（北京时间 YYYY-MM-DD）
_calls_today = 0

_processing_lock = threading.Lock()
_processing_chats = set()  # 正在处理消息的 chat id（同一群同一时间只处理一条）


def today_str():
    return datetime.now(SHANGHAI).strftime("%Y-%m-%d")


def quota_available():
    """今天是否还有免费调用次数（不消耗次数，只查询）。"""
    global _counter_day, _calls_today
    with _counter_lock:
        today = today_str()
        if _counter_day != today:
            _counter_day = today
            _calls_today = 0
        return _calls_today < DAILY_LIMIT


def quota_consume():
    """一次 Gemini 调用成功后记一次数。"""
    global _calls_today
    with _counter_lock:
        _calls_today += 1


# ---------------------------------------------------------------- Telegram

def get_bot_username():
    """获取机器人用户名：优先用环境变量，否则启动时调一次 getMe 缓存。"""
    global BOT_USERNAME
    if BOT_USERNAME:
        return BOT_USERNAME
    if not TELEGRAM_BOT_TOKEN:
        return ""
    try:
        resp = requests.get(
            TELEGRAM_API.format(token=TELEGRAM_BOT_TOKEN, method="getMe"),
            timeout=10,
        )
        data = resp.json()
        if data.get("ok"):
            BOT_USERNAME = data["result"].get("username", "")
    except Exception as exc:  # noqa: BLE001 - 启动时拿不到用户名也不致命
        log.warning("getMe failed: %s", exc)
    return BOT_USERNAME


def send_message(chat_id, text):
    """给指定 chat 发一条文字消息（Telegram 单条上限 4096 字符）。"""
    if not TELEGRAM_BOT_TOKEN:
        log.warning("TELEGRAM_BOT_TOKEN not set, skip send to chat %s", chat_id)
        return
    url = TELEGRAM_API.format(token=TELEGRAM_BOT_TOKEN, method="sendMessage")
    requests.post(
        url,
        json={"chat_id": chat_id, "text": text[:4000]},
        timeout=15,
    )


def is_mentioned(message):
    """群消息是否 @ 了本机器人。"""
    text = message.get("text", "")
    username = get_bot_username()
    if username:
        return ("@" + username) in text
    # 用户名未知时：只要消息里带了 @某人 的 mention 实体就当作被 @
    return any(e.get("type") == "mention" for e in message.get("entities", []))


def is_reply_to_bot(message):
    """群消息是否在回复机器人自己发的消息。"""
    reply = message.get("reply_to_message") or {}
    sender = reply.get("from") or {}
    username = get_bot_username()
    if username:
        return sender.get("username") == username
    return bool(sender.get("is_bot"))


def clean_prompt(text):
    """去掉 @机器人 的部分和开头的命令，只把问题本身发给 Gemini。"""
    username = get_bot_username()
    if username:
        text = text.replace("@" + username, "")
    text = text.strip()
    if text.startswith("/"):
        # /start、/ask 之类的命令词去掉，只留后面的问题
        parts = text.split(None, 1)
        text = parts[1] if len(parts) > 1 else ""
    return text.strip()


# ---------------------------------------------------------------- Gemini

def ask_gemini(prompt):
    """调一次 Gemini，返回回答文本。"""
    headers = {
        "x-goog-api-key": GEMINI_API_KEY,
        "Content-Type": "application/json",
    }
    payload = {"contents": [{"parts": [{"text": prompt}]}]}
    resp = requests.post(GEMINI_URL, headers=headers, json=payload, timeout=120)
    resp.raise_for_status()
    data = resp.json()
    return data["candidates"][0]["content"]["parts"][0]["text"]


# ---------------------------------------------------------------- 路由

@app.route("/")
def index():
    return "Telegram Gemini Bot 正在运行。", 200


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


@app.route("/webhook", methods=["POST"])
def webhook():
    update = request.get_json(force=True, silent=True) or {}
    message = update.get("message") or {}
    text = message.get("text", "")
    chat = message.get("chat", {}) or {}
    chat_id = chat.get("id")
    chat_type = chat.get("type", "private")

    if not chat_id or not text:
        return jsonify({"ok": True})

    log.info("update chat_id=%s type=%s len=%d", chat_id, chat_type, len(text))

    # 群聊：只有被 @ 或被回复时才回答
    if chat_type in ("group", "supergroup"):
        if not is_mentioned(message) and not is_reply_to_bot(message):
            log.info("group message ignored (no mention/reply) chat_id=%s", chat_id)
            return jsonify({"ok": True})

    # /start：介绍
    if text.strip().startswith("/start"):
        try:
            send_message(chat_id, START_TEXT)
        except Exception as exc:  # noqa: BLE001
            log.warning("send failed chat_id=%s err=%s", chat_id, exc)
        return jsonify({"ok": True})

    # 同一个群/私聊同一时间只处理一条，后到的直接忽略（防重复调用烧额度）
    with _processing_lock:
        if chat_id in _processing_chats:
            log.info("chat busy, ignored chat_id=%s", chat_id)
            return jsonify({"ok": True})
        _processing_chats.add(chat_id)

    try:
        if not quota_available():
            send_message(chat_id, QUOTA_OUT_TEXT)
            log.info("quota out chat_id=%s", chat_id)
            return jsonify({"ok": True})

        answer = ask_gemini(clean_prompt(text))
        quota_consume()
        send_message(chat_id, answer)
        log.info("replied chat_id=%s answer_len=%d", chat_id, len(answer))
    except Exception as exc:  # noqa: BLE001 - 出错也要回 200，别让 Telegram 反复重推
        log.warning("failed chat_id=%s err=%s", chat_id, exc)
        try:
            send_message(chat_id, ERROR_TEXT)
        except Exception:  # noqa: BLE001
            pass
    finally:
        with _processing_lock:
            _processing_chats.discard(chat_id)

    return jsonify({"ok": True})


if __name__ == "__main__":
    get_bot_username()  # 启动时先拿一次用户名，群里 @ 判断用得上
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port)
