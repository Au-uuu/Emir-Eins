# -*- coding: utf-8 -*-
"""聊天记录理解链路：记录识别、图片提取、空回复重试、记录不丢上下文、不误触发搜索。"""

import asyncio
import io
import json
import logging
import os
import sys
import tempfile
import types

from PIL import Image

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

TMP = tempfile.mkdtemp(prefix="qqbot_record_understanding_")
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
os.environ["QQ_BOT_VL_DESCRIBE"] = "1"

import bot  # noqa: E402
import group_context  # noqa: E402
import persona  # noqa: E402

failures = 0


def check(label: str, ok: bool, extra="") -> None:
    global failures
    suffix = f" -> {extra}" if extra and not ok else ""
    print(f"  [{'OK' if ok else 'FAIL'}] {label}{suffix}")
    if not ok:
        failures += 1


def png_bytes(color=(200, 60, 90), size=(16, 16)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def make_record(n_images: int = 2) -> str:
    parts = ["[群聊的聊天记录]"]
    parts.append("=== 消息 1 ===\n[发送者] Yun.")
    for i in range(1, n_images + 1):
        parts.append(
            f"[附件{i}] 类型:图片 文件名:img{i}.jpg 尺寸:100x100 大小:1KB "
            f"URL:https://multimedia.nt.qq.com.cn/download?fileid=recimg{i}"
        )
    parts.append("=== 消息 2 ===\n[消息内容] 小米宣发无敌了\n[发送者] Yun.")
    parts.append("=== 消息 3 ===\n[消息内容] 还真是\n[发送者] 布奇烤肉")
    return "\n".join(parts) + "\n"


class FakeMessage:
    def __init__(self, text: str, msg_id: str = "rec-1"):
        self.id = msg_id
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
    print("[1] 聊天记录识别与上下文存储内容")
    rec = make_record(2)
    check("识别 [群聊的聊天记录]", bot.is_chat_record_content(rec) is True)
    check("识别 [杰鸽的聊天记录]", bot.is_chat_record_content("[杰鸽的聊天记录]\n=== 消息 1 ===") is True)
    check("普通提问不算记录", bot.is_chat_record_content("这条聊天记录里是啥？") is False)
    check("普通文本不算记录", bot.is_chat_record_content("今天聊了啥") is False)
    ctx = bot._context_content(rec)
    check("上下文存压缩后的记录（去 URL 留正文）", "小米宣发无敌了" in ctx and "http" not in ctx and "[图片]" in ctx, ctx[:120])
    long_rec = make_record(1) + ("[消息内容] " + "长" * 700 + "\n[发送者] A\n")
    check("上下文里超长记录截到 500", len(bot._context_content(long_rec)) <= 500)

    import raw_events  # noqa: E402

    mq = FakeMessage("引用提问", "q-1")
    quoted_block = (
        "[消息类型] 引用消息\n" + rec
        + "[附件9] 类型:图片 文件名:" + "x" * 300 + " URL:https://x.example/y.png\n"
        + "[消息内容] 结尾的话\n[发送者] B"
    )
    raw_events._remember(mq.id, {"d": {"msg_elements": [{"content": quoted_block}]}})
    q = bot.quoted_content(mq)
    check("引用聊天记录先压缩附件行再截断", "小米宣发无敌了" in q and "结尾的话" in q and "http" not in q and "xxxx" not in q, q[-120:])

    print("[2] 记录里的图片提取（最多 3 张，meta 记总数）")
    big_rec = make_record(5)
    downloaded = []

    async def fake_download(url):
        downloaded.append(url)
        return png_bytes()

    orig_download = bot.store.download
    orig_avail = bot.persona.available
    orig_vision = bot.persona.vision_enabled
    try:
        bot.store.download = fake_download
        bot.persona.available = lambda: True
        bot.persona.vision_enabled = lambda: True
        meta = {}
        imgs = await bot.collect_vision_images(FakeMessage(""), meta, record_text=big_rec)
        check("只取前 3 张", len(imgs) == 3 and len(downloaded) == 3, (len(imgs), len(downloaded)))
        check("图片按记录顺序取 URL", downloaded == [
            "https://multimedia.nt.qq.com.cn/download?fileid=recimg1",
            "https://multimedia.nt.qq.com.cn/download?fileid=recimg2",
            "https://multimedia.nt.qq.com.cn/download?fileid=recimg3",
        ], downloaded)
        check("meta 记录图片总数 5 / 实际 3", meta.get("record_images_total") == 5 and meta.get("record_images") == 3, meta)
        note = bot.vision_media_note(meta)
        check("媒体说明写明共有 5 张附前 3 张", "共有 5 张图片" in note and "前 3 张" in note and "转发聊天记录" in note, note)
        check("普通文本不提取记录图片", await bot.collect_vision_images(FakeMessage(""), {}, record_text="普通聊天 URL:https://x/a.png") == [])
    finally:
        bot.store.download = orig_download
        bot.persona.available = orig_avail
        bot.persona.vision_enabled = orig_vision

    print("[3] persona_reply：记录给到模型 + 图片给视觉描述 + 不误触发搜索/资料")
    calls = {"describe": [], "generate": [], "append": [], "web": [], "local": []}
    orig_gen = bot.persona.generate
    orig_desc = bot.persona.describe
    orig_avail = bot.persona.available
    orig_vn = bot.persona.vision_enabled
    orig_append = bot.append_chat
    orig_chat = bot.chat
    orig_dmin = bot.CHAT_DELAY_MIN
    orig_dmax = bot.CHAT_DELAY_MAX
    orig_split = bot.CHAT_SPLIT
    orig_cool = bot.chat_cooldown
    orig_dl = bot.store.download
    orig_web_should = bot.websearch.should_search
    orig_web_search = bot.websearch.search
    orig_locals = {
        "penguin": bot.penguin.context,
        "arkenemy": bot.arkenemy.context,
        "arkdata": bot.arkdata.context,
        "arklore": bot.arklore.context,
        "kb": bot.kb.context,
        "meme": bot.meme.render,
    }
    orig_bili_pick = bot.bili.pick_url
    try:
        async def fake_dl(url):
            return png_bytes()

        async def fake_desc(images, video_url=None, hint_text="", session=""):
            calls["describe"].append((len(images), hint_text))
            return "聊天记录里的图片：一张紫色小米汽车宣传海报，带代言人。"

        async def fake_gen(history, text, scope="", **kwargs):
            calls["generate"].append(text)
            return "【报告】记录里是在聊小米汽车宣发。"

        async def fake_append(scope, user_text, reply_text):
            calls["append"].append((scope, user_text, reply_text))

        class FakeChat:
            async def history(self, scope):
                return []

            async def summary(self, scope):
                return ""

        def fail_local(name):
            def _f(*a, **k):
                calls["local"].append(name)
                return ""
            return _f

        def fail_web(*a, **k):
            calls["web"].append("search")
            return "不该出现的联网结果"

        def web_should(*a, **k):
            calls["web"].append("should_search")
            return True

        bot.store.download = fake_dl
        bot.persona.describe = fake_desc
        bot.persona.generate = fake_gen
        bot.persona.available = lambda: True
        bot.persona.vision_enabled = lambda: True
        bot.append_chat = fake_append
        bot.chat = FakeChat()
        bot.CHAT_DELAY_MIN = 0.0
        bot.CHAT_DELAY_MAX = 0.0
        bot.CHAT_SPLIT = False
        bot.chat_cooldown = bot.Cooldown(0)
        bot.websearch.should_search = web_should
        bot.websearch.search = fail_web
        bot.penguin.context = fail_local("penguin")
        bot.arkenemy.context = fail_local("arkenemy")
        bot.arkdata.context = fail_local("arkdata")
        bot.arklore.context = fail_local("arklore")
        bot.kb.context = fail_local("kb")
        bot.meme.render = fail_local("meme")
        bot.bili.pick_url = lambda text: ""

        msg = FakeMessage(rec, "rec-2")
        await bot.persona_reply(msg, "c2c:U1", rec, api=types.SimpleNamespace())
        check("描述了记录里的 2 张图", len(calls["describe"]) == 1 and calls["describe"][0][0] == 2, calls["describe"])
        check("视觉提示说明是转发聊天记录", bool(calls["describe"]) and "转发聊天记录" in calls["describe"][0][1] and "2 张图片" in calls["describe"][0][1], calls["describe"])
        text = calls["generate"][0] if calls["generate"] else ""
        check("模型输入带【聊天记录】说明", "【聊天记录】" in text and "不是当前对话的延续" in text, text[:200])
        check("模型看到视觉描述", "小米汽车宣传海报" in text)
        check("模型看到压缩后的记录正文与占位", "小米宣发无敌了" in text and "布奇烤肉" in text and "[图片]" in text)
        check("模型输入不含附件 URL", "http" not in text and "recimg" not in text)
        check("记录不触发联网搜索", calls["web"] == [], calls["web"])
        check("记录不触发本地资料/梗库检索", calls["local"] == [], calls["local"])
        check("回复已发送", bool(msg.replies) and "小米汽车" in msg.replies[-1], msg.replies)
        compact = bot.compact_record_content(rec)
        check("记忆存压缩后记录 + 回复", bool(calls["append"]) and calls["append"][-1] == ("c2c:U1", compact, "【报告】记录里是在聊小米汽车宣发。"), calls["append"][-1:] if calls["append"] else None)

        print("[4] 记录/图片即使本轮没有回复或触发限流，也保留进上下文")
        calls["append"].clear()
        calls["generate"].clear()
        calls["web"].clear()
        bot.websearch.should_search = lambda *a, **k: False
        bot.websearch.search = lambda *a, **k: ""

        async def none_gen(history, text, scope="", **kwargs):
            calls["generate"].append(text)
            return None

        bot.persona.generate = none_gen
        m2 = FakeMessage(rec, "rec-3")
        await bot.persona_reply(m2, "c2c:U1", rec)
        check("空回复也记入用户记录", len(calls["append"]) == 1 and calls["append"][0] == ("c2c:U1", compact, None), calls["append"])

        calls["append"].clear()
        calls["generate"].clear()
        bot.persona.generate = fake_gen
        bot.chat_cooldown = bot.Cooldown(60)
        bot.chat_cooldown._last.clear()
        m3a = FakeMessage("第一句", "rec-4a")
        await bot.persona_reply(m3a, "c2c:U1", "第一句")
        check("限流前第一句正常回复", len(m3a.replies) == 1, m3a.replies)
        calls["append"].clear()
        calls["generate"].clear()
        m3 = FakeMessage("这条聊天记录里是啥？", "rec-4")
        await bot.persona_reply(m3, "c2c:U1", "这条聊天记录里是啥？")
        check("限流内被跳过的那句也记入上下文", len(calls["append"]) == 1 and calls["append"][0] == ("c2c:U1", "这条聊天记录里是啥？", None) and calls["generate"] == [], (calls["generate"], calls["append"]))
        check("限流内不调用模型也不回复", m3.replies == [] and calls["generate"] == [], (m3.replies, calls["generate"]))
    finally:
        bot.persona.generate = orig_gen
        bot.persona.describe = orig_desc
        bot.persona.available = orig_avail
        bot.persona.vision_enabled = orig_vn
        bot.append_chat = orig_append
        bot.chat = orig_chat
        bot.CHAT_DELAY_MIN = orig_dmin
        bot.CHAT_DELAY_MAX = orig_dmax
        bot.CHAT_SPLIT = orig_split
        bot.chat_cooldown = orig_cool
        bot.store.download = orig_dl
        bot.websearch.should_search = orig_web_should
        bot.websearch.search = orig_web_search
        bot.penguin.context = orig_locals["penguin"]
        bot.arkenemy.context = orig_locals["arkenemy"]
        bot.arkdata.context = orig_locals["arkdata"]
        bot.arklore.context = orig_locals["arklore"]
        bot.kb.context = orig_locals["kb"]
        bot.meme.render = orig_locals["meme"]
        bot.bili.pick_url = orig_bili_pick

    print("[5] 模型空正文（思考模式异常）关闭思考重试一次")
    req_calls = []

    def fake_req(*a, **kw):
        req_calls.append(dict(kw))
        if kw.get("reasoning"):
            return ""
        return "降级后的正文"

    orig_req = persona._request_sync
    try:
        persona._request_sync = fake_req
        got = await persona._request_with_retry("p", "k", [], "t", reasoning="max")
        check("第一次 max 思考返回空 → 自动重试", got == "降级后的正文" and len(req_calls) == 2, (got, req_calls))
        check("重试用的是关闭思考", len(req_calls) == 2 and req_calls[1].get("reasoning") is None and req_calls[1].get("thinking_override") == "disabled", req_calls[1:] if len(req_calls) > 1 else req_calls)

        req_calls.clear()

        def none_req(*a, **kw):
            req_calls.append(dict(kw))
            return None

        persona._request_sync = none_req
        got = await persona._request_with_retry("p", "k", [], "t", reasoning="max")
        check("HTTP/安全拦截返回 None 不重试", got is None and len(req_calls) == 1, req_calls)
    finally:
        persona._request_sync = orig_req

    print("[6] _request_sync：空正文返回 ''，thinking_override 强制关闭思考")
    captured = []
    responses = []

    class FakeResp:
        def __init__(self, data):
            self.data = data

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return self.data

    def fake_urlopen(req, timeout=None):
        captured.append(json.loads(req.data.decode("utf-8")))
        return FakeResp(responses.pop(0))

    orig_urlopen = persona.urllib.request.urlopen
    orig_text_url = os.environ.get("QQ_BOT_TEXT_URL")
    try:
        persona.urllib.request.urlopen = fake_urlopen
        # 1) 正常带思考
        responses.append(json.dumps({"choices": [{"message": {"content": "好的"}}]}).encode("utf-8"))
        out = persona._request_sync("sys", "k", [], "hi", None, None, "s1", reasoning="max")
        check("reasoning=max → thinking enabled + effort max",
              out == "好的" and captured[-1].get("thinking") == {"type": "enabled"} and captured[-1].get("reasoning_effort") == "max",
              (out, captured[-1].get("thinking"), captured[-1].get("reasoning_effort")))
        # 2) thinking_override=disabled：即使传了 reasoning 也强制关闭且不带 effort
        responses.append(json.dumps({"choices": [{"message": {"content": "降级"}}]}).encode("utf-8"))
        out = persona._request_sync("sys", "k", [], "hi", None, None, "s2", reasoning="max", thinking_override="disabled")
        check("thinking_override=disabled → thinking disabled 且无 effort",
              out == "降级" and captured[-1].get("thinking") == {"type": "disabled"} and "reasoning_effort" not in captured[-1],
              (captured[-1].get("thinking"), captured[-1].get("reasoning_effort")))
        # 3) 空正文 + 有 reasoning_tokens → 返回 ""（不是 None），供重试判断
        responses.append(json.dumps({
            "choices": [{"message": {"content": ""}}],
            "usage": {"completion_tokens": 12, "completion_tokens_details": {"reasoning_tokens": 12}},
        }).encode("utf-8"))
        out = persona._request_sync("sys", "k", [], "hi", None, None, "s3", reasoning="max")
        check("空正文返回空串 ''", out == "", repr(out))
    finally:
        persona.urllib.request.urlopen = orig_urlopen
        if orig_text_url is not None:
            os.environ["QQ_BOT_TEXT_URL"] = orig_text_url

    print("[7] 群聊上下文：聊天记录保留更多正文（400 字），普通消息仍 200 字截断")
    os.environ["QQ_BOT_GROUP_CONTEXT"] = "1"
    gc = group_context.GroupContextStore(
        db_path=os.path.join(TMP, "gc.db"),
        max_messages=5,
        minutes=30,
        max_chars=2000,
    )
    rec_long = "[群聊的聊天记录]\n=== 消息 1 ===\n[消息内容] " + "记" * 320
    await gc.remember("G1", "m1", "U1", rec_long, "群友A")
    rendered = await gc.render("G1")
    line1 = [l for l in rendered.splitlines() if "群友A" in l][0]
    check("记录行超过 200 字（保留到 400 内）", len(line1) > 250 and len(line1) < 430, len(line1))
    await gc.remember("G1", "m2", "U2", "普" * 500, "群友B")
    rendered = await gc.render("G1")
    line2 = [l for l in rendered.splitlines() if "群友B" in l][0]
    check("普通长消息仍 200 字截断", len(line2) < 230, len(line2))

    print(f"\n失败 {failures} 项")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
