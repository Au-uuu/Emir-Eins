# 功能自查与人格聊天细节优化

- 日期：2026-12-15
- 模块：`chat_store.py`、`bot.py`、`voice.py`、`persona.py`、`websearch.py`、`persona/依蜜尔爱因.md`
- 影响：长期记忆摘要真正生效、时间感知、未知指令纠错、语音回复不再念标签、搜索兜底、日志/文档修正

## 自查发现的问题与改动

### 1. 长期记忆摘要几乎从未触发（真 bug）

线上 `chat.db` 的 `summaries` 表**是空的**：原逻辑只在 60 分钟内存活窗口内攒够
`summary_every(50)` 条「最近 20 条以外」的消息才摘要。普通聊天很难达到，过期消息却在
写入 `messages` 时被 TTL 直接物理删除，结果就是「一小时前的对话全忘，摘要一条没有」。

修法（`chat_store.py`）：

- 写入时不再按 TTL 直接删消息，只按 `max_messages` 裁剪；`history()` 仍然按 TTL 过滤，
  **过期消息不会进上下文**；
- 摘要候选 = 尚未摘要、且不在「最近 N 条未过期原文」里的消息；过期消息即使落在最后 N 条也
  进摘要（因为再也不会进上下文了）；
- 触发条件二选一：攒够 `summary_every` 条 **或** 已有消息过期；
- `set_summary` 写成功后再物理清理「已摘要且已过期」的行；
- `bot.persona_reply` 回复前先 `ensure_summary()`：有到期/过期旧对话就先同步补摘要，
  本轮就能用上长期记忆；`append_chat` 后台摘要保留。

### 2. 人格时间感知（保持依蜜尔爱因味）

- 本轮输入开头注入 `【当前时间】2026-12-15 周二 19:40（北京时间）。`
- 时间放**本轮用户输入**而不是 history 开头的 system，避免每分钟变化打断 DeepSeek 前缀缓存；
- 实测人设会自然按汉字二十四小时制回答「现在是一九四〇时」。

### 3. 未知斜杠指令不再胡诌

- 用户打错指令（线上出现 `/语言 原神nb`、部署前 `/活字印刷`）会落到 persona 链路；
- 现在输入以 `/` 开头且不是已知指令时，注入提示：对照【自身功能速查】找字形/读音相近的
  正确指令（如 `/语言 → /语音`），确实没有就说没有，别编造不存在的功能。

### 4. 语音回复/朗读去掉人设标签

- 实测 TTS 会把 `【注视】` 念成「注视」（ASR 回听像「住室」）；
- `voice.prepare_speech()` 在朗读前去掉 `【…】` 标签与轻量 Markdown 标记；只有标签时退回原文；
- `/语音` 指令和私聊收到语音后的自动语音回复都走这套清理。

### 5. 联网搜索失败兜底（DeepSeek 服务端深度搜索）

- 两步式 Qwen 搜索偶尔 HTTP 400（Dirty query / 脏话/敏感词查询常见，日志里「好鸡巴冷」
  就 400 过）；之前直接放弃；
- 现在搜索返回空且 `persona.link_read_enabled()`（官方端点 + deepseek-flash）时：
  设置 `read_links=True`，带 `deepseek_web_search + deepseek_read_url` 服务端工具，
  并注入当前日期与「先搜索再回答、别把旧活动当最新」提示；
- 实测兜底约 12.6s（在 25s 超时内），只走兜底路径；正常路径仍是 ~4s 的两步式。
- 顺手修复 `websearch.py` 里被写坏的 `[??]` 日志占位（无法定位问题）和 return 后的死代码。

### 6. 其它

- `persona.py` 模型日志的 `reasoning` 字段补充读取 DeepSeek 官方
  `completion_tokens_details.reasoning_tokens`（之前只读 OpenCode 字段，官方 API 一直显示 0）；
- `Cooldown` 字典加 2048 上限清理，防长期运行泄漏；
- `persona/依蜜尔爱因.md`：GIF 说明「首/中/尾三帧」→「默认 5 帧（含开头结尾）」，
  模型名注释更新为 `deepseek-flash` / V4.1-Flash-1214；
- README 删除重复的拆条说明、更新长期记忆摘要描述；`ENV-AND-PITFALLS.md` 更新配置表；
- `_test_persona.py` 显式钉住 `QQ_BOT_CHAT_MEMORY=100`、`QQ_BOT_TAGGER=1`，修复服务器上被
  线上 `.env` 泄漏导致的 2 个假失败。

## 测试

- 新增 `_test_chat_polish.py`：朗读去标签、北京时间格式、Cooldown 清理、时间/未知指令/
  搜索兜底注入、`/语音` 去标签、reasoning_tokens 日志；
- `_test_summary.py` 新增「过期消息自动进摘要 / 摘要后清理 / ensure_summary」用例；
- `_test_persona.py` TTL 用例更新为「过期消息保留待摘要，摘要后清理」；
- 本地全套 `_test_*.py` 通过；服务器上新测试与 `_test_summary.py` 等通过。
