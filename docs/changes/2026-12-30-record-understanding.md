# 修复 bot 看不懂合并转发聊天记录

- 日期：2026-12-30
- 模块：`bot.py`、`persona.py`、`group_context.py`、新增 `_test_record_understanding.py`
- 影响：私聊/群聊 @ 收到的合并转发聊天记录

## 线上现象（2026-12-30 16:58~16:59 单聊）

1. 16:58:39 用户发来一份 798 字的合并转发聊天记录；压缩成 144 字后送模型，但模型调用出现
   `out=352 reasoning=352`、正文为空（思考模式偶发只思考不出正文），bot 静默。
2. 空回复分支直接 `return`，这份记录没有写进 `chat.db`；紧接着 16:59:21 用户问
   「这条聊天记录里是啥？」，历史里根本没有记录，模型只好把最近几轮对话当成「记录」来总结，答非所问。
3. 同一轮记录还误触发了两步式联网搜索（把整份记录当检索词，耗时 2.1s 并注入无关结果）。
4. 记录图片在压缩后只剩 `[图片]` 占位，视觉模型完全看不到记录里的图。
5. 群里转发的记录存在群聊上下文时先被 `_loggable_content` 按 300 字截断，附件 URL 占满额度，
   且渲染时统一按 200 字截断。

## 改动

### persona.py

- `_request_sync` 新增 `thinking_override`：显式 `disabled` 时强制关闭思考且不带 `reasoning_effort`。
- 空正文与错误区分：HTTP 错/内容安全拦截返回 `None`；调用成功但正文为空返回 `""`。
- `_request_with_retry`：当思考模式（`reasoning` 有值）返回 `""` 时，记录 warning 并关闭思考
  （`reasoning=None` + `thinking_override="disabled"`）重试一次；失败/`None` 不重试。

### bot.py

- 新增 `is_chat_record_content()`（首行 `[xxx聊天记录]`）、`_RECORD_IMAGE_URL_RE`（记录里 `类型:图片/动图 ... URL:`）。
- 新增 `RECORD_UNDERSTANDING_NOTE`：主模型输入开头说明这是别人转发的聊天记录，不是与机器人的对话。
- `collect_vision_images(message, meta, record_text=...)`：
  - 记录原文里的图片附件 URL 取前 `VISION_MAX_IMAGES`（3）张，附在 `meta["record_images"]` /
    `meta["record_images_total"]`，交给 `persona.describe`；记录里的 GIF 只取首帧。
  - 带图消息仍走原有链路；普通文本不会触发记录图片提取。
  - `vision_media_note` 为记录图片生成专属【媒体说明】（共 N 张附前 M 张 / 有 N 张）。
- 聊天记录不触发：联网搜索 `search_should`、DeepSeek 读链接、企鹅物流掉率、敌人档案、干员数值、
  干员语音/档案、本地知识库、梗库（记录里零散词不再带偏）。
- 空回复/冷却跳过的被动词消息一律 `append_chat(scope, content, None)` 保留上下文；主动接话不记。
- `quoted_content()`：嵌套内容逐块 `compact_record_content()` 后再抹剩余 URL，避免附件行占满 1200 字预算。
- 群聊缓冲 `group_ctx.remember` 对聊天记录用 `_context_content()`：压缩附件行后最多 500 字
  （普通消息仍走 `_loggable_content`）。

### group_context.py

- 渲染群聊背景时，聊天记录行截断上限为 400 字（`MAX_RECORD_LINE_CHARS`），普通消息仍 200 字。

## 测试

新增 `_test_record_understanding.py`：

1. 记录识别、`_context_content` 压缩/500 字上限、引用聊天记录先压缩附件行再截断（保留结尾正文）
2. 记录图片提取最多 3 张、URL 顺序、meta 总数、媒体说明文案
3. `persona_reply` 记录链路：2 张记录图交给描述、模型输入含【聊天记录】/视觉描述/压缩正文/占位且无 URL、
   不触发联网与本地资料/梗库、回复与记忆写入正常
4. 空回复与冷却跳过时用户记录仍记入上下文；冷却内不调用模型不回复
5. `_request_with_retry` 空正文关闭思考重试一次、`None` 不重试
6. `_request_sync` 的 thinking/effort 负载与空正文返回 `""`
7. 群聊上下文记录行 400 字 / 普通消息 200 字

本地全套 `_test_*.py` 0 失败；服务器部署后复跑并做线上生成验证。
