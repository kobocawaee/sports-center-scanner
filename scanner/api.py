"""主系統 HTTP API 用戶端。

- 登入後的身分存在 cookie，由 requests.Session 保存。
- 後端錯誤格式為 {"error": {"code", "message", "details"}}，這裡轉成 ApiError(code, status, details)，
  上層只依 code 判斷，不比對 message 文字。
- 收到 401（登入過期）時自動重新登入一次再重送；401 代表後端沒有處理這次請求，所以重送 POST 是安全的。
"""

from __future__ import annotations

import logging
import threading
from typing import Any

import requests

log = logging.getLogger(__name__)

API_PREFIX = "/api/v1"

# 掃碼機自己產生的錯誤 code（非後端回傳）
NETWORK_ERROR = "NETWORK_ERROR"
BAD_RESPONSE = "BAD_RESPONSE"


class ApiError(Exception):
    def __init__(self, code: str, status: int | None = None, details: dict[str, Any] | None = None):
        super().__init__(code)
        self.code = code
        self.status = status
        self.details = details or {}

    def __repr__(self) -> str:
        return f"ApiError({self.code!r}, status={self.status}, details={self.details})"


class ApiClient:
    def __init__(self, base_url: str, username: str, password: str, timeout: float = 5.0,
                 session: requests.Session | None = None):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout
        self.session = session or requests.Session()
        self.me: dict[str, Any] | None = None
        self._lock = threading.Lock()  # 同一時間只送一個請求，避免重新登入時互相干擾

    # ---- 登入 ----

    def login(self) -> dict[str, Any]:
        """工作人員與教練都用 staff 登入。帳密錯誤會丟 ApiError("INVALID_CREDENTIALS")。"""
        resp = self._send("POST", "/auth/staff/login",
                          json={"username": self.username, "password": self.password})
        self.me = self._parse(resp)
        log.info("已登入：%s（角色 %s）", self.username, self.me.get("role"))
        return self.me

    # ---- 一般請求 ----

    def get(self, path: str, **kwargs: Any) -> Any:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> Any:
        return self.request("POST", path, **kwargs)

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        with self._lock:
            if self.me is None:
                self.login()
            resp = self._send(method, path, **kwargs)
            if resp.status_code == 401:
                log.info("登入已過期，重新登入一次")
                self.me = None
                self.login()
                resp = self._send(method, path, **kwargs)
            return self._parse(resp)

    # ---- 內部 ----

    def _send(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        kwargs.setdefault("timeout", self.timeout)
        try:
            return self.session.request(method, self.base_url + API_PREFIX + path, **kwargs)
        except requests.RequestException as e:
            log.warning("連線失敗：%s %s：%s", method, path, e)
            raise ApiError(NETWORK_ERROR) from e

    @staticmethod
    def _parse(resp: requests.Response) -> Any:
        if resp.ok:
            if resp.status_code == 204 or not resp.content:
                return None
            try:
                return resp.json()
            except ValueError as e:
                raise ApiError(BAD_RESPONSE, resp.status_code) from e
        try:
            err = resp.json()["error"]
            code = err["code"]
            details = err.get("details") or {}
        except (ValueError, KeyError, TypeError):
            code, details = f"HTTP_{resp.status_code}", {}
        raise ApiError(code, resp.status_code, details)
