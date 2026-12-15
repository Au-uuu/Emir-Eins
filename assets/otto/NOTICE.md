# 电棍 OTTO 活字印刷语音素材

- 来源：`DSP-8192/HuoZiYinShua`（<https://github.com/DSP-8192/HuoZiYinShua>）的
  `sources/`、`ysddSources/`、`dictionary.json`、`ysddTable.json`
- 参考实现：`hua-zhi-wan/otto-hzys`（MIT，<https://github.com/hua-zhi-wan/otto-hzys>）、
  `XKaguya/zhenxun_otto_hzys_plugin`
- 本目录改动：
  - 原始素材统一转成 44.1kHz / 单声道 / 16bit PCM WAV，打包在 `kit.zip` 里
    （`tokens/<拼音>.wav`、`ysdd/y01…y28.wav`；单文件打包是为了少产生几百个部署文件）；
  - 原声大碟文件名改成编号 `y01…y28`，触发词与原文件的映射见 `ysdd_table.json`；
  - `pinyin_table.json` 由 `pypinyin` 生成（单字默认读音）；`_.wav` 为 0.25 秒静音占位。
  - 生成脚本：`tools/build_otto_assets.py`。
- 原项目未声明开源协议；这里仅用于个人 QQ 群的整活/非商用场景。
  如介意请删除本目录（`/活字印刷` 会自动提示素材没装好，不影响其他功能）。
