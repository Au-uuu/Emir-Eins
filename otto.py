# -*- coding: utf-8 -*-
"""
电棍 OTTO 活字印刷（/活字印刷）：文字 → 电棍原声拼接 WAV。

素材：assets/otto/（由 tools/build_otto_assets.py 从 DSP-8192/HuoZiYinShua 的
sources / ysddSources 整理而来，全部统一成 44.1kHz / 单声道 / 16bit PCM WAV）。
运行时只依赖标准库 wave，不需要 soundfile / numpy / pypinyin。

原理：
  1. 原声大碟：把输入按「拼音」去匹配 ysdd_table.json 里的整句（同音即可触发，
     如 说的道理 / 大家好啊 / 我是电棍 / 米浴说的道理 / 今天来点大家想看的东西…），
     命中就整段用原声素材；
  2. 其余按字拆：英文字母/数字查 dictionary.json（电棍式读法：a→ei、w→da bu liu…），
     汉字查 pinyin_table.json（单字拼音），取 tokens/<拼音>.wav；
  3. 直接拼接成 WAV。缺素材的字用 _.wav（0.25 秒静音）补位。

配置（惰性读取）：
  QQ_BOT_OTTO=1              总开关（默认开；素材缺失时自动视为不可用）
  QQ_BOT_OTTO_MAX_CHARS=60   单次最多几个字（4~120）
  QQ_BOT_OTTO_YSDD=1         是否启用原声大碟匹配（1 开 / 0 关）
  QQ_BOT_OTTO_ASSETS=...     素材目录，默认 assets/otto
  QQ_BOT_OTTO_COOLDOWN=5     同一会话同一人冷却秒数（由 bot.py 读取）
"""

from __future__ import annotations

import io
import json
import logging
import os
import threading
import wave
import zipfile

log = logging.getLogger("qqbot.otto")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DIR = os.path.join(BASE_DIR, "assets", "otto")
RATE = 44100
SILENCE_TOKEN = "_"
_OFF = {"0", "false", "off", "no", "none"}


class OttoError(RuntimeError):
    """活字印刷失败（素材缺失、文字为空、太长等）。"""


# ---------------- 配置（惰性读取） ----------------


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name, default) or "").strip()


def _flag(name: str, default: bool = True) -> bool:
    raw = _env(name)
    if not raw:
        return default
    return raw.lower() not in _OFF


def enabled() -> bool:
    return _flag("QQ_BOT_OTTO", True)


def ysdd_enabled() -> bool:
    return _flag("QQ_BOT_OTTO_YSDD", True)


def assets_dir() -> str:
    return _env("QQ_BOT_OTTO_ASSETS") or DEFAULT_DIR


def max_chars() -> int:
    try:
        value = int(_env("QQ_BOT_OTTO_MAX_CHARS") or 60)
    except ValueError:
        value = 60
    return max(4, min(120, value))


def available() -> bool:
    if not enabled():
        return False
    d = assets_dir()
    return all(
        os.path.isfile(os.path.join(d, name))
        for name in ("kit.zip", "pinyin_table.json", "dictionary.json", "ysdd_table.json")
    )


def help_text() -> str:
    return (
        "用法：/活字印刷 <文字>\n"
        "例：/活字印刷 我是电棍　/活字印刷 今天来点大家想看的东西\n"
        "也可以引用一条消息后发 /活字印刷，把那条消息用电棍原声念出来。\n"
        "会自动识别原声大碟（说的道理 / 大家好啊 / 我是电棍 / 米浴说的道理…），\n"
        f"其余按字拼电棍素材；英文字母和数字按电棍读法念。最多 {max_chars()} 字。"
    )


# ---------------- 素材加载 ----------------


def _read_wav_pcm(raw: bytes) -> bytes:
    with wave.open(io.BytesIO(raw), "rb") as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2 or w.getframerate() != RATE:
            raise OttoError(f"素材格式不对（需要 {RATE}Hz 单声道 16bit）")
        return w.readframes(w.getnframes())


class _Kit:
    def __init__(self, directory: str):
        self.dir = directory
        zip_path = os.path.join(directory, "kit.zip")
        if not os.path.isfile(zip_path):
            raise OttoError("活字印刷素材包 kit.zip 缺失")
        self._zip = zipfile.ZipFile(zip_path, "r")
        self._zip_names = set(self._zip.namelist())
        self.dictionary = self._json("dictionary.json")
        self.pinyin_table = self._json("pinyin_table.json")
        self.ysdd_table = self._json("ysdd_table.json")

        # 素材装在 kit.zip 里（tokens/xxx.wav、ysdd/y01.wav），减少仓库/部署文件数量
        self.token_names = {
            n[len("tokens/"):-4]
            for n in self._zip_names
            if n.startswith("tokens/") and n.endswith(".wav")
        }
        self.ysdd_names = {
            n[len("ysdd/"):-4]
            for n in self._zip_names
            if n.startswith("ysdd/") and n.endswith(".wav")
        }

        # 原声大碟：把触发词换算成拼音单元序列；按单元长度降序，匹配时最长优先
        # index: first_unit -> [(units_tuple, token_id, phrase), ...]
        self.ysdd_index: dict[str, list[tuple[tuple[str, ...], str, str]]] = {}
        for phrase, tid in self.ysdd_table.items():
            if tid not in self.ysdd_names:
                continue
            units = tuple(u for u in (self.unit(ch) for ch in phrase.lower()) if u)
            if not units:
                continue
            self.ysdd_index.setdefault(units[0], []).append((units, tid, phrase))
        for key in self.ysdd_index:
            self.ysdd_index[key].sort(key=lambda x: (-len(x[0]), x[2]))

        self._pcm: dict[tuple[str, str], bytes] = {}
        self._lock = threading.Lock()

    def _json(self, name: str) -> dict:
        path = os.path.join(self.dir, name)
        if not os.path.isfile(path):
            return {}
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)

    def unit(self, ch: str) -> str:
        """一个字符对应的拼音单元：汉字查表，ASCII 字母/数字用自身；标点空格返回空串。"""
        py = self.pinyin_table.get(ch)
        if py:
            return py
        if ch.isascii() and ch.isalnum():
            return ch.lower()
        return ""

    def pcm(self, kind: str, name: str) -> bytes:
        """读素材 PCM（带缓存）。kind: tokens / ysdd；缺素材回退 0.25s 静音。"""
        key = (kind, name)
        with self._lock:
            hit = self._pcm.get(key)
        if hit is not None:
            return hit
        names = self.token_names if kind == "tokens" else self.ysdd_names
        if name not in names:
            if name == SILENCE_TOKEN:
                data = b"\x00\x00" * int(RATE * 0.25)
                with self._lock:
                    self._pcm[key] = data
                return data
            return self.pcm("tokens", SILENCE_TOKEN)
        with self._lock:
            raw = self._zip.read(f"{kind}/{name}.wav")
        data = _read_wav_pcm(raw)
        with self._lock:
            self._pcm[key] = data
        return data

    def pieces(self, text: str) -> tuple[list[tuple[str, str]], int]:
        """文字 → [(kind, token_name), ...]；同时返回命中的原声大碟段数。"""
        stream: list[tuple[str, str]] = []
        for ch in text.lower():
            u = self.unit(ch)
            if u:
                stream.append((ch, u))
        out: list[tuple[str, str]] = []
        ysdd_hits = 0
        use_ysdd = ysdd_enabled()
        i = 0
        n = len(stream)
        while i < n:
            matched = False
            if use_ysdd:
                cands = self.ysdd_index.get(stream[i][1], ())
                for units, tid, _phrase in cands:
                    L = len(units)
                    if L <= n - i and all(stream[i + j][1] == units[j] for j in range(L)):
                        out.append(("ysdd", tid))
                        i += L
                        ysdd_hits += 1
                        matched = True
                        break
            if matched:
                continue
            ch = stream[i][0]
            if ch in self.dictionary:
                for word in self.dictionary[ch].split():
                    out.append(("tokens", word))
            elif ch in self.pinyin_table:
                out.append(("tokens", self.pinyin_table[ch]))
            else:
                # ASCII 字符不在词典里 / 生僻字：用静音补位
                out.append(("tokens", SILENCE_TOKEN))
            i += 1
        return out, ysdd_hits


_kit_lock = threading.Lock()
_kit_cache: dict[str, _Kit] = {}


def _kit() -> _Kit:
    directory = assets_dir()
    if not available():
        raise OttoError("活字印刷素材没装好（assets/otto 缺失）")
    with _kit_lock:
        kit = _kit_cache.get(directory)
        if kit is None:
            kit = _Kit(directory)
            _kit_cache[directory] = kit
        return kit


def _reset_cache_for_tests() -> None:
    with _kit_lock:
        _kit_cache.clear()


# ---------------- 合成 ----------------


def render(text: str) -> bytes:
    """文字 → 电棍活字印刷 WAV 字节（44.1kHz / 单声道 / 16bit PCM）。"""
    text = (text or "").strip()
    if not text:
        raise OttoError("没有要念的文字")
    limit = max_chars()
    if len(text) > limit:
        raise OttoError(f"太长了：{len(text)} 字，电棍活字印刷最多 {limit} 字")
    kit = _kit()
    pieces, ysdd_hits = kit.pieces(text)
    if not pieces:
        raise OttoError("没有可朗读的字（试试汉字、字母或数字）")
    chunks = [kit.pcm(kind, name) for kind, name in pieces]
    total = sum(len(c) for c in chunks)
    # 单声道 16bit：每秒 88200 字节；上限 120 秒
    if total > RATE * 2 * 120:
        raise OttoError("音频太长了（超过 120 秒），挑短一点的内容")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"".join(chunks))
    log.info(
        "[活字印刷] %d 字 -> %d 个素材（原声大碟命中 %d 段，%.1f 秒）",
        len(text), len(pieces), ysdd_hits, total / (RATE * 2),
    )
    return buf.getvalue()
