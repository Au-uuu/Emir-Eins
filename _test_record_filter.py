# -*- coding: utf-8 -*-
"""合并转发聊天记录：URL/附件噪声不误触敏感词、附件行压缩、日志截断。"""

import asyncio
import os
import sys
import tempfile
import types

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

TMP = tempfile.mkdtemp(prefix="qqbot_record_")
_words = os.path.join(TMP, "words.txt")
with open(_words, "w", encoding="utf-8") as fh:
    fh.write("gcd\n测试敏感词\n")

os.environ["QQ_BOT_SENSITIVE_WORDS"] = _words
os.environ["QQ_BOT_GROUP_CONTEXT"] = "0"
os.environ["QQ_BOT_MEMORY"] = "0"
os.environ["QQ_BOT_USAGE"] = "0"
os.environ["QQ_BOT_RANDOM_REPLY"] = "0"
os.environ["QQ_BOT_WEBSEARCH"] = "0"
os.environ["QQ_BOT_KB"] = "0"
os.environ["QQ_BOT_TAGGER"] = "0"
os.environ["QQ_BOT_CHAT_DB"] = os.path.join(TMP, "chat.db")
os.environ["QQ_BOT_USAGE_DB"] = os.path.join(TMP, "usage.db")
os.environ["QQ_BOT_TEXT_KEY"] = "test-key"
os.environ["QQ_BOT_QWEN_KEY"] = ""
os.environ["QQ_BOT_TEXT_URL"] = "https://api.deepseek.com/chat/completions"
os.environ["QQ_BOT_TEXT_MODEL"] = "deepseek-flash"
os.environ["QQ_BOT_TEXT_THINKING"] = "disabled"

import bot  # noqa: E402
import sensitive  # noqa: E402

failures = 0


def check(label: str, ok: bool, extra="") -> None:
    global failures
    suffix = f" -> {extra}" if extra and not ok else ""
    print(f"  [{'OK' if ok else 'FAIL'}] {label}{suffix}")
    if not ok:
        failures += 1


RECORD = (
    "=== 消息 1 ===\n"
    "[消息内容] 我的究极操操操帝国完成了\n"
    "[发送者] QQ用户\n"
    "\n"
    "=== 消息 2 ===\n"
    "[消息内容] [群聊的聊天记录]\n"
    "[发送者] QQ用户\n"
    "[消息类型] 合并转发消息\n"
    "--- 第1条 ---\n"
    "    [发送者] QQ用户\n"
    "    [附件1] 类型:图片 文件名:6EE7E3A2E5D037148B6AAF69D4309B15.jpg "
    "尺寸:670x1006 大小:82.6KB "
    "URL:https://multimedia.nt.qq.com.cn/download?appid=1406&fileid=xxGCDxx\n"
    "--- 第2条 ---\n"
    "    [发送者] QQ用户\n"
    "    [附件2] 类型:动图 文件名:63DCC58D55216F41282082619D49B490.jpg "
    "尺寸:240x240 大小:15.7KB "
    "URL:https://multimedia.nt.qq.com.cn/download?appid=1406&fileid=yygcdyy\n"
    "--- 第3条 ---\n"
    "    [发送者] QQ用户\n"
    "    [附件3] 类型:图片 文件名:plain.jpg 尺寸:10x10 大小:1KB "
    "URL:https://example.com/a.png\n"
)


class FakeMessage:
    def __init__(self, text: str):
        self.id = "rec-1"
        self.content = text
        self.group_openid = "G1"
        self.author = types.SimpleNamespace(user_openid="U1", member_openid="U1")
        self.attachments = []
        self.replies = []

    async def reply(self, content=None, **kwargs):
        if content is not None:
            self.replies.append(content)
        return None


async def main() -> int:
    print("[1] 敏感词过滤：URL / 附件噪声不误触")
    check("附件行 URL 里的 gcd 不命中", sensitive.filter.hit(RECORD) is None, sensitive.filter.hit(RECORD))
    check("普通 URL 里的 gcd 不命中", sensitive.filter.hit("看这个 https://x/gcd?a=gcd") is None)
    check("裸 gcd 仍然命中", sensitive.filter.hit("gcd") == "gcd", sensitive.filter.hit("gcd"))
    check("词表正常生效", sensitive.filter.hit("这里有测试敏感词") == "测试敏感词")
    check(
        "正文敏感词 + URL 仍命中",
        sensitive.filter.hit("这里有测试敏感词 https://x/gcd") is not None,
    )

    print("[2] 合并记录附件行压缩")
    compact = bot.compact_record_content(RECORD)
    check("保留消息正文", "我的究极操操操帝国完成了" in compact)
    check("图片/动图占位", "    [图片]" in compact and "    [动图]" in compact, compact[-300:])
    check("去掉 URL 与文件名", "http" not in compact and "fileid" not in compact and "6EE7" not in compact)
    check("普通文本不变", bot.compact_record_content("普通聊天，没有附件") == "普通聊天，没有附件")

    print("[3] 日志截断")
    logged = bot._loggable_content(RECORD)
    check("长记录日志压缩", len(logged) < 400 and "共" in logged and "http" not in logged, logged[:120])
    check("敏感绑定命令仍脱敏", bot._loggable_content("/绑定体力 绝区零 1 ltoken=x") == "[敏感绑定命令]")
    check("短文本日志不变", bot._loggable_content("普通聊天") == "普通聊天")

    print("[4] persona_reply：带 gcd URL 的聊天记录不再被静默")
    calls = []
    appended = []
    orig_gen = bot.persona.generate
    orig_avail = bot.persona.available
    orig_append = bot.append_chat
    orig_chat = bot.chat
    orig_dmin = bot.CHAT_DELAY_MIN
    orig_dmax = bot.CHAT_DELAY_MAX
    orig_split = bot.CHAT_SPLIT
    orig_cool = bot.chat_cooldown
    try:
        async def fake_gen(history, text, scope="", **kwargs):
            calls.append(text)
            return "【考察】你这操操操帝国图也太多了。"

        async def fake_append(scope, user_text, reply_text):
            appended.append((scope, user_text, reply_text))

        class FakeChat:
            async def history(self, scope):
                return []

            async def summary(self, scope):
                return ""

        bot.persona.generate = fake_gen
        bot.persona.available = lambda: True
        bot.append_chat = fake_append
        bot.chat = FakeChat()
        bot.CHAT_DELAY_MIN = 0.0
        bot.CHAT_DELAY_MAX = 0.0
        bot.CHAT_SPLIT = False
        bot.chat_cooldown = bot.Cooldown(0)
        bot.penguin.context = lambda text: ""
        bot.arkenemy.context = lambda text: ""
        bot.arkdata.context = lambda text: ""
        bot.arklore.context = lambda text: ""
        bot.kb.context = lambda text: ""
        bot.meme.render = lambda text: ""

        msg = FakeMessage(RECORD)
        await bot.persona_reply(msg, "c2c:U1", RECORD, api=types.SimpleNamespace())
        check("模型被调用（不再静默）", len(calls) == 1, calls)
        check("模型看到消息正文", bool(calls) and "我的究极操操操帝国完成了" in calls[0])
        check("模型看到的是压缩占位", bool(calls) and "[图片]" in calls[0] and "[动图]" in calls[0])
        check("模型输入不含 URL/gcd", bool(calls) and "http" not in calls[0] and "xxGCDxx" not in calls[0])
        check("已回复人格消息", bool(msg.replies) and "帝国" in msg.replies[-1], msg.replies)
        check("记忆里存压缩后的内容", bool(appended) and appended[-1][1] == compact, len(appended[-1][1]) if appended else None)
    finally:
        bot.persona.generate = orig_gen
        bot.persona.available = orig_avail
        bot.append_chat = orig_append
        bot.chat = orig_chat
        bot.CHAT_DELAY_MIN = orig_dmin
        bot.CHAT_DELAY_MAX = orig_dmax
        bot.CHAT_SPLIT = orig_split
        bot.chat_cooldown = orig_cool

    print(f"\n失败 {failures} 项")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
