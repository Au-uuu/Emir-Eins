"""
QQ 官方机器人 —— 群 @ / 群全量 / 单聊 消息响应骨架

基于官方 SDK qq-botpy。功能：
  - 群里被 @ 时响应指令
  - 群主开启「接收所有消息」后，按关键词响应（带限流防刷屏）
  - 单聊消息响应
  - 消息去重，避免同一事件重复推送导致重复回复
  - 图片库：上传图片（SHA-256 去重 + 关键词关联）、随机取图、查询统计

启动：python bot.py
"""

import asyncio
import hashlib
import logging
import os
import random
import re
import tempfile
import time
import urllib.parse
from collections import OrderedDict
from datetime import datetime, timedelta, timezone

import botpy
from botpy.message import C2CMessage, GroupMessage
from dotenv import load_dotenv

import ark_news
import arkdata
import arkdata_update
import arkenemy
import arklore
import bili
import cuotu
import fortune
import group_context
import help_image
import imgsearch
import kb
import learning
import meme
import memory_store
import names
import notices
import otto
import penguin
import persona
import random_reply
import r6stats
import sensitive
import tagger
import usage_report
import usage_store
import video_frames
import voice
import watchdog
import websearch
import zzz
from chat_store import ChatStore
from image_store import (
    ImageStore,
    first_frame_png,
    make_card_sheet,
    make_contact_sheet,
    sample_frames_png,
)
from push_store import PushStore
from r6_bind import R6BindStore
from raw_events import get_raw, install as install_raw_events
from stamina_store import StaminaStore
from uploader import (
    FILE_TYPE_IMAGE,
    FILE_TYPE_VOICE,
    MediaUploader,
    UploadError,
)

load_dotenv()

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
APP_ID = os.getenv("QQ_BOT_APPID", "").strip()
APP_SECRET = os.getenv("QQ_BOT_SECRET", "").strip()

# 群「全量消息」模式下触发的关键词；留空表示不开启全量响应
KEYWORD = os.getenv("QQ_BOT_KEYWORD", "").strip()

# 同一群内的回复限流（全量模式防刷屏），单位：秒
GROUP_REPLY_COOLDOWN = float(os.getenv("QQ_BOT_COOLDOWN", "10"))

# 取图指令的每群限流，防止有人连点把接口打爆
IMAGE_COOLDOWN = float(os.getenv("QQ_BOT_IMAGE_COOLDOWN", "3"))

# 搓图限流：同一会话同一人两次出图的最小间隔（秒）
CUOTU_COOLDOWN = max(0.0, float(os.getenv("QQ_BOT_CUOTU_COOLDOWN", "3") or 0))

# 语音限流：同一会话同一人两次 /语音 的最小间隔（秒）
VOICE_COOLDOWN = max(0.0, float(os.getenv("QQ_BOT_VOICE_COOLDOWN", "5") or 0))

# 电棍活字印刷限流：同一会话同一人两次 /活字印刷 的最小间隔（秒）
OTTO_COOLDOWN = max(0.0, float(os.getenv("QQ_BOT_OTTO_COOLDOWN", "5") or 0))

# 图片搜索限流：同一会话同一人两次 /搜图 的最小间隔（秒）
IMGSEARCH_COOLDOWN = max(0.0, float(os.getenv("QQ_BOT_IMGSEARCH_COOLDOWN", "8") or 0))

# 人格聊天：同一会话的最小回复间隔（秒），防止连点烧 token；0 = 不限流
CHAT_COOLDOWN = float(os.getenv("QQ_BOT_CHAT_COOLDOWN", "5") or 0)

# 活人感：回复前随机延迟（秒），模拟「看完再打字」。两个都为 0 时关闭。
CHAT_DELAY_MIN = max(0.0, float(os.getenv("QQ_BOT_CHAT_DELAY_MIN", "0.5") or 0))
CHAT_DELAY_MAX = max(CHAT_DELAY_MIN, float(os.getenv("QQ_BOT_CHAT_DELAY_MAX", "1.8") or 0))

# 活人感：长回复拆成 2 条（默认关；线上可在 .env 开）。拆条用 msg_seq 递增，
# 否则同一条消息的第二条会被 QQ 以 40054005 去重拒掉。
CHAT_SPLIT = (os.getenv("QQ_BOT_CHAT_SPLIT", "0") or "0").strip().lower() in (
    "1", "true", "on", "yes"
)
CHAT_SPLIT_CHARS = max(30, int(os.getenv("QQ_BOT_CHAT_SPLIT_CHARS", "80") or 80))
CHAT_SPLIT_MAX = max(2, min(4, int(os.getenv("QQ_BOT_CHAT_SPLIT_MAX", "2") or 2)))

# 思考强度：1214 后 max 也只比 high 慢约 0.2s（实测 1.0s vs 1.2~1.4s），
# 被动聊天也拉满 max；想省时间仍可用 QQ_BOT_PASSIVE_REASONING=high/low 覆盖。
PASSIVE_REASONING = (os.getenv("QQ_BOT_PASSIVE_REASONING", "max") or "max").lower()
PROACTIVE_REASONING = (os.getenv("QQ_BOT_PROACTIVE_REASONING", "max") or "max").lower()
if PASSIVE_REASONING not in ("low", "high", "max"):
    PASSIVE_REASONING = "max"
if PROACTIVE_REASONING not in ("low", "high", "max"):
    PROACTIVE_REASONING = "max"


def _env_prob(name: str, default: float = 0.0) -> float:
    """读概率：支持 0.05 / 5% / 5 三种写法，统一到 0~1。"""
    raw = (os.getenv(name, "") or "").strip()
    if not raw:
        return default
    try:
        value = float(raw[:-1]) / 100.0 if raw.endswith("%") else float(raw)
    except ValueError:
        return default
    if value > 1:
        value /= 100.0
    return max(0.0, min(1.0, value))


# 群友随机接话：非指令、没 @ 机器人、也没命中关键词时，按概率接一句。
# 默认 0（完全关闭）；线上想要“活人感”再调到 0.02~0.05。冷却按群算。
RANDOM_REPLY_P = _env_prob("QQ_BOT_RANDOM_REPLY", 0.0)
RANDOM_REPLY_COOLDOWN = max(
    0.0, float(os.getenv("QQ_BOT_RANDOM_REPLY_COOLDOWN", "300") or 0)
)

# 黑话/人物印象自动学习：每 N 分钟跑一轮（0 = 关闭）；每轮最多看几个群。
MEMORY_LEARN_MINUTES = max(
    0.0, float(os.getenv("QQ_BOT_MEMORY_LEARN_MINUTES", "0") or 0)
)
MEMORY_LEARN_MAX_GROUPS = max(
    1, min(20, int(os.getenv("QQ_BOT_MEMORY_LEARN_MAX_GROUPS", "5") or 5))
)

# 只发了图片时写进上下文的占位文本。
# 开了看图时它同时作为发给视觉模型的文字部分；历史里也只存文本，
# 后续轮次靠模型自己的回复就能知道图里是什么。
IMAGE_ONLY_PLACEHOLDER = "（发了一张图片）"

# 看图：带图消息交给视觉模型。一次最多喂几张、单张多大，
# 超出直接跳过（DashScope 对 base64 图片有体积上限，别顶线）。
VISION_MAX_IMAGES = 3
VISION_MAX_IMAGE_BYTES = 8 * 1024 * 1024
# 单发一张 GIF 时抽几帧给模型（默认 5，可用 QQ_BOT_GIF_FRAMES 在 2~8 间调）。
# 1214 对多图请求更快，从原来的 3 帧（首/中/尾）提到 5 帧，中间的转折动作更不容易漏。
try:
    VISION_GIF_FRAMES = max(
        2, min(8, int(os.getenv("QQ_BOT_GIF_FRAMES", "5") or 5))
    )
except ValueError:
    VISION_GIF_FRAMES = 5

# 媒体说明：抽帧后喂给模型的是多张 PNG，必须显式告诉它这些不是独立图片。
# 不写的话模型会当成「用户连发三张图」，回复就会变成逐张点评，很不自然。
GIF_MEDIA_NOTE = (
    "【媒体说明】这条消息是**一个 GIF 动图**，前面 {n} 张图是同一段动图按时间顺序"
    "均匀抽出的帧（包含开头和结尾），不是 {n} 张独立图片。请把它们连起来理解成一个"
    "连续的动作或表情变化；回复时像看完整段动图那样自然反应，不要逐帧报流水账。"
)
GIF_ONE_FRAME_NOTE = (
    "【媒体说明】这条消息是一个 GIF 动图，但只取到了其中一帧。按动图的一帧来理解，"
    "不要把这一帧当成用户单独发的一张静态图。"
)
VIDEO_MEDIA_NOTE = (
    "【媒体说明】这条消息是一个**视频**，前面 {n} 张图是按时间顺序从视频里抽出的"
    "画面帧，不是独立图片。请连起来理解视频内容，不要逐帧描述。"
)
MEDIA_NEW_TOPIC_NOTE = (  # 名字保留兼容旧测试；语义是“先判断”，不强制独立
    "【话题判断】先判断当前消息是在延续上一话题，还是开启了新话题。"
    "如果是延续，可以引用上文但不要重复；如果是新话题，按当前内容回答，"
    "不要把上一轮的内容当成前提，也不要说「订正」。"
    "拿不准时以当前消息为主，不要硬接旧话题。"
)


def vision_media_note(meta: dict) -> str:
    """根据 collect_vision_images 填的 meta 生成媒体说明（没有则空串）。"""
    if not meta:
        return ""
    n = int(meta.get("gif_frames") or 0)
    if n > 1:
        return GIF_MEDIA_NOTE.format(n=n)
    if meta.get("gif"):
        return GIF_ONE_FRAME_NOTE
    frames = int(meta.get("video_frames") or 0)
    if frames > 1:
        return VIDEO_MEDIA_NOTE.format(n=frames)
    return ""

# 引用消息（含合并转发卡片）：QQ 平台把被引用内容合成为可读文本塞进
# msg_elements[].content，带 [消息类型] 引用消息 标记，图片以 URL: 形式内嵌。
QUOTE_MARKER = "[消息类型] 引用消息"
_QUOTE_URL_RE = re.compile(r"URL:(https?://\S+)")

# 看门狗：超过这么久没收到任何网关消息，就认为长连接已死并重启进程（秒）
WATCHDOG_IDLE_TIMEOUT = float(os.getenv("QQ_BOT_IDLE_TIMEOUT", "900"))

# 管理员口令：只在私聊里用「管理员 <口令>」自助登记管理员（openid 入库）。
# 留空则关闭管理员登记功能。口令属于敏感信息，不要提交仓库、不要外传。
ADMIN_PASSWORD = os.getenv("QQ_BOT_ADMIN_PASSWORD", "").strip()

if not APP_ID or not APP_SECRET:
    raise SystemExit(
        "缺少凭据：请在项目目录下创建 .env 文件并填写 "
        "QQ_BOT_APPID 与 QQ_BOT_SECRET（可参考 .env.example）"
    )

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("qqbot")

# botpy 在 import 阶段就已经调用过 logging.basicConfig()，root 上已有 handler，
# 导致上面这次 basicConfig 变成空操作、root 级别停留在默认的 WARNING。
# 结果是本文件里所有 log.info(...) 都被静默丢弃（日志里只剩 botpy 自己的输出）。
# 显式把本项目的 logger 级别设成 INFO，和 botpy 的日志一起进 logs/bot.log。
log.setLevel(logging.INFO)


def _setup_file_log() -> None:
    """把日志同时写入 logs/bot.log，方便后台运行时排查。"""
    log_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs")
    os.makedirs(log_dir, exist_ok=True)
    handler = logging.FileHandler(
        os.path.join(log_dir, "bot.log"), encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    )
    logging.getLogger().addHandler(handler)


_setup_file_log()


# ---------------------------------------------------------------------------
# 工具：消息去重 + 群级限流
# ---------------------------------------------------------------------------
class DedupCache:
    """
    平台可能对同一事件多次推送；被动回复窗口为 5 分钟、每条最多回 5 次。
    相同 msg_id 只处理一次，避免重复回复。
    """

    def __init__(self, ttl: float = 300.0, maxsize: int = 4096):
        self.ttl = ttl
        self.maxsize = maxsize
        self._store: OrderedDict[str, float] = OrderedDict()

    def seen(self, key: str) -> bool:
        now = time.monotonic()
        # 清理过期项
        while self._store:
            _, ts = next(iter(self._store.items()))
            if now - ts > self.ttl:
                self._store.popitem(last=False)
            else:
                break

        if key in self._store:
            return True

        self._store[key] = now
        if len(self._store) > self.maxsize:
            self._store.popitem(last=False)
        return False


class Cooldown:
    """按 key 限流，防止在 50 人群里被全量消息刷屏。"""

    def __init__(self, seconds: float, maxsize: int = 2048):
        self.seconds = seconds
        self.maxsize = maxsize
        self._last: dict[str, float] = {}

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        last = self._last.get(key)
        if last is not None and now - last < self.seconds:
            return False
        self._last[key] = now
        if len(self._last) > self.maxsize:
            # 防泄漏：key 是 openid/场景，长期运行只增不减；丢掉最旧的一半
            for k in sorted(self._last, key=self._last.get)[: len(self._last) // 2]:
                self._last.pop(k, None)
        return True


dedup = DedupCache()
cooldown = Cooldown(GROUP_REPLY_COOLDOWN)
cuotu_cooldown = Cooldown(CUOTU_COOLDOWN)
voice_cooldown = Cooldown(VOICE_COOLDOWN)
otto_cooldown = Cooldown(OTTO_COOLDOWN)
imgsearch_cooldown = Cooldown(IMGSEARCH_COOLDOWN)
stamina_cooldown = Cooldown(10)

# 被动回复 msg_seq 计数：QQ 按「msg_id + msg_seq」去重，而 SDK 的 reply() 永远发
# seq=1 且不自增——同一条消息回第二条必被 40054005 整条拒掉（/图库 预览的
# 「拼图 + 文字清单」双回复踩过：10-14/10-20/10-22 全中，文字清单从未送达）。
# 需要对同一条消息回多条时，每次都经 next_msg_seq 取号。
_msg_seq_counters: dict[str, int] = {}


def next_msg_seq(msg_id: str | None) -> int:
    if not msg_id:
        return 1
    seq = _msg_seq_counters.get(msg_id, 0) + 1
    _msg_seq_counters[msg_id] = seq
    if len(_msg_seq_counters) > 1024:  # 防泄漏：msg_id 五分钟就失效，丢旧的一半
        for k in list(_msg_seq_counters)[: len(_msg_seq_counters) // 2]:
            _msg_seq_counters.pop(k, None)
    return seq


# 人格聊天的每会话限流（与图片指令的限流分开，互不影响）
chat_cooldown = Cooldown(CHAT_COOLDOWN)

# 群友随机接话的每群冷却（默认 300 秒；概率为 0 时完全不用）
random_reply_cooldown = Cooldown(RANDOM_REPLY_COOLDOWN)

# 图片库（SQLite + 本地文件）
store = ImageStore()

# 人格聊天的短期记忆（按会话隔离，默认每会话 100 条）
chat = ChatStore()

# 群聊上下文缓冲：群里没 @ 机器人的消息也记下来，被 @ 时作为背景注入。
# 只存文字/占位，不进 chat.db，不参与人格记忆；默认开，QQ_BOT_GROUP_CONTEXT=0 关闭。
group_ctx = group_context.GroupContextStore()
if group_context.enabled():
    log.info(
        "群聊上下文：开（最近 %d 条 / %.0f 分钟）",
        group_ctx.max_messages,
        group_ctx.ttl_seconds / 60.0,
    )
else:
    log.info("群聊上下文：关（QQ_BOT_GROUP_CONTEXT=0）")

# 黑话 / 人物印象 / 称呼（按群隔离，data/memory.db）
memory = memory_store.MemoryStore()
if memory_store.enabled():
    if MEMORY_LEARN_MINUTES > 0:
        log.info(
            "记忆：开（黑话/印象；自动学习每 %.0f 分钟，最多 %d 群）",
            MEMORY_LEARN_MINUTES,
            MEMORY_LEARN_MAX_GROUPS,
        )
    else:
        log.info("记忆：开（黑话/印象；自动学习关）")
else:
    log.info("记忆：关（QQ_BOT_MEMORY=0）")

# 模型用量账本（/用量 汇总）
usage = usage_store.UsageStore()

# 群友随机接话：默认 0（完全关闭），线上调到 0.02~0.05 才有“偶尔插一句”的感觉
if RANDOM_REPLY_P > 0:
    log.info(
        "群友随机接话：开（概率 %.1f%%，每群冷却 %.0f 秒）",
        RANDOM_REPLY_P * 100.0,
        RANDOM_REPLY_COOLDOWN,
    )
else:
    log.info("群友随机接话：关（QQ_BOT_RANDOM_REPLY=0）")

# 游戏公告推送：每群 × 每游戏独立开关 + 已见公告去重（默认全部关闭）
push_store = PushStore()

# R6 战绩查询：用户 openid → 绑定的 R6 昵称（`/r6` 直查用）
bind_store = R6BindStore()

# 体力查询：当前只有绝区零，Cookie 存 data/stamina.db（600）
stamina_store = StaminaStore()

# ---------------------------------------------------------------------------
# 图片上传结果（file_info）缓存
#
# 为什么：QQ 对**相同内容**的文件返回同一个 file_info（实测：同一张帮助图三次上传，
# 拿回的 file_info 完全相同），但上传本身必须走「预上传 → 分片 PUT → 分片确认 →
# 合并」四步，实测约 2 秒。缓存下来就能省掉这 2 秒。
#
# 两个约束决定了缓存键与兜底策略：
#   1. **上传接口按会话隔离**：`/v2/groups/{群openid}` 与 `/v2/users/{openid}` 不互通
#      （官方文档明确），所以 file_info 只对同一会话有效 → 键要带 scope:scene_id
#   2. **file_info 有时效（ttl）**：过期后发送会失败 → 设保守 TTL，且发送失败时
#      忽略缓存强制重传一次（见 _reply_image_bytes），能自愈
# ---------------------------------------------------------------------------
_FILE_INFO_TTL = 600.0  # 保守取 10 分钟
_FILE_INFO_MAX = 512  # 上限保护：每会话每文件一条，别让缓存无限长大
_file_info_cache: dict[tuple[str, str], tuple[float, str]] = {}


def _file_info_key(
    scope: str, scene_id: str, data: bytes, kind: str = "image"
) -> tuple[str, str]:
    # 同一段字节按不同 file_type 上传会得到不同的 file_info，所以键里带 kind
    return (f"{kind}:{scope}:{scene_id}", hashlib.sha256(data).hexdigest())


def _file_info_get(key: tuple[str, str]) -> str | None:
    hit = _file_info_cache.get(key)
    if not hit:
        return None
    ts, info = hit
    if time.time() - ts > _FILE_INFO_TTL:
        _file_info_cache.pop(key, None)
        return None
    return info


def _file_info_put(key: tuple[str, str], info: str) -> None:
    _file_info_cache[key] = (time.time(), info)
    if len(_file_info_cache) > _FILE_INFO_MAX:
        oldest = min(_file_info_cache, key=lambda k: _file_info_cache[k][0])
        _file_info_cache.pop(oldest, None)

# 启动时把人格聊天的状态写进日志，运维一眼就能看出有没有生效
if persona.available():
    log.info(
        "人格聊天已启用：文本模型=%s，记忆 %d 条/会话",
        persona.text_model(), chat.max_messages,
    )
    if persona.vision_enabled():
        log.info("看图已启用：视觉模型=%s（带图消息优先走视觉链路）", persona.vl_model())
    else:
        log.info("看图未启用：带图消息只按文本处理")
else:
    log.info("人格聊天未启用（缺 QQ_BOT_QWEN_KEY 或角色卡）")


# ---------------------------------------------------------------------------
# 业务逻辑：指令处理
# ---------------------------------------------------------------------------
HELP_TEXT = (
    "我是群助手依蜜尔爱因，可以收藏图片、随机取图，也能闲聊、看图。\n"
    "\n"
    "【闲聊】不输指令直接说话就能聊：单聊直接说，群里要 @ 我\n"
    "　　　看图：单聊直接发图，群里 @ 我发图，能看懂图说话（动图看前中后三帧）\n"
    "　　　看视频：发 B 站链接并 @ 我，会取标题并按时间抽帧看画面（稍慢）\n"
    "　　　看链接：发普通网页链接并 @ 我，会自己点进去看完再说话\n"
    "　　　听语音：直接发语音（群里 @ 我发），会用语音识别听完再回\n"
    "　　　闲聊发的图片只用来回复，不会被收藏进图库\n"
    "\n"
    "【记忆】/叫我 名字　让本机记住你的称呼\n"
    "　　　/黑话 [词]　查本群黑话　/黑话 添加 词 解释（管理员）\n"
    "　　　/印象　看本机对你的印象\n"
    "【梗库】/梗 查 词　联网查梗并记下；/梗　看最近收录　更多用法：/help 梗\n"
    "【搓图】/搓图 表情名 要加的字　例：/搓图 睦子米 今天也不想上班　/搓图 列表\n"
    "【语音】/语音 [海星|暗潮] 文字　让本机用语音说出来（引用消息后 /语音 可朗读）\n"
    "【电棍】/活字印刷 文字　用电棍原声活字印刷念一句（引用消息可念引用内容）\n"
    "【搜图】/搜图 关键词　联网找图；/以图搜图 发图或引用图找相似图和出处\n"
    "【体力】/体力　查绝区零电量　私聊绑定：/绑定体力 绝区零 <UID> <Cookie>\n"
    "【接话】/接话 [5%|0.03|关|默认]　调整本群随机接话概率\n"
    "\n"
    "【收藏】/添加 关键词…　引用一张图片后回复；也可以先发图，再发「添加 关键词」（10 分钟内）\n"
    "【批量】/批量添加 关键词　一次最多 5 张，把消息里的图片入库\n"
    "【删除】/删除 图库名 [私有/公开/全部]　先「引用一张图片」再回复；默认全部\n"
    "【取图】/来只 [关键词] [私有/公开/全部]　随机发一张图；默认全部\n"
    "【查询】/图库　图库列表　/图库 关键词 [页码]　预览图　更多用法：/help 图库\n"
    "【关联】/关联 主词 别名…　别名等价主词，如 /关联 猫 猫咪\n"
    "【私有】/私有 图库名　设为当前群私有　/公开 图库名 取消\n"
    "【名片】/添加名片 备注　引用图片后添加游戏名片　更多用法：/help 名片\n"
    "【公告】/公告　查看本群推送开关　/公告 查 [游戏]　更多用法：/help 公告\n"
    "【运势】/今日运势　本地黄历 + 抽签（同一人同一天固定）\n"
    "【R6】/r6 [平台] 昵称　彩虹六号战绩，别名 /彩六（平台 pc/ps/xbox，默认 pc）\n"
    "　　　/r6　绑定后直接查自己的　/r6网站　个人主页链接　更多用法：/help r6\n"
    "\n"
    "详查：/help r6　/help 图库　/help 公告　/help 名片（某条指令的完整用法）\n"
    "\n"
    "快捷：只有「添加 / 删除 / 来只」可省略斜杠（添加/删除需引用图片，或 10 分钟内刚发过图），\n"
    "　　　其余指令必须带「/」。图库名不能是纯数字。\n"
    "用法：长按图片选「引用」，再回复「/添加 关键词」；单聊也可以先发图，再直接发「添加 关键词」。"
)

# 人格要能答「怎么删除图库」这类自身用法问题：把同一份 HELP_TEXT 注入系统
# 提示词（见 persona.set_self_manual），跟 /help 永远同源、不会漂移。
persona.set_self_manual(HELP_TEXT)

# 管理员私聊里的完整帮助（包含 /查询标识、/删除图库 等管理指令）
ADMIN_HELP_TEXT = (
    "【管理员指令】\n"
    "　/删除图库　列出所有图库层（图库→群openid/公开）\n"
    "　/删除图库 图库名 <群openid|公开>　删除该图库的这一层\n"
    "　/私有 图库名 群openid　（私聊）对指定群设私有\n"
    "　/公开 图库名 群openid　（私聊）对指定群取消私有\n"
    "　/查询标识　查看自己的 openid 与当前群 openid\n"
    "　/黑话 学　从最近群聊自动提取黑话\n"
    "　/黑话 删除 词　删除黑话\n"
    "　/印象 记 内容　手写一条对自己的印象\n"
    "　/印象 学　从最近群聊自动总结人物印象\n"
    "　/印象 清　清空本群所有印象\n"
    "　/梗 学 词　强制联网重查并更新梗库\n"
    "　/梗 添加 词 解释　手写梗条目\n"
    "　/梗 删 词　删除梗条目\n"
    "　/用量 [天数]　模型调用/费用汇总（默认今天）\n"
    "　/取消关联 关键词　解关联；删除仅剩的最后一个词\n"
    "　/管理员 <口令>　（私聊）登记管理员\n"
    "\n" + HELP_TEXT
)

# 小功能较多的指令：**完整用法放进 `/help <主题>`**，主帮助只列常用几项，
# 免得帮助图越滚越长、真正想找用法的人反而要翻半天。
HELP_TOPICS = {
    "r6": (
        "【彩虹六号 · 完整用法】\n"
        "\n"
        "查询：/r6 [平台] 昵称\n"
        "　平台可写 pc / ps / xbox（也认 uplay / psn / xbl），默认 pc\n"
        "　例：/r6 MacieJay　　/r6 ps 张三\n"
        "　别名：/彩六、/彩虹六号 与 /r6 完全等价\n"
        "\n"
        "绑定：/r6绑定 [平台] 昵称\n"
        "　绑定后直接发 /r6（或 /彩六）就查你自己，不用每次打昵称；\n"
        "　再绑定一次＝覆盖旧的，不需要解绑。\n"
        "　注意：绑定是「按场景」的——单聊和各个群是不同的身份，换个地方要重绑。\n"
        "\n"
        "外链：/r6网站\n"
        "　给出 R6Tracker 与 stats.cc 的个人主页链接，看每场对局等更多历史\n"
        "　（这两个站有反爬，机器人只给链接，请用自己的浏览器打开）\n"
        "\n"
        "卡片内容：段位 / RP / 等级 / 时长、历史最高、本赛季 K/D·胜负、\n"
        "　　　　　近几季段位、RP 走势、常用干员。\n"
        "数据来源：R6 Arenyze，同一玩家 5 分钟内走缓存。"
    ),
    "图库": (
        "【图库 · 完整用法】\n"
        "\n"
        "看列表：/图库\n"
        "　　　　/图库 关键词 [页码]　预览图（每页 8 张，查不到会推荐相关词）\n"
        "　　　　/图库 统计　统计信息\n"
        "\n"
        "存图：/添加 关键词…　（引用一张图片后回复；单聊也可以先发图，再发「添加 关键词」，10 分钟内有效）\n"
        "　　　同一消息附图要写成 /添加；/批量添加 关键词　一次最多 5 张，把消息里的图都入库\n"
        "删图：/删除 图库名 [私有/公开/全部]　（先引用一张图片再回复，默认全部）\n"
        "取图：/来只 [关键词] [私有/公开/全部]　随机发一张，默认全部\n"
        "\n"
        "私有：/私有 图库名　设为当前群私有　　/公开 图库名　取消\n"
        "关联：/关联 主词 别名…　别名等价主词（如 /关联 猫 猫咪）\n"
        "　　　/查找关联 [词]　查某词的所有别名　　/取消关联 别名\n"
        "\n"
        "快捷：只有「添加 / 删除 / 来只」可以省略斜杠（添加、删除须引用图片），\n"
        "　　　其余指令必须带「/」。图库名不能是纯数字。"
    ),
    "公告": (
        "【游戏公告 · 完整用法】\n"
        "\n"
        "看开关：/公告　（默认全关，每个游戏独立）\n"
        "开 关：/公告 开|关 明日方舟|终末地|全部\n"
        "查公告：/公告 查 [游戏]　看最新公告（含活动类）\n"
        "\n"
        "开启后，对应游戏有新版本/公告时我会自动推到本群。"
    ),
    "梗": (
        "【梗库 · 完整用法】\n"
        "\n"
        "查梗：/梗 查 词　（也可以直接 /梗 词）\n"
        "　　　本地没有就联网查，查到会存进全局梗库，之后各群都能用；\n"
        "　　　查不到会明说，不拿旧知识硬编。\n"
        "看库：/梗　列出最近收录的词条\n"
        "来源：/梗 来源 词　看整理来源、置信度和更新时间\n"
        "\n"
        "管理员：\n"
        "　/梗 学 词　强制联网重查并覆盖自动条目\n"
        "　/梗 添加 词 解释　手写一条；手写条目不会被自动结果覆盖\n"
        "　/梗 删 词　删除词条\n"
        "\n"
        "聊天里问「X 是什么梗」时，本机会先查梗库；没有就联网搜，并把结果\n"
        "在后台整理成词条。后台学黑话时也会挑把握较大的词去联网核实。"
    ),
    "体力": (
        "【体力 · 绝区零实时便笺】\n"
        "\n"
        "查询：/体力　（只在私聊；会带账号 Cookie，不进群）\n"
        "绑定：/绑定体力 绝区零 <UID> <Cookie>\n"
        "解绑：/解绑体力\n"
        "\n"
        "Cookie 需要包含 ltoken（或 ltoken_v2）和 ltuid（或 ltuid_v2），\n"
        "写成 ltoken=...; ltuid=... 即可。\n"
        "Cookie 等同账号登录凭证，只存在服务器 data/stamina.db（600 权限），\n"
        "不会写日志、不会发群；怀疑泄露就在米游社退出登录。\n"
        "\n"
        "目前只接绝区零；方舟/终末地后续用森空岛 token。"
    ),
    "搓图": (
        "【搓图 · 完整用法】\n"
        "\n"
        "出图：/搓图 表情名 要加的字\n"
        "　第一个空格前是表情名，后面全部算文字（文字里可以有空格）。\n"
        "　同一表情有多张底图时随机选一张。\n"
        "\n"
        "例：/搓图 睦子米 今天也不想上班\n"
        "　　/搓图 大肥鱼说 正在思考中……\n"
        "\n"
        "看表情：/搓图 列表\n"
        "别名：睦子米 = 睦子米说 / 若叶睦 / 睦头人 / 小黄瓜 / mutsumi\n"
        "　　　大肥鱼说 = 大肥鱼 / DeepSeek说 / 鲸鱼娘说\n"
        "大肥鱼说会自动加灰色「已思考（用时X秒）>」，秒数随机。\n"
        "限制：建议 24~40 字；超长会自动缩小字号，缩到最小仍塞不下才拒绝。"
    ),
    "语音": (
        "【语音 · 完整用法】\n"
        "\n"
        "让本机说话：/语音 [海星|暗潮] <要读的文字>\n"
        "　例：/语音 早上好呀　　/语音 暗潮 该起床了\n"
        "　引用一条消息后只发 /语音，就把那条消息念出来。\n"
        "　音色：海星（女声，默认）/ 暗潮（男声）；最多 150 字。\n"
        "\n"
        "听你说话：单聊直接发语音，群里 @我 发语音。\n"
        "　会用 DeepSeek 语音识别转成文字，再正常回你；私聊里能回语音就回语音。\n"
        "　识别失败时会退回 QQ 的参考文本，都拿不到才说没听清。\n"
        "别名：/朗读、/说话 与 /语音 同义。"
    ),
    "活字印刷": (
        "【电棍活字印刷 · 完整用法】\n"
        "\n"
        "用法：/活字印刷 <文字>\n"
        "　例：/活字印刷 我是电棍　/活字印刷 今天来点大家想看的东西\n"
        "　引用一条消息后只发 /活字印刷，把那条消息念出来。\n"
        "\n"
        "会先匹配原声大碟（同音也能触发：说的道理 / 大家好啊 / 我是电棍 /\n"
        "米浴说的道理 / 今天来点大家想看的东西 / 波比是我爹 / 欧西给 / 再Q …），\n"
        "其余按字拼电棍原声素材；英文字母和数字按电棍读法念。\n"
        "最多 60 字；同一会话同一人 5 秒冷却；生成的是语音条（别名 /otto、/电棍）。"
    ),
    "搜图": (
        "【搜图 · 完整用法】\n"
        "\n"
        "以文搜图：/搜图 <关键词>\n"
        "　例：/搜图 猫猫 表情包　/搜图 DeepSeek 海报\n"
        "以图搜图：/以图搜图 [补充说明]（别名 /搜同款、/搜相似）\n"
        "　发图时把 /以图搜图 写在文字里；或引用一张图后发 /以图搜图；\n"
        "　也可以先发图再发 /以图搜图（10 分钟内最近一张图）。\n"
        "　带图的 /搜图 <补充说明> 也按以图搜图处理。\n"
        "\n"
        "返回来源标题 + 来源页链接，并发送最多 3 张结果图；\n"
        "数据来自 DeepSeek Search API 图片搜索；同一会话同一人 8 秒冷却。"
    ),
    "名片": (
        "【游戏名片 · 完整用法】\n"
        "\n"
        "添加：/添加名片 备注　引用一张图片后回复\n"
        "查看：/游戏名片　把自己的名片拼成一张图发出来\n"
        "删除：/删除名片 备注|编号　或引用图片后 /删除名片\n"
        "\n"
        "名片只属于你自己（按会话身份隔离）。"
    ),
}

# 主题别名：/help 彩六 等价于 /help r6
HELP_TOPIC_ALIASES = {
    "彩六": "r6",
    "彩虹六号": "r6",
    "r6stats": "r6",
    "查询": "图库",
    "取图": "图库",
    "收藏": "图库",
    "推送": "公告",
    "游戏名片": "名片",
    "梗库": "梗",
    "查梗": "梗",
    "表情包": "搓图",
    "做图": "搓图",
    "朗读": "语音",
    "说话": "语音",
    "tts": "语音",
    "asr": "语音",
    "电棍": "活字印刷",
    "otto": "活字印刷",
    "活字": "活字印刷",
    "鬼畜": "活字印刷",
    "以图搜图": "搜图",
    "搜图片": "搜图",
    "搜同款": "搜图",
    "搜相似": "搜图",
    "找图": "搜图",
    "绝区零": "体力",
    "zzz": "体力",
}


def help_topic(name: str) -> str | None:
    """按主题取详细帮助；别名归一；查不到返回 None。"""
    key = (name or "").strip().lower()
    if not key:
        return None
    return HELP_TOPICS.get(HELP_TOPIC_ALIASES.get(key, key))

# /echo 可复读的最大字数，防止超长消息触发平台长度限制
ECHO_MAX_LEN = 200

# 复读指令：**必须带斜杠**（`/复读`、`/echo`）。
# 之前斜杠是可选的，结果群友随口一句"复读 xxx"机器人就学舌；现在裸词按普通聊天走。
# 英文 /echo 与中文 /复读 都认——管理端「指令面板」里配的中文名点一下插入 /复读，
# 得让它和 /echo 等价，否则用户从面板点进来机器人会装死。
ECHO_RE = re.compile(r"^/echo\b\s*(.*)$", re.IGNORECASE | re.DOTALL)
ECHO_CN_RE = re.compile(r"^/复读\s*(.*)$", re.DOTALL)

# 图片指令：斜杠可有可无，`添加` / `/添加`、`来只` / `/来只` 都认
ADD_RE = re.compile(r"^/?添加(?:图片|图)?\s*(.*)$", re.DOTALL)
# 批量添加：一次把消息（或引用消息）里的多张图片入库。必须带斜杠。
BATCH_ADD_RE = re.compile(r"^/批量添加(?:图片|图)?\s*(.*)$", re.DOTALL)
RANDOM_RE = re.compile(r"^/?来只(?:图)?\s*(.*)$", re.DOTALL)
GALLERY_RE = re.compile(r"^/图库\s*(.*)$", re.DOTALL)

# 删除图片指令（斜杠可省）：引用一张图后回复「/删除 图库名称」
DELETE_RE = re.compile(r"^/?删除\s*(.*)$", re.DOTALL)

# 群私有图库（必须带斜杠）：`/私有 图库名` 把图库设为当前群私有；`/公开 图库名` 取消
PRIVATE_RE = re.compile(r"^/私有\s*(.*)$", re.DOTALL)
PUBLIC_RE = re.compile(r"^/公开\s*(.*)$", re.DOTALL)

# 查询自己的 openid / 当前群 openid。故意用较长的指令名，避免被普通用户随手使用。
# 不进普通帮助，只在「管理员私聊帮助」里出现。
WHOAMI_RE = re.compile(r"^/查询标识\b\s*(.*)$", re.DOTALL)

# 记忆：称呼 / 黑话 / 印象（都要求带斜杠，避免和普通聊天混淆）
CALL_ME_RE = re.compile(r"^/叫我\s+(.{1,16})$", re.DOTALL)
SLANG_RE = re.compile(r"^/黑话(?:\s+(.*))?$", re.DOTALL)
MEME_RE = re.compile(r"^/梗(?:\s+(.*))?$", re.DOTALL)
# 搓图：/搓图 表情名 要加的字（必须带斜杠；文字里可以有空格）
CUOTU_RE = re.compile(r"^/搓图(?:\s+(.*))?$", re.DOTALL)
# 语音合成：/语音 [海星|暗潮] 要读的文字（必须带斜杠；/朗读、/说话 同义）
VOICE_CMD_RE = re.compile(r"^/(?:语音|朗读|说话)(?:\s+(.*))?$", re.DOTALL)
# 电棍活字印刷：/活字印刷 要念的文字（别名 /otto、/电棍）
OTTO_CMD_RE = re.compile(r"^/(?:活字印刷|otto|电棍)(?:\s+(.*))?$", re.DOTALL | re.IGNORECASE)
# 图片搜索：/搜图 <关键词>（带图时也能按以图搜图处理）
IMGSEARCH_CMD_RE = re.compile(r"^/(?:搜图|搜图片)(?:\s+(.*))?$", re.DOTALL)
# 以图搜图：/以图搜图 [补充说明]（别名 /搜同款、/搜相似）
IMGSEARCH_SIMILAR_RE = re.compile(
    r"^/(?:以图搜图|搜同款|搜相似)(?:\s+(.*))?$", re.DOTALL
)
IMPRESSION_RE = re.compile(r"^/印象(?:\s+(.*))?$", re.DOTALL)
USAGE_RE = re.compile(r"^/用量(?:\s+(\d{1,3}))?$", re.DOTALL)

# 管理员删除某图库层：`/删除图库 <图库名> <群openid|公开>`
DELETE_GALLERY_RE = re.compile(r"^/删除图库\s*(.*)$", re.DOTALL)

# 游戏名片（必须带斜杠）
CARD_ADD_RE = re.compile(r"^/添加名片\s*(.*)$", re.DOTALL)
CARD_RE = re.compile(r"^/游戏名片\s*(.*)$", re.DOTALL)
CARD_DEL_RE = re.compile(r"^/删除名片\s*(.*)$", re.DOTALL)
# R6 战绩查询（见 r6stats.py）
# R6 战绩查询（见 r6stats.py）。别名：/彩六、/彩虹六号。
# 必须带斜杠——不然群里一聊到「彩六」就会被当成查询。
R6_RE = re.compile(r"^/(?:r6|彩六|彩虹六号)(?:战绩)?\s*(.*)$", re.IGNORECASE | re.DOTALL)

# 帮助：/help、/帮助、/菜单；带主题时 /help r6 查某条指令的完整用法。
HELP_RE = re.compile(r"^/(?:help|帮助|菜单)\s*(.*)$", re.IGNORECASE | re.DOTALL)

# 今日运势：/今日运势 或 /运势（必须带斜杠；裸词留给闲聊）
FORTUNE_RE = re.compile(r"^/(?:今日)?运势\s*$", re.DOTALL)

# 体力：/体力（目前只接绝区零）；绑定只在私聊
STAMINA_RE = re.compile(r"^/体力(?:\s+(.*))?$", re.DOTALL)
ZZZ_BIND_RE = re.compile(r"^/(?:绑定体力|绑定zzz)(?:\s+(.*))?$", re.DOTALL)
ZZZ_UNBIND_RE = re.compile(r"^/(?:解绑体力|解绑zzz)(?:\s+(.*))?$", re.DOTALL)

# 管理员登记指令（**只在私聊可用，且不对外展示**）：「管理员 <口令>」
ADMIN_RE = re.compile(r"^/?管理员\s*(.*)$", re.DOTALL)
ADMIN_EN_RE = re.compile(r"^/?admin\b\s*(.*)$", re.IGNORECASE | re.DOTALL)

# 关键词关联指令（必须带斜杠）。
# 注意「取消关联」「查找关联」都以「关联」结尾，但这两个正则都以 ^ 锚定开头，
# 不写 ^/关联 之外的前缀，所以不会误命中。
LINK_RE = re.compile(r"^/关联\s*(.*)$", re.DOTALL)
UNLINK_RE = re.compile(r"^/取消关联\s*(.*)$", re.DOTALL)
FIND_LINK_RE = re.compile(r"^/查找关联\s*(.*)$", re.DOTALL)

# 游戏公告推送开关 / 查询（必须带斜杠）：/公告 [开|关|查] [游戏]
ANNOUNCE_RE = re.compile(r"^/公告\s*(.*)$", re.DOTALL)

# 一次随机取图的候选数量上限（随机命中后只发一张）
GALLERY_LIST_LIMIT = 30

# /图库 列表每页最多多少个图库
GALLERY_PAGE_SIZE = 30

# /图库 <关键词> 每页回复多少张预览缩略图
GALLERY_IMG_PAGE = 8

# /批量添加 一次最多几张
BATCH_ADD_MAX = 5

# 取图/删除时第二个参数（层选择）
LAYER_WORDS = {"私有": "private", "公开": "public", "全部": "all"}

IMAGE_COOLDOWN_GUARD = Cooldown(IMAGE_COOLDOWN)

# /公告 查 的每群限流：查询走实时网络请求，防连点
NEWS_QUERY_COOLDOWN = 10.0
news_query_guard = Cooldown(NEWS_QUERY_COOLDOWN)


# 提及有两种写法：QQ 原始 payload 里群成员是「<@openid>」，客户端显示成「@昵称」。
# 引用/回复别人时 QQ 会在正文开头自动加一个这样的提及，必须先剥掉再匹配指令。
_MENTION = r"(?:<@[^>\s]+>|@[^\s@]+)"
_LEADING_MENTION_RE = re.compile(rf"^\s*(?:{_MENTION}\s*)+")
_MENTION_TOKEN_RE = re.compile(rf"^{_MENTION}$")

# QQ 会在正文里夹带各种角括号标记（表情 `<faceType=6, faceId="0", ext="...">`、
# 图片/链接卡片等）。不剥掉就会被当成关键词入库，污染图库。
_MARKUP_RE = re.compile(r"<[^<>\n]*>")


def _strip_markup(raw: str) -> str:
    """去掉 QQ 的角括号标记（表情/提及/卡片等），用空格替换避免粘连。"""
    return _MARKUP_RE.sub(" ", raw or "")


def normalize_incoming(raw: str) -> str:
    """
    取出真正用于匹配指令的正文：去掉 QQ 标记与开头的 @提及、空白。

    群全量模式下用户「@机器人 /来只」、引用/回复别人、或正文里带表情时，
    都可能混入 `<faceType=...>`、`<@openid>` 等标记；不剥掉的话指令认不出、
    关键词还会被污染。
    """
    text = (raw or "").replace("\u2005", " ").replace("\u00a0", " ")
    text = _strip_markup(text)
    return _LEADING_MENTION_RE.sub("", text).strip()


_RECORD_ATTACH_RE = re.compile(r"^([ \t]*)\[附件\d+\][^\n]*$", re.MULTILINE)


def compact_record_content(text: str) -> str:
    """
    合并转发聊天记录的平台展开文本：附件行只留 [图片]/[动图]/[视频]/[文件]/[附件]。

    平台会把每张图展开成「类型/文件名/尺寸/大小/URL」一行，几十张图就是几万字；
    随机 URL 也会误触 sensitive 词表（2026-12-19 gcd 误杀），模型也不需要这些元数据。
    """
    raw = text or ""
    if "[附件" not in raw:
        return raw

    def repl(match: re.Match) -> str:
        line = match.group(0)
        if "类型:图片" in line:
            label = "[图片]"
        elif "类型:动图" in line:
            label = "[动图]"
        elif "类型:视频" in line:
            label = "[视频]"
        elif "类型:文件" in line:
            label = "[文件]"
        else:
            label = "[附件]"
        return match.group(1) + label

    return _RECORD_ATTACH_RE.sub(repl, raw)


def _loggable_content(text: str) -> str:
    """绑定体力会带 Cookie，日志里只留占位，绝不能把凭证写进 journal。"""
    raw = text or ""
    if raw.startswith(("/绑定体力", "/绑定zzz")):
        return "[敏感绑定命令]"
    if len(raw) > 400:
        compact = " ".join(compact_record_content(raw).split())
        return compact[:300] + f"…（共 {len(raw)} 字）"
    return raw


def split_keywords(raw: str) -> list[str]:
    """
    把「添加 deepseek 蓝色大肥鱼」里的关键词切开，空格/逗号/中文顿号都算分隔。

    先去掉 QQ 的角括号标记与提及，避免把「@昵称」/「<@openid>」/
    「<faceType=...>」原样存成关键词。
    """
    cleaned = _strip_markup(raw or "")
    parts = re.split(r"[\s,，、]+", cleaned.strip())
    return [
        p
        for p in parts
        if p and not p.startswith("@") and not _MENTION_TOKEN_RE.match(p)
    ]


def author_openid(message) -> str:
    """
    取发送者的 openid。

    QQ 官方机器人拿不到 QQ 号，只能用 openid（单聊是 user_openid，
    群聊是 member_openid，两者都是「本机器人 + 本用户」范围内唯一）。
    """
    author = getattr(message, "author", None)
    return (
        getattr(author, "user_openid", None)
        or getattr(author, "member_openid", None)
        or ""
    )


_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")


def _looks_like_image(content_type, filename, url, width=None, height=None) -> bool:
    """
    判断是不是图片附件。

    QQ 的附件有时 content_type 为空或标错，所以 content_type 不是唯一依据：
    - 图片附件通常带 width/height（官方文档：非图片附件无此字段）；
    - 再看文件名/URL 扩展名；
    - 最后认 QQ 图片 CDN 域名（引用消息里的 URL 常常没有扩展名）。
    """
    ct = (content_type or "").lower()
    if ct.startswith("video/") or ct == "video":
        return False
    if ct.startswith("image/"):
        return True
    if width or height:
        return True
    name = (filename or "").lower()
    if name.endswith(_IMAGE_EXTS):
        return True
    clean = (url or "").lower().split("?")[0]
    if clean.endswith(_IMAGE_EXTS):
        return True
    host = urllib.parse.urlparse(url or "").hostname or ""
    return any(
        host == h or host.endswith("." + h)
        for h in ("qpic.cn", "qlogo.cn", "gtimg.cn")
    )


def pick_image_attachment(attachments) -> object | None:
    """从消息附件中挑出图片（top-level，即本条消息自己带的图）。"""
    for att in attachments or []:
        if _looks_like_image(
            getattr(att, "content_type", ""),
            getattr(att, "filename", ""),
            getattr(att, "url", ""),
            getattr(att, "width", None),
            getattr(att, "height", None),
        ):
            return att
    return None


def _find_image_in_elements(elements, depth: int = 0) -> dict | None:
    """
    在 msg_elements 里递归找图片附件。

    用户「引用一条图片消息」时，平台把被引用图片放在 msg_elements 里，
    top-level 的 attachments 是空的。
    """
    if depth > 4 or not elements:
        return None
    for el in elements:
        if not isinstance(el, dict):
            continue
        for att in el.get("attachments") or []:
            if not isinstance(att, dict):
                continue
            if att.get("url") and _looks_like_image(
                att.get("content_type"),
                att.get("filename"),
                att.get("url"),
                att.get("width"),
                att.get("height"),
            ):
                return att
        # 嵌套元素（聊天记录、引用里再引用）
        nested = _find_image_in_elements(el.get("msg_elements"), depth + 1)
        if nested:
            return nested
    return None


class AttachmentView:
    """把 dict 形式的附件包成带属性的对象，和 SDK 的附件对象保持一致的用法。"""

    def __init__(self, data: dict):
        self.url = data.get("url")
        self.filename = data.get("filename")
        self.content_type = data.get("content_type")
        self.width = data.get("width")
        self.height = data.get("height")
        self.size = data.get("size")


def resolve_image_attachment(message) -> tuple[object | None, str]:
    """
    找出这条消息要用来入库的图片。

    返回 (附件, 来源说明)：
      1. 本条消息自己带的图            -> "本条消息"
      2. 被引用消息里的图（msg_elements）-> "引用的图片消息"
    """
    own = pick_image_attachment(getattr(message, "attachments", None))
    if own is not None:
        return own, "本条消息"

    raw = get_raw(message)
    found = _find_image_in_elements(raw.get("msg_elements"))
    if found:
        return AttachmentView(found), "引用的图片消息"

    return None, ""


def _collect_images_from_elements(elements, out: list, depth: int = 0) -> None:
    """递归收集 msg_elements 里的所有图片附件 dict。"""
    if depth > 4 or not elements:
        return
    for el in elements:
        if not isinstance(el, dict):
            continue
        for att in el.get("attachments") or []:
            if not isinstance(att, dict):
                continue
            if att.get("url") and _looks_like_image(
                att.get("content_type"),
                att.get("filename"),
                att.get("url"),
                att.get("width"),
                att.get("height"),
            ):
                out.append(AttachmentView(att))
        _collect_images_from_elements(el.get("msg_elements"), out, depth + 1)


def collect_image_attachments(message) -> list:
    """收集本条消息（或引用消息）里的所有图片附件，用于批量添加。"""
    out: list = []
    for att in getattr(message, "attachments", None) or []:
        if _looks_like_image(
            getattr(att, "content_type", ""),
            getattr(att, "filename", ""),
            getattr(att, "url", ""),
        ):
            out.append(att)
    if out:
        return out
    raw = get_raw(message)
    _collect_images_from_elements(raw.get("msg_elements"), out)
    return out


# 「先发图，再发『添加 关键词』」的兜底：按 (scope, scene, 用户) 记最近一张图，
# 默认 10 分钟内有效。QQ 单聊里引用图片很别扭，用户经常是图、命令分两条发；
# 没有这个缓存时 do_add_image 只能回「没有图片」，看起来就像指令没识别。
_RECENT_IMAGES: "OrderedDict[tuple[str, str, str], tuple[float, AttachmentView]]" = OrderedDict()
RECENT_IMAGE_TTL = 600.0
RECENT_IMAGE_MAX = 500


def remember_recent_image(scope: str, scene_id: str, openid: str, message) -> None:
    """记住本条消息里的最后一张图，供紧接着的「添加」使用。"""
    atts = collect_image_attachments(message)
    if not atts:
        return
    key = (scope, scene_id or "", openid or "")
    _RECENT_IMAGES[key] = (time.monotonic(), atts[-1])
    now = time.monotonic()
    while _RECENT_IMAGES:
        _, (ts, _) = next(iter(_RECENT_IMAGES.items()))
        if now - ts > RECENT_IMAGE_TTL:
            _RECENT_IMAGES.popitem(last=False)
        else:
            break
    while len(_RECENT_IMAGES) > RECENT_IMAGE_MAX:
        _RECENT_IMAGES.popitem(last=False)


def recall_recent_image(scope: str, scene_id: str, openid: str) -> AttachmentView | None:
    """取同一会话、同一用户最近发过的图片；过期返 None。"""
    key = (scope, scene_id or "", openid or "")
    hit = _RECENT_IMAGES.get(key)
    if not hit:
        return None
    ts, att = hit
    if time.monotonic() - ts > RECENT_IMAGE_TTL:
        _RECENT_IMAGES.pop(key, None)
        return None
    return att


_VIDEO_EXTS = (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi")


def _looks_like_video(content_type, filename, url) -> bool:
    """判断是不是视频附件（content_type 优先，扩展名兜底）。"""
    ct = (content_type or "").lower()
    if ct.startswith("video/"):
        return True
    if (filename or "").lower().endswith(_VIDEO_EXTS):
        return True
    return (url or "").lower().split("?")[0].endswith(_VIDEO_EXTS)


def collect_video_url(message) -> str:
    """
    取本条消息（或引用元素）里第一个视频附件的 URL；没有则返回空串。

    两阶段看图模式下把视频直接交给视觉模型（GLM 支持 video_url）。QQ 是否会把群里
    视频作为附件推给机器人取决于平台，取不到就当没有、不影响其它链路。
    """
    for att in getattr(message, "attachments", None) or []:
        if _looks_like_video(
            getattr(att, "content_type", ""),
            getattr(att, "filename", ""),
            getattr(att, "url", ""),
        ):
            return getattr(att, "url", "") or ""
    raw = get_raw(message)
    for el in raw.get("msg_elements") or []:
        if not isinstance(el, dict):
            continue
        for att in el.get("attachments") or []:
            if isinstance(att, dict) and att.get("url") and _looks_like_video(
                att.get("content_type"), att.get("filename"), att.get("url")
            ):
                return att["url"]
    return ""


def collect_voice_attachment(message) -> dict | None:
    """
    取本条消息里的语音附件（原始 payload 的 dict）。

    QQ 语音消息的附件 content_type=voice，原始 payload 里还会多带两个字段：
      voice_wav_url   平台把 SILK 转好的 WAV 地址（喂 DeepSeek ASR 用这个）
      asr_refer_text  QQ 自己的语音转文字参考（ASR 不可用时的兜底）
    botpy 的 Attachment 对象不保留这两个字段，所以必须读 raw payload。
    """
    raw = get_raw(message)
    atts = raw.get("attachments") if isinstance(raw, dict) else None
    if isinstance(atts, list):
        for att in atts:
            if not isinstance(att, dict):
                continue
            if str(att.get("content_type") or "").lower() == "voice" or att.get(
                "voice_wav_url"
            ):
                return att
            # 个别版本 content_type 写成 audio/*，但带了语音专属字段
            if att.get("asr_refer_text") and str(
                att.get("content_type") or ""
            ).lower().startswith("audio/"):
                return att
    # 兜底：SDK 附件对象只认 content_type == voice（拿不到额外字段）
    for att in getattr(message, "attachments", None) or []:
        if str(getattr(att, "content_type", "") or "").lower() == "voice":
            return {
                "url": getattr(att, "url", "") or "",
                "filename": getattr(att, "filename", "") or "",
                "size": getattr(att, "size", 0) or 0,
                "content_type": "voice",
            }
    return None


def media_placeholder(message) -> str:
    """群聊缓冲用：只发图片/视频/语音时记一个占位，不下载媒体。"""
    if collect_video_url(message):
        return "[视频]"
    if collect_image_attachments(message):
        return "[图片]"
    if collect_voice_attachment(message) is not None:
        return "[语音]"
    return ""


async def transcribe_voice_message(message) -> str:
    """
    把消息里的语音转成文字。

    优先：下载平台转好的 voice_wav_url → DeepSeek ASR（/v1/tools/asr）。
    兜底：ASR 失败/未配置/没有 WAV 地址时用 QQ 的 asr_refer_text。
    两者都拿不到返回空串（调用方回「没听清」），不抛异常。
    """
    att = collect_voice_attachment(message)
    if not att:
        return ""
    refer = str(att.get("asr_refer_text") or "").strip()
    wav_url = str(att.get("voice_wav_url") or "").strip()
    if voice.available() and wav_url:
        try:
            wav = await asyncio.to_thread(voice.download_audio, wav_url)
            text = await asyncio.to_thread(voice.asr_any, wav)
            if text:
                return text
            log.info("[语音] DeepSeek ASR 返回空文本")
        except Exception as exc:  # noqa: BLE001
            log.warning("[语音] DeepSeek ASR 转写失败：%s", exc)
    if refer:
        log.info("[语音] 退回 QQ 参考文本（%d 字）", len(refer))
        return refer
    return ""


def author_is_bot(message, robot_name: str = "") -> bool:
    """True when a group message was sent by a bot/feed account, not a human.

    Official group payloads may include ``author.bot``; some also expose the
    sender's username.  We also compare against our own robot name so messages
    echoed back by the platform never enter the chat context.
    """
    raw = get_raw(message)
    author = raw.get("author") if isinstance(raw, dict) else None
    if not isinstance(author, dict):
        return False
    flag = author.get("bot")
    if flag is True or str(flag).strip().lower() in ("1", "true", "yes"):
        return True
    username = str(author.get("username") or "").strip()
    return bool(robot_name and username and username == robot_name)


def author_display_name(message) -> str:
    """
    群消息发送者的显示名：优先群昵称（card），其次 QQ 昵称（username）。

    官方 Bot 的 `GroupMessage.author` 模型只暴露 member_openid，但原始 payload
    的 `author` 里通常还有 `username`（部分版本带 `card`）。这里只读这两个，
    **不读备注名**；拿不到就返回空串，调用方回退到 openid 尾号。
    """
    raw = get_raw(message)
    author = raw.get("author") if isinstance(raw, dict) else None
    if not isinstance(author, dict):
        return ""
    for key in ("card", "member_name", "username", "nickname"):
        value = str(author.get(key) or "").strip()
        if value:
            return value[:24]
    return ""


def _collect_element_texts(elements, depth: int = 0) -> list[str]:
    """递归收集 msg_elements 里的文本（合并转发/聊天记录是嵌套结构）。"""
    if depth > 4 or not elements:
        return []
    out: list[str] = []
    for el in elements:
        if not isinstance(el, dict):
            continue
        text = (el.get("content") or "").strip()
        if text:
            out.append(text)
        nested = el.get("msg_elements")
        if nested:
            out.extend(_collect_element_texts(nested, depth + 1))
    return out


def quoted_content(message) -> str:
    """
    抽出「被引用消息」的平台展开文本（普通引用和合并转发卡片都适用）。

    QQ 平台把引用内容合成为可读文本塞进 msg_elements[].content（带
    [消息类型] 引用消息 标记；合并转发卡片是 message_type=102 的嵌套结构）。
    之前只收集顶层、且必须带引用标记，导致「引用一份聊天记录问什么意思」时
    模型看不到里面的消息。现在递归收集嵌套 msg_elements，并跳过
    `[xxx聊天记录]` 这种只有标题的占位。
    """
    raw = get_raw(message)
    elements = raw.get("msg_elements") or []
    texts = _collect_element_texts(elements)
    if not texts:
        return ""
    is_record = raw.get("message_type") in (102, 103)
    blocks = [t for t in texts if QUOTE_MARKER in t]
    if not blocks and is_record:
        blocks = texts
    # 只保留「[xxx和yyy的聊天记录]」这种标题没有意义
    blocks = [
        t for t in blocks
        if not re.fullmatch(r"\[[^\[\]]{0,80}聊天记录\]", t)
    ]
    if not blocks:
        return ""
    merged = _QUOTE_URL_RE.sub("URL:（略）", "\n".join(dict.fromkeys(blocks)))
    return merged[:1200]


def _warn_if_blank(data: bytes) -> None:
    """白图哨兵：下载回来疑似全白（亮度极高且几乎无细节）时打 warning。

    2026-10-23 群里集中反馈「发的图机器人看着是白的」，事后复盘下载与模型链路
    都正常（当天应为平台临时故障、次日自愈）。当时没有留证据、说不清哪一环坏的，
    留这个哨兵：再发生时日志直接区分「下载回来就是白的（QQ CDN 问题）」与
    「字节正常但模型看不见（模型/服务商问题）」。纯 Python 算 32x32 亮度，开销可忽略。
    """
    try:
        import io

        from PIL import Image

        im = Image.open(io.BytesIO(data))
        im.load()
        g = im.convert("L").resize((32, 32))
        px = list(g.getdata())
        mean = sum(px) / len(px)
        var = sum((p - mean) ** 2 for p in px) / len(px)
        if mean > 248 and var < 30:
            log.warning(
                "[视觉] 疑似白图：%d KB %s %dx%d 亮度%.0f 方差%.0f",
                len(data) // 1024,
                im.format,
                im.size[0],
                im.size[1],
                mean,
                var,
            )
    except Exception:  # noqa: BLE001
        pass  # 哨兵本身绝不能影响看图链路


async def collect_vision_images(
    message, meta: dict | None = None
) -> list[tuple[str, bytes]]:
    """
    收集消息里的图片，归一化成视觉模型能吃的 (mime, bytes)。

    来源有两处：消息/引用元素的 attachments，以及引用文本里内嵌的图片 URL
    （合并转发卡片把图以 URL: 形式写在文字摘要里）。任何一环失败（未开看图、
    下载、格式、转换）都只跳过那一张，绝不抛异常——看图是聊天的加分项，不能
    因为它把整条回复搞挂。调用方拿到空列表时自行退回纯文本链路。

    meta（可选）：回填媒体来源，给调用方拼「这是 GIF 抽帧/视频抽帧」的说明。
      gif=True / gif_frames=N   单发动图抽了几帧（1 = 只取到首帧）
      video_frames=N            视频抽帧数量由调用方回填
    """
    if not persona.vision_enabled():
        return []
    # 候选：(url, content_type)。先 attachments，再引用文本里的内嵌 URL（去重）
    candidates: list[tuple[str, str]] = [
        (att.url, getattr(att, "content_type", ""))
        for att in collect_image_attachments(message)[:VISION_MAX_IMAGES]
    ]
    seen_urls = {url for url, _ in candidates}
    raw = get_raw(message)
    for el in raw.get("msg_elements") or []:
        if len(candidates) >= VISION_MAX_IMAGES:
            break
        if not isinstance(el, dict):
            continue
        text = el.get("content") or ""
        if QUOTE_MARKER not in text:
            continue
        for url in _QUOTE_URL_RE.findall(text):
            if url not in seen_urls:
                seen_urls.add(url)
                candidates.append((url, ""))
            if len(candidates) >= VISION_MAX_IMAGES:
                break

    out: list[tuple[str, bytes]] = []
    for url, content_type in candidates:
        try:
            data = await store.download(url)
            data, mime, _ = ImageStore._normalize(data, content_type or None)
            if mime == "image/gif" and len(candidates) == 1:
                # 单发动图：抽首/中/尾几帧让模型看懂动作梗；抽帧失败退回首帧。
                # 多图混发时名额要留给每张图，GIF 仍只看第一帧
                frames = [
                    f
                    for f in sample_frames_png(data, VISION_GIF_FRAMES)
                    if len(f) <= VISION_MAX_IMAGE_BYTES
                ]
                if meta is not None:
                    meta["gif"] = True
                    meta["gif_frames"] = len(frames)
                if frames:
                    for f in frames:
                        _warn_if_blank(f)
                    out.extend(("image/png", f) for f in frames)
                    continue
                data, mime = first_frame_png(data), "image/png"
            elif mime == "image/gif":  # 混发里的动图只看第一帧
                data, mime = first_frame_png(data), "image/png"
            if len(data) > VISION_MAX_IMAGE_BYTES:
                log.info("[视觉] 图片过大已跳过：%d 字节", len(data))
                continue
            _warn_if_blank(data)
            out.append((mime, data))
        except Exception as exc:  # noqa: BLE001
            log.info("[视觉] 取图失败，已跳过：%s", exc)
    return out


async def tagger_hints(images: list[tuple[str, bytes]]) -> str:
    """
    离线打标：给视觉模型补「识别线索」（character/copyright 标签）。
    打标模型见 tagger.py 的注册表（默认 Camie Tagger v2，可选 AnimeTimm）。

    打标器训练集截止较早，**不覆盖 2025 年后的新作**——对魔裁这类新角色只会给最像
    的近邻标签（实测把橘雪莉认成 hololive 的兔田佩克拉）。所以低置信候选只作「疑似」
    列出、明确要求与画面核对，绝不当结论。未命中/打标失败返回空串，零影响。
    `QQ_BOT_TAGGER=0` 可关闭，便于对比打标器是否干扰识图。
    """
    if (os.getenv("QQ_BOT_TAGGER", "1") or "1").strip().lower() in (
        "0", "false", "off", "no", "",
    ):
        return ""
    try:
        chars, copies, cands = await tagger.tag_image_detail(images[0][1])
    except Exception as exc:  # noqa: BLE001
        log.info("[视觉] 打标失败：%s", exc)
        return ""
    def _zh(tag: str) -> str:
        cn = names.cn_name(tag)
        return f"{tag}（{cn}）" if cn else tag

    lines = []
    parts = []
    if copies:
        parts.append("作品=" + ",".join(_zh(t) for t in copies))
    if chars:
        parts.append("角色=" + ",".join(_zh(t) for t in chars))
    if parts:
        lines.append(
            "（识别线索：本机离线打标器认为图中含 " + "；".join(parts) +
            "。括号内为词库中文名，可直接采用；与画面矛盾时以画面为准）"
        )
    # 角色未过硬阈值：列出低置信候选，但明确它们是「疑似」、不是结论。
    # 打标器训练集较旧，对 2025+ 新作只能给最像的近邻，误报率高。
    if not chars and cands:
        items = []
        for name, score in cands:
            cn = names.cn_name(name)
            items.append(f"{name}（{cn}）({score:.2f})" if cn else f"{name}({score:.2f})")
        lines.append(
            "（疑似候选（未过硬阈值，**仅供核对、不是结论**；打标器不覆盖 2025 年后"
            "的新作，画风/发色相近也可能误报，不符就完全忽略）："
            + "、".join(items) + "）"
        )
    if not lines:
        return ""
    return "\n".join(lines) + "\n"


def uploader_of(api) -> MediaUploader:
    """每个 client 复用一个上传器（按需创建，避免全局状态）。"""
    up = getattr(api, "_qqbot_uploader", None)
    if up is None:
        up = MediaUploader(api)
        try:
            api._qqbot_uploader = up
        except Exception:  # noqa: BLE001
            pass
    return up


# 平台拒绝图片格式时返回的典型报错文案（850019 = 富媒体文件格式不支持）
_FORMAT_ERROR_MARKERS = ("850019", "格式不支持", "文件格式")


def _is_format_rejected(exc: Exception) -> bool:
    return any(m in str(exc) for m in _FORMAT_ERROR_MARKERS)


def _png_first_frame_temp(path: str) -> str:
    """把本地图片转成 PNG（动图只取首帧）写入临时文件，返回路径。"""
    with open(path, "rb") as fh:
        png = first_frame_png(fh.read())
    fd, tmp = tempfile.mkstemp(suffix=".png")
    with os.fdopen(fd, "wb") as fh:
        fh.write(png)
    return tmp


async def _upload_once(
    up: MediaUploader,
    scope: str,
    scene_id: str,
    path: str,
    name: str,
    file_type: int = FILE_TYPE_IMAGE,
) -> str:
    if file_type == FILE_TYPE_VOICE:
        if scope == "group":
            return await up.upload_group_voice(scene_id, path, name)
        return await up.upload_c2c_voice(scene_id, path, name)
    if scope == "group":
        return await up.upload_group_image(scene_id, path, name)
    return await up.upload_c2c_image(scene_id, path, name)


async def _upload_local_media(
    up: MediaUploader,
    scope: str,
    scene_id: str,
    path: str,
    name: str,
    file_type: int = FILE_TYPE_IMAGE,
    force_fresh: bool = False,
) -> str:
    """
    上传本地富媒体（图片 / 语音），返回 file_info。

    同一会话内**同一份文件**会命中缓存，直接返回上次的 file_info —— 省掉约 2 秒的
    「预上传 → 分片 → 合并」。按内容哈希去重，所以内容一样就是同一个 file_info。

    :param file_type: 1=图片，3=语音（见 uploader.py）
    :param force_fresh: 忽略缓存强制重传。用于缓存里的 file_info 已过期、导致发送
        失败时重试。
    """
    with open(path, "rb") as fh:
        data = fh.read()
    kind = "voice" if file_type == FILE_TYPE_VOICE else "image"
    key = _file_info_key(scope, scene_id, data, kind)

    if not force_fresh:
        cached = _file_info_get(key)
        if cached:
            log.info("[富媒体] 命中 file_info 缓存，跳过上传")
            return cached

    if file_type == FILE_TYPE_IMAGE:
        # 保持旧的可替换点：测试/调用方可能只替换 _upload_local_image_uncached
        info = await _upload_local_image_uncached(up, scope, scene_id, path, name)
    else:
        info = await _upload_local_media_uncached(
            up, scope, scene_id, path, name, file_type
        )
    _file_info_put(key, info)
    return info


async def _upload_local_image_uncached(
    up: MediaUploader, scope: str, scene_id: str, path: str, name: str
) -> str:
    """上传图片（无缓存）；保留原名作为测试/调用方的可替换点。"""
    return await _upload_local_media_uncached(
        up, scope, scene_id, path, name, FILE_TYPE_IMAGE
    )


async def _upload_local_media_uncached(
    up: MediaUploader,
    scope: str,
    scene_id: str,
    path: str,
    name: str,
    file_type: int = FILE_TYPE_IMAGE,
) -> str:
    """
    真正走一遍上传流程（无缓存）。

    平台对动图的支持不稳定：GIF 在部分版本会被以 850019 拒绝。这里先按原格式
    试一次——发得出去就保留动图；被拒则自动转成 PNG 首帧重试，保证发得出去。
    语音不做降级，失败直接抛给调用方。
    """
    try:
        return await _upload_once(up, scope, scene_id, path, name, file_type)
    except UploadError as exc:
        if file_type != FILE_TYPE_IMAGE or not _is_format_rejected(exc):
            raise
        log.warning("平台拒绝该格式，降级为 PNG 首帧重试：%s", exc)

    png_path = await asyncio.to_thread(_png_first_frame_temp, path)
    try:
        return await _upload_once(
            up, scope, scene_id, png_path, os.path.splitext(name)[0] + ".png",
            FILE_TYPE_IMAGE,
        )
    finally:
        try:
            os.remove(png_path)
        except OSError:
            pass


async def _upload_local_image(
    up: MediaUploader,
    scope: str,
    scene_id: str,
    path: str,
    name: str,
    force_fresh: bool = False,
) -> str:
    """上传本地图片（兼容旧调用方）。"""
    return await _upload_local_media(
        up, scope, scene_id, path, name, FILE_TYPE_IMAGE, force_fresh
    )


async def _upload_local_voice(
    up: MediaUploader,
    scope: str,
    scene_id: str,
    path: str,
    name: str,
    force_fresh: bool = False,
) -> str:
    """上传本地语音（file_type=3）。"""
    return await _upload_local_media(
        up, scope, scene_id, path, name, FILE_TYPE_VOICE, force_fresh
    )


async def send_image(
    message, api, scope: str, scene_id: str, path: str, name: str
) -> None:
    """
    发一张本地图片（作为对当前消息的被动回复）。

    图片必须先上传换 file_info，再用 msg_type=7 发送。
    上传时 srv_send_msg=False，所以走的是被动回复、不占用主动消息频次。
    """
    up = uploader_of(api)
    file_info = await _upload_local_image(up, scope, scene_id, path, name)

    # message.reply 由 botpy 分发到 post_group_message / post_c2c_message，
    # 并自动带上 msg_id，因此这是被动回复而非主动消息。
    await message.reply(msg_type=7, media={"file_info": file_info})


async def send_voice_bytes(
    message, api, scope: str, scene_id: str, wav: bytes, name: str = "voice.wav"
) -> bool:
    """
    把一段 WAV 音频作为语音条（富媒体 file_type=3）被动回复出去。

    先上传换 file_info（本地文件走分片上传），再用 msg_type=7 发送。
    缓存里的 file_info 过期时忽略缓存重传一次（和图片发送同一套自愈逻辑）。
    发送失败返回 False，由调用方决定是否退回文字，不抛异常。
    """
    if not wav:
        return False
    fd, tmp = tempfile.mkstemp(suffix=".wav")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(wav)
        up = uploader_of(api)
        for attempt in (1, 2):
            file_info = await _upload_local_voice(
                up, scope, scene_id, tmp, name, force_fresh=(attempt == 2)
            )
            try:
                await message.reply(
                    msg_type=7,
                    media={"file_info": file_info},
                    msg_seq=next_msg_seq(message.id),
                )
                return True
            except Exception as exc:  # noqa: BLE001
                if attempt == 2:
                    raise
                log.info("[语音] 用缓存 file_info 发送失败，忽略缓存重传一次：%s", exc)
    except Exception as exc:  # noqa: BLE001
        log.warning("发送语音失败: %s", exc)
        return False
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


async def _send_preview_sheet(
    message, api, scope: str, scene_id: str, recs: list, start: int = 1
) -> bool:
    """
    把一页缩略图**拼成一张图**，作为对本条消息的被动回复发出去。

    一条消息只能带一张图，所以用拼图承载整页预览；这样只占 1 次被动回复，
    也不依赖主动消息权限。start 是这页第一张的序号（跨页连续，见
    make_contact_sheet）。失败返回 False（调用方降级为文字清单）。
    """
    paths = []
    for rec in recs:
        p = await store.get_thumbnail(rec)
        if p:
            paths.append(p)
    if not paths:
        return False

    sheet = await asyncio.to_thread(make_contact_sheet, paths, start=start)
    if not sheet:
        return False
    return await _reply_image_bytes(
        message, api, scope, scene_id, sheet, "preview.jpg"
    )


async def _reply_image_bytes(
    message, api, scope: str, scene_id: str, data: bytes, name: str
) -> bool:
    """把一段图片字节落临时文件、上传换 file_info，再作为被动回复发出。"""
    if not data:
        return False
    fd, tmp = tempfile.mkstemp(suffix=".jpg")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        up = uploader_of(api)
        # 第一次可能用的是缓存里的 file_info；file_info 有 ttl，过期会让发送失败，
        # 这时忽略缓存强制重传一次即可自愈。
        for attempt in (1, 2):
            file_info = await _upload_local_image(
                up, scope, scene_id, tmp, name, force_fresh=(attempt == 2)
            )
            try:
                # msg_seq 按次取号：重试时换号，避免上一次已被计序而撞去重
                await message.reply(
                    msg_type=7,
                    media={"file_info": file_info},
                    msg_seq=next_msg_seq(message.id),
                )
                return True
            except Exception as exc:  # noqa: BLE001
                if attempt == 2:
                    raise
                log.info("[图片] 用缓存 file_info 发送失败，忽略缓存重传一次：%s", exc)
    except Exception as exc:  # noqa: BLE001
        log.warning("发送图片失败: %s", exc)
        return False
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


_PENDING_ADDS: set[str] = set()


def _is_quote_message(message) -> bool:
    """本条消息是不是引用消息（message_type=103 / 有 msg_elements）。"""
    raw = get_raw(message)
    if not isinstance(raw, dict):
        return False
    return bool(raw.get("msg_elements")) or raw.get("message_type") == 103


async def _retry_add_image(
    message, api, scope: str, scene_id: str, text: str
) -> None:
    """
    引用图片在首包没带附件时，短时间内重试。

    QQ 的相同 msg_id 可能重复推送，后一次可能补上被引用的图片；
    raw_events 会按 msg_id 覆盖 payload，所以这里重新读 resolve_image_attachment
    就能看到更新后的图。最多约 8 秒，仍拿不到就回一句让用户重新引用。
    """
    try:
        for attempt, delay in enumerate((0.6, 1.2, 2.4, 4.0), 1):
            await asyncio.sleep(delay)
            if await do_add_image(
                message, api, scope, scene_id, text, _attempt=attempt
            ):
                log.info("[添加] 第 %d 次重试成功：msg_id=%s", attempt, message.id)
                return
        log.warning("[添加] 重试超时，仍未拿到引用图片：msg_id=%s", message.id)
        try:
            await message.reply(
                content="没读到引用的图片（可能引用的是文字，或图片还没加载出来）。"
                "请确认引用的是图片，或重新引用后再发「添加 关键词」。"
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("[添加] 超时提示发送失败：%s", exc)
    finally:
        _PENDING_ADDS.discard(message.id)


async def do_add_image(
    message, api, scope: str, scene_id: str, text: str, _attempt: int = 0
) -> bool:
    """
    处理「添加」指令（不带斜杠）。

    只有在能拿到图片时才回复；拿不到图（例如群里有人随便打了句「添加 猫」）
    就静默忽略，避免在全量模式的群里刷屏。

    图片来源：
      1. 引用一条图片消息，再回复「添加 关键词」（主要用法）
      2. 图片和文字一起发（部分客户端支持）
      3. 先发图、再发「添加 关键词」（10 分钟内最近一张图）

    返回 True 表示已经处理并回复；False 表示没图、未回复。
    """
    keywords = split_keywords(ADD_RE.match(text).group(1) if ADD_RE.match(text) else "")
    uploader_id = author_openid(message)
    att, source = resolve_image_attachment(message)
    if att is None or not getattr(att, "url", None):
        # 兜底：先发图、再发「添加 关键词」时，用同一用户 10 分钟内最近一张图。
        # 单聊里引用图片很别扭，用户经常分两条发；没有兜底会误以为指令没识别。
        att = recall_recent_image(scope, scene_id, uploader_id)
        if att is not None and getattr(att, "url", None):
            source = "最近发送的图片"
    if att is None or not getattr(att, "url", None):
        # 引用消息可能首包没带图片，后续重复推送才补上；短时间内重试几次。
        if _attempt == 0 and _is_quote_message(message):
            raw = get_raw(message) or {}
            elements = raw.get("msg_elements") or []
            atts = []
            for el in elements:
                if not isinstance(el, dict):
                    continue
                for a in el.get("attachments") or []:
                    if isinstance(a, dict):
                        atts.append({
                            k: a.get(k)
                            for k in ("content_type", "filename", "width", "height", "size")
                        })
            log.info(
                "[添加] 引用消息无图：msg_id=%s elements=%d attachments=%s",
                message.id, len(elements), atts[:3],
            )
        if (
            _attempt == 0
            and keywords
            and _is_quote_message(message)
            and message.id not in _PENDING_ADDS
        ):
            _PENDING_ADDS.add(message.id)
            log.info("[添加] 引用首包没有图片，开始重试：msg_id=%s", message.id)
            asyncio.create_task(
                _retry_add_image(message, api, scope, scene_id, text)
            )
            return False
        # 没有任何图片时保持安静，否则全量模式下任何一句「添加 xxx」都会刷屏。
        log.info("[添加] 本条消息没有图片，忽略")
        return False

    # 同一条消息里「附带」的图片，必须用带斜杠的 /添加（引用图片时才可以省略斜杠）
    if source == "本条消息" and not text.strip().startswith("/"):
        log.info("[添加] 同消息附图但未带斜杠，忽略")
        return False

    log.info("[添加] 图片来源=%s 关键词=%s", source, keywords)

    group_openid = scene_id if scope == "group" else None
    try:
        result = await store.add_from_attachment(
            url=att.url,
            keywords=keywords,
            uploader=uploader_id,
            orig_filename=getattr(att, "filename", None),
            content_type=getattr(att, "content_type", None),
            group_openid=group_openid,
        )
    except ValueError as exc:
        await message.reply(content=f"入库失败：{exc}")
        return True
    except Exception as exc:  # noqa: BLE001
        log.exception("下载或保存图片失败: %s", exc)
        await message.reply(content=f"下载图片失败：{exc}")
        return True

    # 关键词后面带（已存 N 张）：让人添加完就知道这个库现在多大
    counts = await store.keyword_counts(result.keywords, group_openid)
    kws = (
        "、".join(
            f"{k}（已存 {counts.get(k, 0)} 张）" for k in result.keywords
        )
        if result.keywords
        else "（未关联关键词）"
    )
    size_kb = result.size / 1024
    src_note = ""
    if source == "引用的图片消息":
        src_note = "（来自引用的图片）"
    elif source == "最近发送的图片":
        src_note = "（来自最近发送的图片）"
    fmt = (result.mime or "").replace("image/", "").upper() or "未知"
    if result.mime == "image/gif":
        fmt += " 动图"
    fmt_label = result.conversion or fmt

    if result.duplicate:
        if result.newly_linked:
            body = (
                f"这张图已经在库里了（#{result.image_id}）\n"
                f"新补充的关键词：{'、'.join(result.newly_linked)}\n"
                f"当前关键词：{kws}"
            )
        else:
            body = (
                f"这张图已经在库里了（#{result.image_id}），没有新增内容。\n"
                f"当前关键词：{kws}"
            )
    else:
        body = (
            f"入库成功 #{result.image_id}{src_note}\n"
            f"关键词：{kws}\n"
            f"大小：{size_kb:.1f} KB（{fmt_label}）\n"
            f"指纹：{result.sha256[:12]}…"
        )

    log.info(
        "[添加] id=%s dup=%s 新增关键词=%s",
        result.image_id,
        result.duplicate,
        result.newly_linked,
    )
    await message.reply(content=body)
    return True


async def do_batch_add(message, api, scope: str, scene_id: str, text: str) -> None:
    """
    处理「批量添加」指令（必须带斜杠）：一次把消息里的多张图片入库。

    图片来源：本条消息附带的全部图片；若本条没有，则取引用消息里的全部图片。
    关键词与单张 /添加 相同，套用到每一张。
    """
    if not text.strip().startswith("/"):
        log.info("[批量添加] 未带斜杠，忽略")
        return

    atts = collect_image_attachments(message)
    if not atts:
        await message.reply(
            content="用法：附带/引用包含图片的消息，回复 /批量添加 关键词（一次可多张）"
        )
        return
    if len(atts) > BATCH_ADD_MAX:
        await message.reply(
            content=f"一次最多批量添加 {BATCH_ADD_MAX} 张，本次 {len(atts)} 张，已取消。"
        )
        return

    match = BATCH_ADD_RE.match(text)
    keywords = split_keywords(match.group(1) if match else "")
    uploader_id = getattr(getattr(message, "author", None), "member_openid", None)
    group_openid = scene_id if scope == "group" else None

    added = dup = failed = 0
    for att in atts:
        url = getattr(att, "url", None)
        if not url:
            failed += 1
            continue
        try:
            res = await store.add_from_attachment(
                url=url,
                keywords=keywords,
                uploader=uploader_id,
                orig_filename=getattr(att, "filename", None),
                content_type=getattr(att, "content_type", None),
                group_openid=group_openid,
            )
            if res.duplicate:
                dup += 1
            else:
                added += 1
        except Exception as exc:  # noqa: BLE001
            failed += 1
            log.exception("批量添加失败: %s", exc)

    body = f"批量添加完成：共 {len(atts)} 张，新增 {added} 张，重复 {dup} 张"
    if failed:
        body += f"，失败 {failed} 张"
    if keywords:
        counts = await store.keyword_counts(keywords, group_openid)
        body += "\n关键词：" + "、".join(
            f"{k}（已存 {counts.get(k, 0)} 张）" for k in keywords
        )
    log.info(
        "[批量添加] 共=%d 新增=%d 重复=%d 失败=%d", len(atts), added, dup, failed
    )
    await message.reply(content=body)


async def do_add_card(message, api, scope: str, scene_id: str, text: str) -> None:
    """处理「/添加名片 <备注>」：引用一张图片，登记为该用户的游戏名片。"""
    att, source = resolve_image_attachment(message)
    if att is None or not getattr(att, "url", None):
        raw = get_raw(message)
        log.info(
            "[名片] 未找到图片 attachments=%s msg_elements=%s raw_keys=%s",
            [
                (
                    getattr(a, "content_type", None),
                    getattr(a, "filename", None),
                    bool(getattr(a, "url", None)),
                )
                for a in (getattr(message, "attachments", None) or [])
            ],
            bool(raw.get("msg_elements")),
            list(raw.keys()),
        )
        await message.reply(
            content="用法：先「引用一张图片」，再回复 /添加名片 <备注>"
        )
        return

    remark = (CARD_ADD_RE.match(text).group(1) or "").strip()
    if not remark:
        await message.reply(content="用法：/添加名片 <备注>（先引用一张图片）")
        return

    owner = author_openid(message)
    log.info("[名片] 添加 owner=%s 备注=%s 来源=%s", owner[:8], remark, source)
    try:
        card = await store.add_card(
            url=att.url,
            owner=owner,
            remark=remark,
            content_type=getattr(att, "content_type", None),
        )
    except ValueError as exc:
        # 备注重复 / 图库名不合法 / 图片格式问题
        await message.reply(content=f"添加失败：{exc}")
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("添加名片失败: %s", exc)
        await message.reply(content=f"添加失败：{exc}")
        return

    cards = await store.list_cards(owner)
    num = next((i + 1 for i, c in enumerate(cards) if c.id == card.id), len(cards))
    await message.reply(
        content=f"名片添加成功：【{num}】.{card.remark}\n当前共 {len(cards)} 张"
    )


async def do_game_card(message, api, scope: str, scene_id: str, text: str) -> None:
    """处理「/游戏名片」：把该用户的名片竖向拼成一张图发出。"""
    owner = author_openid(message)
    cards = await store.list_cards(owner)
    if not cards:
        await message.reply(
            content="你还没有游戏名片。先引用一张图片，回复 /添加名片 <备注>"
        )
        return

    triples = [(i + 1, c.remark, c.abs_path) for i, c in enumerate(cards)]
    data, included = await asyncio.to_thread(make_card_sheet, triples)
    if not data:
        await message.reply(content="名片拼图生成失败。")
        return

    ok = await _reply_image_bytes(
        message, api, scope, scene_id, data, "cards.jpg"
    )
    body = f"你的游戏名片共 {len(cards)} 张"
    if included < len(cards):
        body += f"（本图显示前 {included} 张）"
    if not ok:
        body += "\n（图片发送失败，名片清单如下）\n" + "\n".join(
            f"【{i + 1}】.{c.remark}" for i, c in enumerate(cards)
        )
    log.info("[名片] 发送 owner=%s 张数=%s 已发=%s", owner[:8], len(cards), ok)
    await message.reply(content=body)


async def do_delete_card(message, api, scope: str, scene_id: str, text: str) -> None:
    """
    处理「/删除名片」：

      - `/删除名片 <备注>` 或 `/删除名片 <编号>`：删自己对应的名片
      - 引用一张图片后 `/删除名片`：删自己名片里指纹相同的那张
    """
    owner = author_openid(message)
    arg = (CARD_DEL_RE.match(text).group(1) or "").strip()

    if arg:
        if arg.isdigit():
            card = await store.delete_card_by_index(owner, int(arg))
        else:
            card = await store.delete_card_by_remark(owner, arg)
        if card is None:
            await message.reply(content=f"没找到你的名片「{arg}」。")
            return
        await message.reply(content=f"已删除名片：{card.remark}")
        return

    att, source = resolve_image_attachment(message)
    if att is None or not getattr(att, "url", None):
        await message.reply(
            content="用法：/删除名片 <备注|编号>，或引用一张图片后回复 /删除名片"
        )
        return
    try:
        sha = await store.fingerprint_of_attachment(
            att.url, getattr(att, "content_type", None)
        )
    except Exception as exc:  # noqa: BLE001
        await message.reply(content=f"删除失败：{exc}")
        return
    card = await store.delete_card_by_sha(owner, sha)
    if card is None:
        await message.reply(content="你的名片里没有这张图。")
        return
    await message.reply(content=f"已删除名片：{card.remark}")


async def do_delete_image(message, api, scope: str, scene_id: str, text: str) -> None:
    """
    处理「删除」指令：引用一张图片，再回复 `/删除 图库名称`。

    图片按指纹只存一份，图库只存指纹索引，所以删除是「把这张图从该图库移除」。
    其他图库若也存了这张图则不受影响；没有任何图库再引用它时，文件才真正清理。
    """
    att, source = resolve_image_attachment(message)
    if att is None or not getattr(att, "url", None):
        await message.reply(
            content="用法：先「引用一张图片」，再回复 /删除 图库名称"
        )
        return

    words = split_keywords(DELETE_RE.match(text).group(1) or "")
    gallery = words[0] if words else ""
    if not gallery:
        await message.reply(content="用法：/删除 图库名称 [私有/公开/全部]（需引用图片）")
        return
    layer = "all"
    if len(words) >= 2 and words[1] in LAYER_WORDS:
        layer = LAYER_WORDS[words[1]]

    group_openid = scene_id if scope == "group" else None
    log.info("[删除] 图库=%s 层=%s 来源=%s", gallery, layer, source)

    try:
        res = await store.delete_from_gallery(
            url=att.url,
            keyword=gallery,
            content_type=getattr(att, "content_type", None),
            group_openid=group_openid,
            layer=layer,
        )
    except ValueError as exc:
        await message.reply(content=f"删除失败：{exc}")
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("下载或删除图片失败: %s", exc)
        await message.reply(content=f"删除失败：{exc}")
        return

    if res.status == "gallery_missing":
        await message.reply(
            content=f"图库「{res.keyword}」不存在（没有任何图片），无法删除。"
        )
        return
    if res.status == "image_unknown":
        await message.reply(
            content=f"图片库里没有这张图（指纹 {res.sha256[:12]}…），无需删除。"
        )
        return
    if res.status == "private_other":
        await message.reply(
            content=f"图库「{res.keyword}」是其他群的群私有图库，这里无法操作。"
        )
        return
    if res.status == "not_in_gallery":
        await message.reply(
            content=(
                f"图库「{res.keyword}」里没有这张图（指纹 {res.sha256[:12]}…），"
                "换一个图库名试试。"
            )
        )
        return

    # deleted
    body = f"已从图库「{res.keyword}」删除 #{res.image_id}（指纹 {res.sha256[:12]}…）"
    if res.gallery_emptied:
        body += "\n该图库已没有图片。"
    if res.orphan_removed:
        body += "\n这张图已不被任何图库引用，文件也一并清理了。"
    if res.purged:
        body += f"\n顺带清理了 {res.purged} 条无图的空关联。"
    log.info(
        "[删除] 已删 #%s 图库=%s 空图库=%s 孤儿清理=%s",
        res.image_id,
        res.keyword,
        res.gallery_emptied,
        res.orphan_removed,
    )
    await message.reply(content=body)


# 「层」的自然说法：**刻意不出现「层」字**。
# 用户没指定层（all）时根本不提——线上真出现过这种尴尬：
#   用户：来只金鑫
#   机器人：没有找到关键词「金鑫」在「全部」层里的图片，换个词/层或先用 /添加 存图。
# 「全部」层是内部概念，用户没得选也不关心；「换个层」更是把实现细节当成了用户操作。
_LAYER_PHRASE = {
    "all": "",
    "public": "公开图库里",
    "private": "本群私有图库里",
}


async def _reply_no_random_image(
    message, keyword: str, layer: str, group_openid: str | None
) -> None:
    """
    「来只」抽不到图时说什么。

    两条原则：

      1. **说人话**：不提「层」这个内部概念；用户没指定层就完全别提
      2. **给下一步**：像 `/图库 关键词` 那样给出相近的关键词，而不是干巴巴一句
         「换个词」——查不到的时候，用户最需要的是「到底有哪些词能用」
    """
    where = _LAYER_PHRASE.get(layer, "")

    if not keyword:
        await message.reply(content=f"{where}还没有图片，先用 /添加 存几张吧。")
        return

    # 别名会解析到主关键词再查，查不到时把真实生效的那个词也告诉用户
    resolved = await store.resolve_keyword(keyword)
    hint = f"（已按关联词「{resolved}」查）" if resolved and resolved != keyword else ""

    # 排除自己/主词，否则会出现「没有『猫』的图，你是不是想找：猫（12）」这种鬼话
    fuzzy = [
        (k, c)
        for k, c in await store.find_keywords(keyword, group_openid, limit=10)
        if k not in (keyword, resolved)
    ]
    if fuzzy:
        lines = "\n".join(f"{k}（{c}）" for k, c in fuzzy)
        await message.reply(
            content=f"{where}没有「{keyword}」的图{hint}，你是不是想找：\n{lines}"
        )
        return

    await message.reply(
        content=(
            f"{where}没有「{keyword}」的图{hint}。"
            f"引用一张图回复「/添加 {keyword}」就能存进来。"
        )
    )


async def do_random_image(message, api, scope: str, scene_id: str, text: str) -> None:
    """处理「来只」指令：随机取一张图并发送。"""
    args = split_keywords(RANDOM_RE.match(text).group(1) or "")
    keyword = args[0] if args else ""
    layer = "all"
    if len(args) >= 2 and args[1] in LAYER_WORDS:
        layer = LAYER_WORDS[args[1]]

    group_openid = scene_id if scope == "group" else None
    rec = await store.random_image(keyword or None, group_openid, layer)
    if rec is None:
        await _reply_no_random_image(message, keyword, layer, group_openid)
        return

    try:
        await send_image(
            message,
            api,
            scope,
            scene_id,
            rec.abs_path,
            os.path.basename(rec.abs_path),
        )
    except UploadError as exc:
        log.exception("上传图片失败: %s", exc)
        await message.reply(content=f"图片发送失败：{exc}")
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("发送图片失败: %s", exc)
        await message.reply(content=f"图片发送失败：{exc}")
        return

    kws = "、".join(rec.keywords) if rec.keywords else "无关键词"
    log.info("[来只] 发出 #%s keyword=%s", rec.id, keyword or "-")

    # 图片已经作为被动消息发出，这里不再重复发文字，避免占用回复次数
    # 如需附带说明，取消下面这行注释即可
    # await message.reply(content=f"#{rec.id} 关键词：{kws}")


async def build_gallery_list_text(
    page: int = 1, group_openid: str | None = None
) -> str:
    """
    构建「所有图库」列表：按图片数量降序，每个图库最多带两个关联词。

    形如：图库A(12)-关联词1 / 图库B[10]-关联词 / 图库C(9)
    各图库用「 / 」隔开（不换行）；关联词超过两个用 … 省略，完整关联词在
    `/图库 关键词` 里展示。别群的私有层不会出现；数字括号区分层级：
    `名称(数量)` = 公开层，`名称[数量]` = 本群私有层。

    - 每页 GALLERY_PAGE_SIZE 个，`page` 从 1 开始。
    - 第 1 页不显示页码；第 2 页起在**消息开头**显示页码。
    - 只有存在更多页（或不在第一页）时，才在**最后换行**补一行小提示。
    """
    page = max(1, page)
    total = await store.gallery_count(group_openid)
    if total == 0:
        return "图库还是空的，先用 /添加 存图。"

    pages = (total + GALLERY_PAGE_SIZE - 1) // GALLERY_PAGE_SIZE
    if page > pages:
        return f"没有第 {page} 页，图库共 {pages} 页。"

    galleries = await store.list_galleries(
        limit=GALLERY_PAGE_SIZE,
        offset=(page - 1) * GALLERY_PAGE_SIZE,
        group_openid=group_openid,
    )
    group = group_openid or ""
    segs = []
    for name, count, aliases, owner in galleries:
        # 层标识靠括号区分：公开层 name(数量)，本群私有层 name[数量]
        if owner and owner == group:
            seg = f"{name}[{count}]"
        else:
            seg = f"{name}({count})"
        if aliases:
            seg += "-" + "-".join(aliases[:2])
            if len(aliases) > 2:
                seg += "…"
        segs.append(seg)

    head = "图库列表（按图片数降序）："
    if page > 1:
        head = f"第{page}/{pages}页\n" + head

    text = head + "\n" + " / ".join(segs)

    # 分页提示：能一页放下就不发
    if total > GALLERY_PAGE_SIZE:
        if page < pages:
            text += f"\n…还有更多，发送 /图库 {page + 1} 看下一页"
        elif page > 1:
            text += f"\n…已是最后一页，发送 /图库 {page - 1} 看上一页"
    return text


def _association_note(info: tuple[str, list[str]] | None, kw: str) -> str:
    """给单个图库补一行关联说明；info 为 (主关键词, [别名...]) 或 None。"""
    if not info:
        return ""
    main, aliases = info
    if kw == main:
        return f"\n主关键词「{main}」　关联词：{'、'.join(aliases)}"
    others = [a for a in aliases if a != kw]
    tail = f"　同组关联词：{'、'.join(others)}" if others else ""
    return f"\n「{kw}」是关联词，主关键词「{main}」{tail}"


def _text_image_list(recs: list, start: int = 1) -> str:
    """预览图下面的文字清单；序号从 start 起跨页连续，与拼图左上角一致。"""
    if not recs:
        return ""
    return "\n" + "\n".join(
        f"{num}. #{r.id}  {r.width or '?'}x{r.height or '?'}  "
        f"{'、'.join(r.keywords) or '无关键词'}"
        for num, r in enumerate(recs, start)
    )


async def do_gallery(
    message,
    text: str,
    group_openid: str | None = None,
    api=None,
    scope: str = "group",
    scene_id: str | None = None,
) -> None:
    """
    处理「图库」指令：

      - 无参数：列出所有图库（按图片数降序，每个最多带 2 个关联词）
      - `/图库 <关键词> [页码]`：发预览缩略图（每页 8 张）并展示关联词
      - `/图库 统计`：统计信息

    所有结果都只包含当前群可见的图库（别群的私有图库会被隐藏）。
    """
    arg = (GALLERY_RE.match(text).group(1) or "").strip()

    if arg in ("-s", "统计", "stats"):
        s = await store.stats(group_openid)
        await message.reply(
            content=(
                "图库统计：\n"
                f"图片总数：{s['total']} 张\n"
                f"占用空间：{s['total_size'] / 1024 / 1024:.2f} MB\n"
                f"关键词数：{s['keywords']} 个\n"
                f"未关联关键词：{s['untagged']} 张\n"
                f"今日新增：{s['today']} 张\n"
                f"累计被取用：{s['hits']} 次"
            )
        )
        return

    # 纯数字参数 = 翻页（图库名是数字时会和翻页冲突，以翻页优先）
    if arg.isdigit():
        await message.reply(
            content=await build_gallery_list_text(int(arg), group_openid)
        )
        return

    if arg:
        words = split_keywords(arg)
        kw = words[0] if words else arg
        page = 1
        if len(words) >= 2 and words[1].isdigit():
            page = max(1, int(words[1]))

        info = await store.links_for(kw)
        note = _association_note(info, kw)
        if await store.is_gallery_private(kw, group_openid):
            note += "　[群私有]"

        recs = await store.search_images(
            keyword=kw, limit=1000, group_openid=group_openid
        )
        if not recs:
            # 精确查不到 -> 模糊搜索相关关键词
            fuzzy = await store.find_keywords(kw, group_openid, limit=15)
            if fuzzy:
                lines = [f"{k}（{c}）" for k, c in fuzzy]
                await message.reply(
                    content=(
                        f"没有「{kw}」这个图库，你是不是想找：\n"
                        + "\n".join(lines)
                    )
                )
                return
            await message.reply(content=f"关键词「{kw}」下没有图片。{note}")
            return

        total = len(recs)
        pages = (total + GALLERY_IMG_PAGE - 1) // GALLERY_IMG_PAGE
        if page > pages:
            await message.reply(
                content=f"关键词「{kw}」共 {total} 张，没有第 {page} 页（共 {pages} 页）。{note}"
            )
            return
        page_recs = recs[(page - 1) * GALLERY_IMG_PAGE : page * GALLERY_IMG_PAGE]
        # 序号跨页连续：第 2 页从 9 开始接着编，与拼图左上角、文字清单一致
        page_start = (page - 1) * GALLERY_IMG_PAGE + 1

        header = (
            f"关键词「{kw}」共 {total} 张"
            f" · 页码 {page}/{pages}（每页 {GALLERY_IMG_PAGE}）{note}"
        )

        sheet_ok = False
        if api is not None:
            sheet_ok = await _send_preview_sheet(
                message, api, scope, scene_id or group_openid, page_recs, page_start
            )
        if sheet_ok:
            header += f"\n上方拼图共 {len(page_recs)} 张（左上角序号跨页连续，对应下面清单）"
        elif api is not None:
            header += "\n（预览图发送失败，已用文字列出）"
        header += _text_image_list(page_recs, page_start)
        if page < pages:
            header += f"\n…发送 /图库 {kw} {page + 1} 看下一页"

        # 这是同一条消息的第二条回复（第一条是拼图）：msg_seq 必须取新号，
        # 否则被 QQ 判成重复整条拒掉（40054005，10-14/10-20/10-22 全中过）
        await message.reply(content=header, msg_seq=next_msg_seq(message.id))
        return

    await message.reply(
        content=await build_gallery_list_text(1, group_openid)
    )


# /公告 的动作词：按最长优先匹配，兼容「/公告 开 明日方舟」与「/公告开启明日方舟」
_ANNOUNCE_ACTIONS = (
    ("开启", "on"), ("关闭", "off"), ("查询", "latest"), ("状态", "status"),
    ("开", "on"), ("关", "off"), ("查", "latest"),
    ("on", "on"), ("off", "off"), ("latest", "latest"), ("status", "status"),
)


def _resolve_announce_targets(word: str) -> list[str] | None:
    """把游戏参数解析成游戏 id 列表；认不出返回 None。"""
    w = (word or "").strip()
    if w in ("全部", "所有", "all", ""):
        return list(ark_news.GAMES)
    game = ark_news.resolve_game(w)
    return [game] if game else None


async def do_announcement(message, api, scope: str, scene_id: str, text: str) -> None:
    """
    处理「/公告」指令：

      - /公告                       查看本群各游戏推送开关（默认全关）
      - /公告 开|关 <游戏|全部>      开/关该游戏的更新推送（仅群聊；每群独立）
      - /公告 查 [游戏]             被动拉最新公告（不过滤类型，网络查询）
      - /公告 <游戏>                等价 /公告 查 <游戏>

    开关按「群 × 游戏」独立存储在 push_store，默认关。
    主动推送本体在 ark_news.poll_loop（on_ready 里启动），这里只管指令交互。
    """
    arg = (ANNOUNCE_RE.match(text).group(1) or "").strip()

    action, rest = "", arg
    lowered = arg.lower()
    for word, canon in _ANNOUNCE_ACTIONS:
        if lowered.startswith(word.lower()):
            action, rest = canon, arg[len(word):].strip()
            break

    # 没写动作：带了游戏名 = 查（/公告 舟 等价 /公告 查 舟），空 = 看状态
    if not action:
        action = "latest" if rest.strip() else "status"

    # 状态：展示开关
    if action == "status":
        states = await push_store.enabled_games(scene_id if scope == "group" else "")
        lines = ["游戏更新推送（每群独立开关，默认关，只推版本更新/维护类公告）："]
        for game, conf in ark_news.GAMES.items():
            lines.append(f"· {conf['name']}：{'开' if states.get(game) else '关'}")
        lines.append("开关：/公告 开|关 明日方舟|终末地|全部")
        lines.append("查看最新：/公告 查 [游戏]")
        if scope != "group":
            lines.append("（推送开关只在群聊里生效；私聊可以随时 /公告 查）")
        await message.reply(content="\n".join(lines))
        return

    # 开 / 关
    if action in ("on", "off"):
        if scope != "group":
            await message.reply(content="推送开关是按群设置的，请在群聊里使用。")
            return
        words = split_keywords(rest)
        word = words[0] if words else ""
        if not word:
            await message.reply(
                content=f"用法：/公告 {'开' if action == 'on' else '关'} 明日方舟|终末地|全部"
            )
            return
        targets = _resolve_announce_targets(word)
        if not targets:
            await message.reply(
                content=f"没认出游戏「{word}」，可选：明日方舟 / 终末地 / 全部。"
            )
            return

        state = "开" if action == "on" else "关"
        parts = []
        for game in targets:
            changed = await push_store.set_enabled(scene_id, game, action == "on")
            name = ark_news.GAMES[game]["name"]
            parts.append(f"{name}：已{state}" if changed else f"{name}：本来就是{state}的")
            log.info("[公告] 群 %s 推送%s %s", scene_id[:10], state, game)
        await message.reply(content="；".join(parts))
        return

    # 查（含无动作直接给游戏名的快捷写法）
    word = (split_keywords(rest) or [""])[0]
    if word and word not in ("全部", "所有", "all"):
        targets = _resolve_announce_targets(word)
        if not targets:
            await message.reply(
                content=(
                    f"没认出游戏「{word}」，可选：明日方舟 / 终末地 / 全部"
                    "（不带游戏名默认查全部）。"
                )
            )
            return
    else:
        targets = list(ark_news.GAMES)

    if not news_query_guard.allow(scene_id):
        await message.reply(content="查询太频繁了，稍等几秒再试。")
        return

    blocks = []
    for game in targets:
        try:
            blocks.append(await ark_news.latest_text(game))
        except Exception as exc:  # noqa: BLE001
            log.warning("[公告] 查询%s失败：%s", ark_news.GAMES[game]["name"], exc)
            blocks.append(
                f"【{ark_news.GAMES[game]['name']}】拉取公告失败（{exc}），稍后再试。"
            )
    await message.reply(content="\n\n".join(blocks))


async def do_admin_setup(message, text: str) -> None:
    """
    私聊专用：输入口令登记管理员。

    只允许在单聊里使用，且不出现在帮助里。群里即使命中该指令也保持沉默，
    避免口令被回显或引发猜测。
    """
    if not ADMIN_PASSWORD:
        await message.reply(content="管理员登记未启用（未配置 QQ_BOT_ADMIN_PASSWORD）。")
        return

    match = ADMIN_RE.match(text) or ADMIN_EN_RE.match(text)
    given = (match.group(1) or "").strip() if match else ""
    if not given:
        await message.reply(content="用法：管理员 <口令>")
        return
    if given != ADMIN_PASSWORD:
        log.warning("[管理员] 口令错误 openid=%s", (author_openid(message) or "")[:12])
        await message.reply(content="口令错误。")
        return

    openid = author_openid(message)
    if not openid:
        await message.reply(content="无法识别你的 openid，登记失败。")
        return

    newly = await store.add_admin(openid)
    log.info("[管理员] 登记成功 openid=%s 新增=%s", openid[:12], newly)
    await message.reply(
        content="管理员登记成功。" + ("" if newly else "（你之前已是管理员）")
    )


async def do_whoami(message, scope: str, scene_id: str) -> None:
    """查询发送者自己的 openid 与当前群 openid（未列入帮助的辅助指令）。"""
    openid = author_openid(message) or "（未识别）"
    if scope == "group":
        body = (
            "你的 openid：\n" + openid + "\n"
            "当前群 openid：\n" + (scene_id or "（无）")
        )
    else:
        body = "你的 openid：\n" + openid + "\n（单聊没有群 openid）"
    log.info("[whoami] scope=%s openid=%s group=%s", scope, openid[:12], (scene_id or "")[:12])
    await message.reply(content=body)


async def do_set_private(message, scope: str, scene_id: str, text: str) -> None:
    """
    处理「私有」指令（图库分层：公开层 + 每群私有层）。

    - 群聊：`/私有 图库名`，把该图库的公开层图片全部移入本群私有层。
    - 私聊：仅**管理员**可用 `/私有 图库名 <群聊openid>`，对指定群执行同样的操作。
    """
    words = split_keywords(PRIVATE_RE.match(text).group(1) or "")

    if scope == "group":
        if not words:
            await message.reply(content="用法：/私有 图库名（把该图库设为当前群私有）")
            return
        if len(words) >= 2:
            await message.reply(content="群聊里 /私有 只能写图库名，不能带第二个参数。")
            return
        name, target = words[0], scene_id
    else:
        # 私聊：仅管理员
        is_admin = await store.is_admin(author_openid(message))
        if not words:
            # 管理员不带参数：查看现有群私有绑定，方便核对群 openid
            if not is_admin:
                await message.reply(
                    content=(
                        "私聊里用法：/私有 图库名 群聊openid（仅管理员）\n"
                        "群聊 openid 可在群里发 /id 查询。"
                    )
                )
                return
            mapping = await store.gallery_privacy_map()
            if not mapping:
                await message.reply(content="当前没有任何群私有图库。")
                return
            lines = [f"{kw} → {g}" for kw, g in mapping]
            await message.reply(
                content="当前群私有绑定（图库 → 群openid）：\n" + "\n".join(lines)
            )
            return

        if len(words) < 2:
            await message.reply(
                content=(
                    "私聊里用法：/私有 图库名 群聊openid（仅管理员）\n"
                    "群聊 openid 可在群里发 /id 查询。"
                )
            )
            return
        if not is_admin:
            await message.reply(content="只有管理员能在私聊里按群 openid 设置群私有。")
            return
        name, target = words[0], words[1]

    resolved = await store.set_gallery_private(name, target)
    if resolved is None:
        await message.reply(
            content=f"图库「{name}」不存在（没有任何图片），无法设为群私有。"
        )
        return
    log.info("[私有] 图库=%s 目标群=%s", resolved, target[:12])
    if scope == "group":
        await message.reply(
            content=(
                f"图库「{resolved}」已设为当前群私有：\n"
                "公开层的图片已全部移入本群私有层，只有在本群能 /来只 抽到、"
                "也只在本群 /图库 中展示；\n"
                "其他群仍可往公开层 /添加 同名图库。"
            )
        )
    else:
        await message.reply(
            content=(
                f"图库「{resolved}」已设为群「{target}」私有：\n"
                "公开层图片已全部移入该群私有层，只有在该群能 /来只 抽到、"
                "也只在该群 /图库 中展示；\n"
                "其他群仍可往公开层 /添加 同名图库。"
            )
        )


async def do_set_public(message, scope: str, scene_id: str, text: str) -> None:
    """
    处理「公开」指令：取消图库的群私有。

    - 群聊：`/公开 图库名`，取消当前群的私有层。
    - 私聊：仅**管理员**可用 `/公开 图库名 <群聊openid>`，对指定群取消私有。
    """
    words = split_keywords(PUBLIC_RE.match(text).group(1) or "")

    if scope == "group":
        if not words:
            await message.reply(content="用法：/公开 图库名（取消该图库的群私有）")
            return
        name, target = words[0], scene_id
    else:
        if len(words) < 2:
            await message.reply(
                content="私聊里用法：/公开 图库名 群聊openid（仅管理员）"
            )
            return
        if not await store.is_admin(author_openid(message)):
            await message.reply(content="只有管理员能在私聊里按群 openid 取消群私有。")
            return
        name, target = words[0], words[1]

    resolved = await store.set_gallery_public(name, target)
    if resolved is None:
        await message.reply(content=f"「{name}」在该群不是私有图库。")
        return
    log.info("[公开] 图库=%s 群=%s", resolved, target[:10])
    await message.reply(
        content=f"图库「{resolved}」已恢复公开（该群私有层已并回公开层）。"
    )


async def do_delete_gallery(message, text: str) -> None:
    """
    管理员图库层管理。

      - `/删除图库`：列出所有图库层（图库 → 群openid/公开）
      - `/删除图库 <图库名> <群openid|公开>`：删除该图库的指定层
    """
    if not await store.is_admin(author_openid(message)):
        await message.reply(content="只有 Bot 管理员可以使用 /删除图库。")
        return

    words = split_keywords(DELETE_GALLERY_RE.match(text).group(1) or "")

    if not words:
        layers = await store.all_gallery_layers()
        if not layers:
            await message.reply(content="没有任何图库。")
            return
        lines = []
        for kw, cnt, owner in layers:
            where = owner if owner else "公开"
            lines.append(f"{kw}（{cnt}）→ {where}")
        await message.reply(
            content=(
                "所有图库层（图库（数量）→ 群openid/公开）：\n"
                + "\n".join(lines)
                + "\n\n删除用法：/删除图库 图库名 <群openid|公开>"
            )
        )
        return

    if len(words) < 2:
        await message.reply(content="用法：/删除图库 图库名 <群openid|公开>")
        return

    name, where = words[0], words[1]
    target = "" if where == "公开" else where
    res = await store.delete_gallery_layer(name, target)
    if res.status == "gallery_missing":
        await message.reply(content=f"没有找到图库「{name}」的「{where}」层。")
        return

    line = f"已删除图库层「{res.keyword}」→ {where}，共 {res.count} 张"
    if res.orphan_removed:
        line += "，其中不再被引用的图片已清理"
    log.info("[删除图库] 图库=%s 层=%s 张数=%s", res.keyword, where, res.count)
    await message.reply(content=line)


async def do_link(message, text: str) -> None:
    """
    处理「关联」指令：/关联 主关键词 别名1 别名2 …

    建立星型关联——所有别名都直连主关键词。之后 /来只 别名 与 /来只 主 等价。
    """
    parts = split_keywords(LINK_RE.match(text).group(1) or "")
    if len(parts) < 2:
        await message.reply(
            content=(
                "用法：/关联 主关键词 别名1 别名2 …\n"
                "例如：/关联 猫 猫咪 喵喵\n"
                "之后 /来只 猫咪 与 /来只 猫 等价。"
            )
        )
        return

    main, aliases = parts[0], parts[1:]
    try:
        res = await store.link_keywords(main, aliases)
    except ValueError as exc:
        await message.reply(content=f"关联失败：{exc}")
        return

    lines = [f"已建立关联，主关键词：{res.main}"]
    if res.linked:
        lines.append("新增别名：" + "、".join(res.linked))
    if res.updated:
        lines.append("改挂到本主：" + "、".join(res.updated))
    if res.already:
        lines.append("已在关联中：" + "、".join(res.already))
    if res.images_merged:
        lines.append(f"有 {res.images_merged} 张图的关键词已合并到「{res.main}」")

    info = await store.links_for(res.main)
    if info:
        lines.append("当前别名：" + "、".join(info[1]))
    log.info("[关联] 主=%s 新增=%s 改挂=%s", res.main, res.linked, res.updated)
    await message.reply(content="\n".join(lines))


async def do_unlink(message, text: str) -> None:
    """
    处理「取消关联」指令。

    无论传别名还是主关键词，都只把这一个词移出集合，集合其余成员保持关联。
    若移出的是主关键词，会自动从剩余成员里改选一个新主。

    保护规则：删除集合**仅剩的最后一个词**（独立图库）只允许管理员操作，
    普通用户会被拒绝。管理员判定见 `author_openid` / `store.is_admin`。
    """
    parts = split_keywords(UNLINK_RE.match(text).group(1) or "")
    if not parts:
        await message.reply(
            content="用法：/取消关联 关键词1 [关键词2 …]（只把该词移出集合，集合不受影响）"
        )
        return

    allow_last = await store.is_admin(author_openid(message))

    done: list[str] = []
    blocked: list[str] = []
    missing: list[str] = []
    for kw in parts:
        res = await store.unlink_keyword(kw, allow_last=allow_last)
        if res.kind == "alias":
            done.append(f"「{kw}」已与主关键词「{res.main}」断开关联")
        elif res.kind == "main":
            done.append(
                f"「{kw}」已移出集合，自动改选主关键词「{res.main}」，"
                f"集合其余 {res.count - 1} 个成员保持关联"
            )
        elif res.kind == "protected_last":
            blocked.append(kw)
        elif res.kind == "gallery_deleted":
            line = f"已删除图库「{kw}」（管理员），影响 {res.count} 张图片"
            if res.orphan_removed:
                line += "，其中不再被引用的图片已清理"
            done.append(line)
        else:
            missing.append(kw)

    body = "\n".join(done)
    if blocked:
        if body:
            body += "\n"
        body += (
            "以下关键词已是集合仅剩的最后一个词，普通用户不能删除："
            + "、".join(blocked)
            + "（如需删除请联系管理员）"
        )
    if missing:
        if body:
            body += "\n"
        body += "未找到关联：" + "、".join(missing)
    log.info(
        "[取消关联] 成功=%d 拒绝=%s 未找到=%s 管理员=%s",
        len(done),
        blocked,
        missing,
        allow_last,
    )
    await message.reply(content=body or "没有需要处理的关联。")


async def do_find_link(message, text: str) -> None:
    """处理「查找关联」指令：查某词所在集合，或不带参数列出全部集合。"""
    arg = (FIND_LINK_RE.match(text).group(1) or "").strip()

    if arg:
        words = split_keywords(arg)
        kw = words[0] if words else ""
        if not kw:
            await message.reply(content="用法：/查找关联 [关键词]")
            return
        info = await store.links_for(kw)
        if info is None:
            await message.reply(content=f"「{kw}」没有任何关联。")
            return
        main, aliases = info
        if kw == main:
            await message.reply(
                content=f"主关键词「{main}」\n别名：" + "、".join(aliases)
            )
        else:
            others = [a for a in aliases if a != kw]
            await message.reply(
                content=(
                    f"「{kw}」是别名，主关键词为「{main}」\n"
                    "同组别名：" + ("、".join(others) if others else "（无）")
                )
            )
        return

    sets = await store.list_link_sets()
    if not sets:
        await message.reply(content="还没有任何关联。用 /关联 主关键词 别名 建立。")
        return
    lines = [f"{main} ← {'、'.join(aliases)}" for main, aliases in sets[:30]]
    more = "" if len(sets) <= 30 else f"\n…共 {len(sets)} 组"
    await message.reply(content="关联列表（主 ← 别名）：\n" + "\n".join(lines) + more)


async def send_help(message, api, scope: str, scene_id: str, full: bool = False) -> None:
    """
    发送帮助。

    full=True 时给管理员显示全部指令。

    优先发**图片**（长文本在 QQ 里按宽度缩放后字更小、一屏看得下更多），
    图片这条路走不通（没配背景图 / 渲染失败 / 上传失败）才退回文本。

    按钮已移除：`/help` 曾挂过三个内嵌按钮，但实测**从未真正生效**
    （点击事件的 `button_data` 恒为空，处理器直接 return），而且改成图片后
    客户端也不再显示。需要找回时见 docs/changes/2026-10-02-help-image.md。
    """
    text = ADMIN_HELP_TEXT if full else HELP_TEXT
    await _send_help_text(message, api, scope, scene_id, text, "帮助")


async def send_help_topic(message, api, scope: str, scene_id: str, topic: str) -> None:
    """某条指令的**完整用法**（`/help r6`）。查不到主题就给出可查清单。"""
    text = help_topic(topic)
    if not text:
        keys = "　/help ".join(HELP_TOPICS.keys())
        await message.reply(
            content=f"没有「{topic}」的详细帮助。可查：/help {keys}"
        )
        return
    await _send_help_text(message, api, scope, scene_id, text, f"帮助·{topic}")


async def _send_help_text(message, api, scope: str, scene_id: str,
                          text: str, tag: str) -> None:
    """帮助统一发送：优先图片（长文本更省屏），渲染/上传失败再退回文本。"""
    started = time.monotonic()

    image = await asyncio.to_thread(help_image.render, text)
    if image and await _reply_image_bytes(message, api, scope, scene_id, image, "help.jpg"):
        log.info("[%s] 已发送图片，我方耗时 %.0f ms", tag, (time.monotonic() - started) * 1000)
        return
    if image:
        log.warning("[%s] 图片发送失败，退回文本形态", tag)

    try:
        await message.reply(content=text)
    except Exception as exc:  # noqa: BLE001
        log.exception("发送帮助失败: %s", exc)


def mentioned_bot(message) -> bool:
    """
    这条消息是否 **@ 了机器人**。

    群主开启「接收所有消息」（全量模式）后，@机器人 与 回复别人 都会走
    `GROUP_MESSAGE_CREATE`，且正文开头都会带 `<@openid>` —— 光看正文分不出来。

    可靠依据在原始 payload 的 `mentions` 数组里：被 @ 的实体中，机器人自己那条
    带 `is_you: true`（实测字段：

        mentions[0].is_you        = True
        mentions[0].bot          = True
        mentions[0].username     = 机器人昵称
        mentions[0].member_openid= 机器人 openid

    这个判定只对群消息有意义；单聊没有 @ 的概念。
    """
    raw = get_raw(message)
    for item in raw.get("mentions") or []:
        if isinstance(item, dict) and item.get("is_you"):
            return True
    return False


# @全体成员 在 content 里的内联标记。已知两种形态：
#   <qqbot-at-everyone />   —— 群消息新 payload 的官方标签（adapter-qq 同款解析）
#   <@!everyone> / <@all>   —— 频道风格的写法，保守起见一并兼容
_EVERYONE_MARKUP_RE = re.compile(
    r"<qqbot-at-everyone\s*/?>|<@!?\s*(?:everyone|all)\s*>", re.IGNORECASE
)


def mentions_others(message) -> bool:
    """
    这条消息是否 @ 了**别人**（不是本机）。

    随机接话只该插「大家都能接」的话题，不该插两个人之间的点名对话。
    mentions[] 里除本机外还有真实用户就返回 True；@全体成员不算「别人」，
    由 mentions_everyone() 先行拦掉。
    """
    raw = get_raw(message)
    for item in raw.get("mentions") or []:
        if not isinstance(item, dict):
            continue
        if item.get("is_you") or item.get("bot"):
            continue
        if str(item.get("scope") or "").strip().lower() == "all":
            continue
        if item.get("id") or item.get("member_openid"):
            return True
    return False


def mentions_everyone(message) -> bool:
    """
    这条消息是否 **@ 了全体成员**。

    真实推送形态（依据 nonebot/adapter-qq 对新版群消息 payload 的建模，
    官方 wiki 未文档化），四种样子全查一遍，宁可误杀不可漏放：

      1. mentions[] 里混入 scope:"all" 的条目——这是群消息的正规形态；
         该条目同样带 is_you:true，所以必须放在 mentioned_bot() 判定之前拦截
      2. mentions[] 里 id/member_openid 为 "everyone" 或 username 含
         「全体成员」的条目——旧版/变体形态
      3. 原始 content 里是 <qqbot-at-everyone />、<@!everyone> 之类的内联标记
         （normalize_incoming 会把标记整个剥掉，必须趁原始形态还在时查）
      4. 原始 content 里直接是「@全体成员」字面文本；以及 payload 里
         mention_everyone 为真值（频道消息的字段，群消息保守兼容）

    命中即整条忽略，后面跟了指令也不响应：@全体成员 本来就是公告性质，
    bot 不该插话，更不该把「只有 @ 没有正文」误判成 /help 刷帮助图。
    """
    raw = get_raw(message)
    if str(raw.get("mention_everyone", "")).lower() in ("true", "1"):
        return True
    for item in raw.get("mentions") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("scope") or "").strip().lower() == "all":
            return True
        ident = str(item.get("id") or item.get("member_openid") or "").strip().lower()
        if ident == "everyone" or "全体成员" in str(item.get("username") or ""):
            return True
    raw_content = getattr(message, "content", "") or ""
    return bool(_EVERYONE_MARKUP_RE.search(raw_content) or "@全体成员" in raw_content)


def group_preamble(message, tag: str, dedup_prefix: str) -> str | None:
    """
    群消息公共前置：去重 → @全体成员守卫 → 正文归一化。

    tag 是日志前缀（群@ / 群全量），dedup_prefix 是去重键前缀（at / all），
    与历史键格式保持一致。返回归一化后的正文；返回 None 表示这条消息
    整条忽略，调用方直接 return。两个群消息入口（群@ / 群全量）都必须
    先过这里，新增入口同理——守卫逻辑只写一遍，避免将来加事件时漏掉。
    """
    if dedup.seen(f"{dedup_prefix}:{message.id}"):
        log.warning("[%s] 重复事件已忽略: %s", tag, message.id)
        return None
    # @全体成员的消息一律不响应：它是公告性质，指令、人格聊天、关键词全跳过，
    # 尤其不能把「只有 @ 没有正文」误判成 /help 往群里刷帮助图
    if mentions_everyone(message):
        log.info("[%s] @全体成员消息，已忽略", tag)
        return None
    return normalize_incoming(message.content)


_LOW_INFO_RE = re.compile(
    "^(?:ok|okay|好|行|嗯|啊|哦|草|？|\\?|…|\\.|。|收到|可以|确实|对|是|嗷|哈+|嘿+|在吗|在不在)$",
    re.I,
)


def should_random_reply(
    group_openid: str, content: str, message=None
) -> bool:
    """群友随机接话：概率（可按群覆盖）+ 每群冷却 + 基本过滤。"""
    p = random_reply.probability(group_openid, RANDOM_REPLY_P)
    if p <= 0:
        return False
    text = (content or "").strip()
    if not text or text.startswith("/"):
        return False
    # 聊天记录/合并转发是旧内容，不当作当前话题随机接；@ 时仍正常处理。
    raw = get_raw(message) if message is not None else {}
    if (isinstance(raw, dict) and raw.get("message_type") == 102) or "聊天记录" in text:
        random_reply.reset_desire(group_openid)
        return False
    # ???/??????????????????
    if _LOW_INFO_RE.match(text) or text.startswith("【"):
        return False
    # ?????/??????????????
    if message is not None and quoted_content(message):
        return False
    if not persona.available():
        return False
    # 回复欲望：至少积累几条连续可接的话，才进入掷骰子阶段；
    # 欲望越高，单条消息的实际回复概率略微上升。
    score = random_reply.note_message(group_openid)
    chance = random_reply.desire_chance(group_openid, p)
    if chance <= 0:
        log.debug(
            "[随机接话] 欲望不足 score=%d/%d: %s",
            score, random_reply.desire_min_messages(), group_openid[:10],
        )
        return False
    if random.random() >= chance:
        return False
    if not random_reply_cooldown.allow(group_openid):
        log.debug("[随机接话] 群冷却中，跳过: %s", group_openid[:10])
        return False
    log.info(
        "[随机接话] 命中 group=%s 欲望=%d 实际概率=%.1f%%: %s",
        group_openid[:10], score, chance * 100.0, text[:30],
    )
    random_reply.reset_desire(group_openid)
    return True


_SENTENCE_END = "。！？!?…\n"
_SOFT_END = "，,；;、 "


def _find_split_cut(text: str, want: int) -> int:
    """在 text 里找一个接近 want 的断点（优先句末，其次逗号，最后硬切）。"""
    n = len(text)
    if n <= 1:
        return n
    want = max(1, min(want, n - 1))
    low = max(6, int(want * 0.55))
    high = min(n - 1, max(want + 4, int(want * 1.35)))
    window = text[:high]
    cut = -1
    # 句末标点：取窗口内最靠后的一个（最接近目标长度）
    for i in range(low, len(window)):
        if window[i] in _SENTENCE_END:
            cut = i + 1
    if cut > 0:
        return cut
    # 逗号/顿号/空格
    for i in range(low, len(window)):
        if window[i] in _SOFT_END:
            cut = i + 1
    if cut > 0:
        return cut
    # 硬切：英文尽量落在空格
    cut = want
    for i in range(max(1, want - 8), min(n - 1, want + 8)):
        if text[i] == " ":
            cut = i + 1
            break
    return max(1, min(cut, n - 1))


def split_reply(
    text: str, max_parts: int | None = None, target: int | None = None
) -> list[str]:
    """把长回复拆成 2~N 条短消息；短回复/代码/URL 不拆。"""
    text = (text or "").strip()
    if not text:
        return []
    max_parts = max(2, min(4, int(max_parts or CHAT_SPLIT_MAX)))
    target = max(30, int(target or CHAT_SPLIT_CHARS))
    if len(text) <= target:
        return [text]
    # 代码块、URL、长链接不拆，避免把可复制的信息切断
    if "```" in text or "http://" in text or "https://" in text:
        return [text]
    total = len(text)
    n = min(max_parts, max(2, (total + target - 1) // target))
    parts: list[str] = []
    rest = text
    while rest and len(parts) < n - 1:
        remaining_parts = n - len(parts)
        want = max(1, len(rest) // remaining_parts)
        cut = _find_split_cut(rest, want)
        head, rest = rest[:cut].strip(), rest[cut:].strip()
        if head:
            parts.append(head)
        if not rest:
            break
    if rest:
        parts.append(rest)
    return [p for p in parts if p] or [text]


SUMMARY_PROMPT = (
    "你是对话记忆整理助手。把下面这段对话压缩成 3~5 条事实，保留："
    "用户身份/偏好/约定、重要事件、未完成事项、关系变化；"
    "不要编造，不要保留寒暄。每条一行，不超过 40 字。"
    "若给了【已有摘要】，把新对话合并进去，最终仍是 3~5 条。"
    "只输出条目，不要解释。"
)

_summary_tasks: set[str] = set()
_meme_tasks: set = set()


async def _learn_meme_bg(question: str, summary: str, scope: str) -> None:
    """后台把联网摘要整理成梗库词条；失败只记日志，不影响回复。"""
    try:
        entry = await meme.learn_from_summary(question, summary, scope)
        if entry:
            log.info("[梗库] 对话学到 %s：%s", entry["term"], entry["meaning"][:40])
    except Exception as exc:  # noqa: BLE001
        log.warning("[梗库] 对话学习失败：%s", exc)


async def _summarize_scope(scope: str) -> None:
    try:
        old, covered, msgs = await chat.summary_input(scope)
        if not msgs:
            return
        lines = []
        for m in msgs:
            role = "本机" if m.get("role") == "assistant" else "对方"
            text = " ".join((m.get("content") or "").split())[:200]
            if text:
                lines.append(f"{role}: {text}")
        transcript = "\n".join(lines)[-5000:]
        data = (f"【已有摘要】\n{old}\n\n【新对话】\n{transcript}" if old else transcript)
        raw = await persona.raw_complete(
            SUMMARY_PROMPT, data, "memory-summary", kind="summary"
        )
        if not raw:
            return
        facts = []
        for line in raw.splitlines():
            line = re.sub(r"^[\s\-*•\d.、]+", "", line).strip()
            if 2 <= len(line) <= 80:
                facts.append(line)
        facts = facts[:5]
        if not facts:
            return
        await chat.set_summary(scope, "\n".join(facts), covered)
        log.info("[记忆] 摘要已更新 scope=%s：%d 条事实", scope, len(facts))
    except Exception as exc:  # noqa: BLE001
        log.warning("[记忆] 摘要失败 scope=%s：%s", scope, exc)


async def ensure_summary(scope: str) -> None:
    """
    回复前补一下摘要：如果库里有过期未摘要的旧对话（比如几小时/几天前聊的），
    先把它压成长期记忆再取上下文，本轮回复就能用上；没有待摘要的立刻返回。
    只有首次回来/攒够条数时才多一次小模型调用（通常 <1.5s）。
    """
    if scope in _summary_tasks or not hasattr(chat, "should_summarize"):
        return
    try:
        if not await chat.should_summarize(scope):
            return
    except Exception as exc:  # noqa: BLE001
        log.warning("[记忆] 回复前检查摘要失败：%s", exc)
        return
    _summary_tasks.add(scope)
    try:
        await _summarize_scope(scope)
    finally:
        _summary_tasks.discard(scope)


async def maybe_summarize(scope: str) -> None:
    """每 N 条触发一次早期对话摘要；后台跑，不阻塞回复。"""
    if scope in _summary_tasks:
        return
    try:
        if not await chat.should_summarize(scope):
            return
    except Exception as exc:  # noqa: BLE001
        log.warning("[记忆] 检查摘要失败：%s", exc)
        return
    _summary_tasks.add(scope)

    async def _run() -> None:
        try:
            await _summarize_scope(scope)
        finally:
            _summary_tasks.discard(scope)

    asyncio.create_task(_run())


async def append_chat(scope: str, user_text: str, reply_text: str | None) -> None:
    await chat.append(scope, user_text, reply_text)
    await maybe_summarize(scope)


# 只吃 URL 合法 ASCII 字符：中文紧跟链接（“看看https://a.com/x怎么样”）时不会把「怎么样」吃进去
_GENERIC_URL_RE = re.compile(
    r"https?://[A-Za-z0-9\-._~:/?#@!$&'()*+,;=%]+", re.IGNORECASE
)


def _message_links(text: str) -> list[str]:
    """从一段话里抠出 http(s) 链接（去掉句尾标点）。"""
    out = []
    for raw in _GENERIC_URL_RE.findall(text or ""):
        url = raw.rstrip(".,;:!?")
        if url:
            out.append(url)
    return out


_BEIJING_TZ = timezone(timedelta(hours=8))
_WEEKDAYS_CN = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def beijing_now_text() -> str:
    """人格场景提示用的当前时间（明确按北京时间，不依赖服务器时区）。"""
    now = datetime.now(_BEIJING_TZ)
    return f"{now:%Y-%m-%d} {_WEEKDAYS_CN[now.weekday()]} {now:%H:%M}"


def _beijing_today() -> str:
    return datetime.now(_BEIJING_TZ).strftime("%Y-%m-%d")


async def persona_reply(
    message,
    scope: str,
    content: str,
    proactive: bool = False,
    voice_input: bool = False,
    api=None,
) -> None:
    """
    人格聊天：把非指令文本交给角色模型，并维护该会话的上下文。

    默认被动——被 @ / 单聊才回。`proactive=True` 是群聊随机接话：本机自己
    决定插一句，提示词会强调「先看群里在聊什么、别答非所问」，并注入群友画像。
    单聊「只发图片/视频」也走这里（content 传 IMAGE_ONLY_PLACEHOLDER）。
    `voice_input=True` 表示这句是语音转写：私聊回复尽量也用语音（失败退回文字）。
    `api` 用来拿富媒体上传器；不传时尝试 message._api（测试里可省）。

    默认：带图消息（含只发图）一次调用视觉模型，人设与纯文本链路共用同一张角色卡。
    两阶段模式（persona.describe_mode()）：视觉模型只做客观描述，再由文本链路
    （qwen-flash-character）转成人设回复；支持视频（交给支持 video_url 的视觉模型）。
    图/视频取不下来、或视觉关闭时自动退回纯文本行为。

    三道静默：
      1. 用户这句话命中敏感词 → 不回，也不记进上下文
      2. 模型调用失败 / 超时 → 不回（避免报错刷屏）
      3. 模型回复命中敏感词 → 丢弃这条回复（宁可装死，也不能把暴论发出去）
    """
    if sensitive.filter.hit(content):
        log.info("[人格] 命中敏感词，已静默: scope=%s", scope)
        return

    # 合并转发记录：附件行压缩成 [图片]/[动图] 再进模型与记忆，别塞几万字文件名/URL
    compacted = compact_record_content(content)
    if compacted != content:
        log.info("[人格] 合并记录已压缩：%d 字 -> %d 字", len(content), len(compacted))
        content = compacted

    reasoning = PROACTIVE_REASONING if proactive else PASSIVE_REASONING

    quote = quoted_content(message)
    media_meta: dict = {}
    images = await collect_vision_images(message, media_meta)
    video_url = collect_video_url(message)
    video_frames_used = False
    if video_url and video_frames.enabled():
        if video_frames.mode() == "frames":
            frames = await asyncio.to_thread(video_frames.frames_from_url, video_url)
            if frames:
                images = images + frames
                video_frames_used = True
                media_meta["video_frames"] = len(frames)
                log.info("[视频] 已抽帧 %d 张，交给视觉模型", len(frames))
            else:
                log.warning("[视频] 抽帧失败，按无视频处理")
            # DS 不支持 video_url；即使抽帧失败也不要把它塞给视觉链路
            video_url = ""
        elif video_frames.mode() == "off":
            video_url = ""
    # B 站链接：官方接口取标题/简介，必要时下载视频流抽帧（QQ 视频附件另走上面）
    bili_meta = ""
    bili_url = bili.pick_url(content) or (bili.pick_url(quote) if quote else "")
    if bili_url and bili.enabled():
        try:
            bili_meta, bili_frames = await asyncio.to_thread(
                bili.parse, bili_url, not proactive
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("[B站] 解析异常：%s", exc)
            bili_meta, bili_frames = "", []
        if bili_meta:
            log.info("[B站] 已解析：%s", bili_meta.splitlines()[0][:40])
        if bili_frames:
            images = images + bili_frames
            video_frames_used = True
            media_meta["video_frames"] = len(bili_frames)
            log.info("[B站] 已抽帧 %d 张，交给视觉模型", len(bili_frames))
    media = bool(images or video_url)
    image_only = content == IMAGE_ONLY_PLACEHOLDER

    if image_only and not media:
        # 人格未启用 / 没开看图 / 图下载失败都会落到这里——维持 2026-09-28
        # 的行为契约：不回复，只把占位写进上下文，让紧接着的下一句接得上
        await append_chat(scope, content, None)
        log.info("[人格] 只发了图片（图不可用）：已记入上下文，不回复")
        return

    if not persona.available():
        return

    if not chat_cooldown.allow(scope):
        log.info("[人格] 触发限流，已跳过: scope=%s", scope)
        if image_only:
            await append_chat(scope, content, None)
        return

    # 旧对话如果已经过期但还没摘要，趁这一轮先补摘要，让本轮就能接上长期记忆
    await ensure_summary(scope)
    history = await chat.history(scope)
    # 场景提示：让模型知道这是群聊还是单聊。否则群聊里容易把随便一个群友叫「主人」。
    # （时间提示放本轮输入里而不是 history 头部：history 头部放每分钟变化的时间会打断前缀缓存）
    time_note = f"【当前时间】{beijing_now_text()}（北京时间）。\n"
    if scope.startswith("group:"):
        scene_note = (
            "【当前场景】群聊。对方是未知个体，不是主人；"
            "禁止称呼「主人」，用「你」或已登记的称呼，恋爱脑对未知个体关闭。"
        )
    else:
        scene_note = "【当前场景】单聊。对方是主人。"
    history = [{"role": "system", "content": scene_note}] + history
    summary = await chat.summary(scope)
    if summary:
        history = [
            {"role": "system", "content": "【长期记忆摘要】\n" + summary}
        ] + history
    # 引用提问（「引用一张图/一段话/一份聊天记录 + 这是什么」）：
    # 把被引用内容的平台展开文本拼进本轮输入，模型才有东西可看可答。
    # 只拼当前轮，历史里仍存原文，不膨胀记忆。
    model_text = content
    if quote:
        model_text = f"（用户引用了下面这条消息提问：\n{quote}\n）\n{content}"
    if bili_meta:
        model_text = bili_meta + "\n" + model_text
    # 材料掉率：先查企鹅物流，命中就不让模型凭印象说“去哪刷”
    penguin_ctx = ""
    if content and content != IMAGE_ONLY_PLACEHOLDER:
        try:
            penguin_ctx = await asyncio.to_thread(penguin.context, content)
        except Exception as exc:  # noqa: BLE001
            log.warning("[材料] 查询失败：%s", exc)
        if penguin_ctx:
            model_text = penguin_ctx + model_text
            log.info("[材料] 已注入 %d 字：%s", len(penguin_ctx), content[:30])
    # 敌人档案：按敌人名查本地快照
    enemy_ctx = ""
    if content and content != IMAGE_ONLY_PLACEHOLDER:
        try:
            enemy_ctx = await asyncio.to_thread(arkenemy.context, content)
        except Exception as exc:  # noqa: BLE001
            log.warning("[敌人] 查询失败：%s", exc)
        if enemy_ctx:
            model_text = enemy_ctx + model_text
            log.info("[敌人] 已注入 %d 字：%s", len(enemy_ctx), content[:30])
    # 明日方舟干员数值：先查本地 PRTS 快照，命中就不让模型凭记忆报数字
    ark_ctx = ""
    if content and content != IMAGE_ONLY_PLACEHOLDER:
        try:
            ark_ctx = await asyncio.to_thread(arkdata.context, content)
        except Exception as exc:  # noqa: BLE001
            log.warning("[数值] 查询失败：%s", exc)
        if ark_ctx:
            model_text = ark_ctx + model_text
            log.info("[数值] 已注入 %d 字：%s", len(ark_ctx), content[:30])
    # 干员语音/档案：按需取一小段，不整本塞进上下文
    lore_ctx = ""
    if content and content != IMAGE_ONLY_PLACEHOLDER:
        try:
            lore_ctx = await asyncio.to_thread(arklore.context, content)
        except Exception as exc:  # noqa: BLE001
            log.warning("[资料] 查询失败：%s", exc)
        if lore_ctx:
            model_text = lore_ctx + model_text
            log.info("[资料] 已注入 %d 字：%s", len(lore_ctx), content[:30])
    # 本地知识库检索（RAG，轻量 BM25）：命中就拼进提示词，让事实更准
    # 带图/视频的消息不塞 KB：图片问题容易被错误的角色条目带偏，交给视觉模型。
    kb_ctx = ""
    if content and content != IMAGE_ONLY_PLACEHOLDER and not media:
        kb_ctx = kb.context(content)
        if kb_ctx:
            model_text = kb_ctx + model_text
    # 全局梗库：只读本地已收录的，联网查梗走 /梗 查 或下面的搜索分支
    meme_ctx = ""
    if content and content != IMAGE_ONLY_PLACEHOLDER:
        meme_text = content + (("\n" + quote) if quote else "")
        try:
            meme_ctx = await asyncio.to_thread(meme.render, meme_text)
        except Exception as exc:  # noqa: BLE001
            log.warning("[梗库] 读取失败：%s", exc)
        if meme_ctx:
            model_text = meme_ctx + model_text
            log.info("[梗库] 已注入 %d 字：%s", len(meme_ctx), content[:30])
    # 联网搜索（两步式）：命中时效性/事实类提问才搜；只把「事实摘要」注入，不塞检索原文。
    # 带图/视频的「这是谁」不搜：图和打标/KB 更直接，搜一句「这是谁」纯浪费。
    meme_question = bool(meme_ctx and meme.question_term(content))
    search_should = bool(
        content
        and content != IMAGE_ONLY_PLACEHOLDER
        and not media
        and not kb_ctx
        and not ark_ctx
        and not lore_ctx
        and not penguin_ctx
        and not enemy_ctx
        and not meme_question
        and websearch.should_search(content)
    )
    # 有知识库/数值/资料/掉率/敌人档案/梗库/联网事实时降低温度，优先准确，少点自由发挥
    factual = bool(
        penguin_ctx or ark_ctx or lore_ctx or enemy_ctx or kb_ctx or meme_ctx or search_should
    )
    link_read = False
    if search_should:
        summary = await asyncio.to_thread(websearch.search, content)
        if summary:
            model_text = websearch.wrap(summary) + model_text
            log.info("[websearch] injected %d chars: %s", len(summary), content[:30])
            if meme.question_term(content):
                task = asyncio.create_task(_learn_meme_bg(content, summary, scope))
                _meme_tasks.add(task)
                task.add_done_callback(_meme_tasks.discard)
        else:
            log.info("[websearch] no result: %s", content[:30])
            # 兜底：DashScope 搜索偶尔 400/抽风（脏话/敏感词查询常见）。DeepSeek 官方端点
            # 支持服务端深度思考搜索，这里把「先搜索再回答」交给角色模型自己跑，别直接放弃。
            if persona.link_read_enabled() and not proactive:
                link_read = True
                model_text = (
                    "（这类问题需要最新事实：联网搜索工具已开启，请先搜索核实再回答；"
                    f"当前日期是 {_beijing_today()}，别把旧活动/旧版本当成最新。"
                    "查不到就直说没查到，别编。）\n" + model_text
                )
                log.info("[联网] 两步式无结果，改用 DeepSeek 服务端深度搜索")
    # DeepSeek 服务端读链接：消息/引用里有普通网页链接时，让模型自己打开看完再答。
    # B 站视频已由 bili 模块解析标题/简介/抽帧，不重复读；时效提问已走上面的搜索。
    if (
        not media
        and not proactive
        and content
        and content != IMAGE_ONLY_PLACEHOLDER
        and not search_should
        and persona.link_read_enabled()
    ):
        quote_text = ("\n" + quote) if quote else ""
        links = [u for u in _message_links(content + quote_text) if not bili.pick_url(u)]
        if links:
            link_read = True
            model_text = (
                "（消息里有链接：需要时先读链接再回答；读不到就直说，别编造内容。）\n"
                + model_text
            )
            log.info("[读链接] 启用 DeepSeek 读链接：%s", links[0][:80])
    # 群聊背景：把最近没 @ 机器人的群消息也喂给模型（只作背景，不主动回复）。
    # 排除当前这条（正文已单独传了），避免同一句话出现两次。
    ctx = ""
    topic_hint = ""
    proactive_window = group_context.proactive_window_minutes() if proactive else 0.0
    if scope.startswith("group:"):
        gid = scope.split(":", 1)[1]
        ctx = await group_ctx.render(
            gid,
            exclude_id=str(getattr(message, "id", "") or ""),
            limit=24 if proactive else None,
            since_ts=(time.time() - proactive_window * 60.0) if proactive else 0.0,
        )
        if ctx:
            model_text = ctx + model_text
            log.info("[群聊上下文] 已注入 %d 字 scope=%s", len(ctx), scope)
        # 随机接话：把最近活跃群友的画像带上，让本机知道接谁的话、用什么口气。
        # 只给主动插话用；被 @ 时当前发言人信息已经够了，避免每轮白烧 token。
        if proactive:
            try:
                topics = await group_ctx.topics(
                    gid, limit=30, minutes=proactive_window
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("[群话题] 读取失败，跳过注入：%s", exc)
                topics = ""
            if topics:
                topic_hint = (
                    f"【当前群话题（最近 {proactive_window:.0f} 分钟，按最近消息）】"
                    f"{topics}\n"
                )
                log.info("[群话题] 已注入：%s", topics[:80])
            try:
                members = await group_ctx.recent_members(gid, limit=80)
                profiles = await memory.render_profiles(scope, members)
            except Exception as exc:  # noqa: BLE001
                log.warning("[群友画像] 读取失败，跳过注入：%s", exc)
                profiles = ""
            if profiles:
                model_text = profiles + model_text
                log.info("[群友画像] 已注入 %d 字 scope=%s", len(profiles), scope)
    # 黑话/印象/称呼：只注入当前发言人 + 当前内容里出现的词，不整本塞入
    openid = author_openid(message)
    try:
        alias = await memory.get_alias(scope, openid)
    except Exception:  # noqa: BLE001
        alias = ""
    speaker = alias or author_display_name(message)
    try:
        mem_block = await memory.render(scope, openid, content, ctx)
    except Exception as exc:  # noqa: BLE001
        log.warning("[记忆] 读取失败，跳过注入：%s", exc)
        mem_block = ""
    if mem_block:
        model_text = mem_block + model_text
        log.info("[记忆] 已注入 %d 字 scope=%s", len(mem_block), scope)
    if speaker and scope.startswith("group:"):
        model_text = f"（发言人：{speaker}）\n" + model_text
    if proactive:
        model_text = (
            "【触发方式】本机是自己决定插一句，不是被点名。"
            "先看【当前群话题】，只接最近还在聊的那个；如果同时有多个话题，"
            "选最近 3 条消息里的那个，不要翻旧账。"
            f"只接最近 {proactive_window:.0f} 分钟内的内容；更早的旧话题不要接。"
            "顺着当前话题接一句；不要答非所问，不要重复别人刚说过的话，也不要把整段群聊复述一遍。"
            "先判断这个话题是否还在进行：如果最后几条已经收尾，就轻轻接最后一句，不要硬续。"
            "不要重复你最近说过的话或固定句式；能接具体的人或具体细节就接具体细节。\n"
            + topic_hint
            + model_text
        )
    # 话题判断：不强行把新图/新消息当独立话题，也不让它盲目接旧话题。
    # 让主模型结合历史自己判断“延续还是新话题”，拿不准以当前消息为主。
    # 当前时间放本轮输入开头（北京时间），让人设能自然报时/知道早晚，也不污染历史缓存。
    model_text = time_note + MEDIA_NEW_TOPIC_NOTE + "\n" + model_text
    # 未识别的斜杠指令（比如打错的 /语言、记错的 /xxx）：明确告诉模型按速查表纠错，
    # 不要在 persona 回复里编造不存在的功能（线上曾把不存在的指令胡诌成别的）。
    if content.startswith("/"):
        model_text = (
            "（对方发来的 `/...` 不在本机已登记指令里，多半是打错字或记错了。"
            "请对照【自身功能速查】：如果有字形/读音相近的指令，直接指出正确写法并简短说明用途"
            "（例如 /语言 → /语音）；确实没有相近的就说没有，别编造不存在的功能。）\n"
            + model_text
        )
    # 离线打标线索（Camie）：已收录角色的特征→标签映射，帮模型报出角色名。
    # 视频抽帧不做打标（几十帧逐个打太慢，且视频重点通常是动作/场景）。
    hints = await tagger_hints(images) if images and not video_frames_used else ""
    # 媒体说明：GIF/视频抽帧是多张 PNG，不说明的话模型会当成连发多图逐张点评。
    media_note = vision_media_note(media_meta) if media else ""

    if media and persona.describe_mode():
        # 两阶段：视觉模型（GLM）先客观描述，再交给文本链路（qwen）转人设。
        # 媒体说明也交给描述阶段，否则它会把 GIF 三帧写成「三张独立的图」。
        desc_hint = "\n".join(x for x in (media_note, hints) if x)
        desc = await persona.describe(images, video_url, desc_hint, scope)
        if desc:
            log.info("[视觉] 描述 %d 字：%s", len(desc), desc[:180].replace("\n", " "))
            model_text = f"（视觉模型对这条内容的客观描述：\n{desc}\n）\n" + model_text
            if media_note:
                model_text = media_note + "\n" + model_text
            reply = await persona.generate(
                history, model_text, scope,
                temperature=0.5 if factual else (0.9 if proactive else 0.8),
                reasoning=reasoning,
                read_links=link_read,
            )
        elif images:
            # 描述失败：退回单次视觉调用（仍带打标线索 + 媒体说明）
            if hints:
                model_text = hints + model_text
            if media_note:
                model_text = media_note + "\n" + model_text
            reply = await persona.generate_vision(history, model_text, images, scope)
        else:
            reply = await persona.generate(
                history, model_text, scope,
                temperature=0.5 if factual else (0.9 if proactive else 0.8),
                reasoning=reasoning,
                read_links=link_read,
            )
    elif images:
        if hints:
            model_text = hints + model_text
        if media_note:
            model_text = media_note + "\n" + model_text
        reply = await persona.generate_vision(history, model_text, images, scope)
    else:
        reply = await persona.generate(
            history, model_text, scope,
            temperature=0.5 if factual else (0.9 if proactive else 0.8),
            reasoning=reasoning,
            read_links=link_read,
        )
    if not reply:
        log.info("[人格] 本轮无回复: scope=%s", scope)
        if image_only:
            await append_chat(scope, content, None)
        return

    hit = sensitive.filter.hit(reply)
    if hit:
        # 把回复开头一起打出来：「怎么不回复」类问题没有原文根本没法排查
        #（2026-10-07 实锤：【抗议】标签整段回复被杀，日志只有个词）
        log.warning("[人格] 模型回复命中敏感词「%s」，已丢弃：%s", hit, reply[:60])
        await append_chat(scope, content, None)
        return

    # 活人感：先「看完再打字」的随机延迟，再把长回复拆成短条。
    # 只作用于人格回复，指令/公告/图片等链路不受影响。
    if CHAT_DELAY_MAX > 0:
        delay = random.uniform(CHAT_DELAY_MIN, CHAT_DELAY_MAX)
        if len(reply) > 100:
            delay += random.uniform(0.2, 0.8)
        await asyncio.sleep(delay)

    # 语音回复：私聊里收到语音消息时，回复也尽量用语音（TTS → 语音条）。
    # 太长 / 合成失败 / 发送失败就照旧发文字，绝不因为语音链路丢回复。
    if (
        voice_input
        and scope.startswith("c2c:")
        and voice.auto_reply()
        and len(reply) <= voice.max_chars()
    ):
        voice_api = api or getattr(message, "_api", None)
        if voice_api is not None:
            try:
                wav = await asyncio.to_thread(
                    voice.tts, voice.prepare_speech(reply), voice.tts_voice()
                )
                scene = scope.split(":", 1)[1]
                if await send_voice_bytes(
                    message, voice_api, "c2c", scene, wav, "voice.wav"
                ):
                    await append_chat(scope, content, reply)
                    log.info("[人格] 已语音回复 scope=%s: %s", scope, reply[:40])
                    return
                log.warning("[语音] 语音回复发送失败，改发文字: scope=%s", scope)
            except Exception as exc:  # noqa: BLE001
                log.warning("[语音] 语音回复失败，改发文字: scope=%s %s", scope, exc)

    parts = split_reply(reply) if CHAT_SPLIT else [reply]
    if len(parts) > 1:
        log.info("[人格] 分条回复 %d 段", len(parts))
    try:
        for i, part in enumerate(parts):
            if i:
                await asyncio.sleep(random.uniform(0.2, 0.5))
            await message.reply(content=part, msg_seq=next_msg_seq(message.id))
    except Exception as exc:  # noqa: BLE001
        log.exception("发送人格回复失败: %s", exc)
        return

    await append_chat(scope, content, reply)
    log.info("[人格] 已回复 scope=%s: %s", scope, reply[:40])


def _r6_split(args: str) -> tuple[str, str]:
    """把「[平台] 昵称」拆成 (platform, name)；平台缺省 uplay。

    只写了个平台名（如 `/r6 pc`）时返回空昵称，让调用方提示用法——
    以前会把 "pc" 当昵称拿去查，然后回一句莫名其妙的「没查到 pc」。
    """
    token = (args or "").strip()
    parts = token.split(maxsplit=1)
    if len(parts) == 2 and r6stats.normalize_platform(parts[0]):
        return r6stats.normalize_platform(parts[0]), parts[1].strip()
    if parts and r6stats.normalize_platform(parts[0]):
        return "uplay", ""
    return "uplay", token


R6_USAGE = "用法：/r6 [平台] 昵称　平台：pc / ps / xbox（默认 pc）"


async def _r6_fetch(message, platform: str, name: str):
    """查一次 R6；失败时**已经回复过用户**，返回 None。

    区分「查无此人」和「接口抽风」是必须的：Arenyze 偶发 503 时，
    以前一律回「没查到…确认拼写」，害得用户去改一个本来正确的昵称。

    ⚠️ 这里**只回复一次**。QQ 的被动回复是「msg_id + msg_seq」去重：对同一条消息
    发第二条必须递增 msg_seq，而 `message.reply()` 不会自动递增——多发一条就会被
    判成重复消息整个丢掉（40054005 消息被去重，实测把卡片都吞了）。
    真要对同一条消息回多条，每次经 `next_msg_seq(message.id)` 取号
    （/图库 预览的「拼图 + 文字清单」就是这么做的）。
    """
    try:
        data = await asyncio.to_thread(r6stats.query, platform, name)
    except r6stats.R6NotFound:
        log.info("[R6] 查无此人：%s/%s", platform, name)
        await message.reply(
            content=f"没查到「{name}」——这个昵称在 {r6stats.platform_label(platform)} 上没有。\n"
            f"先确认拼写；如果这号其实在主机上，带上平台再查：/r6 ps 昵称、/r6 xbox 昵称。"
        )
        return None
    except r6stats.R6Unavailable as exc:
        log.warning("[R6] 接口不稳定：%s", exc)
        if "限流" in str(exc):
            await message.reply(
                content=f"R6 数据源的额度暂时用完了（{exc}）——"
                f"免费版是 20 次/分、120 次/时、300 次/天，查太勤会被掐。\n"
                f"想马上看的话可以先 /r6网站 去站上看。"
            )
        else:
            await message.reply(
                content="R6 数据接口刚才抽风了（超时 / 503），自动重试也没成功——"
                "过十几秒再发一次就行，不是你的昵称写错了。"
            )
        return None
    if data:
        return data
    log.warning("[R6] 查询没拿到数据（未启用？）platform=%s name=%s", platform, name[:32])
    await message.reply(content="R6 查询没拿到数据，稍后再试一次～")
    return None


async def do_r6(message, api, scope: str, scene_id: str, text: str) -> None:
    """R6 战绩查询（指令 /r6，别名 /彩六、/彩虹六号）。

    /r6 [平台] 昵称　查指定玩家（平台 pc/ps/xbox，默认 pc）
    /r6　用绑定的昵称直查（没绑定给提示）
    /r6绑定 [平台] 昵称　绑定；再绑一次即覆盖（不需要解绑）
    /r6网站　给出 R6Tracker / stats.cc 个人主页链接（看每场对局）
    /r6帮助　完整用法（同 /help r6）

    成品优先发**图片卡片**，渲染/上传失败退回文本；网址类用文本（可点）。
    """
    if not r6stats.enabled():
        await message.reply(content="R6 战绩查询未启用（服务器缺 QQ_BOT_R6_KEY）")
        return
    m = R6_RE.match(text)
    args = ((m.group(1) if m else "") or "").strip()
    low = args.lower()
    openid = author_openid(message)

    if low in ("帮助", "help", "?", "？"):
        await send_help_topic(message, api, scope, scene_id, "r6")
        return

    if low in ("网站", "网址", "链接", "site", "url"):
        b = await bind_store.get(openid)
        if not b:
            await message.reply(content="先绑定才能给你个人主页链接：/r6绑定 [平台] 昵称")
            return
        urls = r6stats.site_urls(b["platform"], b["name"], b.get("profile_id"))
        await message.reply(
            content=f"🎮 R6 战绩网站 · {b['name']}\n" + "\n".join(urls)
            + "\n（每场对局等更多历史看上面两个站）"
        )
        return

    if low.startswith("绑定"):
        platform, name = _r6_split(args[2:].strip())
        if not name:
            await message.reply(content="用法：/r6绑定 [平台] 昵称　平台：pc / ps / xbox（默认 pc）")
            return
        data = await _r6_fetch(message, platform, name)
        if not data:
            return
        # 存接口返回的规范昵称（大小写会被纠正），这样外链也好看
        await bind_store.bind(openid, platform, data["name"], data.get("profile_id"))
        await message.reply(
            content=f"已绑定：{name}（{data['platform_label']} · {data['rank']}）。"
            f"之后直接发 /r6 就能查。再绑定一次会直接覆盖（不用解绑）；"
            f"绑定按场景算，单聊 / 各群是各自的身份，换地方要重绑。"
        )
        return

    if not args:
        b = await bind_store.get(openid)
        if not b:
            await message.reply(
                content="你还没绑定。用 /r6绑定 [平台] 昵称 绑定后，直接发 /r6 就能查"
                "（完整用法 /help r6）。"
            )
            return
        platform, name = b["platform"], b["name"]
    else:
        platform, name = _r6_split(args)

    if not name:
        await message.reply(content=R6_USAGE)
        return

    log.info("[R6] 查询 platform=%s name=%s", platform, name[:32])
    data = await _r6_fetch(message, platform, name)
    if not data:
        return
    if r6stats.image_enabled():
        image = await asyncio.to_thread(r6stats.render_card, data)
        if image and await _reply_image_bytes(message, api, scope, scene_id, image, "r6.jpg"):
            return
    await message.reply(content=r6stats.format_reply(data))


async def do_call_me(message, scope: str, text: str) -> None:
    match = CALL_ME_RE.match(text)
    alias = (match.group(1) if match else "").strip()
    if not alias:
        await message.reply(content="用法：/叫我 小明（1~16 字）")
        return
    await memory.set_alias(scope, author_openid(message), alias)
    await message.reply(content=f"好，本机记住了，{alias}。")


async def do_slang(message, scope: str, text: str) -> None:
    match = SLANG_RE.match(text)
    arg = ((match.group(1) if match else "") or "").strip()
    admin = await store.is_admin(author_openid(message))

    if not arg:
        rows = await memory.list_slang(scope, 30)
        if not rows:
            await message.reply(
                content="本群还没记黑话。管理员可以：/黑话 添加 yyds 永远的神"
            )
            return
        lines = [f"{r['term']}={r['meaning']}" for r in rows]
        await message.reply(content="本群黑话：\n" + "\n".join(lines))
        return

    if arg in ("学", "学习"):
        if not scope.startswith("group:"):
            await message.reply(content="只在群里学黑话。")
            return
        if not admin:
            await message.reply(content="只有管理员能让本机学黑话。")
            return
        gid = scope.split(":", 1)[1]
        added = await learning.learn_slang(group_ctx, memory, gid, limit=40)
        if added:
            body = "、".join(f"{x['term']}={x['meaning']}" for x in added)
            await message.reply(content=f"学到了：\n{body}")
        else:
            await message.reply(content="这轮没学到新的黑话（上下文不够明确）。")
        return

    if arg.startswith("添加 "):
        if not admin:
            await message.reply(content="只有管理员能添加黑话。")
            return
        rest = arg[3:].strip()
        parts = rest.split(maxsplit=1)
        if len(parts) != 2:
            await message.reply(content="用法：/黑话 添加 词 解释")
            return
        term, meaning = parts[0].strip(), parts[1].strip()
        if len(term) < 2 or len(meaning) < 2:
            await message.reply(content="词和解释都至少 2 个字。")
            return
        ok = await memory.add_slang(scope, term, meaning, "manual", 1.0)
        await message.reply(
            content=f"记下了：{term}={meaning}" if ok else "没记下（自动条目不能覆盖手写条目）。"
        )
        return

    if arg.startswith("删除 "):
        if not admin:
            await message.reply(content="只有管理员能删除黑话。")
            return
        term = arg[3:].strip()
        ok = await memory.delete_slang(scope, term)
        await message.reply(content=f"删掉了：{term}" if ok else f"没找到：{term}")
        return

    if arg.startswith("查 "):
        arg = arg[2:].strip()
    row = await memory.get_slang(scope, arg)
    if not row:
        await message.reply(content=f"本群没记过「{arg}」。")
        return
    tag = "手写" if row.get("source") == "manual" else "自动"
    await message.reply(content=f"{arg}：{row['meaning']}（{tag}）")


async def do_stamina_bind(message, scope: str, text: str) -> None:
    """/绑定体力 绝区零 <UID> <Cookie>；只在私聊。"""
    if scope != "c2c":
        await message.reply(
            content="体力绑定会带账号 Cookie，只能在私聊里做。私聊发 /绑定体力 绝区零 <UID> <Cookie>。"
        )
        return
    match = ZZZ_BIND_RE.match(text)
    arg = ((match.group(1) if match else "") or "").strip()
    parts = arg.split(None, 2)
    if len(parts) < 3:
        await message.reply(content=zzz.bind_hint())
        return
    game, uid, cookie = parts[0], parts[1].strip(), parts[2].strip()
    if zzz.normalize_game(game) != "zzz":
        await message.reply(content="目前只支持绝区零：/绑定体力 绝区零 <UID> <Cookie>")
        return
    try:
        cookie = zzz.validate_cookie(cookie)
    except ValueError as exc:
        await message.reply(content=f"Cookie 格式不对：{exc}")
        return
    owner = author_openid(message)
    if not owner:
        await message.reply(content="拿不到你的用户标识，绑定失败。")
        return
    stamina_store.set_zzz(owner, uid, zzz.default_server(), cookie)
    await message.reply(
        content=(
            f"已绑定绝区零 UID {uid}。\n"
            "Cookie 只存在服务器 data/stamina.db（600 权限），不会写日志、不会发群。\n"
            "发 /体力 查电量。"
        )
    )


async def do_stamina_unbind(message, scope: str, text: str) -> None:
    """/解绑体力：删除当前私聊用户的绝区零绑定。"""
    if scope != "c2c":
        await message.reply(content="请在私聊里解绑。")
        return
    owner = author_openid(message)
    if not owner:
        await message.reply(content="拿不到你的用户标识。")
        return
    ok = stamina_store.delete_zzz(owner)
    await message.reply(content="已解绑绝区零体力。" if ok else "你还没有绑定绝区零。")


async def do_stamina(message, scope: str, text: str) -> None:
    """/体力：查绝区零实时电量（只在私聊，避免 Cookie 账号信息进群）。"""
    if scope != "c2c":
        await message.reply(
            content="体力查询会带账号 Cookie，只在私聊里用：私聊发 /体力。"
        )
        return
    if not zzz.enabled():
        await message.reply(content="绝区零体力查询已关闭。")
        return
    owner = author_openid(message)
    binding = stamina_store.get_zzz(owner)
    if not binding:
        await message.reply(content=zzz.bind_hint())
        return
    if not stamina_cooldown.allow(f"zzz:{owner}"):
        await message.reply(content="体力查询冷却中，10 秒后再试。")
        return
    try:
        note = await asyncio.to_thread(
            zzz.fetch_note, binding["uid"], binding["server"], binding["cookie"]
        )
    except zzz.ZzzAuthError as exc:
        await message.reply(content=f"绝区零 Cookie 失效：{exc}。请 /解绑体力 后重新绑定。")
        return
    except zzz.ZzzError as exc:
        log.warning("[体力] 绝区零查询失败：%s", exc)
        await message.reply(content=f"绝区零查询失败：{exc}")
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("[体力] 绝区零查询异常：%s", exc)
        await message.reply(content="绝区零查询异常，稍后再试。")
        return
    await message.reply(content=zzz.format_note(note))


def _quoted_for_voice(quote: str) -> str:
    """引用消息的平台展开文本 → 适合朗读的纯文字（去标记与省略行）。"""
    lines = []
    for raw in (quote or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("==="):
            continue
        if QUOTE_MARKER in line:
            line = line.replace(QUOTE_MARKER, "").strip()
        line = re.sub(r"^\[消息(?:类型|内容)\]\s*", "", line).strip()
        if line:
            lines.append(line)
    return voice.clean_text(" ".join(lines))


async def do_voice(message, api, scope: str, scene_id: str, text: str) -> None:
    """/语音：用 DeepSeek TTS 把一段文字读成语音条。"""
    match = VOICE_CMD_RE.match(text)
    arg = ((match.group(1) if match else "") or "").strip()
    if not arg:
        quote = quoted_content(message)
        if quote:
            arg = _quoted_for_voice(quote)
    if not arg:
        await message.reply(content=voice.help_text())
        return
    if not voice.enabled():
        await message.reply(content="语音功能已关闭。")
        return
    if not voice.key():
        await message.reply(content="语音功能还没配置 API Key。")
        return

    voice_id, body = voice.split_args(arg)
    body = voice.clean_text(body)
    if not body:
        await message.reply(content=voice.help_text())
        return
    limit = voice.max_chars()
    if len(body) > limit:
        await message.reply(
            content=f"太长了：{len(body)} 字，语音最多 {limit} 字，挑短一点的说。"
        )
        return
    spoken = voice.prepare_speech(body)
    hit = sensitive.filter.hit(body)
    if hit:
        log.info("[语音] 命中敏感词，已拒绝：%s", hit)
        await message.reply(content="这句不适合念出来，换一句吧。")
        return
    key = f"{scope}:{scene_id}:{author_openid(message)}"
    if not voice_cooldown.allow(key):
        await message.reply(content=f"语音冷却中，{VOICE_COOLDOWN:.0f} 秒后再试。")
        return
    try:
        wav = await asyncio.to_thread(voice.tts, spoken, voice_id)
    except voice.VoiceError as exc:
        log.warning("[语音] TTS 失败：%s", exc)
        await message.reply(content="语音合成失败了，稍后再试。")
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("[语音] TTS 异常：%s", exc)
        await message.reply(content="语音合成失败了，稍后再试。")
        return
    ok = await send_voice_bytes(message, api, scope, scene_id, wav, "voice.wav")
    if not ok:
        await message.reply(content="语音发送失败了，稍后再试。")
        return
    log.info("[语音] TTS %d 字 voice=%s：%s", len(spoken), voice_id, spoken[:30])


async def do_otto(message, api, scope: str, scene_id: str, text: str) -> None:
    """/活字印刷：把文字拼成电棍原声语音条。"""
    match = OTTO_CMD_RE.match(text)
    arg = ((match.group(1) if match else "") or "").strip()
    if not arg:
        quote = quoted_content(message)
        if quote:
            arg = _quoted_for_voice(quote)
    if not arg:
        await message.reply(content=otto.help_text())
        return
    if not otto.enabled():
        await message.reply(content="活字印刷已关闭。")
        return
    if not otto.available():
        await message.reply(content="活字印刷素材没装好，先找管理员。")
        return
    body = voice.clean_text(arg)
    if not body:
        await message.reply(content=otto.help_text())
        return
    limit = otto.max_chars()
    if len(body) > limit:
        await message.reply(
            content=f"太长了：{len(body)} 字，电棍最多念 {limit} 字，挑短一点。"
        )
        return
    hit = sensitive.filter.hit(body)
    if hit:
        log.info("[活字印刷] 命中敏感词，已拒绝：%s", hit)
        await message.reply(content="这句不适合让电棍念，换一句吧。")
        return
    key = f"{scope}:{scene_id}:{author_openid(message)}"
    if not otto_cooldown.allow(key):
        await message.reply(content=f"活字印刷冷却中，{OTTO_COOLDOWN:.0f} 秒后再试。")
        return
    try:
        wav = await asyncio.to_thread(otto.render, body)
    except otto.OttoError as exc:
        log.warning("[活字印刷] 合成失败：%s", exc)
        await message.reply(content=f"活字印刷失败了：{exc}")
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("[活字印刷] 合成异常：%s", exc)
        await message.reply(content="活字印刷出错了，稍后再试。")
        return
    ok = await send_voice_bytes(message, api, scope, scene_id, wav, "otto.wav")
    if not ok:
        await message.reply(content="活字印刷语音发送失败了，稍后再试。")
        return
    log.info("[活字印刷] %d 字：%s", len(body), body[:40])


async def do_imgsearch(
    message, api, scope: str, scene_id: str, text: str, similar: bool = False
) -> None:
    """/搜图（以文搜图）与 /以图搜图（以图搜图，基于 DeepSeek Search API 图片搜索）。"""
    pattern = IMGSEARCH_SIMILAR_RE if similar else IMGSEARCH_CMD_RE
    match = pattern.match(text)
    arg = ((match.group(1) if match else "") or "").strip()

    if not imgsearch.enabled():
        await message.reply(content="搜图功能已关闭。")
        return
    if not imgsearch.available():
        await message.reply(content="搜图功能还没配置搜索 API Key。")
        return

    # 找图：本条附件 / 引用图 / 10 分钟内最近发的图；有图就按以图搜图处理
    att, _source = resolve_image_attachment(message)
    if att is None or not getattr(att, "url", None):
        att = recall_recent_image(scope, scene_id, author_openid(message))
    has_image = att is not None and bool(getattr(att, "url", None))

    if similar and not has_image:
        await message.reply(
            content=(
                "用法：发图时带上 /以图搜图（可加补充说明），或引用一张图后发 /以图搜图。\n"
                "例：/以图搜图 同款　/以图搜图 出处"
            )
        )
        return
    if not has_image and not arg:
        await message.reply(content=imgsearch.help_text())
        return

    if arg:
        hit = sensitive.filter.hit(arg)
        if hit:
            log.info("[搜图] 命中敏感词，已拒绝：%s", hit)
            await message.reply(content="这个搜索词不太合适，换一个吧。")
            return

    key = f"{scope}:{scene_id}:{author_openid(message)}"
    if not imgsearch_cooldown.allow(key):
        await message.reply(content=f"搜图冷却中，{IMGSEARCH_COOLDOWN:.0f} 秒后再试。")
        return

    count = imgsearch.result_count()
    used_query = arg
    try:
        if has_image:
            data = await store.download(att.url)
            results = await asyncio.to_thread(
                imgsearch.search_similar, data, arg, count
            )
        else:
            results, used_query = await asyncio.to_thread(
                imgsearch.search_images_auto, arg, count
            )
    except imgsearch.SearchError as exc:
        log.warning("[搜图] 搜索失败：%s", exc)
        await message.reply(content=f"搜图失败：{exc}")
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("[搜图] 搜索异常：%s", exc)
        await message.reply(content="搜图出错了，稍后再试。")
        return

    if not results:
        await message.reply(content="没搜到相关图片，换个关键词试试。")
        return

    # 下载并发送结果图（转成 QQ 可发送格式；单张失败只跳过不拖垮整条）
    sent = 0
    max_send = imgsearch.send_count()
    ext_map = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif"}
    for item in results:
        if sent >= max_send:
            break
        img_url = imgsearch.result_image_url(item)
        if not img_url:
            continue
        try:
            raw = await store.download(img_url)
            norm, mime, _ = ImageStore._normalize(raw, None)
            if len(norm) > VISION_MAX_IMAGE_BYTES:
                log.info("[搜图] 结果图过大已跳过：%d 字节", len(norm))
                continue
            ext = ext_map.get(mime, ".jpg")
            if await _reply_image_bytes(
                message, api, scope, scene_id, norm, f"imgsearch_{sent + 1}{ext}"
            ):
                sent += 1
        except Exception as exc:  # noqa: BLE001
            log.info("[搜图] 结果图下载/转换失败，跳过：%s", exc)

    sources = imgsearch.format_sources(results, limit=4)
    if not sources:
        if sent:
            return
        await message.reply(content="搜到了结果但内容都取不下来，稍后再试。")
        return

    header = f"【搜图】共 {len(results)} 条结果" + (f"，已发 {sent} 张图" if sent else "")
    await message.reply(
        content=(header + "\n" + sources).strip(),
        msg_seq=next_msg_seq(message.id),
    )
    log.info(
        "[搜图] %s %d 条，发图 %d 张：%s%s",
        "以图搜图" if has_image else "以文搜图",
        len(results),
        sent,
        (arg or "（无补充）")[:40],
        f"（实用查询：{used_query[:60]}）" if used_query != arg else "",
    )


async def do_cuotu(message, api, scope: str, scene_id: str, text: str) -> None:
    """/搓图：把一句话画进角色表情的空白气泡。"""
    match = CUOTU_RE.match(text)
    arg = ((match.group(1) if match else "") or "").strip()
    if not arg:
        await message.reply(content=cuotu.help_text())
        return

    name, body = cuotu.split_args(arg)
    if not body:
        if name.casefold() in ("列表", "list", "帮助", "help", "?"):
            await message.reply(content=cuotu.list_text())
        elif cuotu.normalize_name(name):
            await message.reply(
                content=(
                    f"用法：/搓图 {name} <要加的字>\n"
                    f"例：/搓图 {name} 今天也不想上班"
                )
            )
        else:
            await message.reply(
                content=f"没有「{name}」这个表情。\n{cuotu.list_text()}"
            )
        return

    # 和人格链路用同一份敏感词表；宁可不出图，也别把政治梗画出来
    hit = sensitive.filter.hit(body)
    if hit:
        log.info("[搓图] 命中敏感词，已拒绝：%s", hit)
        await message.reply(content="这句不适合做图，换一句吧。")
        return

    key = f"{scope}:{scene_id}:{author_openid(message)}"
    if not cuotu_cooldown.allow(key):
        await message.reply(
            content=f"搓图冷却中，{CUOTU_COOLDOWN:.0f} 秒后再试。"
        )
        return

    try:
        image = await asyncio.to_thread(cuotu.render, name, body)
    except cuotu.UnknownTemplate:
        await message.reply(content=f"没有「{name}」这个表情。\n{cuotu.list_text()}")
        return
    except cuotu.TextTooLong:
        await message.reply(
            content="字太多了，缩到最小还是塞不下；再短一点。"
        )
        return
    except cuotu.AssetsMissing as exc:
        log.error("[搓图] 素材缺失：%s", exc)
        await message.reply(content="搓图素材没装好，先找管理员。")
        return
    except Exception as exc:  # noqa: BLE001
        log.exception("[搓图] 渲染失败：%s", exc)
        await message.reply(content="搓图失败了，换个短一点的文字试试。")
        return

    log.info("[搓图] %s %d 字：%s", name, len(body), body[:30])
    await _reply_image_bytes(message, api, scope, scene_id, image, "cuotu.jpg")


async def do_meme(message, scope: str, text: str) -> None:
    """/梗：查梗、看梗库、管理员手写/删除/强制联网重查。"""
    match = MEME_RE.match(text)
    arg = ((match.group(1) if match else "") or "").strip()
    admin = await store.is_admin(author_openid(message))

    def fmt(row: dict, detail: bool = False) -> str:
        line = f"{row['term']}：{row['meaning']}"
        origin = (row.get("origin") or "").strip()
        usage = (row.get("usage") or "").strip()
        if origin:
            line += f"\n出处：{origin}"
        if usage:
            line += f"\n用法：{usage}"
        if detail:
            source = {"manual": "手写", "web": "联网整理", "chat": "对话整理"}.get(
                row.get("source") or "", row.get("source") or "未知"
            )
            stamp = time.strftime("%Y-%m-%d", time.localtime(row.get("updated_at") or 0))
            line += (
                f"\n来源：{source}｜置信度 {float(row.get('confidence') or 0):.2f}"
                f"｜更新 {stamp}"
            )
        return line

    if not arg:
        rows = await meme.list_recent(20)
        if not rows:
            await message.reply(
                content="梗库还是空的。发 /梗 查 词 让我联网查一条，管理员也可以 /梗 添加 词 解释。"
            )
            return
        lines = [f"{r['term']}={r['meaning'][:40]}" for r in rows]
        await message.reply(content=f"梗库最近 {len(rows)} 条：\n" + "\n".join(lines))
        return

    if arg.startswith("添加 "):
        if not admin:
            await message.reply(content="只有管理员能手写梗条目。")
            return
        rest = arg[3:].strip()
        parts = rest.split(maxsplit=1)
        if len(parts) != 2:
            await message.reply(content="用法：/梗 添加 词 解释")
            return
        term, meaning = parts[0].strip(), parts[1].strip()
        ok = await meme.add_manual(term, meaning)
        await message.reply(
            content=f"记下了：{term}。以后聊天里出现会带上这条解释。"
            if ok else "没记下：词或解释太短，或内容不合适。"
        )
        return

    if arg.startswith("删 "):
        if not admin:
            await message.reply(content="只有管理员能删梗条目。")
            return
        term = arg[2:].strip()
        ok = await meme.delete(term)
        await message.reply(content=f"删掉了：{term}" if ok else f"没找到：{term}")
        return

    if arg.startswith("来源 "):
        term = arg[3:].strip()
        row = await meme.get(term)
        if not row:
            await message.reply(content=f"梗库里没有「{term}」。")
            return
        await message.reply(content=fmt(row, detail=True))
        return

    if arg.startswith("学 "):
        if not admin:
            await message.reply(content="只有管理员能让本机强制联网重查。")
            return
        term = arg[2:].strip()
        entry = await meme.research(term, scope=scope, force=True)
        if entry:
            await message.reply(content="重查完成：\n" + fmt(entry, detail=True))
        else:
            await message.reply(content=f"没查到「{term}」的可靠出处，先不编。")
        return

    if arg.startswith("查 "):
        arg = arg[2:].strip()

    row = await meme.get(arg)
    if row:
        await message.reply(content=fmt(row))
        return
    entry = await meme.research(arg, scope=scope)
    if entry:
        await message.reply(content=fmt(entry))
    elif await meme.is_rejected(arg):
        await message.reply(
            content=f"「{arg}」之前查过，模型判断不是梗或把握不足，没入库。"
            "管理员可以 /梗 学 词 强制重查，或 /梗 添加 词 解释 手写。"
        )
    else:
        await message.reply(
            content=f"没查到「{arg}」的可靠出处（也可能刚查过、还在冷却），稍等再试；"
            "管理员可以 /梗 添加 词 解释 手写。"
        )


async def do_impression(message, scope: str, text: str) -> None:
    match = IMPRESSION_RE.match(text)
    arg = ((match.group(1) if match else "") or "").strip()
    openid = author_openid(message)
    admin = await store.is_admin(openid)

    if not arg:
        alias = await memory.get_alias(scope, openid)
        note = await memory.get_impression(scope, openid)
        if not alias and not note:
            await message.reply(content="本机还没记住你。可以 /叫我 小明 先登记称呼。")
            return
        lines = []
        if alias:
            lines.append(f"称呼：{alias}")
        if note:
            lines.append(f"印象：{note}")
        await message.reply(content="\n".join(lines))
        return

    if arg in ("学", "学习"):
        if not scope.startswith("group:"):
            await message.reply(content="只在群里学人物印象。")
            return
        if not admin:
            await message.reply(content="只有管理员能让本机学人物印象。")
            return
        gid = scope.split(":", 1)[1]
        n = await learning.learn_impressions(group_ctx, memory, gid)
        await message.reply(content=f"更新了 {n} 个人的印象。" if n else "这轮没学到新印象。")
        return

    if arg.startswith("记 "):
        if not admin:
            await message.reply(content="只有管理员能写印象。")
            return
        note = arg[2:].strip()
        if len(note) < 2:
            await message.reply(content="用法：/印象 记 说话直，常聊终末地")
            return
        await memory.set_impression(scope, openid, note, "manual")
        await message.reply(content="记下了。")
        return

    if arg in ("清", "清除"):
        if not admin:
            await message.reply(content="只有管理员能清空印象。")
            return
        n = await memory.clear_impressions(scope)
        await message.reply(content=f"清掉了 {n} 条印象。")
        return

    await message.reply(
        content="用法：/印象　/印象 记 <内容>　/印象 学（管理员）"
    )


async def do_usage(message, text: str) -> None:
    match = USAGE_RE.match(text)
    try:
        days = int((match.group(1) if match else "") or 1)
    except ValueError:
        days = 1
    days = max(1, min(30, days))
    if not await store.is_admin(author_openid(message)):
        await message.reply(content="只有管理员能看用量。")
        return
    data = await usage.summary(days)
    total = data.get("total") or {}
    calls = int(total.get("calls") or 0)
    prompt = int(total.get("prompt") or 0)
    completion = int(total.get("completion") or 0)
    reasoning = int(total.get("reasoning") or 0)
    cached = int(total.get("cached") or 0)
    cost = float(total.get("cost") or 0.0)
    lines = [
        f"用量（最近 {days} 天）",
        f"调用 {calls} 次 · 输入 {prompt:,} · 输出 {completion:,} · "
        f"推理 {reasoning:,} · 缓存 {cached:,}",
        f"费用 ${cost:.4f}（约 ¥{cost * 7.2:.2f}）",
    ]
    kind_names = {"text": "对话", "vision": "看图", "learn": "学习", "summary": "摘要"}
    kinds = [
        f"{kind_names.get(k.get('kind'), k.get('kind'))} {k.get('calls', 0)}"
        for k in (data.get("kinds") or [])
    ]
    if kinds:
        lines.append("分项：" + " / ".join(kinds))
    scopes = []
    for s in (data.get("scopes") or [])[:5]:
        name = (s.get("scope") or "").replace("group:", "群 ").replace("c2c:", "单聊 ")
        scopes.append(f"{name[:18]} ${float(s.get('cost') or 0):.4f}")
    if scopes:
        lines.append("Top：" + " / ".join(scopes))
    await message.reply(content="\n".join(lines))


async def handle_command(message, api, scope: str, scene_id: str, content: str) -> bool:
    """
    处理指令。返回 True 表示已回复，False 表示不是指令。
    回复统一走 message.reply()，SDK 会自动带上被动回复所需的 msg_id。
    """
    text = content.strip()
    cmd = text.lower()
    # ?/????? scope?group:<gid> / c2c:<openid>?
    # ??????? send_help ??? "group"/"c2c"?????????? id?
    store_scope = (
        f"group:{scene_id}" if scope == "group"
        else f"c2c:{scene_id}" if scope == "c2c"
        else scope
    )

    # 管理员登记：只在私聊生效；群里命中也不回复、不回显，避免口令外泄。
    if ADMIN_RE.match(text) or ADMIN_EN_RE.match(text):
        if scope == "c2c":
            await do_admin_setup(message, text)
        else:
            log.info("[管理员] 非私聊使用，已忽略")
        return True

    if cmd in ("帮助", "菜单") or HELP_RE.match(text):
        # 带主题 → 某条指令的完整用法（/help r6）；不带 → 完整指令表
        m_help = HELP_RE.match(text)
        topic = ((m_help.group(1) if m_help else "") or "").strip()
        if topic:
            await send_help_topic(message, api, scope, scene_id, topic)
        else:
            # 管理员私聊里给完整指令表；群里/普通用户只给用户指令
            full = scope == "c2c" and await store.is_admin(author_openid(message))
            await send_help(message, api, scope, scene_id, full=full)
        return True

    if cmd in ("/ping", "/在线", "在线"):
        await message.reply(content="pong 🏓")
        return True

    # 记忆：称呼 / 黑话 / 印象
    if CALL_ME_RE.match(text):
        await do_call_me(message, store_scope, text)
        return True

    if SLANG_RE.match(text):
        await do_slang(message, store_scope, text)
        return True

    if ZZZ_BIND_RE.match(text):
        await do_stamina_bind(message, scope, text)
        return True

    if ZZZ_UNBIND_RE.match(text):
        await do_stamina_unbind(message, scope, text)
        return True

    if STAMINA_RE.match(text):
        await do_stamina(message, scope, text)
        return True

    if CUOTU_RE.match(text):
        await do_cuotu(message, api, scope, scene_id, text)
        return True

    if VOICE_CMD_RE.match(text):
        await do_voice(message, api, scope, scene_id, text)
        return True

    if OTTO_CMD_RE.match(text):
        await do_otto(message, api, scope, scene_id, text)
        return True

    if IMGSEARCH_SIMILAR_RE.match(text):
        await do_imgsearch(message, api, scope, scene_id, text, similar=True)
        return True

    if IMGSEARCH_CMD_RE.match(text):
        await do_imgsearch(message, api, scope, scene_id, text, similar=False)
        return True

    if MEME_RE.match(text):
        await do_meme(message, store_scope, text)
        return True

    if IMPRESSION_RE.match(text):
        await do_impression(message, store_scope, text)
        return True

    # 随机接话概率：任何人可调，只影响本群
    if random_reply.PATTERN.match(text):
        await random_reply.handle(
            message, store_scope, text, RANDOM_REPLY_P, memory
        )
        return True

    if USAGE_RE.match(text):
        await do_usage(message, text)
        return True

    # /今日运势、/运势 —— 本地黄历 + 抽签（同一人同一天固定）
    if FORTUNE_RE.match(text):
        await message.reply(content=fortune.format_reply(author_openid(message)))
        return True

    if R6_RE.match(text):
        await do_r6(message, api, scope, scene_id, text)
        return True

    # /echo、/复读 <内容> —— 复读群用户的话
    match = ECHO_RE.match(text) or ECHO_CN_RE.match(text)
    if match:
        echoed = (match.group(1) or "").strip()
        if not echoed:
            await message.reply(content="用法：/复读 你想让我复读的内容")
            return True
        if len(echoed) > ECHO_MAX_LEN:
            echoed = echoed[:ECHO_MAX_LEN] + "…（内容过长已截断）"
        log.info("[echo] 复读 %d 字: %s", len(echoed), echoed[:40])
        await message.reply(content=echoed)
        return True

    # 关键词关联：先判「取消/查找」，再判「关联」（前缀互不重叠，顺序仅为清晰）
    if UNLINK_RE.match(text):
        await do_unlink(message, text)
        return True

    if FIND_LINK_RE.match(text):
        await do_find_link(message, text)
        return True

    if LINK_RE.match(text):
        await do_link(message, text)
        return True

    # 查询自己的 openid / 当前群 openid（辅助指令）
    if WHOAMI_RE.match(text):
        await do_whoami(message, scope, scene_id)
        return True

    # 群私有图库：/私有、/公开
    if PRIVATE_RE.match(text):
        await do_set_private(message, scope, scene_id, text)
        return True

    if PUBLIC_RE.match(text):
        await do_set_public(message, scope, scene_id, text)
        return True

    # 游戏名片：/添加名片、/游戏名片、/删除名片
    if CARD_ADD_RE.match(text):
        await do_add_card(message, api, scope, scene_id, text)
        return True

    if CARD_RE.match(text):
        await do_game_card(message, api, scope, scene_id, text)
        return True

    # 删除名片必须放在 /删除、/删除图库 之前
    if CARD_DEL_RE.match(text):
        await do_delete_card(message, api, scope, scene_id, text)
        return True

    # 管理员：删除整层图库（必须放在 /删除 之前，否则会被 /删除 抢先匹配）
    if DELETE_GALLERY_RE.match(text):
        await do_delete_gallery(message, text)
        return True

    # 删除图片（引用图片后使用）
    if DELETE_RE.match(text):
        await do_delete_image(message, api, scope, scene_id, text)
        return True

    # 添加 / 批量添加 / 来只 / 图库
    if BATCH_ADD_RE.match(text):
        await do_batch_add(message, api, scope, scene_id, text)
        return True

    if ADD_RE.match(text):
        await do_add_image(message, api, scope, scene_id, text)
        return True

    if RANDOM_RE.match(text):
        if not IMAGE_COOLDOWN_GUARD.allow(scene_id):
            log.info("[来只] 触发限流，已跳过")
            return True
        await do_random_image(message, api, scope, scene_id, text)
        return True

    if GALLERY_RE.match(text):
        await do_gallery(
            message,
            text,
            scene_id if scope == "group" else None,
            api,
            scope,
            scene_id,
        )
        return True

    # 游戏公告：开关 / 查询
    if ANNOUNCE_RE.match(text):
        await do_announcement(message, api, scope, scene_id, text)
        return True

    return False


# ---------------------------------------------------------------------------
# 机器人
# ---------------------------------------------------------------------------
class MyClient(botpy.Client):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._watchdog_task: asyncio.Task | None = None
        self._news_task: asyncio.Task | None = None
        self._notice_task: asyncio.Task | None = None
        self._usage_report_task: asyncio.Task | None = None
        self._arkdata_task: asyncio.Task | None = None
        self._r6_warm_task: asyncio.Task | None = None
        self._memory_task: asyncio.Task | None = None

    async def on_ready(self):
        log.info("机器人「%s」已上线", self.robot.name)
        # 看门狗必须在这里启动：此时事件循环已在运行。
        # 若在 asyncio.run() 之前创建 Client 并调度任务，任务会被挂到另一个
        # 未运行的事件循环上，导致机器人卡在启动阶段无法连接。
        # 群级随机接话覆盖（/接话 设置的），上线时从 memory.db 读回
        await random_reply.load(memory)
        if self._watchdog_task is None or self._watchdog_task.done():
            self._watchdog_task = asyncio.create_task(
                watchdog.watch(WATCHDOG_IDLE_TIMEOUT)
            )
        # 公告轮询同理：事件循环已运行才能 create_task。
        # 未配置推送间隔（QQ_BOT_NEWS_POLL_MINUTES=0）时 poll_loop 会自己退出。
        if self._news_task is None or self._news_task.done():
            self._news_task = asyncio.create_task(
                ark_news.poll_loop(self.api, push_store)
            )
        # 管理员汇报（key 过期等需人处理的事）：同理，事件循环已运行才 create_task。
        if self._notice_task is None or self._notice_task.done():
            self._notice_task = asyncio.create_task(
                notices.poll_loop(self.api, store, push_store)
            )
        # 每日用量日报：固定时间主动发到管理员群（未配置群则自动跳过）
        if self._usage_report_task is None or self._usage_report_task.done():
            self._usage_report_task = asyncio.create_task(
                usage_report.poll_loop(self.api, usage)
            )
        # 每天 12:00 检查明日方舟数值快照的上游更新
        if self._arkdata_task is None or self._arkdata_task.done():
            self._arkdata_task = asyncio.create_task(
                arkdata_update.poll_loop(self.api)
            )
        # 黑话/人物印象自动学习（默认关闭；线上 .env 配 120 分钟）
        if MEMORY_LEARN_MINUTES > 0 and (
            self._memory_task is None or self._memory_task.done()
        ):
            self._memory_task = asyncio.create_task(
                learning.poll_loop(
                    group_ctx, memory, MEMORY_LEARN_MINUTES, MEMORY_LEARN_MAX_GROUPS
                )
            )
        # R6 段位表预热（后台线程，不挡上线）：不预热的话，第一个来查 R6 的人
        # 要额外等 2-3 秒去拉 /ranks（每个进程只拉一次）。
        if self._r6_warm_task is None or self._r6_warm_task.done():
            if r6stats.enabled():
                self._r6_warm_task = asyncio.create_task(
                    asyncio.to_thread(r6stats.warm_up)
                )

    # 群里被 @ 时触发
    async def on_group_at_message_create(self, message: GroupMessage):
        content = group_preamble(message, "群@", "at")
        if author_is_bot(message, getattr(getattr(self, "robot", None), "name", "")):
            log.debug("[群@] ???/feed ??????: %s", getattr(message, "id", ""))
            return
        if content is None:
            return

        has_image = pick_image_attachment(message.attachments) is not None
        has_voice = collect_voice_attachment(message) is not None
        log.info(
            "[群@] group=%s %s: %s%s%s",
            message.group_openid,
            (message.author.member_openid or "")[:8],
            _loggable_content(content),
            " [+图片]" if has_image else "",
            " [+语音]" if has_voice else "",
        )
        remember_recent_image(
            "group", message.group_openid, author_openid(message), message
        )

        try:
            # 只有 @ 没有任何内容：语音先转写；带图走看图；其余视为 /help。
            if not content:
                if has_voice:
                    transcript = await transcribe_voice_message(message)
                    if not transcript:
                        await message.reply(content="语音没听清，再说一遍？")
                        return
                    log.info(
                        "[语音] 群@ 转写 %d 字：%s",
                        len(transcript), _loggable_content(transcript)[:60],
                    )
                    await group_ctx.remember(
                        message.group_openid,
                        message.id,
                        author_openid(message),
                        _loggable_content(transcript),
                        author_display_name(message),
                    )
                    await persona_reply(
                        message,
                        f"group:{message.group_openid}",
                        transcript,
                    )
                    return
                if (collect_image_attachments(message) or collect_video_url(message)) and persona.vision_enabled():
                    await group_ctx.remember(
                        message.group_openid,
                        message.id,
                        author_openid(message),
                        media_placeholder(message) or "[图片]",
                        author_display_name(message),
                    )
                    await persona_reply(
                        message, f"group:{message.group_openid}", IMAGE_ONLY_PLACEHOLDER
                    )
                else:
                    await send_help(message, self.api, "group", message.group_openid)
                return
            # 指令照常处理；认不出的内容直接无视，不做任何回复
            if await handle_command(
                message, self.api, "group", message.group_openid, content
            ):
                return
            # 非指令文本 → 先记进群聊缓冲，再走人格聊天（群里只在被 @ 时触发）
            await group_ctx.remember(
                message.group_openid,
                message.id,
                author_openid(message),
                _loggable_content(content),
                author_display_name(message),
            )
            await persona_reply(message, f"group:{message.group_openid}", content)
        except Exception as exc:  # noqa: BLE001
            log.exception("回复群@消息失败: %s", exc)

    # 群主在群设置里开启「接收所有消息」后，群内每条消息都会推到这里。
    #
    # 官方文档明确：开启全量模式后，@机器人的消息也走这个事件（content 已去掉
    # @前缀），不再单独推 GROUP_AT_MESSAGE_CREATE。所以这里的指令处理不是
    # 「可选的全量响应」，而是群里 @ 机器人能不能用指令的关键。
    async def on_group_message_create(self, message: GroupMessage):
        content = group_preamble(message, "群全量", "all")
        if author_is_bot(message, getattr(getattr(self, "robot", None), "name", "")):
            log.debug("[群全量] ???/feed ??????: %s", getattr(message, "id", ""))
            return
        if content is None:
            return

        mentions_me = mentioned_bot(message)
        has_voice = collect_voice_attachment(message) is not None

        # 管理员群：如果有因为没开主动发言而积压的用量日报，趁普通聊天补发。
        # 跳过指令和 @ 消息，避免和它们的回复抢 msg_seq。
        if (
            message.group_openid == usage_report.group_id()
            and content
            and not content.startswith("/")
            and not mentions_me
        ):
            await usage_report.flush_pending(message, next_msg_seq(message.id))

        if not content:
            # 只 @ 了机器人、没写正文 → 语音先转写；带图且开了看图走看图；
            # 其余与「群@」事件保持一致，给帮助。
            if mentions_me:
                if has_voice:
                    transcript = await transcribe_voice_message(message)
                    if not transcript:
                        await message.reply(content="语音没听清，再说一遍？")
                        return
                    log.info(
                        "[语音] 群全量 转写 %d 字：%s",
                        len(transcript), _loggable_content(transcript)[:60],
                    )
                    await group_ctx.remember(
                        message.group_openid,
                        message.id,
                        author_openid(message),
                        _loggable_content(transcript),
                        author_display_name(message),
                    )
                    await persona_reply(
                        message,
                        f"group:{message.group_openid}",
                        transcript,
                    )
                elif (collect_image_attachments(message) or collect_video_url(message)) and persona.vision_enabled():
                    await group_ctx.remember(
                        message.group_openid,
                        message.id,
                        author_openid(message),
                        media_placeholder(message) or "[图片]",
                        author_display_name(message),
                    )
                    await persona_reply(
                        message, f"group:{message.group_openid}", IMAGE_ONLY_PLACEHOLDER
                    )
                else:
                    await send_help(message, self.api, "group", message.group_openid)
            else:
                # 没 @ 机器人的图片/视频/语音也记一笔，后面被 @ 时能接上“刚发了张图/语音”
                ph = media_placeholder(message)
                if ph:
                    await group_ctx.remember(
                        message.group_openid,
                        message.id,
                        author_openid(message),
                        ph,
                        author_display_name(message),
                    )
            return

        log.info(
            "[群全量] group=%s %s%s%s",
            message.group_openid,
            _loggable_content(content)[:60],
            " [+@本机]" if mentions_me else "",
            " [+语音]" if has_voice else "",
        )
        remember_recent_image(
            "group", message.group_openid, author_openid(message), message
        )

        # 图片指令加一道群级限流，防止群里被连续刷（/来只 另有一层 3 秒限流）
        if (
            BATCH_ADD_RE.match(content)
            or CARD_ADD_RE.match(content)
            or ADD_RE.match(content)
            or RANDOM_RE.match(content)
        ):
            if not cooldown.allow(message.group_openid):
                log.info("[群全量] 图片指令触发限流，已跳过")
                return

        # 指令：与群@完全一致
        try:
            if await handle_command(
                message, self.api, "group", message.group_openid, content
            ):
                return
        except Exception as exc:  # noqa: BLE001
            log.exception("处理群全量指令失败: %s", exc)
            return

        # 非指令：先记进群聊缓冲（没 @ 机器人的也记），再决定要不要回应。
        # 命令不进来（上面 return 了），图片/视频在空正文分支已用占位记录。
        await group_ctx.remember(
            message.group_openid,
            message.id,
            author_openid(message),
            _loggable_content(content),
            author_display_name(message),
        )

        # 被 @ 且不是指令 → 人格聊天。
        # 判定用 payload 的 mentions[].is_you，而不是正文里的 <@openid>
        # —— 回复别人时正文开头同样会带 <@openid>，靠正文会误触发。
        if mentions_me:
            await persona_reply(message, f"group:{message.group_openid}", content)
            return

        # 非指令：先看关键词（命中就回固定提示），否则按概率随机接话。
        # 关键词保持原行为；随机接话默认概率 0，只有显式配置才生效。
        if KEYWORD and KEYWORD in content:
            if not cooldown.allow(message.group_openid):
                log.info("[群全量] 命中关键词但触发限流，已跳过")
                return
            log.info("[群全量] 命中关键词: %s", content[:30])
            try:
                await message.reply(content=f"检测到关键词「{KEYWORD}」")
            except Exception as exc:  # noqa: BLE001
                log.exception("回复群全量消息失败: %s", exc)
            return

        if mentions_others(message):
            log.debug("[随机接话] 这条在 @ 别人，跳过")
        elif should_random_reply(message.group_openid, content, message):
            log.info(
                "[随机接话] 回复中 group=%s: %s",
                message.group_openid[:10],
                content[:30],
            )
            await persona_reply(
                message,
                f"group:{message.group_openid}",
                content,
                proactive=True,
            )

    # 消息列表单聊
    async def on_c2c_message_create(self, message: C2CMessage):
        if dedup.seen(f"c2c:{message.id}"):
            return

        content = normalize_incoming(message.content)
        has_image = pick_image_attachment(message.attachments) is not None
        has_voice = collect_voice_attachment(message) is not None
        log.info(
            "[单聊] %s%s%s",
            _loggable_content(content),
            " [+图片]" if has_image else "",
            " [+语音]" if has_voice else "",
        )

        openid = getattr(message.author, "user_openid", None) or getattr(
            message.author, "member_openid", None
        )
        remember_recent_image(
            "c2c", openid or "", author_openid(message) or openid or "", message
        )

        try:
            voice_input = False
            # 语音消息：先走 DeepSeek ASR 转成文字，再当成普通文本往下走。
            if has_voice and not content:
                transcript = await transcribe_voice_message(message)
                if transcript:
                    content = transcript
                    voice_input = True
                    log.info(
                        "[语音] 单聊转写 %d 字：%s",
                        len(transcript), _loggable_content(transcript)[:60],
                    )
                else:
                    await message.reply(content="语音没听清，再说一遍？")
                    return
            # 空内容：只发了一张图片（含引用的图片）→ 交给人格链路：开了看图
            # 就能让模型「看着图」回复，图不可用时自动退回旧行为（只记占位）
            # 其余空内容（例如只发了个表情）→ 视为 /help（管理员给完整表）
            if not content:
                if collect_image_attachments(message) or collect_video_url(message):
                    await persona_reply(
                        message, f"c2c:{openid or 'unknown'}", IMAGE_ONLY_PLACEHOLDER,
                        api=self.api,
                    )
                    return
                await send_help(
                    message,
                    self.api,
                    "c2c",
                    openid or "unknown",
                    full=await store.is_admin(author_openid(message)),
                )
                return
            if await handle_command(message, self.api, "c2c", openid, content):
                return
            # 非指令文本 → 人格聊天（单聊没有 @ 的概念，直接触发）
            await persona_reply(
                message,
                f"c2c:{openid or 'unknown'}",
                content,
                voice_input=voice_input,
                api=self.api,
            )
        except Exception as exc:  # noqa: BLE001
            log.exception("回复单聊消息失败: %s", exc)

def main():
    # 安装原始事件拦截：用于读取「被引用图片」所在的 msg_elements
    install_raw_events()

    # 安装连接看门狗：长连接静默失效时主动退出，避免"假在线"
    watchdog.install()

    # public_messages      -> 群聊 + 单聊事件（GROUP_AND_C2C_EVENT, 1<<25）
    # public_guild_messages -> 频道 @机器人消息（AT_MESSAGE_CREATE, 1<<30）
    intents = botpy.Intents(
        public_messages=True,
        public_guild_messages=True,
    )

    client = MyClient(intents=intents)

    # 用 SDK 推荐的 run()，它内部会正确建立并运行事件循环。
    # 不能自己 asyncio.run(client.start(...))：Client 是在此之前构造的，
    # 其内部任务会被调度到另一个未运行的事件循环上，导致卡在启动阶段。
    client.run(appid=APP_ID, secret=APP_SECRET)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log.info("已手动停止")
