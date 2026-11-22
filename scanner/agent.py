"""給總頁面用的管理 API（掛在 --stream 的網頁伺服器上，路徑 /api/...）。

所有 /api/ 請求都要帶 `Authorization: Bearer <SCANNER_AGENT_TOKEN>`；沒設定密鑰的板子不開放管理功能。
帳號密碼只能寫入、不能讀出：讀設定時只回帳號名稱。

  GET  /api/status   狀態（模式、場地、主系統連線、最近一次掃碼）
  GET  /api/config   目前設定
  PUT  /api/config   修改模式／場地／名稱／帳號：先實際登入並確認場地類型，通過才寫檔，然後掃碼機自動重新啟動
  GET  /api/scans    掃碼紀錄（?limit=&before_id=&member_no=）
  POST /api/restart  重新啟動掃碼機
"""

from __future__ import annotations

import copy
import hmac
import logging
import socket
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

import requests

from .api import ApiClient
from .config import MAX_ACCOUNTS, MODES, Account, AppConfig
from .modes import MODE_LABELS, TAIPEI, SetupError
from .scanlog import ScanLog
from .settings_store import update_config_file, write_env_file

log = logging.getLogger(__name__)


@dataclass
class Runtime:
    """執行中的狀態，主迴圈、掃碼執行緒與管理 API 共用。"""
    venue_name: str | None = None        # 查到場地名稱前為 None（例如開機時還連不到主系統）
    camera_ok: bool | None = None        # None：剛啟動，還沒讀到第一張畫面
    started_at: str = field(default_factory=lambda: datetime.now(TAIPEI).isoformat(timespec="seconds"))
    restart: threading.Event = field(default_factory=threading.Event)


class Agent:
    def __init__(self, cfg: AppConfig, config_path: str, env_path: str, runtime: Runtime, scanlog: ScanLog,
                 make_clients: Callable[[AppConfig], list[ApiClient]],
                 validate_setup: Callable[[AppConfig, list[ApiClient]], str | None],
                 http_get: Callable[..., Any] = requests.get):
        self.cfg = cfg
        self.config_path = config_path
        self.env_path = env_path
        self.runtime = runtime
        self.scanlog = scanlog
        self._make_clients = make_clients
        self._validate_setup = validate_setup
        self._http_get = http_get
        self._health: tuple[float, bool] = (0.0, False)

    # ---- 權限 ----

    def check_auth(self, authorization: str | None) -> tuple[int, dict] | None:
        """通過回傳 None；否則回傳 (狀態碼, 錯誤內容)。"""
        if not self.cfg.agent.token:
            return 503, {"error": "這台掃碼機沒有設定管理密鑰（.env 的 SCANNER_AGENT_TOKEN），不開放管理功能"}
        given = (authorization or "").removeprefix("Bearer ").strip()
        if not given or not hmac.compare_digest(given.encode(), self.cfg.agent.token.encode()):
            return 401, {"error": "管理密鑰錯誤"}
        return None

    # ---- 讀取 ----

    def main_system_ok(self) -> bool:
        """主系統的 health 檢查，5 秒內重複查詢用快取。"""
        checked_at, ok = self._health
        if time.monotonic() - checked_at < 5:
            return ok
        try:
            ok = self._http_get(self.cfg.api.base_url + "/api/v1/health", timeout=2).status_code == 200
        except requests.RequestException:
            ok = False
        self._health = (time.monotonic(), ok)
        return ok

    def status(self) -> dict:
        s = self.cfg.scanner
        last = self.scanlog.query(limit=1)
        return {
            "name": self.cfg.agent.name or socket.gethostname(),
            "hostname": socket.gethostname(),
            "mode": s.mode,
            "mode_label": MODE_LABELS[s.mode],
            "venue_id": s.venue_id,
            "venue_name": self.runtime.venue_name,
            "accounts": [a.username for a in self.cfg.api.accounts],
            "main_system": {"url": self.cfg.api.base_url, "ok": self.main_system_ok()},
            "camera_ok": self.runtime.camera_ok,
            "started_at": self.runtime.started_at,
            "last_scan": last[0] if last else None,
        }

    def get_config(self) -> dict:
        return {
            "name": self.cfg.agent.name,
            "mode": self.cfg.scanner.mode,
            "venue_id": self.cfg.scanner.venue_id,
            "accounts": [{"username": a.username} for a in self.cfg.api.accounts],
        }

    def scans(self, params: dict[str, str]) -> dict:
        try:
            limit = int(params.get("limit", "100"))
            before_id = int(params["before_id"]) if params.get("before_id") else None
        except ValueError:
            limit, before_id = 100, None
        return {"items": self.scanlog.query(limit=limit, before_id=before_id,
                                            member_no=params.get("member_no", "").strip())}

    # ---- 修改 ----

    def put_config(self, body: Any) -> tuple[int, dict]:
        if not isinstance(body, dict):
            return 400, {"error": "格式錯誤"}
        mode = body.get("mode")
        venue_id = body.get("venue_id")
        name = body.get("name", self.cfg.agent.name)
        raw_accounts = body.get("accounts")

        if mode not in MODES:
            return 400, {"error": f"模式必須是 {'、'.join(MODES)} 之一"}
        if not isinstance(venue_id, int) or isinstance(venue_id, bool) or venue_id < 1:
            return 400, {"error": "場地 id 必須是正整數"}
        if not isinstance(name, str) or len(name) > 50:
            return 400, {"error": "名稱最多 50 個字"}
        if not isinstance(raw_accounts, list) or not raw_accounts:
            return 400, {"error": "至少要設定一組帳號"}
        if len(raw_accounts) > MAX_ACCOUNTS:
            return 400, {"error": f"最多 {MAX_ACCOUNTS} 組帳號"}
        if mode != "course" and len(raw_accounts) != 1:
            return 400, {"error": "入場／出場／預約點交只需要一組工作人員帳號；多位教練只用在課程點名"}

        old = {a.username: a.password for a in self.cfg.api.accounts}
        accounts: list[Account] = []
        for item in raw_accounts:
            if not isinstance(item, dict):
                return 400, {"error": "帳號格式錯誤"}
            username = str(item.get("username") or "").strip()
            password = str(item.get("password") or "")
            if not username:
                return 400, {"error": "帳號不可空白"}
            if any(a.username == username for a in accounts):
                return 400, {"error": f"帳號 {username} 重複"}
            if not password:  # 留空：沿用原本的密碼
                if username not in old:
                    return 400, {"error": f"新帳號 {username} 需要輸入密碼"}
                password = old[username]
            accounts.append(Account(username, password))

        # 用新設定實際登入、確認權限與場地類型，通過才寫檔
        trial = copy.deepcopy(self.cfg)
        trial.scanner.mode, trial.scanner.venue_id = mode, venue_id
        trial.api.accounts = accounts
        try:
            venue_name = self._validate_setup(trial, self._make_clients(trial))
        except SetupError as e:
            return 400, {"error": str(e)}
        if venue_name is None:
            return 502, {"error": "掃碼機目前連不到主系統，無法確認帳號與場地，設定沒有儲存"}

        update_config_file(self.config_path, mode, venue_id, name)
        write_env_file(self.env_path, accounts)
        log.info("設定已由管理頁面更新：%s · %s（%d 組帳號），重新啟動", MODE_LABELS[mode], venue_name, len(accounts))
        self.request_restart()
        return 200, {"ok": True, "message": f"已儲存：{MODE_LABELS[mode]} · {venue_name}，掃碼機重新啟動中"}

    def request_restart(self) -> tuple[int, dict]:
        # 稍等一下再重啟，讓這次的 HTTP 回應先送出去
        threading.Timer(0.5, self.runtime.restart.set).start()
        return 200, {"ok": True, "message": "掃碼機重新啟動中"}
