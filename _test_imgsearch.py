# -*- coding: utf-8 -*-
"""DeepSeek 图片搜索（/搜图、/以图搜图）：API 封装、结果格式、指令接线。"""

import asyncio
import base64
import io
import json
import os
import sys
import tempfile
import types
import urllib.error

from PIL import Image

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ["QQ_BOT_GROUP_CONTEXT"] = "0"
os.environ["QQ_BOT_MEMORY"] = "0"
os.environ["QQ_BOT_USAGE"] = "0"
os.environ["QQ_BOT_RANDOM_REPLY"] = "0"
os.environ["QQ_BOT_WEBSEARCH"] = "0"
os.environ["QQ_BOT_KB"] = "0"
os.environ["QQ_BOT_TAGGER"] = "0"
os.environ["QQ_BOT_IMGSEARCH"] = "1"
os.environ["QQ_BOT_IMGSEARCH_COOLDOWN"] = "0"
os.environ["QQ_BOT_IMGSEARCH_COUNT"] = "4"
os.environ["QQ_BOT_IMGSEARCH_SEND"] = "3"
os.environ["QQ_BOT_IMGSEARCH_KEY"] = "test-key"
os.environ["QQ_BOT_TEXT_KEY"] = "test-key"
os.environ["QQ_BOT_CHAT_DB"] = os.path.join(tempfile.mkdtemp(), "chat.db")
os.environ["QQ_BOT_USAGE_DB"] = os.path.join(tempfile.mkdtemp(), "usage.db")

import bot  # noqa: E402
import imgsearch  # noqa: E402

failures = 0


def check(label: str, ok: bool, extra="") -> None:
    global failures
    suffix = f" -> {extra}" if extra and not ok else ""
    print(f"  [{'OK' if ok else 'FAIL'}] {label}{suffix}")
    if not ok:
        failures += 1


def png_bytes(color=(255, 0, 0), size=(8, 8)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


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
    def __init__(self, data: bytes | None = None, error: Exception | None = None):
        self.data = data
        self.error = error
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        if self.error is not None:
            raise self.error
        return FakeResp(self.data or b"")


class FakeMessage:
    def __init__(self, text: str, attachments=None, msg_id: str = "is1", user: str = "U1"):
        self.id = msg_id
        self.content = text
        self.group_openid = "G1"
        self.author = types.SimpleNamespace(user_openid=user, member_openid=user)
        self.attachments = attachments or []
        self.replies = []
        self.raw_replies = []

    async def reply(self, content=None, **kwargs):
        self.replies.append(content)
        self.raw_replies.append(kwargs)
        return None


RESULTS = [
    {
        "title": "猫猫表情包合集",
        "url": "https://example.com/cat-memes",
        "site_name": "Example",
        "image": {"url": "https://img.example.com/cat1.png", "thumbnail_url": "https://img.example.com/t1.png"},
        "rerank_score": 2.4,
        "snippet": "猫猫表情包",
        "summary": "很多猫猫表情包",
    },
    {
        "title": "第二张猫图",
        "url": "https://example.org/cat2",
        "site_name": "",
        "image": {"url": None, "thumbnail_url": "https://img.example.com/t2.png"},
        "rerank_score": 1.8,
        "snippet": "猫2",
        "summary": "猫2",
    },
    {
        "title": "没有图的结果",
        "url": "https://example.net/noimg",
        "site_name": "NoImg",
        "image": {"url": None, "thumbnail_url": None},
        "rerank_score": 1.1,
    },
]


async def main() -> int:
    print("[1] 图片搜索 API 封装（mock 网络）")
    check("默认开启可用", imgsearch.available() is True)
    check("默认条数 4 / 发图 3", imgsearch.result_count() == 4 and imgsearch.send_count() == 3)

    fixture_body = {
        "type": "text_to_image",
        "results": RESULTS,
    }
    fake = FakeURL(json.dumps(fixture_body, ensure_ascii=False).encode("utf-8"))
    orig_urlopen = imgsearch.urllib.request.urlopen
    try:
        imgsearch.urllib.request.urlopen = fake
        res = imgsearch.search_images("猫猫 表情包", count=2)
        req = fake.requests[-1]
        body = json.loads(req.data.decode("utf-8"))
        check("以文搜图请求字段", body == {"type": "text_to_image", "query": "猫猫 表情包", "count": 2}, body)
        check("请求地址与鉴权", req.full_url == imgsearch.DEFAULT_URL and req.get_header("Authorization") == "Bearer test-key")
        check("结果解析 3 条", len(res) == 3, len(res))

        png = png_bytes((0, 255, 0))
        imgsearch.search_similar(png, query="同款", count=3)
        body = json.loads(fake.requests[-1].data.decode("utf-8"))
        check("以图搜图 type", body.get("type") == "image_to_image" and body.get("query") == "同款", body.keys())
        check("base64 无 data 前缀且正确", body["image"]["base64"] == base64.b64encode(png).decode())
        imgsearch.search_similar(png, query="")
        body = json.loads(fake.requests[-1].data.decode("utf-8"))
        check("无补充说明时不带 query", "query" not in body, body.keys())

        err = urllib.error.HTTPError(
            imgsearch.DEFAULT_URL, 400, "Bad", {},
            io.BytesIO(b'{"error":{"message":"Content Exists Risk"}}'),
        )
        imgsearch.urllib.request.urlopen = FakeURL(error=err)
        try:
            imgsearch.search_images("bad")
            check("审核 400 转中文错误", False)
        except imgsearch.SearchError as exc:
            check("审核 400 转中文错误", "内容审核" in str(exc) and "Content Exists Risk" in str(exc), str(exc))
        try:
            imgsearch.search_images("  ")
            check("空关键词拒绝", False)
        except imgsearch.SearchError:
            check("空关键词拒绝", True)
    finally:
        imgsearch.urllib.request.urlopen = orig_urlopen

    print("[2] 结果图片地址选择与来源格式")
    check("优先临时原图 url", imgsearch.result_image_url(RESULTS[0]) == "https://img.example.com/cat1.png")
    check("回退 thumbnail_url", imgsearch.result_image_url(RESULTS[1]) == "https://img.example.com/t2.png")
    check("都没有返回空", imgsearch.result_image_url(RESULTS[2]) == "")
    src = imgsearch.format_sources(RESULTS, limit=2)
    check("来源含编号/标题/站点/链接", "1. 猫猫表情包合集（Example）" in src and "https://example.com/cat-memes" in src and "2. 第二张猫图" in src, src)
    check("来源数量限制", "3." not in src)

    print("[2b] 短专有名词自动补作品上下文")
    orig_search_text = imgsearch.search_text
    orig_search_images_mod = imgsearch.search_images
    try:
        def fake_text_ema(query, count=5):
            return [
                {"title": "樱羽艾玛", "snippet": "游戏《魔法少女的魔女审判》中的角色 樱羽艾玛（日语：桜羽エマ）是游戏《魔法少女的魔女审判》的登场角色", "summary": ""},
                {"title": "樱羽艾玛 - 萌娘百科", "snippet": "《魔法少女的魔女审判》", "summary": ""},
            ]

        imgsearch.search_text = fake_text_ema
        expanded, work = imgsearch.enrich_query("樱羽艾玛")
        check("精确百科标题时补作品名", expanded == "樱羽艾玛 立绘 魔法少女的魔女审判" and work == "魔法少女的魔女审判", (expanded, work))

        imgsearch.search_text = lambda query, count=5: [{"title": "猫猫动力", "snippet": "《药屋少女的呢喃》", "summary": ""}]
        check("标题不精确不扩写", imgsearch.enrich_query("猫猫") == ("猫猫", ""))

        def no_text(query, count=5):
            raise AssertionError("不该调用文本搜索")

        imgsearch.search_text = no_text
        check("带空格/长词不扩写", imgsearch.enrich_query("猫猫 表情包") == ("猫猫 表情包", ""))
        check("纯英文/长词不扩写", imgsearch.enrich_query("SakurabaEma") == ("SakurabaEma", ""))

        imgsearch.search_text = fake_text_ema
        seen_q = []

        def fake_raw_images(query, count=None, ori_question=None):
            seen_q.append(query)
            return RESULTS[:1]

        imgsearch.search_images = fake_raw_images
        auto_res, effective = imgsearch.search_images_auto("樱羽艾玛", 4)
        check("search_images_auto 用扩写后的查询", seen_q == ["樱羽艾玛 立绘 魔法少女的魔女审判"] and effective == seen_q[0] and len(auto_res) == 1, (seen_q, effective))
    finally:
        imgsearch.search_text = orig_search_text
        imgsearch.search_images = orig_search_images_mod

    print("[3] /搜图 以文搜图指令接线")
    orig_search_images = bot.imgsearch.search_images
    orig_search_auto = bot.imgsearch.search_images_auto
    orig_search_similar = bot.imgsearch.search_similar
    orig_download = bot.store.download
    orig_reply_image = bot._reply_image_bytes
    orig_hit = bot.sensitive.filter.hit
    captured_images = []
    calls = {}

    async def fake_download(url):
        return png_bytes((10, 20, 30))

    async def fake_reply_image(message, api, scope, scene_id, data, name):
        captured_images.append((name, len(data)))
        return True

    try:
        bot.store.download = fake_download
        bot._reply_image_bytes = fake_reply_image

        def fake_search_auto(query, count=None):
            calls["text"] = (query, count)
            return RESULTS, query

        bot.imgsearch.search_images_auto = fake_search_auto
        bot.imgsearch_cooldown = bot.Cooldown(0)
        api = types.SimpleNamespace()
        msg = FakeMessage("/搜图 猫猫 表情包")
        ok = await bot.handle_command(msg, api, "group", "G1", "/搜图 猫猫 表情包")
        check("命中 /搜图", ok is True)
        check("以文搜图参数", calls.get("text") == ("猫猫 表情包", 4), calls)
        check("跳过无图结果，发了 2 张图", len(captured_images) == 2 and all(n.endswith(".png") for n, _ in captured_images), captured_images)
        text_replies = [r for r in msg.replies if r]
        check("来源文本一条", len(text_replies) == 1, text_replies)
        text = text_replies[-1] if text_replies else ""
        check("来源带图片数和标题/链接", "已发 2 张图" in text and "猫猫表情包合集" in text and "https://example.org/cat2" in text, text)

        print("[4] /以图搜图 以图搜图指令接线")
        captured_images.clear()
        attached = types.SimpleNamespace(
            url="https://multimedia.nt.qq.com.cn/src.png", content_type="image/png",
            filename="src.png", width=8, height=8, size=100,
        )

        def fake_search_similar(data, query="", count=None, ori_question=None):
            calls["similar"] = (data, query, count)
            return RESULTS[:2]

        bot.imgsearch.search_similar = fake_search_similar
        msg2 = FakeMessage("/以图搜图 同款", attachments=[attached], msg_id="is2")
        ok = await bot.handle_command(msg2, api, "group", "G1", "/以图搜图 同款")
        check("命中 /以图搜图", ok is True)
        check("以图搜图参数", calls.get("similar", ("", "", 0))[0][:8] == b"\x89PNG\r\n\x1a\n"
              and calls["similar"][1] == "同款" and calls["similar"][2] == 4, calls.get("similar", ("",))[1:])
        check("以图搜图发了 2 张 + 来源", len(captured_images) == 2 and any(r and "【搜图】" in r for r in msg2.replies), msg2.replies)

        # 带图 + /搜图 <补充说明> 也走以图搜图
        calls.clear()
        msg3 = FakeMessage("/搜图 出处", attachments=[attached], msg_id="is3")
        await bot.handle_command(msg3, api, "group", "G1", "/搜图 出处")
        check("带图的 /搜图 走以图搜图", "similar" in calls and "text" not in calls, calls.keys())

        # 无图/空参数
        msg4 = FakeMessage("/搜图", msg_id="is4")
        await bot.handle_command(msg4, api, "group", "G1", "/搜图")
        check("空参数给用法", any(r and "用法：/搜图" in r for r in msg4.replies), msg4.replies)

        msg5 = FakeMessage("/以图搜图", msg_id="is5")
        await bot.handle_command(msg5, api, "group", "G1", "/以图搜图")
        check("无图 /以图搜图 给提示", any(r and "发图时带上 /以图搜图" in r for r in msg5.replies), msg5.replies)

        # 敏感词
        bot.sensitive.filter.hit = lambda t: "测试"
        msg6 = FakeMessage("/搜图 坏词", msg_id="is6")
        await bot.do_imgsearch(msg6, api, "group", "G1", "/搜图 坏词")
        check("敏感词拒绝", any(r and "不太合适" in r for r in msg6.replies), msg6.replies)
        bot.sensitive.filter.hit = orig_hit

        # 无结果
        bot.imgsearch.search_images_auto = lambda query, count=None: ([], query)
        msg7 = FakeMessage("/搜图 找不到的东西", msg_id="is7")
        await bot.do_imgsearch(msg7, api, "group", "G1", "/搜图 找不到的东西")
        check("无结果提示", any(r and "没搜到" in r for r in msg7.replies), msg7.replies)

        # 搜索失败
        def boom(*a, **k):
            raise imgsearch.SearchError("HTTP 503 服务繁忙")

        bot.imgsearch.search_images_auto = boom
        msg8 = FakeMessage("/搜图 抽风", msg_id="is8")
        await bot.do_imgsearch(msg8, api, "group", "G1", "/搜图 抽风")
        check("失败提示", any(r and "搜图失败" in r and "503" in r for r in msg8.replies), msg8.replies)

        # 冷却
        bot.imgsearch.search_images_auto = lambda query, count=None: (RESULTS[:1], query)
        bot.imgsearch_cooldown = bot.Cooldown(60)
        msg9 = FakeMessage("/搜图  primeira", msg_id="is9")
        await bot.do_imgsearch(msg9, api, "group", "G1", "/搜图 primeira")
        msg10 = FakeMessage("/搜图 第二次", msg_id="is10")
        await bot.do_imgsearch(msg10, api, "group", "G1", "/搜图 第二次")
        check("冷却拦截", any(r and "冷却中" in r for r in msg10.replies), msg10.replies)
    finally:
        bot.imgsearch.search_images = orig_search_images
        bot.imgsearch.search_images_auto = orig_search_auto
        bot.imgsearch.search_similar = orig_search_similar
        bot.store.download = orig_download
        bot._reply_image_bytes = orig_reply_image
        bot.sensitive.filter.hit = orig_hit
        bot.imgsearch_cooldown = bot.Cooldown(0)

    print("[5] 帮助接线")
    check("主帮助含搜图", "/搜图" in bot.HELP_TEXT and "/以图搜图" in bot.HELP_TEXT)
    check("主题帮助 /help 搜图", "/搜图" in (bot.help_topic("搜图") or ""))
    check("别名 /help 以图搜图", bot.help_topic("以图搜图") == bot.help_topic("搜图"))
    check("别名 /help 搜同款", bot.help_topic("搜同款") == bot.help_topic("搜图"))

    print(f"\n失败 {failures} 项")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
