# -*- coding: utf-8 -*-
"""读 GIF 优化：5 帧抽样、重复帧去重、描述预算不被 400 字截断、max 思考默认值。"""

import asyncio
import io
import json
import os
import sys
import tempfile
import types

from PIL import Image

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

for _name in ("QQ_BOT_PASSIVE_REASONING", "QQ_BOT_PROACTIVE_REASONING", "QQ_BOT_GIF_FRAMES"):
    os.environ.pop(_name, None)
os.environ["QQ_BOT_GROUP_CONTEXT"] = "0"
os.environ["QQ_BOT_MEMORY"] = "0"
os.environ["QQ_BOT_USAGE"] = "0"
os.environ["QQ_BOT_RANDOM_REPLY"] = "0"
os.environ["QQ_BOT_WEBSEARCH"] = "0"
os.environ["QQ_BOT_TEXT_KEY"] = "test-key"
os.environ["QQ_BOT_QWEN_KEY"] = "test-key"
os.environ["QQ_BOT_TEXT_URL"] = "https://api.deepseek.com/chat/completions"
os.environ["QQ_BOT_TEXT_MODEL"] = "deepseek-flash"
os.environ["QQ_BOT_TEXT_THINKING"] = "disabled"
os.environ["QQ_BOT_CHAT_DB"] = os.path.join(tempfile.mkdtemp(), "chat.db")
os.environ["QQ_BOT_USAGE_DB"] = os.path.join(tempfile.mkdtemp(), "usage.db")

import bot  # noqa: E402
import image_store  # noqa: E402
import persona  # noqa: E402

failures = 0


def check(label: str, ok: bool, extra="") -> None:
    global failures
    suffix = f" -> {extra}" if extra and not ok else ""
    print(f"  [{'OK' if ok else 'FAIL'}] {label}{suffix}")
    if not ok:
        failures += 1


def make_gif(colors, duration=100) -> bytes:
    frames = [Image.new("RGB", (32, 32), c) for c in colors]
    buf = io.BytesIO()
    frames[0].save(
        buf, format="GIF", save_all=True, append_images=frames[1:], duration=duration
    )
    return buf.getvalue()


def png_color(data: bytes) -> tuple:
    with Image.open(io.BytesIO(data)) as im:
        return im.convert("RGB").getpixel((16, 16))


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


async def main() -> int:
    print("[1] 默认配置：GIF 5 帧、被动/主动都 max")
    check("VISION_GIF_FRAMES 默认 5", bot.VISION_GIF_FRAMES == 5, bot.VISION_GIF_FRAMES)
    check("PASSIVE_REASONING 默认 max", bot.PASSIVE_REASONING == "max", bot.PASSIVE_REASONING)
    check("PROACTIVE_REASONING 默认 max", bot.PROACTIVE_REASONING == "max", bot.PROACTIVE_REASONING)
    check("GIF 说明不再写死三帧", "不是 {n} 张独立图片" in bot.GIF_MEDIA_NOTE)

    print("[2] sample_frames_png：7 帧取 5 帧，首尾必取")
    colors = [
        (255, 0, 0), (255, 128, 0), (255, 255, 0), (0, 255, 0),
        (0, 255, 255), (0, 0, 255), (128, 0, 255),
    ]
    gif7 = make_gif(colors)
    frames = image_store.sample_frames_png(gif7, 5)
    got_colors = [png_color(f) for f in frames]
    want_colors = [colors[i] for i in (0, 2, 3, 5, 6)]
    check("抽 5 帧", len(frames) == 5, len(frames))
    check("抽中的帧是 0/2/3/5/6", got_colors == want_colors, got_colors)

    print("[3] sample_frames_png：短动图全取、重复帧去重、静态图返回空")
    gif3 = make_gif([(255, 0, 0), (0, 255, 0), (0, 0, 255)])
    frames3 = image_store.sample_frames_png(gif3, 5)
    check("3 帧动图全取", len(frames3) == 3, len(frames3))

    gif_dup = make_gif([
        (255, 0, 0), (255, 0, 0), (0, 255, 0), (0, 255, 0), (0, 0, 255), (0, 0, 255),
    ])
    frames_dup = image_store.sample_frames_png(gif_dup, 5)
    dup_colors = [png_color(f) for f in frames_dup]
    check(
        "重复帧去重后 3 张",
        len(frames_dup) == 3 and dup_colors == [(255, 0, 0), (0, 255, 0), (0, 0, 255)],
        dup_colors,
    )

    static = io.BytesIO()
    Image.new("RGB", (32, 32), (10, 20, 30)).save(static, format="PNG")
    check("静态图返回空", image_store.sample_frames_png(static.getvalue(), 5) == [])

    print("[4] collect_vision_images：单发 6 帧 GIF 抽成 5 张 + meta + 说明")
    gif6 = make_gif([
        (255, 0, 0), (255, 128, 0), (255, 255, 0),
        (0, 255, 0), (0, 0, 255), (128, 0, 255),
    ])

    class Att:
        def __init__(self, ct="image/gif"):
            self.url = "http://img/a.gif"
            self.content_type = ct
            self.filename = "a.gif"
            self.width = 32
            self.height = 32

    class Msg:
        id = "gif-opt-1"
        attachments = [Att()]
        author = types.SimpleNamespace(user_openid="U1", member_openid="U1")

    orig_download = bot.store.download

    async def fake_download(url):
        return gif6

    bot.store.download = fake_download
    try:
        meta = {}
        imgs = await bot.collect_vision_images(Msg(), meta)
        check("GIF 抽成 5 张 PNG", len(imgs) == 5 and all(m == "image/png" for m, _ in imgs), len(imgs))
        check("meta.gif_frames=5", meta.get("gif") is True and meta.get("gif_frames") == 5, meta)
        note = bot.vision_media_note(meta)
        check(
            "媒体说明是 5 帧且均匀抽取",
            "不是 5 张独立图片" in note and "均匀抽出" in note,
            note,
        )
    finally:
        bot.store.download = orig_download

    print("[5] describe 描述预算：多帧不被 400 字 / 512 token 截断")
    captured = {}

    async def fake_retry(*args, **kwargs):
        captured.update(kwargs)
        return "描述"

    orig_retry = persona._request_with_retry
    orig_vl_key = persona.vl_key
    try:
        persona._request_with_retry = fake_retry
        persona.vl_key = lambda: "test-key"
        imgs5 = [("image/png", b"fake")] * 5
        await persona.describe(imgs5, None, "5 帧动图", "bench")
        check("5 帧描述 max_chars>=1400", captured.get("max_chars", 0) >= 1400, captured)
        check("5 帧描述 token_budget>=1100", captured.get("token_budget", 0) >= 1100, captured)
        captured.clear()
        await persona.describe([("image/png", b"fake")], None, "单图", "bench")
        check("单图也放宽到 760 字", captured.get("max_chars") == 760, captured)
        await persona.describe([], "https://example.com/a.mp4", "视频", "bench")
        check("视频描述预算", captured.get("max_chars") == 1200 and captured.get("token_budget") == 1000, captured)
    finally:
        persona._request_with_retry = orig_retry
        persona.vl_key = orig_vl_key

    print("[6] _request_sync：描述长文不截断，普通聊天仍 400 字")
    orig_urlopen = persona.urllib.request.urlopen
    orig_record = persona.usage_store.record
    try:
        long_desc = "描" * 800
        resp = {
            "choices": [{"message": {"role": "assistant", "content": long_desc}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 500},
        }
        fake = FakeURL(json.dumps(resp, ensure_ascii=False).encode("utf-8"))
        persona.urllib.request.urlopen = fake
        persona.usage_store.record = lambda *a, **k: None
        out = persona._request_sync(
            "sys", "test-key", [], "describe",
            [("image/png", b"x")] * 5, None, "bench",
            kind="vision", max_chars=1400, token_budget=1100,
        )
        payload = json.loads(fake.requests[-1].data.decode("utf-8"))
        check("描述请求 max_tokens 用预算", payload.get("max_tokens") == 1100, payload.get("max_tokens"))
        check("800 字描述完整保留", out == long_desc, len(out or ""))

        out2 = persona._request_sync("sys", "test-key", [], "chat")
        check("普通聊天仍截断到 400+省略号", len(out2 or "") == 401 and out2.endswith("…"), len(out2 or ""))
    finally:
        persona.urllib.request.urlopen = orig_urlopen
        persona.usage_store.record = orig_record

    print(f"\n失败 {failures} 项")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
