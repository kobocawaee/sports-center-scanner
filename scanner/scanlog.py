"""掃碼紀錄：每次掃碼的結果存在板子上的 SQLite 檔，供總頁面查詢。

主系統本來就有入場、點交、點名等紀錄；這裡補上「哪台機器、什麼時間、掃到誰、結果如何」，
包含失敗的掃碼（例如沒有票、不在名單內），方便現場排查。
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .modes import TAIPEI, ScanResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         TEXT    NOT NULL,   -- 台北時間 ISO 字串
    mode       TEXT    NOT NULL,
    venue_id   INTEGER NOT NULL,
    venue_name TEXT    NOT NULL,
    member_no  TEXT    NOT NULL,
    ok         INTEGER NOT NULL,
    warn       INTEGER NOT NULL,
    code       TEXT    NOT NULL,
    title      TEXT    NOT NULL,
    detail     TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS scans_member ON scans (member_no, id);
"""

COLUMNS = ("id", "at", "mode", "venue_id", "venue_name", "member_no", "ok", "warn", "code", "title", "detail")


class ScanLog:
    def __init__(self, path: str | Path, keep_days: int = 90):
        self.path = Path(path)
        self.keep_days = keep_days
        if str(path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        # 背景執行緒寫入、網頁執行緒讀取：共用一條連線，用鎖保護
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(SCHEMA)
        self._inserts = 0
        self.prune()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def add(self, result: ScanResult, mode: str, venue_id: int, venue_name: str,
            at: datetime | None = None) -> int:
        at = (at or datetime.now(TAIPEI)).astimezone(TAIPEI)
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO scans (at, mode, venue_id, venue_name, member_no, ok, warn, code, title, detail) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (at.isoformat(timespec="seconds"), mode, venue_id, venue_name, result.member_no,
                 int(result.ok), int(result.warn), result.code, result.title, result.detail),
            )
            self._conn.commit()
            row_id = cur.lastrowid
        self._inserts += 1
        if self._inserts % 500 == 0:
            self.prune()
        return row_id

    def query(self, limit: int = 100, before_id: int | None = None, member_no: str = "") -> list[dict[str, Any]]:
        """由新到舊。before_id 用來翻下一頁（傳上一頁最後一筆的 id）。"""
        limit = max(1, min(int(limit), 1000))
        sql = f"SELECT {', '.join(COLUMNS)} FROM scans WHERE 1=1"
        args: list[Any] = []
        if before_id:
            sql += " AND id < ?"
            args.append(int(before_id))
        if member_no:
            sql += " AND member_no = ?"
            args.append(member_no)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(limit)
        with self._lock:
            rows = self._conn.execute(sql, args).fetchall()
        out = []
        for row in rows:
            item = dict(zip(COLUMNS, row))
            item["ok"], item["warn"] = bool(item["ok"]), bool(item["warn"])
            out.append(item)
        return out

    def prune(self) -> int:
        """刪掉超過 keep_days 天的紀錄，回傳刪了幾筆。"""
        if self.keep_days <= 0:
            return 0
        cutoff = (datetime.now(TAIPEI) - timedelta(days=self.keep_days)).isoformat(timespec="seconds")
        with self._lock:
            cur = self._conn.execute("DELETE FROM scans WHERE at < ?", (cutoff,))
            self._conn.commit()
            return cur.rowcount
