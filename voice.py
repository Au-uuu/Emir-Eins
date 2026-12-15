"""
DeepSeek 语音能力：听懂语音（ASR）+ 说话（TTS）。

官方接口（2026-11-13 全家桶工具 API，2026-12-14 V4.1-Flash-1214 同款）：
  POST {base}/v1/tools/asr  multipart 上传 WAV/Ogg Opus，≤8 MiB、≤120 秒，返回文字
  POST {base}/v1/tools/tts  JSON 发送文本，直接返回 WAV（24kHz / 16bit / 单声道）

配置（都走惰性读取，bot.py 的 load_dotenv() 在 import 之后才执行）：
  QQ_BOT_VOICE=1                 总开关
  QQ_BOT_VOICE_REPLY=1           私聊收到语音时，人格回复也尽量用语音回
  QQ_BOT_VOICE_KEY=sk-...        留空复用 QQ_BOT_TEXT_KEY / QQ_BOT_QWEN_KEY
  QQ_BOT_VOICE_URL=...           默认 https://api.deepseek.com
  QQ_BOT_TTS_VOICE=stella        默认音色：stella（海星，女声）/ tide（暗潮，男声）
  QQ_BOT_TTS_MAX_CHARS=150       单条语音最多字数（QQ 语音条太长体验差）
  QQ_BOT_VOICE_TIMEOUT=60        单次 TTS/ASR 请求超时（秒）

职责边界：本模块只做「文字 ↔ 音频」和音频编解码，不碰 QQ 消息收发；
发语音在 bot.py 里走富媒体上传（file_type=3），收语音在 bot.py 里取附件。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import struct
import subprocess
import tempfile
import urllib.error
import urllib.request
import uuid

log = logging.getLogger("qqbot.voice")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_BASE = "https://api.deepseek.com"
MAX_ASR_BYTES = 8 * 1024 * 1024
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) QQBot/1.0"
_OFF = {"0", "false", "off", "no", "none"}


class VoiceError(RuntimeError):
    """语音接口失败（网络、限额、内容审核等）。"""


class VoiceFormatError(VoiceError):
    """ASR 拒绝了音频格式（HTTP 400），可尝试转码后重试。"""


# ---------------- 配置（惰性读取） ----------------


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name, default) or "").strip()


def _flag(name: str, default: bool = True) -> bool:
    raw = _env(name)
    if not raw:
        return default
    return raw.lower() not in _OFF


def enabled() -> bool:
    return _flag("QQ_BOT_VOICE", True)


def auto_reply() -> bool:
    """私聊收到语音时，是否让回复也走语音（失败自动退回文字）。"""
    return enabled() and _flag("QQ_BOT_VOICE_REPLY", True)


def key() -> str:
    return _env("QQ_BOT_VOICE_KEY") or _env("QQ_BOT_TEXT_KEY") or _env("QQ_BOT_QWEN_KEY")


def available() -> bool:
    return enabled() and bool(key())


def base_url() -> str:
    return (_env("QQ_BOT_VOICE_URL") or DEFAULT_BASE).rstrip("/")


def timeout() -> float:
    try:
        return float(_env("QQ_BOT_VOICE_TIMEOUT") or 60)
    except ValueError:
        return 60.0


def max_chars() -> int:
    try:
        value = int(_env("QQ_BOT_TTS_MAX_CHARS") or 150)
    except ValueError:
        value = 150
    return max(10, min(500, value))


VOICE_ALIASES = {
    "stella": "stella",
    "海星": "stella",
    "女": "stella",
    "女声": "stella",
    "tide": "tide",
    "暗潮": "tide",
    "男": "tide",
    "男声": "tide",
}


def normalize_voice(value: str) -> str:
    """把音色别名归一成 API 的 voice_id；认不出返回空串。"""
    return VOICE_ALIASES.get((value or "").strip().lower(), "")


def tts_voice() -> str:
    return normalize_voice(_env("QQ_BOT_TTS_VOICE")) or "stella"


def split_args(arg: str, default: str | None = None) -> tuple[str, str]:
    """/语音 参数拆成 (voice_id, 要读的文字)。

    开头是音色名且后面还有文字时当音色（如 `/语音 暗潮 你好`）；
    否则整句都算文字，用默认音色（`/语音 海星真可爱` 不会被吃掉开头）。
    """
    text = (arg or "").strip()
    parts = text.split(None, 1)
    if len(parts) == 2:
        vid = normalize_voice(parts[0])
        if vid:
            return vid, parts[1].strip()
    return default or tts_voice(), text


def clean_text(text: str) -> str:
    """朗读前整理：折叠空白/换行，去掉多余的空白。"""
    return re.sub(r"\s+", " ", (text or "").strip())


_TTS_TAG_RE = re.compile(r"【[^【】]{1,12}】")
_TTS_MARKUP_RE = re.compile(r"[*_`#>]+")


def prepare_speech(text: str) -> str:
    """朗读前清理人设标签/轻量 Markdown。

    实测 TTS 会把「【注视】」念成「注视」（ASR 回听像「住室」），自动语音回复
    里必须把【标签】去掉；如果整句只有标签，则退回原文，交给调用方决定。
    """
    raw = clean_text(text)
    s = _TTS_TAG_RE.sub("", raw)
    s = _TTS_MARKUP_RE.sub("", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s or raw


def help_text() -> str:
    return (
        "用法：/语音 [海星|暗潮] <要读的文字>\n"
        "例：/语音 早上好呀　/语音 暗潮 该起床了\n"
        "也可以引用一条消息后发 /语音，把那条消息念出来。\n"
        f"音色：海星（女声，默认）/ 暗潮（男声）；最多 {max_chars()} 字。"
    )


# ---------------- 音频工具 ----------------


def normalize_wav(data: bytes) -> bytes:
    """
    修正 WAV 头里的 RIFF/data 长度。

    DeepSeek TTS 边合成边返回，头里 chunk 长度是占位值 0xFFFFFFFF；
    ASR 和 QQ 上传都更喜欢真实长度，这里按实际字节数回填。
    """
    if len(data) < 16 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return data
    b = bytearray(data)
    idx = b.find(b"data", 12)
    if idx <= 0 or idx + 8 > len(b):
        return data
    struct.pack_into("<I", b, 4, len(b) - 8)
    struct.pack_into("<I", b, idx + 4, len(b) - idx - 8)
    return bytes(b)


def _error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        raw = exc.read().decode("utf-8", "replace")[:500]
    except Exception:  # noqa: BLE001
        return str(exc)
    try:
        body = json.loads(raw)
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or raw)
        if err:
            return str(err)
    except Exception:  # noqa: BLE001
        pass
    return raw


# ---------------- TTS ----------------


def tts(text: str, voice_id: str | None = None, req_timeout: float | None = None) -> bytes:
    """整段合成：文字 → WAV 字节（24kHz / 16bit / 单声道）。"""
    text = clean_text(text)
    if not text:
        raise VoiceError("没有要朗读的文字")
    k = key()
    if not k:
        raise VoiceError("未配置语音 API Key")
    vid = normalize_voice(voice_id or "") or tts_voice()
    body = json.dumps(
        {"text": text, "voice_id": vid, "format": "wav"}, ensure_ascii=False
    ).encode("utf-8")
    req = urllib.request.Request(
        base_url() + "/v1/tools/tts",
        data=body,
        headers={
            "Authorization": f"Bearer {k}",
            "Content-Type": "application/json",
            "User-Agent": _UA,
        },
        method="POST",
    )
    started = req_timeout or timeout()
    try:
        with urllib.request.urlopen(req, timeout=started) as resp:
            data = resp.read()
    except urllib.error.HTTPError as exc:
        detail = _error_detail(exc)
        raise VoiceError(f"TTS HTTP {exc.code}: {detail[:160]}") from exc
    except Exception as exc:  # noqa: BLE001
        raise VoiceError(f"TTS 请求失败: {exc}") from exc
    if not data or data[:4] != b"RIFF":
        raise VoiceError("TTS 返回的不是 WAV 音频")
    return normalize_wav(data)


# ---------------- ASR ----------------


def _multipart(field: str, filename: str, data: bytes,
               content_type: str = "audio/wav") -> tuple[str, bytes]:
    boundary = "----qqbotvoice" + uuid.uuid4().hex
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return boundary, head + data + tail


def asr(wav: bytes, filename: str = "voice.wav",
        req_timeout: float | None = None) -> str:
    """一次整段识别：WAV/Ogg Opus 字节 → 文字（可能是空串）。"""
    if not wav:
        raise VoiceError("空音频")
    if len(wav) > MAX_ASR_BYTES:
        raise VoiceError("音频超过 8 MiB，ASR 不收")
    k = key()
    if not k:
        raise VoiceError("未配置语音 API Key")
    boundary, body = _multipart("file", filename, wav)
    req = urllib.request.Request(
        base_url() + "/v1/tools/asr",
        data=body,
        headers={
            "Authorization": f"Bearer {k}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "User-Agent": _UA,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=req_timeout or timeout()) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = _error_detail(exc)
        if exc.code == 400:
            raise VoiceFormatError(f"ASR 不接受该音频：{detail[:160]}") from exc
        raise VoiceError(f"ASR HTTP {exc.code}: {detail[:160]}") from exc
    except Exception as exc:  # noqa: BLE001
        raise VoiceError(f"ASR 请求失败: {exc}") from exc
    try:
        data = json.loads(raw)
    except Exception as exc:  # noqa: BLE001
        raise VoiceError(f"ASR 返回无法解析：{raw[:120]}") from exc
    return str(data.get("text") or "").strip()


def _ffmpeg_to_wav(data: bytes, ext: str = ".wav") -> bytes:
    """用 ffmpeg 转成 16kHz 单声道 16bit PCM WAV（ASR 最稳的输入）。"""
    exe = shutil.which("ffmpeg")
    if not exe:
        raise VoiceError("音频转码需要 ffmpeg，但系统里没有")
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "in" + ext)
        dst = os.path.join(td, "out.wav")
        with open(src, "wb") as fh:
            fh.write(data)
        proc = subprocess.run(
            [
                exe, "-y", "-loglevel", "error", "-i", src,
                "-ac", "1", "-ar", "16000", "-sample_fmt", "s16",
                "-f", "wav", dst,
            ],
            capture_output=True,
            timeout=60,
        )
        if proc.returncode != 0 or not os.path.exists(dst):
            raise VoiceError(
                "ffmpeg 转码失败：" + proc.stderr.decode("utf-8", "replace")[:120]
            )
        with open(dst, "rb") as fh:
            return fh.read()


def asr_any(data: bytes, filename: str = "voice.wav",
            req_timeout: float | None = None) -> str:
    """识别任意音频：能直接喂 ASR 就直接喂，格式被拒再用 ffmpeg 转 WAV 重试。"""
    if data[:4] == b"RIFF":
        try:
            return asr(data, filename, req_timeout)
        except VoiceFormatError as exc:
            log.info("[语音] ASR 直接识别被拒，尝试 ffmpeg 转码重试：%s", exc)
            fixed = _ffmpeg_to_wav(data)
            return asr(fixed, "voice.wav", req_timeout)
    # 不是 RIFF：可能是 SILK/Ogg 等，先转码再说
    fixed = _ffmpeg_to_wav(data)
    return asr(fixed, "voice.wav", req_timeout)


def download_audio(url: str, req_timeout: float = 20.0) -> bytes:
    """下载 QQ 给的语音 WAV（voice_wav_url）。超过 8 MiB 直接放弃。"""
    if not url:
        raise VoiceError("缺少语音地址")
    req = urllib.request.Request(url, headers={"User-Agent": _UA})
    try:
        with urllib.request.urlopen(req, timeout=req_timeout) as resp:
            data = resp.read(MAX_ASR_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise VoiceError(f"下载语音 HTTP {exc.code}") from exc
    except Exception as exc:  # noqa: BLE001
        raise VoiceError(f"下载语音失败: {exc}") from exc
    if len(data) > MAX_ASR_BYTES:
        raise VoiceError("语音太长（超过 8 MiB）")
    return data
