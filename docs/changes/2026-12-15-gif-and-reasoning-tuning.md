# 1214 提速后的读 GIF 与思考深度优化

- 日期：2026-12-15
- 模块：`image_store.py`、`persona.py`、`bot.py`
- 影响：GIF 抽帧 3 → 5、描述预算放宽、被动聊天思考 `high` → `max`

## 背景

2026-12-14 DeepSeek V4.1-Flash-1214 上线后实测（服务器直连官方 `deepseek-flash`）：

### 文本思考强度（真实角色卡 + 缓存命中后）

| 档位 | 问题 1 | 问题 2 |
|---|---:|---:|
| low | 1.00s | 0.94s |
| high | 1.01s | 1.18s |
| max | 1.15s | 1.40s |

`max` 只比 `high` 慢约 0.2s，回复更放松、角度更多，被动 15s 目标完全够用。

### 多帧视觉描述（5 帧合成 GIF 场景，thinking disabled）

- 描述耗时约 **2.0~2.6s**；输出 613 字。
- 但线上 `persona._request_sync` 对所有调用统一套 `MAX_REPLY_CHARS=400` 和
  `max_tokens=512`，导致 5 帧描述被截到 401 字——后几帧的信息直接丢了。
- 开启视觉思考（enabled low/high）描述要 5~12s，且 512~1000 token 容易被思考吃光
  （实测 5 帧 + low + max_tokens=1000 返回空正文），对「客观描述」阶段收益不明显；
  真正理解动图的推理放在文本人设阶段（现在默认 max）。

## 改动

1. **GIF 抽帧 3 → 5 帧**
   - `bot.py`：`VISION_GIF_FRAMES` 默认 5，新增 `QQ_BOT_GIF_FRAMES`（2~8 可调）。
   - `image_store.sample_frames_png`：
     - 帧数 > count 时用半进位均匀取样（如 7 帧取 5 帧 → 0/2/3/5/6），首尾必取；
     - 帧数 ≤ count 时直接取全部帧；
     - 画面完全相同的帧自动去重（很多表情包靠停帧凑时长，不去重会重复喂同一张图）。
   - `GIF_MEDIA_NOTE` 文案改为「均匀抽出的帧（包含开头和结尾）」。
2. **描述预算按帧数放宽**
   - `persona._request_sync` 新增 `max_chars` / `token_budget` 可选参数，默认仍是
     400 字 / `max_tokens()`（普通聊天与 `generate_vision` 回复不变）。
   - `persona.describe`：按帧数计算预算
     `max_chars = min(2400, 600 + 160*frames)`、`token_budget = min(1600, 500 + 120*frames)`
     （单图 760/620，5 帧 1400/1100，视频 1200/1000）。描述不再被后截断。
3. **思考强度默认拉满**
   - `PASSIVE_REASONING` 默认 `high` → `max`（`PROACTIVE_REASONING` 仍为 `max`）。
   - 线上 `.env` 同步改 `QQ_BOT_PASSIVE_REASONING=max`（备份在 `/root/qqbot-env.bak-*`）。

## 配置

```ini
QQ_BOT_GIF_FRAMES=5             # 2~8；默认 5
QQ_BOT_PASSIVE_REASONING=max
QQ_BOT_PROACTIVE_REASONING=max
```

## 测试

新增 `_test_gif_reading.py`：

- 默认配置（GIF 5 帧、被动/主动 max）；
- 7 帧取 5 帧首尾与中间分布；3 帧全取；重复帧去重；静态图返回空；
- `collect_vision_images` 单发 6 帧 GIF → 5 张 PNG + `gif_frames=5` + 新说明文案；
- `persona.describe` 预算参数（5 帧 1400/1100、单图 760/620、视频 1200/1000）；
- `_request_sync` 800 字描述完整保留、普通聊天仍 400 字截断。

同步更新 `_test_persona.py`（4 帧 GIF 全取 4 帧）与 `_test_group_context.py`
（被动 max 断言）。

## 备注

- 多图混发时 GIF 仍只看第一帧（名额留给其他静态图）；
- 视觉描述阶段仍关闭思考（`QQ_BOT_VL_THINKING=disabled`），要更慢更细可手动打开；
- 「视频抽帧描述」也自动受益于放宽后的描述预算。
