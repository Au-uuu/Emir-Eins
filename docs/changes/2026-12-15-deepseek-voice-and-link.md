# DeepSeek 语音（TTS + ASR）与服务端读链接

- 日期：2026-12-15
- 模块：`voice.py`（新增）、`persona.py`、`uploader.py`、`bot.py`
- 影响：新增 `/语音`（`/朗读`、`/说话`）；收到语音自动转写；私聊语音回语音；带链接消息启用 DeepSeek 服务端读链接

## 背景

DeepSeek 在 2026-11-13 开放了全套应用工具 API（联网搜索、读链接、文件解析、OCR、ASR、TTS），
2026-12-14 更新 V4.1-Flash-1214（Agent 能力增强，API 用法不变，模型名仍是 `deepseek-flash`）。
本次挑了两个对 QQ 群最好玩、改造成本也低的能力：

1. **说话 / 听懂话**：`/v1/tools/tts` + `/v1/tools/asr`；
2. **丢链接给它看**：Chat Completions 里声明 `deepseek_read_url` + `deepseek_web_search` 服务端工具。

## 语音（voice.py）

- TTS：`POST https://api.deepseek.com/v1/tools/tts`
  - JSON `{text, voice_id, format:"wav"}`；音色 `stella`（海星，女声，默认）/ `tide`（暗潮，男声）
  - 返回 24kHz / 16bit / 单声道 WAV；流式返回时 RIFF/data 长度是 `0xFFFFFFFF`，
    `normalize_wav()` 按实际字节数回填后再用（ASR 与 QQ 上传都需要）
- ASR：`POST https://api.deepseek.com/v1/tools/asr`
  - multipart `file` 字段，16bit PCM WAV 或 Ogg Opus，≤8 MiB、≤120 秒
  - 直接调用走 `asr()`；`asr_any()` 在格式被 400 拒绝时用 ffmpeg 转 16kHz 单声道 PCM WAV 重试
- 密钥复用 `QQ_BOT_TEXT_KEY`（可用 `QQ_BOT_VOICE_KEY` 覆盖）；地址默认 `https://api.deepseek.com`

### 发语音

- 指令：`/语音 [海星|暗潮] <文字>`，别名 `/朗读`、`/说话`
  - 开头单独一个音色名且后面还有文字时才当音色（`/语音 海星真可爱` 整句都读）
  - 引用一条消息后只发 `/语音`：朗读被引用内容（去掉平台 `[消息类型]` 等标记）
  - 默认最多 150 字（`QQ_BOT_TTS_MAX_CHARS`）、同一会话同一人 5 秒冷却、敏感词拒绝
- 发送链路：TTS wav → 临时文件 → 富媒体分片上传 `file_type=3` → `msg_type=7` 被动回复
  - `uploader.py` 新增 `FILE_TYPE_VOICE=3`、`upload_group_voice`、`upload_c2c_voice`
  - bot.py 的 `send_voice_bytes` 复用和图片相同的 `file_info` 缓存、TTL、过期重传自愈
  - 实测预上传接口接受 DeepSeek TTS 的 24kHz 单声道 WAV 作为语音（无需转 silk）
- 群聊 / 单聊都可用；失败时回文字提示，不静默。

### 听语音

- QQ 语音消息在原始 payload 的 `attachments[]` 里：`content_type=voice`，另带
  `voice_wav_url`（平台转好的 WAV）与 `asr_refer_text`（QQ 参考文本）
  - botpy 的 Attachment 对象不保留这两个字段 → 必须用 `get_raw(message)` 读原始 payload
- 单聊直接发语音 / 群里 @ 发语音（群@ 与群全量两个入口都接）：
  - 下载 `voice_wav_url` → DeepSeek ASR → 得到文字后正常走指令/人格链路
  - ASR 失败/未配置 → 退回 `asr_refer_text`；都没有才回「语音没听清，再说一遍？」
  - 群全量模式里没 @ 的语音只在上下文记 `[语音]` 占位，不花钱转写、不回复
- 私聊收到语音时，人格回复也尽量用语音回（`QQ_BOT_VOICE_REPLY=1` 默认开）：
  - 回复 ≤ 语音字数上限才转语音；TTS/上传/发送任一步失败自动退回文字
  - 群聊里人格回复保持文字（避免刷屏）

## 服务端读链接（persona.py / bot.py）

- 仅当消息或引用里有普通 `http(s)` 链接、且不是 B 站视频链接（B 站走原解析+抽帧）、
  未命中时效搜索、非 proactive 时启用
- `persona.generate(..., read_links=True)` → Chat Completions 请求带：
  ```json
  "tools": [
    {"type": "deepseek_web_search", "name": "deepseek_web_search"},
    {"type": "deepseek_read_url", "name": "deepseek_read_url"}
  ]
  ```
  - 实测只声明 `read_url` 模型不一定会调用；两个一起声明才会稳定触发服务端抓取
  - 抓取和搜索在 DeepSeek 服务端完成，客户端只收最终正文；`usage.server_tool_use`
    会出现在日志（`tools(search=0,fetch=1,image=0)`）
- 仅 DeepSeek 官方端点 + `deepseek-flash` 生效（`persona.link_read_enabled()`）；
  `QQ_BOT_LINK_READ=0` 可关闭；其它厂商不会收到不认识的 `tools` 字段
- 注意：历史里只保存正文，不会回传 `server_tool_calls`/`signature`，所以之前读过的网页
  不会跨轮保留；跨轮需要重新带链接或等后续改造

## 配置

```ini
# 语音（默认开启，密钥复用 QQ_BOT_TEXT_KEY）
QQ_BOT_VOICE=1
QQ_BOT_VOICE_REPLY=1
# QQ_BOT_VOICE_KEY=
# QQ_BOT_VOICE_URL=https://api.deepseek.com
QQ_BOT_TTS_VOICE=stella
QQ_BOT_TTS_MAX_CHARS=150
QQ_BOT_VOICE_TIMEOUT=60
QQ_BOT_VOICE_COOLDOWN=5

# 读链接（默认开启，仅 DeepSeek 官方端点 + deepseek-flash）
# QQ_BOT_LINK_READ=1
```

## 测试

`_test_voice.py` 覆盖：

- 音色/参数拆分、WAV 头回填、TTS/ASR 请求参数与解析（mock 网络）、ASR 400 分类；
- 语音附件提取（raw payload）、ASR 成功/失败退回 QQ 参考文本/无兜底；
- 上传器语音扩展名校验；
- `/语音`、`/朗读` 指令接线（群/私聊上传 + msg_type=7）、空参数、超长、敏感词、
  TTS 失败、上传失败、引用消息朗读；
- `persona` 读链接开关与 `tools` 注入、普通请求不带 `tools`；
- 单聊/群@ 收到语音后转写并调用人格链路；
- 帮助与别名。

本地还回归了 `_test_persona.py`、`_test_cuotu.py`、`_test_group_context.py`、
`_test_reply_policy.py`、`_test_commands.py`、`_test_random_reply.py`、`_test_help_image.py`。

## 后续可玩

- 语音消息 + `/语音` 的角色化语气、开场白音效等；
- 图片/PDF OCR（`/v1/tools/ocr`）：引用截图或文档时提取文字再总结；
- 把读链接升级为深度思考搜索（thinking enabled + `deepseek_web_search`），做 `/查` 带来源的
  深度调研；或让历史回传 `server_tool_calls` 记住读过的网页。
