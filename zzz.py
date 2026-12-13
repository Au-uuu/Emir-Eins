# -*- coding: utf-8 -*-
"""绝区零实时便笺（体力/电量）查询。

数据源：米游社战绩页的实时便笺接口（社区逆向，非官方公开 API）：
  国服   https://api-takumi-record.mihoyo.com/event/game_record_zzz/api/zzz/note
  国际服 https://sg-public-api.hoyolab.com/event/game_record_zzz/api/zzz/note

鉴权：米游社 Cookie（至少含 ltoken/ltuid，或 ltoken_v2/ltuid_v2）+ 游戏 UID。
其中 `ltoken`/`ltuid` 等同账号登录凭证，只应存在服务器 600 权限的数据文件里，
不写日志、不发群。

接口返回里 `energy.restore` 是“回满还剩多少秒”，比 `progress.current` 更适合
推算实时电量；绝区零电量恢复速度按 360 秒/点计算。
"""

from __future__ import annotations

import json
import logging
import math
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

log = logging.getLogger("qqbot.zzz")

CN_URL = (
    "https://api-takumi-record.mihoyo.com"
    "/event/game_record_zzz/api/zzz/note"
)
OS_URL = (
    "https://sg-public-api.hoyolab.com"
    "/event/game_record_zzz/api/zzz/note"
)
DEFAULT_SERVER = "prod_gf_cn"
SECONDS_PER_ENERGY = 360  # 绝区零电量恢复速度

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class ZzzError(RuntimeError):
    """绝区零查询失败。"""


class ZzzAuthError(ZzzError):
    """Cookie 失效/未绑定。"""


@dataclass
class ZzzNote:
    uid: str
    server: str
    current: int
    maximum: int
    restore: int
    full_at: float
    vitality_current: int
    vitality_max: int


def enabled() -> bool:
    return (os.getenv("QQ_BOT_ZZZ", "1") or "1").strip().lower() not in (
        "0", "false", "off", "no", "",
    )


def _timeout() -> float:
    try:
        return float(os.getenv("QQ_BOT_ZZZ_TIMEOUT", "") or 15)
    except ValueError:
        return 15.0


def default_server() -> str:
    return (os.getenv("QQ_BOT_ZZZ_SERVER", "") or DEFAULT_SERVER).strip()


def normalize_game(word: str) -> str | None:
    w = (word or "").strip().lower()
    if w in ("绝区零", "zzz", "绝", "绝区"):
        return "zzz"
    return None


def validate_cookie(cookie: str) -> str:
    cookie = (cookie or "").strip()
    if not cookie:
        raise ValueError("Cookie 为空")
    low = cookie.lower()
    has_token = "ltoken=" in low or "ltoken_v2=" in low
    has_uid = "ltuid=" in low or "ltuid_v2=" in low
    if not (has_token and has_uid):
        raise ValueError(
            "Cookie 需要同时包含 ltoken（或 ltoken_v2）和 ltuid（或 ltuid_v2）"
        )
    return cookie


def _endpoint(server: str) -> str:
    # 国服 server 形如 prod_gf_cn；国际服走 hoyolab
    return CN_URL if server.endswith("_cn") or server in ("cn", "") else OS_URL


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _headers(cookie: str) -> dict[str, str]:
    return {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Origin": "https://act.mihoyo.com",
        "Referer": "https://act.mihoyo.com/",
        "x-rpc-client_type": "5",
        "x-rpc-app_version": "2.0.0",
        "x-rpc-platform": "4",
        "Cookie": cookie,
    }


def fetch_note(uid: str, server: str, cookie: str) -> ZzzNote:
    """查询 ZZZ 实时便笺；失败抛 ZzzError。"""
    if not enabled():
        raise ZzzError("绝区零体力查询已关闭（QQ_BOT_ZZZ=0）")
    uid = (uid or "").strip()
    server = (server or default_server()).strip() or DEFAULT_SERVER
    cookie = validate_cookie(cookie)
    if not uid:
        raise ValueError("UID 为空")

    url = (
        f"{_endpoint(server)}?role_id={urllib.parse.quote(uid)}"
        f"&server={urllib.parse.quote(server)}"
    )
    req = urllib.request.Request(url, headers=_headers(cookie))
    try:
        with _OPENER.open(req, timeout=_timeout()) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        raise ZzzError(f"HTTP {exc.code}") from exc
    except Exception as exc:  # noqa: BLE001
        raise ZzzError(f"请求失败：{exc}") from exc

    retcode = _int(data.get("retcode"), -1)
    message = str(data.get("message") or "").strip()
    if retcode == 0:
        payload = data.get("data") or {}
        energy = payload.get("energy") or {}
        progress = energy.get("progress") or {}
        maximum = _int(progress.get("max"), 0)
        restore = _int(energy.get("restore"), 0)
        raw_current = _int(progress.get("current"), 0)
        # restore 是回满秒数；用它推算实时值，避免 current 是旧快照。
        if maximum > 0 and restore > 0:
            current = max(0, min(maximum, maximum - math.ceil(restore / SECONDS_PER_ENERGY)))
        else:
            current = max(0, min(maximum, raw_current))
        vitality = payload.get("vitality") or {}
        return ZzzNote(
            uid=uid,
            server=server,
            current=current,
            maximum=maximum,
            restore=max(0, restore),
            full_at=time.time() + max(0, restore),
            vitality_current=_int(vitality.get("current"), 0),
            vitality_max=_int(vitality.get("max"), 0),
        )

    if retcode in (10001, 10002):
        raise ZzzAuthError("Cookie 已失效，请重新绑定")
    if retcode == 1034:
        raise ZzzError("米游社触发了人机验证，稍后再试或重新登录")
    raise ZzzError(f"米游社返回 {retcode}: {message or '未知错误'}")


def _duration(seconds: int) -> str:
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes = rem // 60
    if hours:
        return f"{hours} 小时 {minutes} 分"
    return f"{minutes} 分"


def format_note(note: ZzzNote) -> str:
    lines = ["【绝区零 · 体力】"]
    if note.maximum <= 0:
        lines.append("接口没返回电量上限，稍后再试。")
        return "\n".join(lines)
    if note.current >= note.maximum:
        lines.append(f"电量：{note.current}/{note.maximum}（已满，快去清体力）")
    else:
        lines.append(
            f"电量：{note.current}/{note.maximum}"
            f"（约 {_duration(note.restore)}后回满）"
        )
        lines.append(f"回满时间：{time.strftime('%m-%d %H:%M', time.localtime(note.full_at))}")
    if note.vitality_max > 0:
        lines.append(
            f"今日活跃度：{note.vitality_current}/{note.vitality_max}"
        )
    lines.append(f"UID：{note.uid}　服务器：{note.server}")
    return "\n".join(lines)


def bind_hint() -> str:
    return (
        "绝区零体力查询需要先绑定米游社 Cookie（只在私聊绑定）：\n"
        "1. 浏览器登录米游社，打开开发者工具 → Application → Cookies；\n"
        "2. 复制 ltoken（或 ltoken_v2）和 ltuid（或 ltuid_v2）；\n"
        "3. 私聊发送：/绑定体力 绝区零 <UID> <Cookie>\n"
        "　 Cookie 写成 ltoken=...; ltuid=... 即可。\n"
        "Cookie 等同账号登录凭证，别发到群里。"
    )
