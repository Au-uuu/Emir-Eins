# 合并转发聊天记录被敏感词误杀（URL 里的 gcd）修复

- 日期：2026-12-19
- 模块：`sensitive.py`、`bot.py`
- 影响：私聊/群聊收到带附件的合并转发聊天记录时不再被随机 URL 误静默；模型上下文与日志不再塞几万字附件元数据

## 现象（2026-12-19 21:56 私聊）

用户私聊发了一份合并转发聊天记录：

- 顶层两条：消息 1 文本「我的究极操操操帝国完成了」，消息 2 是嵌套群聊记录；
- 展开共 92 条、89 个附件（82 张图片 + 7 张动图），平台文本约 33KB；
- 机器人完全静默，`bot.log` 只有 `[人格] 命中敏感词，已静默`。

## 根因

- 平台把每张图展开成一行 `[附件N] 类型/文件名/尺寸/大小/URL:https://multimedia.nt.qq.com.cn/...`；
- `sensitive.filter.hit(content)` 先把全文归一化（去掉 `- _ / . +` 等分隔符），
  词表里有 `gcd`（3 字母缩写）等短 ASCII 词，QQ 图片 URL 的 base64 `fileid` 随机串里
  恰好出现 `gcd`，整条消息被当成敏感内容静默；
- 实测日志命中行：第 20、26 行的两个附件 URL；正文「操操操」本身不在词表。

## 改动

1. `sensitive.py`
   - 新增 `sanitize(text)`：匹配前剔除 `http(s)://...` URL 和 `[附件N] ...` 元数据行；
   - `WordFilter.hit()` 改为 `normalize(sanitize(text))`；正常正文里的敏感词仍命中，
     裸 `gcd` 仍命中，URL 里的随机字母不再误杀（模型输出里的链接同样受益）。
2. `bot.py`
   - 新增 `compact_record_content(text)`：把 `[附件N] ...` 行压成
     `[图片]` / `[动图]` / `[视频]` / `[文件]` / `[附件]`，保留消息正文与结构；
   - `persona_reply` 通过敏感词检查后，先把合并记录压成占位再进模型与 `chat.db`；
   - `_loggable_content` 对 >400 字内容先压缩再截断到 300 字（附「共 N 字」），
     避免一次日志刷 33KB 的随机 URL。

## 测试

新增 `_test_record_filter.py`：

- 附件行/普通 URL 里的 `gcd` 不命中，裸 `gcd` 与正常敏感词仍命中，正文敏感词 + URL 仍命中；
- 合并记录压缩：保留正文、图片/动图占位、去掉文件名与 URL；
- `_loggable_content` 长记录截断、绑定命令脱敏、短文本不变；
- `persona_reply` 带 `gcd` URL 的聊天记录不再静默：模型收到压缩内容、回复正常、记忆存压缩版。

`_test_persona.py` / `_test_chat_polish.py` / `_test_meme.py` 回归通过。
