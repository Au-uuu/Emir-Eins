# -*- coding: utf-8 -*-
"""绝区零 /体力：绑定、解析、格式化、指令接线。"""

import asyncio
import os
import sys
import tempfile
import time
import types

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ["QQ_BOT_GROUP_CONTEXT"] = "0"
os.environ["QQ_BOT_MEMORY"] = "0"
os.environ["QQ_BOT_USAGE"] = "0"
os.environ["QQ_BOT_RANDOM_REPLY"] = "0"
os.environ["QQ_BOT_WEBSEARCH"] = "0"
os.environ["QQ_BOT_CHAT_DB"] = os.path.join(tempfile.mkdtemp(), "chat.db")
os.environ["QQ_BOT_STAMINA_DB"] = os.path.join(tempfile.mkdtemp(), "stamina.db")
os.environ["QQ_BOT_TEXT_KEY"] = "test-key"

import bot  # noqa: E402
import stamina_store  # noqa: E402
import zzz  # noqa: E402

failures = 0


def check(label: str, ok: bool, extra="") -> None:
    global failures
    suffix = f" -> {extra}" if extra and not ok else ""
    print(f"  [{'OK' if ok else 'FAIL'}] {label}{suffix}")
    if not ok:
        failures += 1


class FakeMessage:
    def __init__(self, text: str):
        self.id = "m1"
        self.content = text
        self.group_openid = "G1"
        self.author = types.SimpleNamespace(user_openid="U1", member_openid="U1")
        self.replies: list[str] = []

    async def reply(self, content=None, **kwargs):
        if content is not None:
            self.replies.append(content)
        return None


async def main() -> int:
    print("[1] Cookie 校验与游戏别名")
    check("绝区零别名", zzz.normalize_game("绝区零") == "zzz")
    check("zzz 别名", zzz.normalize_game("ZZZ") == "zzz")
    good = "ltoken=abc; ltuid=123"
    check("合法 Cookie", zzz.validate_cookie(good) == good)
    try:
        zzz.validate_cookie("ltoken=abc")
        check("缺 ltuid 拒绝", False)
    except ValueError:
        check("缺 ltuid 拒绝", True)
    try:
        zzz.validate_cookie("ltuid=123")
        check("缺 ltoken 拒绝", False)
    except ValueError:
        check("缺 ltoken 拒绝", True)

    print("[2] 便笺格式化")
    now = time.time()
    note = zzz.ZzzNote(
        uid="100000001", server="prod_gf_cn", current=180, maximum=240,
        restore=21600, full_at=now + 21600,
        vitality_current=200, vitality_max=400,
    )
    text = zzz.format_note(note)
    check("标题", "【绝区零 · 体力】" in text)
    check("电量", "180/240" in text)
    check("回满小时", "6 小时 0 分" in text)
    full = zzz.ZzzNote("100000001", "prod_gf_cn", 240, 240, 0, now, 0, 0)
    check("已满提示", "已满" in zzz.format_note(full))

    print("[3] 绑定存储")
    store = stamina_store.StaminaStore(os.environ["QQ_BOT_STAMINA_DB"])
    store.set_zzz("U1", "100000001", "prod_gf_cn", good)
    row = store.get_zzz("U1")
    check("读回绑定", row and row["uid"] == "100000001", row)
    check("删除绑定", store.delete_zzz("U1") is True)
    check("删除后为空", store.get_zzz("U1") is None)

    print("[4] 指令接线")
    bot.stamina_store = stamina_store.StaminaStore(os.environ["QQ_BOT_STAMINA_DB"])
    bot.stamina_cooldown = bot.Cooldown(0)

    msg = FakeMessage(f"/绑定体力 绝区零 100000001 {good}")
    await bot.do_stamina_bind(msg, "c2c", msg.content)
    check("绑定成功", bool(msg.replies) and "已绑定" in msg.replies[-1], msg.replies)
    check("存储生效", bot.stamina_store.get_zzz("U1") is not None)

    group_msg = FakeMessage("/体力")
    await bot.do_stamina(group_msg, "group", "/体力")
    check("群里拒绝查询", bool(group_msg.replies) and "私聊" in group_msg.replies[-1], group_msg.replies)

    bot.zzz.fetch_note = lambda uid, server, cookie: note
    msg = FakeMessage("/体力")
    await bot.do_stamina(msg, "c2c", "/体力")
    check("私聊出体力", bool(msg.replies) and "180/240" in msg.replies[-1], msg.replies)

    msg = FakeMessage("/解绑体力")
    await bot.do_stamina_unbind(msg, "c2c", msg.content)
    check("解绑成功", bool(msg.replies) and "已解绑" in msg.replies[-1], msg.replies)

    check("帮助接线", "体力" in bot.HELP_TEXT and "体力" in bot.HELP_TOPICS)
    print(f"\n失败 {failures} 项")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
