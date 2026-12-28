# -*- coding: utf-8 -*-
"""
DeepSeek Search API 图片搜索：以文搜图（text_to_image）/ 以图搜图（image_to_image）。

官方文档（2026-12-25 上线图片搜索）：
  POST https://api.deepseek.com/v1/tools/search
  - type=text_to_image: 必填 query，返回含 image/title/url/snippet/summary 的结果
  - type=image_to_image: image.base64 或 image.url（二选一），query 可选
  - 图片结果：image.url / image.thumbnail_url 是 7 天临时外链（可能为 null），
    image.originurl 是原站图片（不保证能访问）
  - 计费：每 1000 次成功请求 5 元（只对 HTTP 200 且 results 非空计费）；
    QPS 100；输入图/查询词命中内容审核返回 400 Content Exists Risk

配置（惰性读取）：
  QQ_BOT_IMGSEARCH=1            总开关
  QQ_BOT_IMGSEARCH_KEY=sk-...   留空复用 QQ_BOT_VOICE_KEY / QQ_BOT_TEXT_KEY / QQ_BOT_QWEN_KEY
  QQ_BOT_IMGSEARCH_URL=...      默认 https://api.deepseek.com/v1/tools/search
  QQ_BOT_IMGSEARCH_TIMEOUT=30
  QQ_BOT_IMGSEARCH_COUNT=4      搜索返回/取用几条（1~8）
  QQ_BOT_IMGSEARCH_SEND=3       最多发几张图给 QQ（1~count）
  QQ_BOT_IMGSEARCH_COOLDOWN=8   同一会话同一人冷却秒数（bot.py 用）
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
import urllib.error
import urllib.request

log = logging.getLogger("qqbot.imgsearch")

DEFAULT_URL = "https://api.deepseek.com/v1/tools/search"
MAX_IMAGE_BYTES = 32 * 1024 * 1024
_OFF = {"0", "false", "off", "no", "none"}


class SearchError(RuntimeError):
    """图片搜索失败（网络/鉴权/审核/无结果不算错，空列表返回）。"""


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name, default) or "").strip()


def enabled() -> bool:
    raw = _env("QQ_BOT_IMGSEARCH")
    return raw.lower() not in _OFF if raw else True


def key() -> str:
    return (
        _env("QQ_BOT_IMGSEARCH_KEY")
        or _env("QQ_BOT_VOICE_KEY")
        or _env("QQ_BOT_TEXT_KEY")
        or _env("QQ_BOT_QWEN_KEY")
    )


def url() -> str:
    return _env("QQ_BOT_IMGSEARCH_URL") or DEFAULT_URL


def available() -> bool:
    return enabled() and bool(key())


def timeout() -> float:
    try:
        return float(_env("QQ_BOT_IMGSEARCH_TIMEOUT") or 30)
    except ValueError:
        return 30.0


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(_env(name) or default)
    except ValueError:
        value = default
    return max(low, min(high, value))


def result_count() -> int:
    return _env_int("QQ_BOT_IMGSEARCH_COUNT", 4, 1, 8)


def send_count() -> int:
    return min(result_count(), _env_int("QQ_BOT_IMGSEARCH_SEND", 3, 1, 8))


def help_text() -> str:
    return (
        "用法：/搜图 <关键词>　联网找图片（以文搜图）\n"
        "　　　/以图搜图 [补充说明]　发图时带指令，或引用一张图后使用（找相似图/出处）\n"
        "例：/搜图 猫猫 表情包　/以图搜图 同款\n"
        f"每次返回 {result_count()} 条结果、最多发 {send_count()} 张图；"
        "别名：/搜图片、/搜同款、/搜相似。"
    )


def _post(payload: dict, req_timeout: float | None = None) -> dict:
    k = key()
    if not k:
        raise SearchError("未配置图片搜索 API Key")
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {k}",
        "Content-Type": "application/json",
        "User-Agent": "Emir-Eins-QQBot/1.0",
    }
    last: Exception | None = None
    # 408/429/5xx 按官方建议稍后重试一次；4xx 其它错误不重试
    for attempt in (0, 1):
        req = urllib.request.Request(url(), data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=req_timeout or timeout()) as resp:
                raw = resp.read().decode("utf-8", "replace")
            try:
                body = json.loads(raw)
            except Exception as exc:  # noqa: BLE001
                raise SearchError(f"搜索返回无法解析：{raw[:120]}") from exc
            if not isinstance(body, dict):
                raise SearchError("搜索返回格式异常")
            return body
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                raw = exc.read().decode("utf-8", "replace")
                try:
                    err = json.loads(raw).get("error")
                    if isinstance(err, dict):
                        detail = str(err.get("message") or raw)
                    elif err:
                        detail = str(err)
                    else:
                        detail = raw
                except Exception:  # noqa: BLE001
                    detail = raw
            except Exception:  # noqa: BLE001
                detail = str(exc)
            detail = detail[:200]
            if exc.code in (408, 429, 500, 502, 503, 504) and attempt == 0:
                last = exc
                time.sleep(1.0)
                continue
            if exc.code == 400 and "content exists risk" in detail.lower():
                raise SearchError("内容审核未通过（Content Exists Risk）") from exc
            raise SearchError(f"图片搜索 HTTP {exc.code}：{detail}") from exc
        except SearchError:
            raise
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt == 0:
                time.sleep(0.8)
                continue
            raise SearchError(f"图片搜索请求失败：{exc}") from exc
    raise SearchError(f"图片搜索请求失败：{last}")


def _normalize_results(body: dict) -> list[dict]:
    results = body.get("results") if isinstance(body, dict) else None
    if not isinstance(results, list):
        return []
    out = []
    for item in results:
        if isinstance(item, dict):
            out.append(item)
    return out


def search_images(query: str, count: int | None = None,
                  ori_question: str | None = None) -> list[dict]:
    """以文搜图。返回结果列表；调用失败抛 SearchError。"""
    query = (query or "").strip()
    if not query:
        raise SearchError("没有搜索关键词")
    n = max(1, min(50, int(count or result_count())))
    payload = {"type": "text_to_image", "query": query, "count": n}
    if ori_question:
        payload["ori_question"] = ori_question
    body = _post(payload)
    results = _normalize_results(body)
    log.info("[搜图] 以文搜图「%s」→ %d 条", query[:40], len(results))
    return results


def search_similar(image_bytes: bytes, query: str = "",
                   count: int | None = None,
                   ori_question: str | None = None) -> list[dict]:
    """以图搜图（optional query 作为辅助文字）。"""
    if not image_bytes:
        raise SearchError("没有查询图片")
    if len(image_bytes) > MAX_IMAGE_BYTES:
        raise SearchError("查询图片超过 32 MiB，搜索接口不收")
    n = max(1, min(50, int(count or result_count())))
    b64 = base64.b64encode(image_bytes).decode("ascii")
    payload = {
        "type": "image_to_image",
        "image": {"base64": b64},
        "count": n,
    }
    q = (query or "").strip()
    if q:
        payload["query"] = q
    if ori_question:
        payload["ori_question"] = ori_question
    body = _post(payload)
    results = _normalize_results(body)
    log.info("[搜图] 以图搜图（%d 字节%s）→ %d 条",
             len(image_bytes), f"，补充「{q[:30]}」" if q else "", len(results))
    return results


def result_image_url(item: dict) -> str:
    """从一条结果里挑可下载的图片地址：临时原图 URL 优先，其次缩略图、原站图。"""
    img = item.get("image") if isinstance(item, dict) else None
    if not isinstance(img, dict):
        return ""
    for k in ("url", "thumbnail_url", "originurl"):
        value = str(img.get(k) or "").strip()
        if value.lower().startswith(("http://", "https://")):
            return value
    return ""


def format_sources(results: list[dict], limit: int = 4) -> str:
    """把结果整理成编号的来源列表（标题 + 来源页链接）。"""
    lines = []
    for i, item in enumerate(results[:limit], 1):
        title = " ".join(str(item.get("title") or "").split()).strip() or "(无标题)"
        if len(title) > 48:
            title = title[:48].rstrip() + "…"
        site = str(item.get("site_name") or "").strip()
        suffix = f"（{site[:16]}）" if site else ""
        link = str(item.get("url") or "").strip()
        lines.append(f"{i}. {title}{suffix}" + (f"\n   {link}" if link else ""))
    return "\n".join(lines)
