# -*- coding: utf-8 -*-
"""电棍活字印刷（/活字印刷）：素材、拼字规则、原声大碟、指令接线。"""

import array
import asyncio
import os
import sys
import tempfile
import types
import wave

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ["QQ_BOT_GROUP_CONTEXT"] = "0"
os.environ["QQ_BOT_MEMORY"] = "0"
os.environ["QQ_BOT_USAGE"] = "0"
os.environ["QQ_BOT_RANDOM_REPLY"] = "0"
os.environ["QQ_BOT_WEBSEARCH"] = "0"
os.environ["QQ_BOT_OTTO_COOLDOWN"] = "0"
os.environ["QQ_BOT_OTTO_MAX_CHARS"] = "60"
os.environ["QQ_BOT_OTTO_YSDD"] = "1"
os.environ["QQ_BOT_TEXT_KEY"] = "test-key"
os.environ["QQ_BOT_CHAT_DB"] = os.path.join(tempfile.mkdtemp(), "chat.db")
os.environ["QQ_BOT_USAGE_DB"] = os.path.join(tempfile.mkdtemp(), "usage.db")

import bot  # noqa: E402
import otto  # noqa: E402
import raw_events  # noqa: E402
import uploader  # noqa: E402

failures = 0


def check(label: str, ok: bool, extra="") -> None:
    global failures
    suffix = f" -> {extra}" if extra and not ok else ""
    print(f"  [{'OK' if ok else 'FAIL'}] {label}{suffix}")
    if not ok:
        failures += 1


class FakeUploader:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.calls: list[tuple] = []

    async def upload_c2c_voice(self, openid, path, name=None):
        if self.fail:
            raise uploader.UploadError("850019 富媒体文件格式不支持")
        self.calls.append(("c2c_voice", openid, name, os.path.getsize(path)))
        return "otto-voice-c2c"

    async def upload_group_voice(self, gid, path, name=None):
        if self.fail:
            raise uploader.UploadError("850019 富媒体文件格式不支持")
        self.calls.append(("group_voice", gid, name, os.path.getsize(path)))
        return "otto-voice-group"


class FakeMessage:
    def __init__(self, text: str = "", msg_id: str = "o1", user: str = "U1"):
        self.id = msg_id
        self.content = text
        self.group_openid = "G1"
        self.author = types.SimpleNamespace(user_openid=user, member_openid=user)
        self.attachments = []
        self.replies: list = []
        self.raw_replies: list = []

    async def reply(self, content=None, **kwargs):
        self.replies.append(content)
        self.raw_replies.append(kwargs)
        return None


async def main() -> int:
    print("[1] 配置与素材")
    check("素材可用", otto.available() is True)
    check("默认开启", otto.enabled() is True and otto.ysdd_enabled() is True)
    check("默认最多 60 字", otto.max_chars() == 60, otto.max_chars())
    kit = otto._kit()
    check("拼音表 >2 万字", len(kit.pinyin_table) > 20000, len(kit.pinyin_table))
    check("单字素材齐全", len(kit.token_names) >= 350, len(kit.token_names))
    check("原声大碟 28 段", len(kit.ysdd_names) == 28, len(kit.ysdd_names))

    print("[2] 拼字规则")
    pieces, hits = kit.pieces("大家好啊")
    check("整句原声大碟", hits == 1 and len(pieces) == 1 and pieces[0][0] == "ysdd", pieces)
    pieces, hits = kit.pieces("我是电棍")
    check("我是电棍 命中原声", hits == 1 and pieces[0][0] == "ysdd", pieces)
    pieces, hits = kit.pieces("今天来点大家想看的东西")
    check("长句原声大碟", hits == 1 and len(pieces) == 1, pieces)
    pieces, hits = kit.pieces("米浴说得道理")
    check("同音也能触发原声大碟", hits == 1 and pieces[0][0] == "ysdd", pieces)

    pieces, hits = kit.pieces("abc")
    check(
        "英文字母按电棍读法",
        hits == 0 and [p[1] for p in pieces] == ["ei", "bi", "xi"],
        pieces,
    )
    pieces, hits = kit.pieces("草")
    check("汉字按拼音取素材", hits == 0 and pieces == [("tokens", "cao")], pieces)
    pieces2, _ = kit.pieces("草！！  ")
    check("标点空格忽略", pieces2 == pieces, pieces2)
    pieces, hits = kit.pieces("再Q")
    check("字母混合原声触发", hits == 1 and pieces[0][0] == "ysdd", pieces)

    os.environ["QQ_BOT_OTTO_YSDD"] = "0"
    pieces, hits = kit.pieces("我是电棍")
    check(
        "关闭原声大碟后按字拼",
        hits == 0 and len(pieces) == 4 and all(p[0] == "tokens" for p in pieces),
        pieces,
    )
    os.environ["QQ_BOT_OTTO_YSDD"] = "1"

    print("[3] 音频合成")
    wav = otto.render("我是电棍")
    with wave.open(__import__("io").BytesIO(wav), "rb") as w:
        ch, sw, sr, nf = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        raw = w.readframes(nf)
    check("WAV 参数 44.1k/单声道/16bit", (ch, sw, sr) == (1, 2, 44100), (ch, sw, sr))
    check("有音频内容", nf > 0 and len(raw) == nf * 2, nf)
    samples = array.array("h")
    samples.frombytes(raw)
    check("不是全静音", samples and max(abs(x) for x in samples) > 1000, max(abs(x) for x in samples) if samples else 0)
    wav2 = otto.render("abc")
    check("不同文字音频不同", wav2 != wav)
    check("纯标点无字可念抛错", _raises_otto(lambda: otto.render("！！！")) )
    check("超过上限抛错", _raises_otto(lambda: otto.render("啊" * 61)))
    os.environ["QQ_BOT_OTTO_MAX_CHARS"] = "10"
    check("环境变量可调上限", otto.max_chars() == 10 and _raises_otto(lambda: otto.render("草" * 11)))
    os.environ["QQ_BOT_OTTO_MAX_CHARS"] = "60"

    print("[4] /活字印刷 指令接线")
    orig_render = bot.otto.render
    orig_hit = bot.sensitive.filter.hit
    try:
        bot.otto_cooldown = bot.Cooldown(0)
        up = FakeUploader()
        api = types.SimpleNamespace(_qqbot_uploader=up)
        seen: list[str] = []

        def fake_render(text):
            seen.append(text)
            return orig_render("草")

        bot.otto.render = fake_render

        msg = FakeMessage("/活字印刷 大家好呀")
        ok = await bot.handle_command(msg, api, "c2c", "U1", msg.content)
        check("命中指令", ok is True)
        check("渲染文字正确", seen and seen[-1] == "大家好呀", seen)
        media = [r for r in msg.raw_replies if r.get("msg_type") == 7]
        check("发出语音富媒体", bool(media) and media[-1]["media"]["file_info"] == "otto-voice-c2c", media)
        check("上传私聊语音 otto.wav", up.calls and up.calls[-1][:3] == ("c2c_voice", "U1", "otto.wav"), up.calls)

        msg2 = FakeMessage("/otto 草", msg_id="o2")
        ok = await bot.handle_command(msg2, api, "group", "G1", msg2.content)
        check(
            "别名 /otto + 群聊上传",
            ok is True and up.calls[-1][:3] == ("group_voice", "G1", "otto.wav"),
            up.calls[-1],
        )
        check("/电棍 别名匹配", bool(bot.OTTO_CMD_RE.match("/电棍 草")))

        msg3 = FakeMessage("/活字印刷", msg_id="o3")
        await bot.do_otto(msg3, api, "c2c", "U1", "/活字印刷")
        check("空参数给用法", any(r and "用法：/活字印刷" in r for r in msg3.replies), msg3.replies)

        msg4 = FakeMessage("/活字印刷 " + "草" * 61, msg_id="o4")
        await bot.do_otto(msg4, api, "c2c", "U1", msg4.content)
        check("超长拒绝", any(r and "太长了" in r and "60" in r for r in msg4.replies), msg4.replies)

        bot.sensitive.filter.hit = lambda text: "测试"
        msg5 = FakeMessage("/活字印刷 坏话", msg_id="o5")
        await bot.do_otto(msg5, api, "c2c", "U1", "/活字印刷 坏话")
        check("敏感词拒绝", any(r and "不适合让电棍念" in r for r in msg5.replies), msg5.replies)
        bot.sensitive.filter.hit = orig_hit

        # 冷却
        bot.otto_cooldown = bot.Cooldown(60)
        msg6 = FakeMessage("/活字印刷 草", msg_id="o6")
        await bot.do_otto(msg6, api, "c2c", "U1", "/活字印刷 草")
        check("冷却首次通过", any(r is None for r in msg6.replies) and msg6.raw_replies, msg6.replies)
        msg7 = FakeMessage("/活字印刷 草", msg_id="o7")
        await bot.do_otto(msg7, api, "c2c", "U1", "/活字印刷 草")
        check("冷却拦截", any(r and "冷却中" in r for r in msg7.replies), msg7.replies)
        bot.otto_cooldown = bot.Cooldown(0)

        # 引用消息朗读
        seen.clear()
        msg8 = FakeMessage("/活字印刷", msg_id="o-quote")
        raw_events._remember("o-quote", {"t": "C2C_MESSAGE_CREATE", "d": {
            "id": "o-quote", "message_type": 103,
            "msg_elements": [{"content": "[消息类型] 引用消息\n[消息内容] 引用文字"}],
        }})
        await bot.do_otto(msg8, api, "c2c", "U1", "/活字印刷")
        check("引用消息可念", seen and seen[-1] == "引用文字", seen)
    finally:
        bot.otto.render = orig_render
        bot.sensitive.filter.hit = orig_hit

    # 渲染失败 / 发送失败
    orig_render = bot.otto.render
    try:
        def bad_render(text):
            raise otto.OttoError("素材坏了")
        bot.otto.render = bad_render
        msg9 = FakeMessage("/活字印刷 草", msg_id="o9")
        await bot.do_otto(msg9, api, "c2c", "U1", "/活字印刷 草")
        check("合成失败提示", any(r and "活字印刷失败了" in r and "素材坏了" in r for r in msg9.replies), msg9.replies)
    finally:
        bot.otto.render = orig_render

    bot._file_info_cache.clear()
    bad_api = types.SimpleNamespace(_qqbot_uploader=FakeUploader(fail=True))
    msg10 = FakeMessage("/活字印刷 草", msg_id="o10")
    await bot.do_otto(msg10, bad_api, "c2c", "U1", "/活字印刷 草")
    check("发送失败提示", any(r and "语音发送失败了" in r for r in msg10.replies), msg10.replies)

    print("[5] 帮助接线")
    check("主帮助含活字印刷", "/活字印刷" in bot.HELP_TEXT)
    check("主题帮助 /help 活字印刷", "/活字印刷" in (bot.help_topic("活字印刷") or ""))
    check("别名 /help 电棍", bot.help_topic("电棍") == bot.help_topic("活字印刷"))
    check("别名 /help otto", bot.help_topic("otto") == bot.help_topic("活字印刷"))

    print(f"\n失败 {failures} 项")
    return 1 if failures else 0


def _raises_otto(fn) -> bool:
    try:
        fn()
        return False
    except otto.OttoError:
        return True


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
