# -*- coding: utf-8 -*-
"""DeepSeek 语音（TTS/ASR）、读链接工具与指令接线。"""

import asyncio
import io
import json
import os
import struct
import sys
import tempfile
import types
import urllib.error

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ["QQ_BOT_GROUP_CONTEXT"] = "0"
os.environ["QQ_BOT_MEMORY"] = "0"
os.environ["QQ_BOT_USAGE"] = "0"
os.environ["QQ_BOT_RANDOM_REPLY"] = "0"
os.environ["QQ_BOT_WEBSEARCH"] = "0"
os.environ["QQ_BOT_CUOTU_COOLDOWN"] = "0"
os.environ["QQ_BOT_VOICE_COOLDOWN"] = "0"
os.environ["QQ_BOT_VOICE"] = "1"
os.environ["QQ_BOT_VOICE_REPLY"] = "1"
os.environ["QQ_BOT_TTS_VOICE"] = "stella"
os.environ["QQ_BOT_TTS_MAX_CHARS"] = "50"
os.environ["QQ_BOT_TEXT_KEY"] = "test-key"
os.environ["QQ_BOT_TEXT_URL"] = "https://api.deepseek.com/chat/completions"
os.environ["QQ_BOT_TEXT_MODEL"] = "deepseek-flash"
os.environ["QQ_BOT_TEXT_THINKING"] = "disabled"
os.environ["QQ_BOT_LINK_READ"] = "1"
os.environ["QQ_BOT_CHAT_DB"] = os.path.join(tempfile.mkdtemp(), "chat.db")
os.environ["QQ_BOT_USAGE_DB"] = os.path.join(tempfile.mkdtemp(), "usage.db")
os.environ["QQ_BOT_LINK_READ"] = "1"

import bot  # noqa: E402
import persona  # noqa: E402
import raw_events  # noqa: E402
import uploader  # noqa: E402
import voice  # noqa: E402

failures = 0


def check(label: str, ok: bool, extra="") -> None:
    global failures
    suffix = f" -> {extra}" if extra and not ok else ""
    print(f"  [{'OK' if ok else 'FAIL'}] {label}{suffix}")
    if not ok:
        failures += 1


def fake_wav(payload: bytes = b"\x00\x01" * 64) -> bytes:
    """带 0xFFFFFFFF 占位长度的流式 WAV（和 DeepSeek TTS 返回的头一致）。"""
    return (
        b"RIFF" + struct.pack("<I", 0xFFFFFFFF) + b"WAVEfmt " + b"\x00" * 16
        + b"data" + struct.pack("<I", 0xFFFFFFFF) + payload
    )


def fresh_wav(payload: bytes = b"\x00\x01" * 64) -> bytes:
    good = fake_wav(payload)
    return voice.normalize_wav(good)


class FakeResp:
    def __init__(self, data: bytes):
        self.data = data

    def read(self, *args):
        return self.data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeUploader:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.calls: list[tuple] = []

    async def upload_c2c_voice(self, openid, path, name=None):
        if self.fail:
            raise uploader.UploadError("850019 富媒体文件格式不支持")
        self.calls.append(("c2c_voice", openid, name, os.path.getsize(path)))
        return "voice-file-info-c2c"

    async def upload_group_voice(self, gid, path, name=None):
        if self.fail:
            raise uploader.UploadError("850019 富媒体文件格式不支持")
        self.calls.append(("group_voice", gid, name, os.path.getsize(path)))
        return "voice-file-info-group"

    async def upload_c2c_image(self, openid, path, name=None):
        self.calls.append(("c2c_image", openid, name))
        return "image-file-info"

    async def upload_group_image(self, gid, path, name=None):
        self.calls.append(("group_image", gid, name))
        return "image-file-info"


class FakeMessage:
    def __init__(self, text: str = "", msg_id: str = "m1", user: str = "U1"):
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


class FakeURL:
    """替换 urllib.request.urlopen：记录请求，返回固定响应或抛 HTTP 错误。"""

    def __init__(self, data: bytes | None = None, error: urllib.error.HTTPError | None = None):
        self.data = data
        self.error = error
        self.requests: list = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        if self.error is not None:
            raise self.error
        return FakeResp(self.data or b"")


async def main() -> int:
    print("[1] 配置与参数拆分")
    check("默认音色 stella", voice.tts_voice() == "stella")
    check("音色别名 海星", voice.normalize_voice("海星") == "stella")
    check("音色别名 暗潮", voice.normalize_voice("暗潮") == "tide")
    check("音色别名 未知", voice.normalize_voice("萝莉音") == "")
    check("带音色参数", voice.split_args("暗潮 该起床了") == ("tide", "该起床了"))
    check("不带音色整句保留", voice.split_args("海星真可爱") == ("stella", "海星真可爱"))
    check("空白折叠", voice.clean_text("  你好\n  世界  ") == "你好 世界")
    check("字数上限读取", voice.max_chars() == 50)
    os.environ["QQ_BOT_VOICE"] = "0"
    check("总开关可关", not voice.enabled() and not voice.available() and not voice.auto_reply())
    os.environ["QQ_BOT_VOICE"] = "1"
    check("恢复开启", voice.available() and voice.auto_reply())

    print("[2] WAV 头修正")
    wav = fake_wav()
    fixed = voice.normalize_wav(wav)
    data_at = fixed.find(b"data", 12)
    check("RIFF 长度回填", struct.unpack("<I", fixed[4:8])[0] == len(fixed) - 8)
    check("data 长度回填", struct.unpack("<I", fixed[data_at + 4:data_at + 8])[0] == len(fixed) - data_at - 8)
    check("非 WAV 原样返回", voice.normalize_wav(b"OggS123") == b"OggS123")

    print("[3] TTS / ASR 请求与解析（mock 网络）")
    orig_urlopen = voice.urllib.request.urlopen
    try:
        tts_data = fake_wav()
        fake = FakeURL(data=tts_data)
        voice.urllib.request.urlopen = fake
        out = voice.tts("你好呀", "tide")
        req = fake.requests[0]
        body = json.loads(req.data.decode("utf-8"))
        check("TTS 地址", req.full_url == "https://api.deepseek.com/v1/tools/tts", req.full_url)
        check("TTS 请求体", body == {"text": "你好呀", "voice_id": "tide", "format": "wav"}, body)
        check("TTS 返回 WAV 已修正", out[:4] == b"RIFF" and struct.unpack("<I", out[4:8])[0] == len(out) - 8)
        check("TTS 鉴权头", req.get_header("Authorization") == "Bearer test-key")

        fake = FakeURL(data=json.dumps({"text": " 你好世界 ", "duration_ms": 1200}).encode())
        voice.urllib.request.urlopen = fake
        text = voice.asr(fresh_wav(), "voice.wav")
        req = fake.requests[0]
        check("ASR 地址", req.full_url == "https://api.deepseek.com/v1/tools/asr", req.full_url)
        check("ASR 解析文本", text == "你好世界", text)
        check("ASR multipart 带文件", b'name="file"' in req.data and b"RIFF" in req.data)
        check("ASR content-type", "multipart/form-data; boundary=" in req.get_header("Content-type"))

        err = urllib.error.HTTPError(
            "https://api.deepseek.com/v1/tools/asr", 400, "Bad",
            {}, io.BytesIO(b'{"error":{"message":"bad audio"}}'),
        )
        voice.urllib.request.urlopen = FakeURL(error=err)
        try:
            voice.asr(fresh_wav())
            check("ASR 400 抛出 VoiceFormatError", False)
        except voice.VoiceFormatError as exc:
            check("ASR 400 抛出 VoiceFormatError", "bad audio" in str(exc), str(exc))

        voice.urllib.request.urlopen = FakeURL(data=fresh_wav())
        audio = voice.download_audio("https://example.com/a.wav")
        check("下载语音 WAV", audio[:4] == b"RIFF")
    finally:
        voice.urllib.request.urlopen = orig_urlopen

    print("[4] 语音附件提取与转写兜底")
    msg = FakeMessage(msg_id="voice-1")
    raw_events._remember("voice-1", {"t": "C2C_MESSAGE_CREATE", "d": {
        "id": "voice-1",
        "attachments": [{
            "content_type": "voice",
            "url": "https://multimedia.nt.qq.com.cn/a.silk",
            "voice_wav_url": "https://multimedia.nt.qq.com.cn/a.wav",
            "asr_refer_text": "QQ参考文本",
            "filename": "a.silk",
            "size": 1234,
        }],
    }})
    att = bot.collect_voice_attachment(msg)
    check("识别语音附件", att is not None and att.get("voice_wav_url", "").endswith("a.wav"), att)
    check("占位符是 [语音]", bot.media_placeholder(msg) == "[语音]", bot.media_placeholder(msg))

    orig_avail, orig_dl, orig_asr = voice.available, voice.download_audio, voice.asr_any
    try:
        voice.available = lambda: True
        voice.download_audio = lambda url: fresh_wav()
        voice.asr_any = lambda data: "你好呀"
        got = await bot.transcribe_voice_message(msg)
        check("ASR 转写成功", got == "你好呀", got)

        def boom(data):
            raise voice.VoiceError("asr down")
        voice.asr_any = boom
        got = await bot.transcribe_voice_message(msg)
        check("ASR 失败退回 QQ 参考文本", got == "QQ参考文本", got)
    finally:
        voice.available, voice.download_audio, voice.asr_any = orig_avail, orig_dl, orig_asr

    msg_no_ref = FakeMessage(msg_id="voice-2")
    raw_events._remember("voice-2", {"t": "C2C_MESSAGE_CREATE", "d": {
        "id": "voice-2",
        "attachments": [{"content_type": "voice", "url": "https://x/a.silk"}],
    }})
    check("无兜底返回空串", await bot.transcribe_voice_message(msg_no_ref) == "")

    print("[5] 上传器格式校验")
    uploader._ensure_sendable("x.wav", "voice.wav", uploader.FILE_TYPE_VOICE)
    check("语音允许 wav", True)
    try:
        uploader._ensure_sendable("x.exe", "voice.exe", uploader.FILE_TYPE_VOICE)
        check("语音拒绝 exe", False)
    except uploader.UploadError:
        check("语音拒绝 exe", True)

    print("[6] /语音 指令接线")
    orig_tts = bot.voice.tts
    orig_hit = bot.sensitive.filter.hit
    try:
        bot.voice_cooldown = bot.Cooldown(0)
        seen_tts: list[tuple] = []

        def fake_tts(text, voice_id=None):
            seen_tts.append((text, voice_id))
            return fresh_wav()

        bot.voice.tts = fake_tts

        up = FakeUploader()
        api = types.SimpleNamespace(_qqbot_uploader=up)
        msg = FakeMessage("/语音 海星 早上好呀")
        ok = await bot.handle_command(msg, api, "group", "G1", msg.content)
        check("群聊 /语音 命中指令", ok is True)
        check("TTS 被调用", seen_tts[-1] == ("早上好呀", "stella"), seen_tts)
        check("上传群语音", up.calls and up.calls[-1][:3] == ("group_voice", "G1", "voice.wav"), up.calls)
        media = [r for r in msg.raw_replies if r.get("msg_type") == 7]
        check("发出语音富媒体", bool(media) and media[-1]["media"]["file_info"] == "voice-file-info-group", media)

        msg2 = FakeMessage("/朗读 暗潮 该起床了", msg_id="m2")
        ok = await bot.handle_command(msg2, api, "c2c", "U1", msg2.content)
        check("私聊 /朗读 别名 + 音色", ok is True and seen_tts[-1] == ("该起床了", "tide"), seen_tts)
        check("上传私聊语音", up.calls[-1][:2] == ("c2c_voice", "U1"), up.calls[-1])

        msg3 = FakeMessage("/语音", msg_id="m3")
        await bot.do_voice(msg3, api, "c2c", "U1", "/语音")
        check("空参数给用法", any(r and "用法：/语音" in r for r in msg3.replies), msg3.replies)

        msg4 = FakeMessage("/语音 " + "啊" * 60, msg_id="m4")
        await bot.handle_command(msg4, api, "c2c", "U1", msg4.content)
        check("超长拒绝", any(r and "太长了" in r and "50" in r for r in msg4.replies), msg4.replies)

        bot.sensitive.filter.hit = lambda text: "测试"
        msg5 = FakeMessage("/语音 坏话", msg_id="m5")
        await bot.do_voice(msg5, api, "c2c", "U1", "/语音 坏话")
        check("敏感词拒绝", any(r and "不适合念出来" in r for r in msg5.replies), msg5.replies)
        bot.sensitive.filter.hit = orig_hit

        def fail_tts(text, voice_id=None):
            raise voice.VoiceError("TTS down")

        bot.voice.tts = fail_tts
        msg6 = FakeMessage("/语音 你好", msg_id="m6")
        await bot.do_voice(msg6, api, "c2c", "U1", "/语音 你好")
        check("TTS 失败提示", any(r and "语音合成失败" in r for r in msg6.replies), msg6.replies)

        bot.voice.tts = fake_tts
        bot._file_info_cache.clear()  # 避免同内容命中前面用例的缓存
        bad_up = FakeUploader(fail=True)
        bad_api = types.SimpleNamespace(_qqbot_uploader=bad_up)
        msg7 = FakeMessage("/语音 你好", msg_id="m7")
        await bot.do_voice(msg7, bad_api, "c2c", "U1", "/语音 你好")
        check("发送失败提示", any(r and "语音发送失败" in r for r in msg7.replies), msg7.replies)

        # 引用消息朗读
        msg8 = FakeMessage("/语音", msg_id="voice-quote")
        raw_events._remember("voice-quote", {"t": "C2C_MESSAGE_CREATE", "d": {
            "id": "voice-quote", "message_type": 103,
            "msg_elements": [{"content": "[消息类型] 引用消息\n[消息内容] 念这一句"}],
        }})
        seen_tts.clear()
        await bot.do_voice(msg8, api, "c2c", "U1", "/语音")
        check("引用消息可朗读", seen_tts and seen_tts[-1][0] == "念这一句", seen_tts)
    finally:
        bot.voice.tts = orig_tts
        bot.sensitive.filter.hit = orig_hit

    print("[7] 人格链路：读链接工具参数")
    links = bot._message_links("看看https://a.com/x怎么样，还有 https://b.com/y。")
    check("链接抽取不吃中文", links == ["https://a.com/x", "https://b.com/y"], links)
    captured = {}

    async def fake_retry(prompt, key, history, text, *args, **kwargs):
        captured.update(kwargs)
        return "好的"

    orig_retry = persona._request_with_retry
    orig_prompt = persona.system_prompt
    orig_key = persona.text_key
    try:
        persona._request_with_retry = fake_retry
        persona.system_prompt = lambda: "system"
        persona.text_key = lambda: "test-key"
        check("DeepSeek 官方时启用读链接", persona.link_read_enabled() is True)
        await persona.generate([], "看看这个链接", "c2c:U1", read_links=True)
        check("generate 透传 server_tools", captured.get("server_tools") is True, captured)
        await persona.generate([], "普通聊天", "c2c:U1", read_links=False)
        check("无链接不带工具", captured.get("server_tools") is False, captured)
    finally:
        persona._request_with_retry = orig_retry
        persona.system_prompt = orig_prompt
        persona.text_key = orig_key

    orig_urlopen2 = persona.urllib.request.urlopen
    orig_record = persona.usage_store.record
    try:
        resp = {
            "choices": [{"message": {"role": "assistant", "content": "看完了"}}],
            "usage": {
                "prompt_tokens": 301, "completion_tokens": 10,
                "server_tool_use": {"tool_search": 0, "tool_fetch": 1},
            },
        }
        fake = FakeURL(data=json.dumps(resp, ensure_ascii=False).encode("utf-8"))
        persona.urllib.request.urlopen = fake
        persona.usage_store.record = lambda *a, **k: None
        reply = persona._request_sync(
            "system", "test-key", [], "看看 https://example.com/",
            server_tools=True,
        )
        payload = json.loads(fake.requests[0].data.decode("utf-8"))
        tools = payload.get("tools") or []
        check("请求里带服务端工具", len(tools) == 2 and {t["type"] for t in tools} == {
            "deepseek_web_search", "deepseek_read_url"
        }, tools)
        check("读链接回答正常返回", reply == "看完了", reply)
        persona.urllib.request.urlopen = fake
        persona._request_sync("system", "test-key", [], "普通聊天")
        payload2 = json.loads(fake.requests[-1].data.decode("utf-8"))
        check("普通请求不带 tools", "tools" not in payload2, payload2.get("tools"))
    finally:
        persona.urllib.request.urlopen = orig_urlopen2
        persona.usage_store.record = orig_record

    print("[8] 消息入口：语音消息走转写")
    orig_transcribe = bot.transcribe_voice_message
    orig_persona = bot.persona_reply
    orig_remember = bot.group_ctx.remember
    try:
        calls: list[dict] = []

        async def fake_transcribe(message):
            return "帮我看看这个"

        async def fake_persona(message, scope, content, **kwargs):
            calls.append({"scope": scope, "content": content, **kwargs})

        async def fake_remember(*a, **k):
            return None

        bot.transcribe_voice_message = fake_transcribe
        bot.persona_reply = fake_persona
        bot.group_ctx.remember = fake_remember

        client = object.__new__(bot.MyClient)
        client.api = types.SimpleNamespace()
        client._connection = types.SimpleNamespace(
            state=types.SimpleNamespace(
                robot=types.SimpleNamespace(name="测试机器人")
            )
        )

        c2c_msg = FakeMessage("", msg_id="c2c-voice-1", user="U1")
        raw_events._remember("c2c-voice-1", {"t": "C2C_MESSAGE_CREATE", "d": {
            "id": "c2c-voice-1", "author": {"user_openid": "U1"},
            "attachments": [{"content_type": "voice", "voice_wav_url": "https://x/a.wav"}],
        }})
        await client.on_c2c_message_create(c2c_msg)
        check("单聊语音转写后走人格", bool(calls) and calls[-1]["content"] == "帮我看看这个"
              and calls[-1].get("voice_input") is True, calls)

        calls.clear()
        at_msg = FakeMessage("", msg_id="at-voice-1", user="U2")
        raw_events._remember("at-voice-1", {"t": "GROUP_AT_MESSAGE_CREATE", "d": {
            "id": "at-voice-1", "group_openid": "G1",
            "author": {"member_openid": "U2"},
            "attachments": [{"content_type": "voice", "voice_wav_url": "https://x/b.wav"}],
        }})
        await client.on_group_at_message_create(at_msg)
        check("群@语音转写后走人格", bool(calls) and calls[-1]["scope"] == "group:G1"
              and calls[-1]["content"] == "帮我看看这个", calls)
    finally:
        bot.transcribe_voice_message = orig_transcribe
        bot.persona_reply = orig_persona
        bot.group_ctx.remember = orig_remember

    print("[9] 私聊收到语音时，人格回复自动走语音（失败退回文字）")
    orig_gen = bot.persona.generate
    orig_avail2 = bot.persona.available
    orig_append = bot.append_chat
    orig_chat = bot.chat
    orig_dmin = bot.CHAT_DELAY_MIN
    orig_dmax = bot.CHAT_DELAY_MAX
    orig_split = bot.CHAT_SPLIT
    orig_cool = bot.chat_cooldown
    orig_tts2 = bot.voice.tts
    try:
        async def fake_gen(history, text, scope="", **kwargs):
            return "好的呀"

        async def noop_append(scope, user_text, reply_text):
            return None

        class FakeChat:
            async def history(self, scope):
                return []

            async def summary(self, scope):
                return ""

        bot.persona.generate = fake_gen
        bot.persona.available = lambda: True
        bot.append_chat = noop_append
        bot.chat = FakeChat()
        bot.CHAT_DELAY_MIN = 0.0
        bot.CHAT_DELAY_MAX = 0.0
        bot.CHAT_SPLIT = False
        bot.chat_cooldown = bot.Cooldown(0)
        bot._file_info_cache.clear()
        bot.voice.tts = lambda text, voice_id=None: fresh_wav()
        up2 = FakeUploader()
        api2 = types.SimpleNamespace(_qqbot_uploader=up2)
        vm = FakeMessage("语音输入", msg_id="persona-voice-1", user="U9")
        await bot.persona_reply(vm, "c2c:U9", "语音输入", voice_input=True, api=api2)
        media = [r for r in vm.raw_replies if r.get("msg_type") == 7]
        texts = [r for r in vm.replies if r]
        check("语音回复发语音条", bool(media) and not texts, (media, texts))
        check("语音回复走 c2c 上传", up2.calls and up2.calls[-1][:2] == ("c2c_voice", "U9"), up2.calls)

        async def long_gen(history, text, scope="", **kwargs):
            return "啊" * 60  # 超过本用例 max_chars=50

        bot.persona.generate = long_gen
        vm2 = FakeMessage("再来", msg_id="persona-voice-2", user="U9")
        await bot.persona_reply(vm2, "c2c:U9", "再来", voice_input=True, api=api2)
        check("太长退回文字", any(r for r in vm2.replies if r), vm2.replies)

        bot.persona.generate = fake_gen
        bot.voice.tts = lambda text, voice_id=None: (_ for _ in ()).throw(voice.VoiceError("x"))
        vm3 = FakeMessage("再试", msg_id="persona-voice-3", user="U9")
        await bot.persona_reply(vm3, "c2c:U9", "再试", voice_input=True, api=api2)
        check("TTS 失败退回文字", any(r for r in vm3.replies if r), vm3.replies)
    finally:
        bot.persona.generate = orig_gen
        bot.persona.available = orig_avail2
        bot.append_chat = orig_append
        bot.chat = orig_chat
        bot.CHAT_DELAY_MIN = orig_dmin
        bot.CHAT_DELAY_MAX = orig_dmax
        bot.CHAT_SPLIT = orig_split
        bot.chat_cooldown = orig_cool
        bot.voice.tts = orig_tts2

    print("[10] 帮助接线")
    check("主帮助含语音", "【语音】" in bot.HELP_TEXT and "/语音" in bot.HELP_TEXT)
    check("主题帮助 /help 语音", "语音" in bot.help_topic("语音") and "/语音" in bot.help_topic("语音"))
    check("别名 /help 朗读", bot.help_topic("朗读") == bot.help_topic("语音"))
    check("正则匹配 /说话", bool(bot.VOICE_CMD_RE.match("/说话 你好")))

    print(f"\n失败 {failures} 项")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
