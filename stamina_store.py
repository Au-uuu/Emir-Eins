# -*- coding: utf-8 -*-
"""体力查询绑定（当前只有绝区零）。

只存私聊用户的 Cookie；数据库文件 600，不写日志。Cookie 等同账号登录凭证，
不要提交到 git，也不要发到群里。
"""

from __future__ import annotations

import logging
import os
import sqlite3
import time

log = logging.getLogger("qqbot.stamina_store")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "stamina.db")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS zzz_bindings (
    owner_openid TEXT PRIMARY KEY,
    uid          TEXT NOT NULL,
    server       TEXT NOT NULL,
    cookie       TEXT NOT NULL,
    updated_at   REAL NOT NULL
);
"""


class StaminaStore:
    def __init__(self, db_path: str | None = None):
        self.db_path = (
            db_path
            or (os.getenv("QQ_BOT_STAMINA_DB", "") or "").strip()
            or DB_PATH
        )
        self._ready = False

    def _connect(self) -> sqlite3.Connection:
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        if not self._ready:
            conn.executescript(_SCHEMA)
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass
            self._ready = True
        return conn

    def set_zzz(self, owner_openid: str, uid: str, server: str, cookie: str) -> None:
        if not owner_openid:
            raise ValueError("缺少用户标识")
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO zzz_bindings(owner_openid, uid, server, cookie, updated_at) "
                "VALUES(?,?,?,?,?) "
                "ON CONFLICT(owner_openid) DO UPDATE SET "
                "uid=excluded.uid, server=excluded.server, "
                "cookie=excluded.cookie, updated_at=excluded.updated_at",
                (owner_openid, uid, server, cookie, time.time()),
            )

    def get_zzz(self, owner_openid: str) -> dict | None:
        if not owner_openid:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT uid, server, cookie, updated_at FROM zzz_bindings "
                "WHERE owner_openid = ?",
                (owner_openid,),
            ).fetchone()
        return dict(row) if row else None

    def delete_zzz(self, owner_openid: str) -> bool:
        if not owner_openid:
            return False
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM zzz_bindings WHERE owner_openid = ?",
                (owner_openid,),
            )
        return cur.rowcount > 0
