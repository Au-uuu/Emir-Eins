"""人格聊天测试：敏感词过滤、会话记忆隔离、回复流程的静默策略。

不需要真的调模型 —— 用假的 generate() 替换掉 persona.generate。
"""
import asyncio
import base64
import json
import os
import sys
import tempfile
import types

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# 测试不联网、也不受服务器知识库影响：
#   - 显式关掉联网搜索（否则「今天天气不错」这类用例会真的去检索）；
#   - KB 指到空临时目录（否则服务器上已填充的 KB 会把资料拼进 prompt，断言原文就挂了）。
# 放在 import bot 之前，且 python-dotenv 默认不覆盖已有环境变量，故 .env 里开了也没用。
os.environ["QQ_BOT_WEBSEARCH"] = "0"
os.environ["QQ_BOT_KB_DIR"] = tempfile.mkdtemp()
# 群聊上下文测试单独放 _test_group_context.py；这里关掉，避免线上 data/ 的
# 真实群消息被拼进断言。
os.environ["QQ_BOT_GROUP_CONTEXT"] = "0"
os.environ["QQ_BOT_GROUP_CONTEXT_DB"] = os.path.join(tempfile.mkdtemp(), "gc.db")
os.environ["QQ_BOT_MEMORY"] = "0"
os.environ["QQ_BOT_MEMORY_DB"] = os.path.join(tempfile.mkdtemp(), "mem.db")
os.environ["QQ_BOT_CHAT_DB"] = os.path.join(tempfile.mkdtemp(), "chat.db")
os.environ["QQ_BOT_USAGE"] = "0"
# 线上 .env 把 CHAT_MEMORY 设成 200、TAGGER 设成 0；本文件要断言默认 100 条和打标线索，
# 显式钉住这两个值，避免服务器上跑测试时被 .env 泄漏带挂。
os.environ["QQ_BOT_CHAT_MEMORY"] = "100"
os.environ["QQ_BOT_TAGGER"] = "1"
# 测试不要真的等延迟/拆条；相关行为由 _test_chat_style.py 单独测。
os.environ["QQ_BOT_CHAT_DELAY_MIN"] = "0"
os.environ["QQ_BOT_CHAT_DELAY_MAX"] = "0"
os.environ["QQ_BOT_CHAT_SPLIT"] = "0"
# 测试跑在线上服务器时会读到真实 .env；这里显式清空模型凭据，
# 保证任何遗漏的 mock 都不会真的联网（下面需要视觉/文本的用例会自己再设）。
for _k in (
    "QQ_BOT_QWEN_KEY", "QQ_BOT_QWEN_URL", "QQ_BOT_TEXT_KEY", "QQ_BOT_TEXT_URL",
    "QQ_BOT_VL_KEY", "QQ_BOT_VL_URL", "QQ_BOT_VL_MODEL", "QQ_BOT_QWEN_VL_MODEL",
    "QQ_BOT_VL_DESCRIBE",
):
    os.environ[_k] = ""

import bot  # noqa: E402
import persona  # noqa: E402
import sensitive  # noqa: E402
import tagger  # noqa: E402
from chat_store import ChatStore  # noqa: E402


# 看图兜底（打标不确定时）会调 persona.describe → 测试里 mock 成空串，避免真联网。
# 需要描述内容的小节（两阶段）会各自覆盖它。
async def _no_describe(images, video_url=None, hint_text="", session=""):
    return ""


persona.describe = _no_describe

failures = 0


def check(label: str, ok: bool, extra: str = "") -> None:
    global failures
    print(f"  [{'OK' if ok else 'FAIL'}] {label}{(' -> ' + extra) if extra else ''}")
    if not ok:
        failures += 1


class FakeMessage:
    _seq = 0

    def __init__(self, content: str = ""):
        FakeMessage._seq += 1
        self.content = content
        self.id = f"p{FakeMessage._seq}"
        self.group_openid = "G_TEST"
        self.replies: list[dict] = []

    async def reply(self, **kwargs):
        self.replies.append(kwargs)
        return {"id": "sent"}

    @property
    def text(self) -> str:
        return "\n".join(r.get("content") or "" for r in self.replies)


async def main() -> int:
    tmp = tempfile.mkdtemp(prefix="qqbot_persona_")

    # ---------------- 1. 敏感词过滤 ----------------
    print("\n[1] 敏感词过滤")
    words_path = os.path.join(tmp, "words.txt")
    with open(words_path, "w", encoding="utf-8") as fh:
        fh.write("# 注释行\n测试敏感词\n另一个词\n单\n")

    filt = sensitive.WordFilter(words_path)
    check("词表加载（单字词被丢弃）", filt.size == 2, f"size={filt.size}")
    check("直接命中", filt.hit("这里出现测试敏感词了") == "测试敏感词")
    check("未命中返回 None", filt.hit("今天天气不错") is None)
    check("空格绕过拦得住", filt.hit("测 试 敏 感 词") == "测试敏感词")
    check("符号绕过拦得住", filt.hit("测*试·敏-感_词") == "测试敏感词")
    check("全角绕过拦得住", filt.hit("测　　试－敏感词") == "测试敏感词")
    check("单字词不会误杀", filt.hit("单选一个") is None)

    missing = sensitive.WordFilter(os.path.join(tmp, "nope.txt"))
    check("词表缺失时自动禁用", missing.enabled is False)
    check("禁用时空转", missing.hit("测试敏感词") is None)

    # ---------------- 2. 会话记忆 ----------------
    print("\n[2] 会话记忆：按会话隔离 + 上限裁剪")
    store = ChatStore(db_path=os.path.join(tmp, "chat.db"), max_messages=4)
    await store.append("group:A", "你好", "【肯定】你好")
    await store.append("group:B", "另一个群的消息", "【回答】在")
    hb = await store.history("group:B")
    check("群与群不串台", len(hb) == 2 and hb[0]["content"] == "另一个群的消息", str(hb))

    for i in range(10):
        await store.append("group:A", f"m{i}", f"r{i}")
    ha = await store.history("group:A")
    check("超出上限被裁剪", len(ha) == 4, f"len={len(ha)}")
    check("保留的是最近的", ha[-1]["content"] == "r9", ha[-1]["content"])

    await store.append("group:C", "只有用户这句", None)
    hc = await store.history("group:C")
    check("reply 为空时只记用户那句", len(hc) == 1 and hc[0]["role"] == "user", str(hc))

    check("默认上限 100 条", ChatStore(db_path=os.path.join(tmp, "d.db")).max_messages == 100)

    # ---------------- 2b. 记忆过期（20 分钟） ----------------
    print("\n[2b] 记忆过期：超过存活时间的旧消息不再喂给模型")
    import sqlite3
    import time as _time

    ttl_path = os.path.join(tmp, "ttl.db")
    ttl_store = ChatStore(db_path=ttl_path, max_messages=100, memory_minutes=20)
    await ttl_store.append("c2c:u1", "刚说的话", "【回答】好")

    conn = sqlite3.connect(ttl_path)
    conn.execute(
        "INSERT INTO messages(scope, role, content, ts) VALUES (?, ?, ?, ?)",
        ("c2c:u1", "user", "21分钟前的旧话", _time.time() - 21 * 60),
    )
    conn.commit()
    conn.close()

    texts = [x["content"] for x in await ttl_store.history("c2c:u1")]
    check(
        "过期消息被排除在上下文外",
        "21分钟前的旧话" not in texts and "刚说的话" in texts,
        str(texts),
    )

    await ttl_store.append("c2c:u1", "触发一次写入", "【回答】好")
    conn = sqlite3.connect(ttl_path)
    n = conn.execute(
        "SELECT COUNT(*) FROM messages WHERE scope='c2c:u1' AND content='21分钟前的旧话'"
    ).fetchone()[0]
    conn.close()
    check("过期旧话先保留，不会直接丢弃", n == 1, f"只剩 {n} 行")
    check("过期旧话触发长期摘要", await ttl_store.should_summarize("c2c:u1") is True)
    _old, _covered, _msgs = await ttl_store.summary_input("c2c:u1")
    check(
        "摘要输入含过期旧话、不含未过期原文",
        [m["content"] for m in _msgs] == ["21分钟前的旧话"],
        str(_msgs),
    )
    await ttl_store.set_summary("c2c:u1", "用户提过 21 分钟前的旧话", _covered)
    conn = sqlite3.connect(ttl_path)
    n2 = conn.execute(
        "SELECT COUNT(*) FROM messages WHERE scope='c2c:u1' AND content='21分钟前的旧话'"
    ).fetchone()[0]
    conn.close()
    check("摘要写完后物理清理过期行", n2 == 0, f"残留 {n2} 行")

    # ---------------- 3. 回复流程 ----------------
    print("\n[3] 回复流程的静默策略")
    bot.chat = ChatStore(db_path=os.path.join(tmp, "chat2.db"), max_messages=100)
    bot.sensitive.filter = filt
    bot.chat_cooldown.seconds = 0
    persona.available = lambda: True

    async def ok_generate(history, text, session="", temperature=0.8, **kwargs):
        return f"【回答】收到「{text}」上下文{len(history)}条"

    async def none_generate(history, text, session="", temperature=0.8, **kwargs):
        return None

    async def bad_generate(history, text, session="", temperature=0.8, **kwargs):
        return "这条回复里有测试敏感词"

    persona.generate = ok_generate
    m = FakeMessage("今天天气不错")
    await bot.persona_reply(m, "group:G1", "今天天气不错")
    check("正常回复", "收到" in m.text, m.text)
    check("上下文已写入", len(await bot.chat.history("group:G1")) == 2)

    m = FakeMessage("这是测试敏感词")
    await bot.persona_reply(m, "group:G1", "这是测试敏感词")
    check("用户命中敏感词 → 静默", m.replies == [], str(m.replies))
    check("且不写进上下文", len(await bot.chat.history("group:G1")) == 2)

    persona.generate = none_generate
    m = FakeMessage("模型会失败")
    await bot.persona_reply(m, "group:G1", "模型会失败")
    check("模型返回空 → 静默", m.replies == [], str(m.replies))

    persona.generate = bad_generate
    m = FakeMessage("正常提问")
    await bot.persona_reply(m, "group:G2", "正常提问")
    check("模型回复命中敏感词 → 丢弃不发送", m.replies == [], str(m.replies))
    h = await bot.chat.history("group:G2")
    check("只记用户那句（回复不回滚）", len(h) == 1 and h[0]["role"] == "user", str(h))

    persona.generate = ok_generate
    bot.chat_cooldown.seconds = 60
    bot.chat_cooldown._last.clear()
    m1 = FakeMessage("第一次")
    m2 = FakeMessage("第二次")
    await bot.persona_reply(m1, "group:G3", "第一次")
    await bot.persona_reply(m2, "group:G3", "第二次")
    check(
        "限流内只回一次",
        len(m1.replies) == 1 and m2.replies == [],
        f"{len(m1.replies)}/{len(m2.replies)}",
    )
    m3 = FakeMessage("别的会话")
    await bot.persona_reply(m3, "group:G4", "别的会话")
    check("限流按会话独立", len(m3.replies) == 1, str(m3.replies))

    persona.available = lambda: False
    m = FakeMessage("没配 Key")
    await bot.persona_reply(m, "group:G5", "没配 Key")
    check("未配置 API Key → 完全不回复", m.replies == [], str(m.replies))

    # ---------------- 4. 全量模式：靠 mentions 判定 @ ----------------
    print("\n[4] 全量模式：靠 payload 的 mentions[].is_you 判定「被 @」")
    import raw_events

    class GroupFakeMessage:
        _seq = 0

        def __init__(self, content: str, mentions=None):
            GroupFakeMessage._seq += 1
            self.content = content
            self.attachments: list = []
            self.id = f"g{GroupFakeMessage._seq}"
            self.group_openid = "G_ALL"
            self.author = types.SimpleNamespace(member_openid="user_x")
            self.replies: list[dict] = []
            if mentions is not None:
                raw_events._remember(self.id, {"d": {"mentions": mentions}})

        async def reply(self, **kwargs):
            self.replies.append(kwargs)
            return {"id": "sent"}

        @property
        def text(self) -> str:
            return "\n".join(r.get("content") or "" for r in self.replies)

    class GroupFakeApi:
        async def post_group_message(self, **kwargs):
            return {"id": "m"}

    group_client = types.SimpleNamespace(api=GroupFakeApi())

    async def group_all(m):
        await bot.MyClient.on_group_message_create(group_client, m)

    persona.available = lambda: True
    persona.generate = ok_generate
    bot.chat_cooldown.seconds = 0

    m = GroupFakeMessage(
        "<@BOTOPENID> 111",
        mentions=[{"is_you": True, "bot": True, "username": "依蜜尔爱因-测试中"}],
    )
    await group_all(m)
    check("明确 @ 机器人 → 人格回复", len(m.replies) == 1, str(m.replies))

    m2 = GroupFakeMessage(
        "<@SOMEONE> 你好啊",
        mentions=[{"is_you": False, "bot": False, "username": "别人"}],
    )
    await group_all(m2)
    check("回复别人（mentions 无 is_you）→ 不回复", m2.replies == [], str(m2.replies))

    m3 = GroupFakeMessage("222")
    await group_all(m3)
    check("普通群消息（无 mentions）→ 不回复", m3.replies == [], str(m3.replies))

    # ---------------- 5. 看图链路 ----------------
    print("\n[5] 看图：带图消息走视觉模型，图不可用自动退回旧行为")

    # ⚠️ 断言「默认值」前必须先把相关环境变量清掉：服务器 .env 可能配了 plus / 独立视觉厂商
    #    （GLM）——直接读环境会拿到非默认值，导致本地过、服务器挂（同类坑踩过两次）。
    _vl_env = {}
    for _k in ("QQ_BOT_QWEN_VL_MODEL", "QQ_BOT_VL_MODEL", "QQ_BOT_VL_KEY",
               "QQ_BOT_VL_URL", "QQ_BOT_VL_IMAGE_FORMAT", "QQ_BOT_VL_THINKING",
               "QQ_BOT_VL_DESCRIBE", "QQ_BOT_VL_TIMEOUT", "QQ_BOT_VL_VIDEO_TIMEOUT"):
        _vl_env[_k] = os.environ.pop(_k, None)

    # content 构造：纯文本 vs 多模态
    check("纯文本 content 保持字符串", persona._user_content("你好", []) == "你好")
    parts = persona._user_content("看看", [("image/png", b"png")])
    check("带图 content 是数组", isinstance(parts, list) and len(parts) == 2, str(type(parts)))
    check("图片在文字前", parts[0]["type"] == "image_url" and parts[1]["type"] == "text")
    check(
        "data URI 形态正确",
        parts[0]["image_url"]["url"].startswith("data:image/png;base64,"),
    )

    # 视觉模型配置
    check("未配置时视觉模型默认 qwen3-vl-flash", persona.vl_model() == "qwen3-vl-flash")
    persona.available = lambda: True
    os.environ["QQ_BOT_QWEN_VL_MODEL"] = "qwen3-vl-flash"
    check("默认开启看图", persona.vision_enabled() is True)
    os.environ["QQ_BOT_QWEN_VL_MODEL"] = "off"
    check("设为 off 可关闭看图", persona.vision_enabled() is False)

    # 视觉独立厂商（如智谱 GLM）：URL/KEY 必须成对，只配一个视为配置错误、禁用看图
    os.environ.pop("QQ_BOT_QWEN_VL_MODEL", None)
    os.environ["QQ_BOT_VL_MODEL"] = "glm-4.6v-flash"
    os.environ["QQ_BOT_VL_URL"] = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
    check("只配 VL_URL → 禁用看图", persona.vision_enabled() is False)
    os.environ["QQ_BOT_VL_KEY"] = "fake"
    check("VL_URL+VL_KEY 成对 → 启用看图", persona.vision_enabled() is True)
    os.environ["QQ_BOT_VL_IMAGE_FORMAT"] = "base64"
    _p = persona._user_content("看看", [("image/png", b"png")])
    check(
        "智谱格式为裸 base64（无 data: 前缀）",
        not _p[0]["image_url"]["url"].startswith("data:"),
        _p[0]["image_url"]["url"][:16],
    )

    # 视频：作为 video_url 拼进 content
    _v = persona._user_content("看看", [], "https://x/y.mp4")
    check(
        "视频 content 带 video_url",
        isinstance(_v, list)
        and any(
            p.get("type") == "video_url" and p["video_url"]["url"].endswith(".mp4")
            for p in _v
        ),
        str(_v),
    )

    # 两阶段开关
    check("默认关闭两阶段", persona.describe_mode() is False)
    os.environ["QQ_BOT_VL_DESCRIBE"] = "1"
    check("QQ_BOT_VL_DESCRIBE=1 开启两阶段", persona.describe_mode() is True)

    # 超时：图片/视频分开（视频理解很慢）
    check("图片视觉超时默认 60", persona.vl_timeout(False) == 60)
    check("视频视觉超时默认 180", persona.vl_timeout(True) == 180)

    # OpenCode Go：Cloudflare 拦默认 Python-urllib UA，且强制要 x-opencode-session
    _text_env = {k: os.environ.get(k) for k in (
        "QQ_BOT_TEXT_URL", "QQ_BOT_TEXT_KEY", "QQ_BOT_TEXT_MODEL", "QQ_BOT_TEXT_UA",
    )}
    os.environ["QQ_BOT_TEXT_URL"] = "https://opencode.ai/inference/go/openai/v1/chat/completions"
    os.environ["QQ_BOT_TEXT_KEY"] = "test-key"
    os.environ["QQ_BOT_TEXT_MODEL"] = "deepseek-v4.1-flash"
    os.environ.pop("QQ_BOT_TEXT_UA", None)
    captured: dict = {}

    class _FakeResp:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b'{"choices":[{"message":{"content":"ok"}}]}'

    def _fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["headers"] = {k.lower(): v for k, v in req.header_items()}
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _FakeResp()

    _orig_urlopen = persona.urllib.request.urlopen
    persona.urllib.request.urlopen = _fake_urlopen
    try:
        persona._request_sync("sys", "test-key", [], "hi", None, None, "group:G1")
        check("自定义 UA 已带上", captured["headers"].get("user-agent") == "Emir-Eins-QQBot/1.0",
              captured["headers"].get("user-agent"))
        check(
            "OpenCode 会话头是 scope 的哈希",
            captured["headers"].get("x-opencode-session") == persona.session_id("group:G1"),
            captured["headers"].get("x-opencode-session"),
        )
        persona._request_sync(
            "sys", "test-key", [], "hi", None, None, "group:G1", reasoning="low"
        )
        check(
            "显式 reasoning 开启思考并带强度",
            captured["body"].get("thinking", {}).get("type") == "enabled"
            and captured["body"].get("reasoning_effort") == "low",
            str(captured["body"]),
        )
        check("不同群会话 ID 不同", persona.session_id("group:G1") != persona.session_id("group:G2"))
        os.environ["QQ_BOT_TEXT_URL"] = "https://example.com/chat"
        persona._request_sync("sys", "test-key", [], "hi", None, None, "group:G1")
        check("非 OpenCode 端点不带会话头", "x-opencode-session" not in captured["headers"])
    finally:
        persona.urllib.request.urlopen = _orig_urlopen
        for _k, _v in _text_env.items():
            if _v is None:
                os.environ.pop(_k, None)
            else:
                os.environ[_k] = _v

    # 恢复环境
    for _k, _v in _vl_env.items():
        if _v is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _v

    class ImgMessage(FakeMessage):
        def __init__(self, content: str = "", atts=None):
            super().__init__(content)
            self.attachments = list(atts or [])

    def make_att(ct="image/png", url="http://img/a.png"):
        return types.SimpleNamespace(content_type=ct, filename="a.png", url=url)

    PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"fake-png-bytes"
    GIF_BYTES = base64.b64decode(
        "R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7"
    )

    async def png_download(url):
        return PNG_BYTES

    seen = {}

    async def fake_vision(history, text, images, session=""):
        seen["history"], seen["text"], seen["images"] = history, text, images
        return "【看图】我看到了"

    async def fail_generate(history, text, session="", temperature=0.8, **kwargs):
        raise AssertionError("带图消息不该走纯文本模型")

    persona.available = lambda: True
    persona.vision_enabled = lambda: True
    persona.generate = fail_generate
    persona.generate_vision = fake_vision
    bot.store.download = png_download

    m = ImgMessage("这张图是什么", [make_att()])
    await bot.persona_reply(m, "group:V1", "这张图是什么")
    check("带图文字消息 → 视觉模型回复", "看到" in m.text, m.text)
    check(
        "图片传给了模型",
        len(seen.get("images", [])) == 1 and seen["images"][0][0] == "image/png",
    )
    check("文字一并传给模型", "这张图是什么" in seen.get("text", ""), seen.get("text", ""))
    check("新图提示话题判断", "【话题判断】" in seen.get("text", ""), seen.get("text", "")[:80])
    check("上下文照常记录", len(await bot.chat.history("group:V1")) == 2)

    m = ImgMessage("", [make_att()])
    await bot.persona_reply(m, "c2c:V2", bot.IMAGE_ONLY_PLACEHOLDER)
    check("只发图片也能收到看图回复", "看到" in m.text, m.text)
    h = await bot.chat.history("c2c:V2")
    check(
        "占位文本照旧记进上下文",
        len(h) == 2 and h[0]["content"] == bot.IMAGE_ONLY_PLACEHOLDER,
        str(h),
    )

    async def none_vision(history, text, images, session=""):
        return None

    persona.generate_vision = none_vision
    m = ImgMessage("", [make_att()])
    await bot.persona_reply(m, "c2c:V3", bot.IMAGE_ONLY_PLACEHOLDER)
    check("视觉模型失败 → 不回复", m.replies == [])
    h = await bot.chat.history("c2c:V3")
    check(
        "视觉模型失败 → 占位仍记进上下文",
        len(h) == 1 and h[0]["content"] == bot.IMAGE_ONLY_PLACEHOLDER,
    )

    persona.vision_enabled = lambda: False
    m = ImgMessage("", [make_att()])
    await bot.persona_reply(m, "c2c:V4", bot.IMAGE_ONLY_PLACEHOLDER)
    check("未开看图 → 不回复", m.replies == [])
    h = await bot.chat.history("c2c:V4")
    check("未开看图 → 记占位（旧行为）", len(h) == 1 and h[0]["content"] == bot.IMAGE_ONLY_PLACEHOLDER)
    persona.vision_enabled = lambda: True

    async def bad_download(url):
        raise OSError("下载失败")

    bot.store.download = bad_download
    m = ImgMessage("", [make_att()])
    await bot.persona_reply(m, "c2c:V5", bot.IMAGE_ONLY_PLACEHOLDER)
    check("图片下载失败 → 不回复", m.replies == [])
    h = await bot.chat.history("c2c:V5")
    check("图片下载失败 → 记占位", len(h) == 1 and h[0]["content"] == bot.IMAGE_ONLY_PLACEHOLDER)
    bot.store.download = png_download

    # 视频附件识别（两阶段模式下交给支持 video_url 的视觉模型）
    check(
        "视频附件被识别",
        bot.collect_video_url(
            ImgMessage("", [make_att(ct="video/mp4", url="http://v/x.mp4")])
        )
        == "http://v/x.mp4",
    )
    check(
        "图片附件不会被当成视频",
        bot.collect_video_url(ImgMessage("", [make_att()])) == "",
    )

    # 两阶段：describe_mode 打开时，视觉模型只描述、文本链路转人设
    os.environ["QQ_BOT_VL_DESCRIBE"] = "1"
    orig_describe = persona.describe
    desc_seen = {}

    async def fake_describe(images, video_url=None, hint_text="", session=""):
        desc_seen["images"], desc_seen["video"], desc_seen["hint"] = images, video_url, hint_text
        return "图中是初音未来（蓝绿双马尾），坐在栏杆上。"

    async def fake_generate(history, text, session="", temperature=0.8, **kwargs):
        desc_seen["text"] = text
        return "【分析】检测到初音未来。【肯定】本机也在。"

    vcalls = {"n": 0}

    async def no_vision(history, text, images, session=""):
        vcalls["n"] += 1
        raise AssertionError("两阶段模式不该走单次视觉链路")

    persona.describe = fake_describe
    persona.generate = fake_generate
    persona.generate_vision = no_vision
    m = ImgMessage("这是谁", [make_att()])
    await bot.persona_reply(m, "group:TWO1", "这是谁")
    check("两阶段：describe 收到图片", len(desc_seen.get("images", [])) == 1)
    check(
        "两阶段：描述拼进文本链路输入",
        "客观描述" in desc_seen.get("text", "")
        and "初音未来" in desc_seen.get("text", ""),
        desc_seen.get("text", "")[:70],
    )
    check("两阶段：回复来自文本链路", "本机也在" in m.text, m.text)
    check("两阶段：未走单次视觉链路", vcalls["n"] == 0)
    check("有话题判断提示", "【话题判断】" in desc_seen.get("text", ""), desc_seen.get("text", "")[:80])

    # describe 失败 → 退回单次视觉调用
    async def fail_describe(images, video_url=None, hint_text="", session=""):
        return None

    persona.describe = fail_describe
    persona.generate = fail_generate
    persona.generate_vision = fake_vision
    m = ImgMessage("这是谁", [make_att()])
    await bot.persona_reply(m, "group:TWO2", "这是谁")
    check("describe 失败 → 退回单次视觉", "看到" in m.text, m.text)

    persona.describe = orig_describe
    os.environ.pop("QQ_BOT_VL_DESCRIBE", None)

    # 重试：429/5xx 这类瞬时错误会重试（免费 GLM 会突发 429）
    orig_req = persona._request_sync
    rcalls = {"n": 0}

    def flaky_request(*args, **kwargs):
        rcalls["n"] += 1
        if rcalls["n"] == 1:
            raise persona._Retryable("HTTP 429")
        return "重试成功"

    persona._request_sync = flaky_request
    got = await persona._request_with_retry("p", "k", [], "t", delay=0.01)
    check(
        "429 会重试并成功",
        got == "重试成功" and rcalls["n"] == 2,
        f"{got!r} n={rcalls['n']}",
    )
    persona._request_sync = orig_req

    imgs = await bot.collect_vision_images(
        ImgMessage("", [make_att(ct="image/gif")])
    )
    check(
        "假 GIF（魔数是 PNG）不受抽帧影响",
        len(imgs) == 1 and imgs[0][0] == "image/png" and imgs[0][1][:4] == b"\x89PNG",
    )

    # 真·动图：PIL 生成 4 帧彩色 GIF（红/绿/蓝/黄），验证抽帧
    import io as _io

    from PIL import Image as _Img

    _buf = _io.BytesIO()
    _frames = [
        _Img.new("RGB", (32, 32), c)
        for c in ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0))
    ]
    _frames[0].save(
        _buf, format="GIF", save_all=True, append_images=_frames[1:], duration=100
    )

    async def gif_download(url):
        return _buf.getvalue()

    bot.store.download = gif_download
    gif_meta = {}
    imgs = await bot.collect_vision_images(
        ImgMessage("", [make_att(ct="image/gif")]), gif_meta
    )
    check(
        "单发 4 帧动图全取（不超过新的 5 帧上限，PNG）",
        len(imgs) == 4
        and all(m == "image/png" and d[:4] == b"\x89PNG" for m, d in imgs),
        f"n={len(imgs)}",
    )
    check("抽的是 4 张不同帧", len({d for _, d in imgs}) == 4)
    check(
        "GIF 抽帧回填 meta",
        gif_meta.get("gif") is True and gif_meta.get("gif_frames") == 4,
        str(gif_meta),
    )
    gif_note = bot.vision_media_note(gif_meta)
    check(
        "GIF 媒体说明点明是一个动图、不是多张独立图",
        "GIF" in gif_note and "不是 4 张独立图片" in gif_note,
        gif_note,
    )
    check(
        "视频抽帧也有媒体说明",
        "视频" in bot.vision_media_note({"video_frames": 9}),
    )
    check("没有媒体时不加说明", bot.vision_media_note({}) == "")

    imgs = await bot.collect_vision_images(
        ImgMessage("", [make_att(ct="image/gif"), make_att(url="http://img/b.png")])
    )
    check(
        "动图混发时只看首帧（共 2 张）",
        len(imgs) == 2 and all(m == "image/png" for m, _ in imgs),
        f"n={len(imgs)}",
    )
    bot.store.download = png_download

    imgs = await bot.collect_vision_images(
        ImgMessage("", [make_att(url=f"http://img/{i}.png") for i in range(5)])
    )
    check("一次最多喂 3 张", len(imgs) == 3, f"n={len(imgs)}")

    persona.generate_vision = fake_vision
    m = GroupFakeMessage(
        "",
        mentions=[{"is_you": True, "bot": True, "username": "依蜜尔爱因-测试中"}],
    )
    m.attachments = [make_att()]
    await group_all(m)
    check("群@只发图 → 看图回复而不是 /help", len(m.replies) == 1 and "看到" in m.text, str(m.replies))

    persona.vision_enabled = lambda: False
    m = GroupFakeMessage(
        "",
        mentions=[{"is_you": True, "bot": True, "username": "依蜜尔爱因-测试中"}],
    )
    m.attachments = [make_att()]
    await group_all(m)
    check(
        "群@只发图 + 未开看图 → 维持 /help",
        len(m.replies) == 1 and "群助手" in m.text,
        str(m.replies)[:60],
    )
    persona.vision_enabled = lambda: True

    # ---------------- 6. 引用消息：引用文本进模型 + 引用卡片里的图 ----------------
    print("\n[6] 引用消息：引用文本与合并转发卡片")

    QUOTE_BLOCK = (
        "=== 消息 1 ===\n[消息内容] [群聊的聊天记录]\n[消息类型] 引用消息\n"
        "--- 第1条 ---\n    [发送者] s_hamster\n"
        "    [附件1] 类型:图片 文件名:a.jpg URL:https://img.example/a.jpg"
    )

    m = FakeMessage("这句话啥意思")
    raw_events._remember(m.id, {"d": {"msg_elements": [{"content": QUOTE_BLOCK}]}})
    q = bot.quoted_content(m)
    check("引用文本被抽出", "引用消息" in q and "s_hamster" in q, q[:40])
    check("引用里的 URL 被抹掉", "img.example" not in q)

    m2 = FakeMessage("总结一下")
    raw_events._remember(
        m2.id,
        {
            "d": {
                "message_type": 102,
                "msg_elements": [
                    {"content": "[小明和依蜜尔爱因的聊天记录]"},
                    {
                        "msg_elements": [
                            {"content": "[消息1] 第一句"},
                            {"content": "[消息2] 第二句"},
                        ]
                    },
                ],
            }
        },
    )
    q2 = bot.quoted_content(m2)
    check("嵌套聊天记录可读", "第一句" in q2 and "第二句" in q2, q2)
    check("聊天记录标题占位被跳过", "聊天记录]" not in q2, q2)

    m = FakeMessage("没有引用")
    check("无引用返回空串", bot.quoted_content(m) == "")

    persona.available = lambda: True
    persona.vision_enabled = lambda: True
    cap = {}

    async def vision_cap(history, text, images, session=""):
        cap["text"], cap["imgs"] = text, images
        return "【看图】好的"

    persona.generate = fail_generate
    persona.generate_vision = vision_cap

    async def url_png_download(url):
        return PNG_BYTES

    bot.store.download = url_png_download
    m = FakeMessage("这是什么")
    raw_events._remember(m.id, {"d": {"msg_elements": [{"content": QUOTE_BLOCK}]}})
    await bot.persona_reply(m, "group:QT1", "这是什么")
    check(
        "引用文本拼进模型输入",
        "引用了下面这条消息" in cap.get("text", "") and "s_hamster" in cap["text"],
    )
    check(
        "引用块里的图片被取到",
        len(cap.get("imgs", [])) == 1 and cap["imgs"][0][0] == "image/png",
    )

    persona.vision_enabled = lambda: False

    async def text_cap(history, text, session="", temperature=0.8, **kwargs):
        cap["text2"] = text
        return "【回答】好的"

    persona.generate = text_cap

    async def boom_download(url):
        raise AssertionError("未开看图不该下载引用图")

    bot.store.download = boom_download
    m = FakeMessage("这是什么")
    raw_events._remember(m.id, {"d": {"msg_elements": [{"content": QUOTE_BLOCK}]}})
    await bot.persona_reply(m, "group:QT2", "这是什么")
    check("未开看图时引用文本仍进模型", "引用了下面这条消息" in cap.get("text2", ""))
    persona.vision_enabled = lambda: True
    bot.store.download = png_download

    # ---------------- 7. 离线打标线索 ----------------
    print("\n[7] 离线打标线索（Camie）")

    async def fake_tag(data):
        return ["hatsune_miku"], ["vocaloid"], []

    tagger.tag_image_detail = fake_tag
    m = ImgMessage("这是谁", [make_att()])
    await bot.persona_reply(m, "group:TH1", "这是谁")
    check(
        "打标线索进模型输入",
        "识别线索" in cap.get("text", "") and "hatsune_miku" in cap.get("text", ""),
        cap.get("text", "")[:60],
    )

    async def empty_tag(data):
        return [], [], []

    tagger.tag_image_detail = empty_tag
    m = ImgMessage("这是谁", [make_att(url="http://img/b2.png")])
    await bot.persona_reply(m, "group:TH2", "这是谁")
    check("无标签则无线索前缀", "识别线索" not in cap.get("text", ""))

    print(f"\n{'=' * 50}")
    print(f"失败 {failures} 项")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
