# 变更记录

每次改动单独一份记录，放在 `docs/changes/`，本文件只做索引。

| 日期 | 变更 | 记录 |
|---|---|---|
| 2026-09-21 | 关键词关联（别名）：`/关联`、`/取消关联`、`/查找关联` | [keyword-links](changes/2026-09-21-keyword-links.md) |
| 2026-09-21 | 取消关联改为只移出单个词，主词移出时自动改选新主、集合与图片池不变 | [unlink-reassign-main](changes/2026-09-21-unlink-reassign-main.md) |
| 2026-09-21 | 按图库删除图片 `/删除`（引用图片），空关键词自动清理 | [delete-from-gallery](changes/2026-09-21-delete-from-gallery.md) |
| 2026-09-21 | `/图库` 改为输出所有图库（按图片数降序、每库最多 2 个关联词） | [gallery-list](changes/2026-09-21-gallery-list.md) |
| 2026-09-21 | 管理员机制（私聊口令登记）+「集合最后一个词」删除保护 | [admin-and-last-keyword-guard](changes/2026-09-21-admin-and-last-keyword-guard.md) |
| 2026-09-21 | 图库列表分页：`/图库 <页码>`，每页 50，多页时末尾提示、第 2 页起显示页码 | [gallery-pagination](changes/2026-09-21-gallery-pagination.md) |
| 2026-09-21 | 回复策略：不再回「收到：」，错误指令静默无视，空 @ 视为 `/help` | [reply-policy](changes/2026-09-21-reply-policy.md) |
| 2026-09-21 | 群私有图库 `/私有`、`/公开`；`/图库` 列表改用 ` / ` 分隔 | [group-private-gallery](changes/2026-09-21-group-private-gallery.md) |
| 2026-09-22 | 入库提示合并格式/大小；同消息附图添加须带 `/`；新增 `/批量添加` | [add-format-batch](changes/2026-09-22-add-format-batch.md) |
| 2026-09-22 | 移除 `/图库 -k`（与 `/图库` 重复） | [remove-gallery-k](changes/2026-09-22-remove-gallery-k.md) |
| 2026-09-22 | 收紧斜杠：仅 添加/删除/来只 可省略；帮助补充 `/图库 统计` 与快捷规则 | [require-slash](changes/2026-09-22-require-slash.md) |
| 2026-09-22 | 新增 `/id` 查询 openid；管理员可私聊 `/私有 图库名 群openid` | [openid-and-remote-private](changes/2026-09-22-openid-and-remote-private.md) |
| 2026-09-22 | 入库提示：大小在前、格式放括号 `大小：x KB（JPEG）` | [add-line-order](changes/2026-09-22-add-line-order.md) |
| 2026-09-22 | 图库分层模型：公开层 + 每群私有层（`(关键词,群)`），支持多群各自私有 | [gallery-layer-model](changes/2026-09-22-gallery-layer-model.md) |
| 2026-09-22 | 私有标识改 `名称[数量]`；修复分层重构遗留的 5 处 bug | [private-marker-and-layer-fixes](changes/2026-09-22-private-marker-and-layer-fixes.md) |
| 2026-09-23 | 层选择指令、`/删除图库`、管理员完整帮助、命名与限额 | [layer-commands-and-admin-help](changes/2026-09-23-layer-commands-and-admin-help.md) |
| 2026-09-23 | 自检修复：单聊私有取图误命中公开；跨层关键词名泄露 | [self-review-fixes](changes/2026-09-23-self-review-fixes.md) |
| 2026-09-23 | 入库缩略图（≤100KB）+ `/图库 关键词` 预览图（每页 8）；列表每页 30 | [thumbnails-and-gallery-preview](changes/2026-09-23-thumbnails-and-gallery-preview.md) |
| 2026-09-23 | 游戏名片：`/添加名片`、`/游戏名片`（竖排拼图）、`/删除名片` | [game-cards](changes/2026-09-23-game-cards.md) |
| 2026-09-23 | 名片修复：图片识别放宽（content_type 缺失）、禁纯数字备注、拼图 1920 | [card-image-parse-and-width](changes/2026-09-23-card-image-parse-and-width.md) |
| 2026-09-23 | `/图库 关键词` 精确查不到时模糊推荐相关关键词 | [gallery-fuzzy-search](changes/2026-09-23-gallery-fuzzy-search.md) |
| 2026-09-27 | 图库异地备份到坚果云（WebDAV）：增量上传、远端只增不减、数据库一致性快照 | [nutstore-backup](changes/2026-09-27-nutstore-backup.md) |
| 2026-09-28 | 单聊只发图片时不再回复 `/help`（图片消息正文为空被误判为「空内容」） | [c2c-image-silent](changes/2026-09-28-c2c-image-silent.md) |
| 2026-09-28 | 修正 Noto CJK 取到日文字形；新增文本转图片模块（尚未接入 `bot.py`） | [font-face-and-text-image](changes/2026-09-28-font-face-and-text-image.md) |
| 2026-09-30 | 人格聊天：单聊/群@ 非指令文本接入 `qwen-flash-character`，按会话隔离记忆 + 敏感词过滤 | [persona-chat](changes/2026-09-30-persona-chat.md) |
| 2026-10-02 | `/help` 改为发送图片（带背景图、JPEG 压缩）；移除从未生效的帮助按钮；file_info 缓存把上传 2 秒降到 0 | [help-image](changes/2026-10-02-help-image.md) |
| 2026-10-02 | 游戏公告推送：`/公告` 开关/查询 + 轮询推送明日方舟/终末地更新公告（每群×每游戏独立，默认关） | [ark-news-push](changes/2026-10-02-ark-news-push.md) |
| 2026-10-04 | @全体成员的消息一律不响应（防「空正文」误判成 `/help` 刷帮助图） | [ignore-at-everyone](changes/2026-10-04-ignore-at-everyone.md) |
| 2026-10-04 | 公告推送：修复重启会吞公告的隐患（首轮判定改用持久化 seen 表）+ 关键词放宽到含「活动预告」 | [ark-news-push](changes/2026-10-02-ark-news-push.md) |
| 2026-10-04 | 架构调研落地：群消息前置抽取、@全体成员真实 payload 形态、公告推送配额认知修正（22009 识别） | [arch-review-optimizations](changes/2026-10-04-arch-review-optimizations.md) |
| 2026-10-05 | 人格聊天看图：带图消息切换 `qwen3-vl-flash`（同角色卡同历史），单聊发图会回复；隐私协议同步改写 | [persona-vision](changes/2026-10-05-persona-vision.md) |
| 2026-10-07 | 看图升级：单发 GIF 抽首/中/尾 3 帧（混发仍看首帧），动图「梗在后面」能看懂了 | [gif-frames](changes/2026-10-07-gif-frames.md) |
| 2026-10-07 | 角色卡重写：新增看图行为（图≠本机自拍、先识图后入戏）与群聊守则（短回复/防复读/恋爱脑只对主人）；删「自拍配菜」示例台词 | [persona-card-group](changes/2026-10-07-persona-card-group.md) |
| 2026-10-07 | `/help` 加入 AI 聊天介绍：【闲聊】小节（单聊直说/群 @、看图玩法、图片不入库） | [help-chat-section](changes/2026-10-07-help-chat-section.md) |
| 2026-10-07 | 动漫角色识别：角色卡补「尽力报名、不编名字」；视觉模型升级 `qwen3-vl-plus`（实测不瞎猜不自拍） | [anime-recognition](changes/2026-10-07-anime-recognition.md) |
| 2026-10-07 | 修复回复被静默吞掉：敏感词表误杀角色标签【抗议】（含游行/示威）加入放行名单；丢弃日志附回复原文 | [sensitive-allow-tags](changes/2026-10-07-sensitive-allow-tags.md) |
| 2026-10-07 | 引用消息接入：引用文本喂给模型、合并转发卡片（聊天记录）展开内容可读、卡片里的图能看 | [quoted-message-context](changes/2026-10-07-quoted-message-context.md) |
| 2026-10-07 | 动漫识别强化：图库指纹反查把群标注喂给模型 + 角色速查表（佩丽卡/阿米娅）+ 描述规避政治词 | [gallery-hints-anime](changes/2026-10-07-gallery-hints-anime.md) |
| 2026-10-07 | 撤销图库反查（群标注不可靠）；接入 WD14 本地打标：已收录角色出「识别线索」，实测初音 0.99/周边 0.94 | [wd14-tagger](changes/2026-10-07-wd14-tagger.md) |
| 2026-10-08 | `/来只` 查不到图时的提示去掉「层」的说法，并像 `/图库` 那样推荐相近关键词 | [random-image-no-result-copy](changes/2026-10-08-random-image-no-result-copy.md) |
| 2026-10-08 | WD14 打标结果进日志（可观测）+ 按图片内容缓存省 2 秒；修一处依赖环境的测试断言 | [tagger-observability-and-cache](changes/2026-10-08-tagger-observability-and-cache.md) |
| 2026-10-09 | 离线打标 WD14 → Camie Tagger v2：角色标签 2.6 万+、角色 F1 0.83，重写预处理与标签解析 | [camie-tagger](changes/2026-10-09-camie-tagger.md) |
| 2026-10-09 | 打标注册表化：Camie 默认 + AnimeTimm swinv2_base 可选，补每标签 best_threshold；按服务器 4C/3.6G 选型 | [tagger-registry](changes/2026-10-09-tagger-registry.md) |
| 2026-10-09 | 视觉链路可切厂商：文本(DashScope)/视觉(智谱 GLM-4.6V-Flash)分离配置，图片支持裸 base64 | [vision-vl-provider](changes/2026-10-09-vision-vl-provider.md) |
| 2026-10-09 | 两阶段看图（可选 `QQ_BOT_VL_DESCRIBE=1`）：GLM 客观描述 → qwen 转人设；并支持视频识别 | [vision-vl-provider](changes/2026-10-09-vision-vl-provider.md) |
| 2026-10-09 | 识别修复：删角色卡误导性速查表（陈千语→佩丽卡）；打标新增「低置信角色候选」软线索 | [anime-recognition-fixes](changes/2026-10-09-anime-recognition-fixes.md) |
| 2026-10-09 | 角色译名接社区词库（Danbooru 中英对照）：修「curren_chan→当前酱」；卡片改为信任线索/接受同人差异 | [anime-name-dictionary](changes/2026-10-09-anime-name-dictionary.md) |
| 2026-10-09 | 角色卡 §8 去掉「本机的自拍」措辞（不再提及自拍），改为中性表述 | [persona-no-selfie](changes/2026-10-09-persona-no-selfie.md) |
| 2026-10-09 | 文本链路可切厂商：接入 DeepSeek（`QQ_BOT_TEXT_*` 覆盖，默认仍 qwen-flash-character） | [deepseek-provider](changes/2026-10-09-deepseek-provider.md) |
| 2026-10-09 | 本地知识库检索（文字 RAG，轻量 BM25）：`data/kb/*.md` 资料注入提示词 | [local-kb-rag](changes/2026-10-09-local-kb-rag.md) |
| 2026-10-09 | 知识库内容：从萌娘百科抓世界观+角色设定，用便宜 Qwen 模型整理（覆盖方舟/终末地/原神/赛马娘/星铁/R6围攻） | [kb-from-wiki](changes/2026-10-09-kb-from-wiki.md) |
| 2026-10-09 | 角色卡：回复中不得提及「打标器/识别线索」，非动漫图直接无视线索（打标仍照跑） | [no-tagger-talk](changes/2026-10-09-no-tagger-talk.md) |
| 2026-10-10 | 联网搜索（两步式）：命中时效性提问时单独检索、只注入事实摘要；角色模型切 qwen-flash | [web-search](changes/2026-10-10-web-search.md) |
| 2026-10-10 | 看图行为重写：回应优先、打标线索弱化（KB 图像识别因误报已回退） | [image-reply-respond-first](changes/2026-10-10-image-reply-respond-first.md) |
| 2026-10-10 | 知识库采集修复：resolve 改用「限定标题+links」（碧蓝航线 22→418）；模型池/--works/额度观测；扩面魔裁+大肥鱼 | [kb-build-fixes](changes/2026-10-10-kb-build-fixes.md) |
| 2026-10-11 | 知识库纳入坚果云异地备份（`deploy/backup-nutstore.sh` 增 `kb/`） | [kb-backup](changes/2026-10-11-kb-backup.md) |
| 2026-10-12 | R6 战绩查询：`/r6 [平台] 昵称`，走 R6 Arenyze 公开 API（段位/RP/本赛季/近几季/常用干员） | [r6-stats](changes/2026-10-12-r6-stats.md) |
| 2026-10-12 | 向管理员汇报（主动私聊）+ R6 key 过期提醒（可扩展的定时检查项） | [admin-notices](changes/2026-10-12-admin-notices.md) |
| 2026-10-12 | R6 绑定（`/r6绑定`，重绑即覆盖）、`/r6网站` 外链、帮助分层、错误分类 | [r6-bind-help-and-errors](changes/2026-10-12-r6-bind-help-and-errors.md) |
| 2026-10-13 | 知识库召回收紧——必须提到作品/角色才检索，日常泛词不触发 | [kb-gate-tighten](changes/2026-10-13-kb-gate-tighten.md) |
| 2026-10-13 | 公告推送关键词放宽（活动/联动/上线/开放/预告也推；服务器 .env） | [news-keywords-widen](changes/2026-10-13-news-keywords-widen.md) |
| 2026-10-21 | `/今日运势`：本地黄历（lunar-python）+ 确定性抽签（同人同日固定） | [fortune](changes/2026-10-21-fortune.md) |
| 2026-10-21 | 复读指令必须带斜杠（裸「复读/echo」不再触发，走人格） | [echo-require-slash](changes/2026-10-21-echo-require-slash.md) |
| 2026-10-24 | 群反馈修复：`/添加` 提示「已存 x 张」、人格自知用法（HELP_TEXT 注入系统提示词）、热梗知识库、白图哨兵（10-23 白图诊断为平台临时故障） | [group-feedback-fixes](changes/2026-10-24-group-feedback-fixes.md) |
| 2026-10-24 | /图库 预览：msg_seq 计数器修「文字清单被 40054005 整条吞」（10-14 起全中）；预览图下方显示页码 x/n；拼图与清单编号跨页连续 | [gallery-msgseq-pagenum](changes/2026-10-24-gallery-msgseq-pagenum.md) |
| 2026-10-26 | 新增 **[环境与错题本](ENV-AND-PITFALLS.md)**：线上环境/服务/部署、`data/` 状态文件、R6 字段口径与额度、KB 门槛、公告配额、排查手册 + 14 条踩坑记录 | [env-and-pitfalls](ENV-AND-PITFALLS.md) |
| 2026-10-26 | 人格聊天切 OpenCode Go / DeepSeek V4.1 Flash（文本+识图）；补自定义 UA、`x-opencode-session`、用量日志；长人设单阶段看图会误判，改两阶段 | [opencode-go](changes/2026-10-26-opencode-go.md) |
| 2026-10-26 | 群聊上下文缓冲：群里没 @ 机器人的消息也记最近 30 条/30 分钟，被 @ 时作为背景注入人格提示词 | [group-context](changes/2026-10-26-group-context.md) |
| 2026-10-27 | 活人感：角色卡“标签是口癖不是格式”+ 回复延迟 0.5~1.8s + 长回复拆 2 条（msg_seq 递增） | [human-feel](changes/2026-10-27-human-feel.md) |
| 2026-10-27 | 群友随机接话：全量模式下按概率接一句，默认 0，支持 `0.03`/`3%`，每群冷却 300s | [random-reply](changes/2026-10-27-random-reply.md) |
| 2026-10-27 | 上下文加长（记忆 200/60、群背景 60/120/4000）+ 机娘味回补 + 群昵称/QQ 昵称字段（官方成员列表无权限，先读 payload） | [context-flavor-nickname](changes/2026-10-27-context-flavor-nickname.md) |
| 2026-10-27 | 黑话/人物印象/称呼：`/叫我`、`/黑话`、`/印象` + 每 120 分钟自动学习（按群隔离、自动不覆盖手写） | [memory-auto-learn](changes/2026-10-27-memory-auto-learn.md) |
| 2026-10-27 | 长期记忆摘要（每 50 条压 3~5 条事实、最近 20 条原文）+ 视频每 15s 抽帧至少 9 帧 + `/用量` + 自然语言只提示指令 | [summary-video-usage](changes/2026-10-27-summary-video-usage.md) |
| 2026-10-27 | 爱因味回补（每 1~2 条一处机娘味）+ 群聊场景提示禁止叫主人 + 联网搜索改 `forced_search`/扩触发词/图片题不搜 | [persona-websearch](changes/2026-10-27-persona-websearch.md) |
| 2026-10-27 | 新梗 KB：`疯狂新妻祀` / `疯狂星期祀` / `小葱（祀）`；梗类/看不懂触发联网兜底 | [persona-websearch](changes/2026-10-27-persona-websearch.md) |
| 2026-10-29 | 群聊随机接话开启 + `/接话` 按群调概率；群友画像/自动学习 60 分钟 | [recent-features](changes/2026-10-29-recent-features.md) |
| 2026-10-29 | GIF/视频媒体说明、公告 5 分钟 no-cache/心跳、每日用量日报、B 站本地插件 | [recent-features](changes/2026-10-29-recent-features.md) |
| 2026-10-29 | 文本关闭思考提速 + 依蜜尔爱因风味加强 | [recent-features](changes/2026-10-29-recent-features.md) |
| 2026-11-01 | 明日方舟数据扩展：面板按等级插值、天赋、模组效果、敌人档案、企鹅物流材料掉率、每日更新检查、快照构建脚本 | [arkdata-expansion](changes/2026-11-01-arkdata-expansion.md) |
| 2026-11-01 | B 站链接解析（官方接口 + 抽帧）、独立全局梗库（联网查梗/对话学习/后台补梗）、Webhook 现状调研 | [bili-and-meme](changes/2026-11-01-bili-and-meme.md) |
| 2026-11-02 | 事实类回答单次开 `low` 思考强度（闲聊仍关闭）；`max_tokens` 提到 4096；实测 `high` 60 秒且更易答错 | [reasoning-effort](changes/2026-11-02-reasoning-effort.md) |
| 2026-11-12 | 「添加」支持先发图再发命令：按会话+用户缓存最近一张图 10 分钟；修单聊 `uploader_id` 为 `author_openid` | [add-recent-image](changes/2026-11-12-add-recent-image.md) |
| 2026-11-12 | 引用图片首包无附件时重试约 8 秒；图片识别增加 `width/height` 与 QQ 图片 CDN 域名 | [add-recent-image](changes/2026-11-12-add-recent-image.md) |
| 2026-11-12 | 用量日报去掉 openid Top；只列花费 >¥0.5 的群并显示群名（缓存 `data/group_names.json`） | [usage-report-top](changes/2026-11-12-usage-report-top.md) |
| 2026-11-12 | 网盘图库备份增加 `gallery/` 可读视图：按公开/群+关键词分文件夹、文件名带序号/关键词/SHA、`_索引.csv` | [readable-gallery-backup](changes/2026-11-12-readable-gallery-backup.md) |
| 2026-11-12 | 随机接话先总结当前群话题（主模型、缓存 60s、只看 10 分钟），上下文缩到 15 条并开 `high` 思考；被 @ 闲聊不开思考 | [proactive-topics](changes/2026-11-12-proactive-topics.md) |
| 2026-11-13 | 递归解析合并转发/聊天记录；线上试关打标器与 KB，带图消息不再查 KB；新增 `QQ_BOT_TAGGER`/`QQ_BOT_KB` 开关 | [chat-record-image-experiment](changes/2026-11-13-chat-record-image-experiment.md) |
| 2026-11-14 | 确认图片消息不触发联网；收紧视觉描述提示词；改为 `【话题判断】` 软提示（不再强制新图独立），人格聊天统一 `high` 思考 | [vision-guard](changes/2026-11-14-vision-guard.md) |
| 2026-11-14 | 文本/视觉从 OpenCode Go 切到 DeepSeek 官方 `deepseek-flash`：实测 high 2~2.7s（原 4.4~5.6s），识图 6.3s（原 12~16s）；补直连费用估算 | [deepseek-direct](changes/2026-11-14-deepseek-direct.md) |
| 2026-11-21 | 随机接话改成「回复欲望」：先累计 3 条连续可接的话（180s 窗口）再掷骰子，聊天记录/引用不累计；时效窗口 10→5 分钟；修 `Cooldown` 启动初期误判 | [reply-desire](changes/2026-11-21-reply-desire.md) |
| 2026-11-21 | 新增 `/搓图 <表情名> <要加的字>`：本地 Pillow 把文字画进角色气泡，内置睦子米（4 张）和大肥鱼说（带「已思考（用时X秒）>」），支持别名/列表/超长自动缩字号 | [cuotu](changes/2026-11-21-cuotu.md) |
| 2026-11-21 | 明日方舟公告推送切到 B 站官方图文动态（活动/复刻/123罗德岛），B 站独立去重命名空间；终末地仍走官网 | [bili-dynamic-push](changes/2026-11-21-bili-dynamic-push.md) |
| 2026-11-29 | 思考强度分层：被动回复 `high`（15s 目标），随机接话 `max`；主动上下文 24 条、温度 0.9，补“话题收尾/不重复”提示；超时 25s | [reasoning-split](changes/2026-11-29-reasoning-split.md) |
| 2026-12-13 | 新增绝区零 `/体力` 被动查询：私聊绑定米游社 Cookie，查实时电量/回满时间；Cookie 存 600 权限 SQLite，日志脱敏 | [zzz-stamina](changes/2026-12-13-zzz-stamina.md) |
| 2026-12-15 | 接入 DeepSeek 语音：`/语音` TTS 语音条、收到语音自动 ASR 转写、私聊语音回语音；顺带接入服务端读链接工具（deepseek_read_url） | [deepseek-voice-and-link](changes/2026-12-15-deepseek-voice-and-link.md) |
| 2026-12-15 | 1214 提速后的读图/思考优化：GIF 抽帧 3→5 帧并去重、视觉描述预算按帧数放宽（不再被 400 字截断）、被动聊天思考默认改 max | [gif-and-reasoning-tuning](changes/2026-12-15-gif-and-reasoning-tuning.md) |
| 2026-12-15 | 新增 `/活字印刷`（别名 `/otto`、`/电棍`）：文字拼成电棍 OTTO 原声语音条，支持原声大碟拼音同音触发、引用消息朗读 | [otto-hzys](changes/2026-12-15-otto-hzys.md) |
| 2026-12-15 | 功能自查：修复长期记忆摘要从不触发（过期消息先摘要再清理、回复前 ensure_summary）；人格加北京时间/未知指令纠错；语音去【标签】；搜索失败兜底 DeepSeek 深度搜索；reasoning 日志/Cooldown/文档修正 | [self-review-chat-polish](changes/2026-12-15-self-review-chat-polish.md) |
| 2026-12-19 | 修复合并转发聊天记录被敏感词误杀：图片 URL 随机串里的 `gcd` 触发过滤；过滤前剔除 URL/附件元数据，附件行压成 [图片]/[动图] 再进模型，长记录日志截断 | [record-filter-fix](changes/2026-12-19-record-filter-fix.md) |
| 2026-12-30 | 修复 bot 看不懂聊天记录：思考模式空正文关闭思考重试、失败/限流消息也记入上下文；记录图片取前 3 张给视觉描述；记录加【聊天记录】说明且不误触发联网/资料检索；群聊上下文记录行放宽到 400 字 | [record-understanding](changes/2026-12-30-record-understanding.md) |

## 约定

- 文件名：`YYYY-MM-DD-简短英文名.md`。
- 内容至少包含：需求、设计、改动文件、测试方式、备注。
- 行为/契约变化必须同步更新 `README.md`。
