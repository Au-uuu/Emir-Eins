# DeepSeek 图片搜索：`/搜图` 与 `/以图搜图`

- 日期：2026-12-28
- 模块：`imgsearch.py`（新增）、`bot.py`、`.env.example`、`README.md`、`docs/ENV-AND-PITFALLS.md`
- 影响：新增 `/搜图`（别名 `/搜图片`）与 `/以图搜图`（别名 `/搜同款`、`/搜相似`）

## 背景

DeepSeek 2026-12-25 更新：Search API 支持图片搜索（`POST /v1/tools/search`）：

- `type=text_to_image`：以文搜图；必填 `query`、`count`（1~50）
- `type=image_to_image`：以图搜图；`image.base64` 或 `image.url`，`query` 可选，`region` 可指定裁剪区域
- 返回 `image.url` / `image.thumbnail_url`（7 天临时外链，可能为 null）与 `image.originurl`、
  标题/来源页 `url`/站点/摘要/时间等
- 计费 5 元/1000 次成功请求（仅 HTTP 200 且 results 非空计费）；100 QPS；命中审核返回 400 Content Exists Risk
- 实测 `text_to_image`/`image_to_image` 均 <1s；结果图（WebP）可取回并归一化

（12-14 的 V4.1-Flash-1214 和 11-13 的语音/TTS/ASR/读链接此前已接入，本次是搜索侧更新。）

## 实现

### imgsearch.py

- 惰性配置：`QQ_BOT_IMGSEARCH=1`、复用 `QQ_BOT_TEXT_KEY`（可 `QQ_BOT_IMGSEARCH_KEY` 覆盖）；
  URL 默认 `https://api.deepseek.com/v1/tools/search`、超时 30s
- `search_images(query, count)`：`text_to_image`；`search_similar(image_bytes, query, count)`：`image_to_image`（base64 不带 data 前缀，query 为空则不传）
- 408/429/5xx 重试一次；4xx 不重试；`Content Exists Risk` 转中文提示
- `result_image_url()`：临时 `image.url` → `thumbnail_url` → `originurl`；`format_sources()`：编号 + 标题（站点）+ 来源页链接
- 结果条数 `COUNT=4`（1~8）、最多发图 `SEND=3`
- 短专有名词自动补作品上下文（`enrich_query` / `search_images_auto`）：实测只搜「樱羽艾玛」图片结果全跑偏（土耳其剧集/公众号文章等），
  但文本搜索首条正好是《樱羽艾玛》百科且提到《魔法少女的魔女审判》；此时自动扩成「樱羽艾玛 立绘 魔法少女的魔女审判」再搜图，第 1 条命中 Danbooru 的 sakuraba ema
  - 仅在 query 为 2~8 个纯汉字、文本搜索首条标题与 query 完全相同、摘要/标题含《作品名》时触发，其余原样搜，不额外花钱
  - 拓写失败（文本搜索报错）时静默回退原词

### bot.py

- `/搜图 <关键词>`（`/搜图片`）：无图时以文搜图；空参数给用法
- `/以图搜图 [补充说明]`（`/搜同款`、`/搜相似`）：
  - 发图时带指令 / 引用图片后发 / 先发图再发（10 分钟内最近一张图）
  - 带图的 `/搜图 <补充说明>` 也按以图搜图处理，补充说明作为辅助检索文本
- 流程：敏感词过滤（关键词）→ 同会话同人 8 秒冷却 → 调 API → 结果图下载 + `ImageStore._normalize` 转
  QQ 可发格式 → `_reply_image_bytes` 最多发 3 张 → 最后发一条来源文本（`【搜图】共 N 条结果，已发 M 张图` + 编号来源）
- 单张结果图失败只跳过不拖垮整条；无结果/失败/未配置 Key 都给文字提示
- 帮助：主帮助增行、`/help 搜图`、别名 以图搜图/搜图片/搜同款/搜相似/找图

## 配置

```ini
QQ_BOT_IMGSEARCH=1
QQ_BOT_IMGSEARCH_COUNT=4
QQ_BOT_IMGSEARCH_SEND=3
QQ_BOT_IMGSEARCH_COOLDOWN=8
QQ_BOT_IMGSEARCH_TIMEOUT=30
# QQ_BOT_IMGSEARCH_KEY=  # 留空复用 QQ_BOT_TEXT_KEY
```

## 测试

`_test_imgsearch.py`：

- mock 网络下校验 `text_to_image`/`image_to_image` 请求体、鉴权、base64、结果解析、审核 400 提示、空关键词拒绝
- `result_image_url` 回退顺序、`format_sources` 编号/标题/链接/条数限制
- `/搜图` 以文搜图接线（跳过无图结果、发 2 张图 + 来源文本）
- `/以图搜图`（传图 bytes + 补充说明）、带图 `/搜图` 走以图搜图、空参数/无图提示、敏感词、无结果、搜索失败、冷却
- 帮助接线与别名

## 后续可做（本次未做）

- 把以图搜图结果注入人格链路：被 @ 发图问「出处/同款/相似图」时自动查结果辅助回答（注意误匹配）
- 区域搜图（`image.region`）：结合「只搜图中某块」的交互（如引用图 + 坐标/自动裁剪）
- 用 DS Search API 文本搜索替换/兜底现有 Qwen 两步式搜索（结构化结果、日期/权威度更全）
