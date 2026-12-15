# -*- coding: utf-8 -*-
"""
构建电棍活字印刷素材（assets/otto/）。

数据来源：DSP-8192/HuoZiYinShua（sources/、ysddSources/、dictionary.json、ysddTable.json）。
原来素材混着 16/24bit、单/双声道、44.1k/48k，这里统一转成 44.1kHz / 单声道 / 16bit PCM WAV，
运行时只用标准库 wave 拼接，不需要 soundfile / numpy / pypinyin。

用法（需要 ffmpeg；生成 pinyin_table.json 需要 pip install pypinyin）：
    python tools/build_otto_assets.py --src <HuoZiYinShua 仓库目录>
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import wave
import zipfile

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RATE = 44100
SILENCE_TOKEN = "_"


def run_ffmpeg(ffmpeg: str, src: str, dst: str) -> None:
    proc = subprocess.run(
        [
            ffmpeg, "-y", "-loglevel", "error", "-i", src,
            "-ac", "1", "-ar", str(RATE), "-sample_fmt", "s16",
            "-map_metadata", "-1", dst,
        ],
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"ffmpeg 转码失败：{os.path.basename(src)}: "
            + proc.stderr.decode("utf-8", "replace")[:200]
        )


def make_silence(path: str, seconds: float = 0.25) -> None:
    frames = int(RATE * seconds)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(b"\x00\x00" * frames)


def build_pinyin_table() -> dict[str, str]:
    from pypinyin import lazy_pinyin  # 仅构建时需要

    table: dict[str, str] = {}
    # CJK 扩展 A + 基本区；按单字取默认读音（不依赖词组，和前端 js-pinyin 的做法一致）
    for lo, hi in ((0x3400, 0x4DC0), (0x4E00, 0xA000)):
        for cp in range(lo, hi):
            ch = chr(cp)
            py = lazy_pinyin(ch)
            if py and py[0] and py[0] != ch:
                table[ch] = py[0].lower()
    return table


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="HuoZiYinShua 仓库目录")
    ap.add_argument("--out", default=os.path.join(BASE_DIR, "assets", "otto"))
    ap.add_argument("--ffmpeg", default=os.environ.get("QQ_BOT_FFMPEG", "ffmpeg"))
    args = ap.parse_args()

    src = os.path.abspath(args.src)
    out = os.path.abspath(args.out)
    tok_src = os.path.join(src, "sources")
    ysdd_src = os.path.join(src, "ysddSources")
    if not os.path.isdir(tok_src):
        print(f"找不到 sources 目录：{tok_src}")
        return 1
    os.makedirs(out, exist_ok=True)
    # 清理旧版散装目录（现在素材统一打进 kit.zip）
    for old_dir in ("tokens", "ysdd"):
        p = os.path.join(out, old_dir)
        if os.path.isdir(p):
            shutil.rmtree(p)

    with tempfile.TemporaryDirectory() as td:
        tok_out = os.path.join(td, "tokens")
        ysdd_out = os.path.join(td, "ysdd")
        os.makedirs(tok_out)
        os.makedirs(ysdd_out)

        # 1) 单字拼音素材
        tokens = 0
        for name in sorted(os.listdir(tok_src)):
            if not name.lower().endswith(".wav"):
                continue
            stem = os.path.splitext(name)[0]
            if not stem.isascii():
                print("跳过非 ASCII 文件名：", name)
                continue
            run_ffmpeg(args.ffmpeg, os.path.join(tok_src, name),
                       os.path.join(tok_out, stem.lower() + ".wav"))
            tokens += 1
        if not os.path.exists(os.path.join(tok_out, SILENCE_TOKEN + ".wav")):
            make_silence(os.path.join(tok_out, SILENCE_TOKEN + ".wav"))
        print(f"单字拼音素材：{tokens} 个 + 静音占位")

        # 2) 原声大碟：中文文件名统一改成编号，映射写进 ysdd_table.json
        table_src = json.load(open(os.path.join(src, "ysddTable.json"), encoding="utf-8"))
        uniq = sorted(set(table_src.values()))
        name_to_id: dict[str, str] = {}
        ysdd_n = 0
        for idx, old in enumerate(uniq, 1):
            path = os.path.join(ysdd_src, old + ".wav")
            if not os.path.exists(path):
                print("缺少原声素材：", old)
                continue
            tid = f"y{idx:02d}"
            name_to_id[old] = tid
            run_ffmpeg(args.ffmpeg, path, os.path.join(ysdd_out, tid + ".wav"))
            ysdd_n += 1
        ysdd_table = {}
        for phrase, old in table_src.items():
            tid = name_to_id.get(old)
            if tid:
                ysdd_table[phrase.strip().lower()] = tid
        with open(os.path.join(out, "ysdd_table.json"), "w", encoding="utf-8") as fh:
            json.dump(ysdd_table, fh, ensure_ascii=False, indent=1, sort_keys=True)
        print(f"原声大碟：{ysdd_n} 段 / {len(ysdd_table)} 个触发词")

        # 3) 打包成 kit.zip（tokens/xxx.wav、ysdd/y01.wav）+ 词典/拼音表放外面
        zip_path = os.path.join(out, "kit.zip")
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for kind, src_dir in (("tokens", tok_out), ("ysdd", ysdd_out)):
                for fn in sorted(os.listdir(src_dir)):
                    if fn.lower().endswith(".wav"):
                        zf.write(os.path.join(src_dir, fn), f"{kind}/{fn}")
        print(f"素材包：{os.path.basename(zip_path)}（{os.path.getsize(zip_path) / 1048576:.1f} MB）")

    # 4) 英文字母/数字的读法词典 + 汉字拼音表
    shutil.copyfile(os.path.join(src, "dictionary.json"), os.path.join(out, "dictionary.json"))
    table_path = os.path.join(out, "pinyin_table.json")
    try:
        pinyin_table = build_pinyin_table()
        with open(table_path, "w", encoding="utf-8") as fh:
            json.dump(pinyin_table, fh, ensure_ascii=False, separators=(",", ":"))
        print(f"汉字拼音表：{len(pinyin_table)} 字")
    except ImportError:
        if os.path.exists(table_path):
            print("未安装 pypinyin，保留已有的 pinyin_table.json")
        else:
            print("缺少 pypinyin，无法生成 pinyin_table.json：pip install pypinyin")
            return 2
    print("完成 ->", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
