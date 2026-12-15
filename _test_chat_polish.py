# -*- coding: utf-8 -*-
"""人格聊天细节优化：时间感知、语音去标签、未识别指令纠错、搜索兜底、用量日志。"""

import asyncio
import json
import os
import re
import sys
import tempfile
import types

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ["QQ_BOT_GROUP_CONTEXT"] = "0"
os.environ["QQ_BOT_MEMORY"] = "0"
os.environ["QQ_BOT_USAGE"] = "0"
os.environ["QQ_BOT_RANDOM_REPLY"] = "0"
os.environ["QQ_BOT_WEBSEARCH"] = "1"
os.environ["QQ_BOT_KB"] = "0"
os.environ["QQ_BOT_TAGGER"] = "0"
os.environ["QQ_BOT_VOICE_COOLDOWN"] = "0"
os.environ["QQ_BOT_TEXT_KEY"] = "test-key"
os.environ["QQ_BOT_TEXT_URL"] = "https://api.deepseek.com/chat/completions"
os.environ["QQ_BOT_TEXT_MODEL"] = "deepseek-flash"
os.environ["QQ_BOT_TEXT_THINKING"] = "disabled"
os.environ["QQ_BOT_CHAT_DB"] = os.path.join(tempfile.mkdtemp(), "chat.db")
os.environ["QQ_BOT_USAGE_DB"] = os.path.join(tempfile.mkdtemp(), "usage.db")

import bot  # noqa: E402
import persona  # noqa: E402
import voice  # noqa: E402

failures = 0


def check(label: str, ok: bool, extra="") -> None:
    global failures
    suffix = f" -> {extra}" if extra and not ok else ""
    print(f"  [{'OK' if ok else 'FAIL'}] {label}{suffix}")
    if not ok:
        failures += 1


class FakeResp:
    def __init__(self, data: bytes):
        self.data = data

    def read(self, *args):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeURL:
    def __init__(self, data: bytes):
        self.data = data
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        return FakeResp(self.data)


class FakeMessage:
    def __init__(self, text: str, user: str = "U1"):
        self.id = "polish-1"
        self.content = text
        self.group_openid = "G1"
        self.author = types.SimpleNamespace(user_openid=user, member_openid=user)
        self.attachments = []
        self.replies = []
        self.raw_replies = []

    async def reply(self, content=None, **kwargs):
        self.replies.append(content)
        self.raw_replies.append(kwargs)
        return None


async def main() -> int:
    print("[1] 语音朗读前清理人设标签")
    spoken = voice.prepare_speech("【注视】又熬夜了？……过来，本机借你靠一会儿。")
    check("去掉句首标签", spoken == "又熬夜了？……过来，本机借你靠一会儿。", spoken)
    spoken2 = voice.prepare_speech("【报告】**任务**完成。")
    check("去标签与 markdown", spoken2 == "任务完成。", spoken2)
    check("只有标签时退回原文", voice.prepare_speech("【笑】") == "【笑】")
    check("普通文本不变", voice.prepare_speech("  你好   世界 ") == "你好 世界")

    print("[2] 北京时间场景提示")
    now_text = bot.beijing_now_text()
    check(
        "北京时间格式",
        bool(re.fullmatch(r"\d{4}-\d{2}-\d{2} 周[一二三四五六日] \d{2}:\d{2}", now_text)),
        now_text,
    )
    check("日期格式", bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", bot._beijing_today())))

    print("[3] Cooldown 有界清理")
    cd = bot.Cooldown(0, maxsize=4)
    for i in range(5):
        cd.allow(f"k{i}")
    check("key 数量受限", len(cd._last) <= 4, len(cd._last))
    check("最近 key 保留", "k4" in cd._last, list(cd._last))

    print("[4] 人格链路：时间 / 未识别指令 / 搜索兜底")
    orig_gen = bot.persona.generate
    orig_avail = bot.persona.available
    orig_append = bot.append_chat
    orig_chat = bot.chat
    orig_dmin = bot.CHAT_DELAY_MIN
    orig_dmax = bot.CHAT_DELAY_MAX
    orig_split = bot.CHAT_SPLIT
    orig_cool = bot.chat_cooldown
    orig_should = bot.websearch.should_search
    orig_search = bot.websearch.search
    orig_link = bot.persona.link_read_enabled
    try:
        async def noop_append(scope, user_text, reply_text):
            return None

        class FakeChat:
            async def history(self, scope):
                return []

            async def summary(self, scope):
                return ""

        bot.append_chat = noop_append
        bot.chat = FakeChat()
        bot.CHAT_DELAY_MIN = 0.0
        bot.CHAT_DELAY_MAX = 0.0
        bot.CHAT_SPLIT = False
        bot.chat_cooldown = bot.Cooldown(0)
        bot.persona.available = lambda: True

        calls: list[dict] = []

        async def fake_gen(history, text, scope="", **kwargs):
            calls.append({
                "history_head": history[0]["content"] if history else "",
                "text": text,
                **kwargs,
            })
            return "【肯定】好的。"

        bot.persona.generate = fake_gen

        # 4a 时间提示：放本轮输入，不进 history 头部（保前缀缓存）
        m = FakeMessage("现在几点了")
        await bot.persona_reply(m, "c2c:U1", "现在几点了", api=types.SimpleNamespace())
        c = calls[-1]
        check("本轮输入带当前时间", "【当前时间】" in c["text"] and "北京时间" in c["text"], c["text"][:60])
        check("history 头部不带时间", "【当前时间】" not in c["history_head"] and "【当前场景】" in c["history_head"], c["history_head"])

        # 4b 未识别斜杠指令
        m2 = FakeMessage("/语言 原神nb")
        await bot.persona_reply(m2, "c2c:U1", "/语言 原神nb", api=types.SimpleNamespace())
        c = calls[-1]
        check("未知指令加纠错提示", "不在本机已登记指令里" in c["text"] and "别编造" in c["text"], c["text"][:100])
        check("未知指令提示保留", "【当前时间】" in c["text"])

        # 4c 两步式搜索成功：不启用服务端工具
        bot.websearch.should_search = lambda text: True
        bot.websearch.search = lambda q: "今日新闻：新活动已上线。"
        bot.persona.link_read_enabled = lambda: True
        calls.clear()
        m3 = FakeMessage("今天有什么新闻")
        await bot.persona_reply(m3, "c2c:U1", "今天有什么新闻", api=types.SimpleNamespace())
        c = calls[-1]
        check("搜索成功注入摘要", "今日新闻" in c["text"], c["text"][:120])
        check("搜索成功不开服务端工具", c.get("read_links") is False, c.get("read_links"))

        # 4d 两步式搜索失败：退回 DeepSeek 服务端深度搜索
        bot.websearch.search = lambda q: ""
        calls.clear()
        m4 = FakeMessage("今天有什么新闻")
        await bot.persona_reply(m4, "c2c:U1", "今天有什么新闻", api=types.SimpleNamespace())
        c = calls[-1]
        check("搜索失败启用服务端搜索", c.get("read_links") is True, c.get("read_links"))
        check("搜索失败带日期与搜索提示", "联网搜索工具已开启" in c["text"] and bot._beijing_today() in c["text"], c["text"][:140])
    finally:
        bot.persona.generate = orig_gen
        bot.persona.available = orig_avail
        bot.append_chat = orig_append
        bot.chat = orig_chat
        bot.CHAT_DELAY_MIN = orig_dmin
        bot.CHAT_DELAY_MAX = orig_dmax
        bot.CHAT_SPLIT = orig_split
        bot.chat_cooldown = orig_cool
        bot.websearch.should_search = orig_should
        bot.websearch.search = orig_search
        bot.persona.link_read_enabled = orig_link

    print("[5] /语音 解析标签后再 TTS")
    orig_tts = bot.voice.tts
    orig_hit = bot.sensitive.filter.hit
    orig_upload = bot._upload_local_voice
    try:
        bot.voice_cooldown = bot.Cooldown(0)
        seen_tts: list[str] = []

        def fake_tts(text, voice_id=None):
            seen_tts.append(text)
            return b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 16 + b"data\x00\x00\x00\x00"

        bot.voice.tts = fake_tts

        async def fake_upload(up, scope, scene_id, path, name, force_fresh=False):
            return "fi-voice"

        bot._upload_local_voice = fake_upload
        msg = FakeMessage("/语音 【报告】你好")
        api = types.SimpleNamespace(_qqbot_uploader=object())
        await bot.do_voice(msg, api, "c2c", "U1", "/语音 【报告】你好")
        check("TTS 收到去标签文本", seen_tts and seen_tts[-1] == "你好", seen_tts)
    finally:
        bot.voice.tts = orig_tts
        bot.sensitive.filter.hit = orig_hit
        bot._upload_local_voice = orig_upload

    print("[6] 用量日志读取 DeepSeek reasoning_tokens")
    orig_urlopen = persona.urllib.request.urlopen
    orig_record = persona.usage_store.record
    logged: list[str] = []
    orig_log_info = persona.log.info
    try:
        resp = {
            "choices": [{"message": {"role": "assistant", "content": "好"}}],
            "usage": {
                "prompt_tokens": 100, "completion_tokens": 80,
                "completion_tokens_details": {"reasoning_tokens": 64},
            },
        }
        fake = FakeURL(json.dumps(resp, ensure_ascii=False).encode("utf-8"))
        persona.urllib.request.urlopen = fake
        persona.usage_store.record = lambda *a, **k: None
        persona.log.info = lambda msg, *args, **kw: logged.append(msg % args if args else msg)
        out = persona._request_sync("sys", "test-key", [], "hi")
        check("调用成功", out == "好", out)
        check("日志含 reasoning=64", any("reasoning=64" in line for line in logged), logged)
    finally:
        persona.urllib.request.urlopen = orig_urlopen
        persona.usage_store.record = orig_record
        persona.log.info = orig_log_info

    print(f"\n失败 {failures} 项")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
