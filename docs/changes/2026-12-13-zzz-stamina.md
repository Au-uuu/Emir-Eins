# 绝区零 /体力 被动查询（第一版）

- 日期：2026-12-13
- 模块：`zzz.py`、`stamina_store.py`、`bot.py`
- 影响：新增 `/体力`、`/绑定体力`、`/解绑体力`

## 范围

先只做**绝区零的被动查询**：

```text
/绑定体力 绝区零 <UID> <Cookie>   # 只私聊
/体力                              # 只私聊
/解绑体力
```

暂不做定时主动提醒，也不接方舟/终末地；等 ZZZ 跑稳后再加。

## 数据源

米游社战绩页实时便笺（社区逆向，非官方公开 API）：

```text
GET https://api-takumi-record.mihoyo.com/event/game_record_zzz/api/zzz/note
    ?role_id=<uid>&server=prod_gf_cn
Cookie: ltoken=...; ltuid=...
```

- 国际服走 `sg-public-api.hoyolab.com`；
- ZZZ 当前不需要 DS 签名；
- 用 `energy.restore`（回满剩余秒数）推算实时电量，按 360 秒/点；
- 返回 `energy.progress.current/max`、`vitality.current/max`。

## 绑定与安全

- **只在私聊绑定**，群里发 `/绑定体力` 会被拒绝；
- Cookie 必须含 `ltoken`（或 `ltoken_v2`）+ `ltuid`（或 `ltuid_v2`）；
- 存 `data/stamina.db`，文件权限 600；
- 不写日志、不发群、不进 git；
- 日志对 `/绑定体力` / `/绑定zzz` 只记录 `[敏感绑定命令]`，防止 Cookie 进 journal；
- `/体力` 也只在私聊，避免账号信息进群。

## 指令

有帮助、绑定、解绑三个入口：

- `/绑定体力 绝区零 <UID> <Cookie>`
- `/体力`
- `/解绑体力`

`/体力` 有 10 秒冷却，避免连续打米游社接口。

## 配置

```ini
QQ_BOT_ZZZ=1                     # 0 关闭
QQ_BOT_ZZZ_SERVER=prod_gf_cn     # 国服默认；国际服按实际 server
QQ_BOT_ZZZ_TIMEOUT=15
QQ_BOT_STAMINA_DB=data/stamina.db
```

## 测试

`_test_zzz.py`：

- 游戏别名 / Cookie 校验；
- 便笺格式化（电量、回满时间、已满）；
- SQLite 绑定读写/删除；
- 指令接线：私聊绑定、群里拒绝、私聊查询、解绑、帮助。

## 后续

1. 用真实 Cookie 跑通后，加“快满提醒 / 每日提醒”（主动消息，注意 22009 配额）；
2. 接森空岛 token，做明日方舟 `status.ap` 和终末地 `dungeon.curStamina/maxTs`；
3. 多账号/多用户绑定，需要把 owner 键扩展到群场景并做权限隔离。
