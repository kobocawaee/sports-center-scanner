"""呼叫各板子的管理 API（scanner/agent.py）。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests

from .config import BoardEntry


class BoardError(Exception):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.message = message
        self.status = status


class BoardClient:
    def __init__(self, entry: BoardEntry, timeout: float = 3, http: Any = requests):
        self.entry = entry
        self.timeout = timeout
        self._http = http

    def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        kwargs.setdefault("timeout", self.timeout)
        headers = {"Authorization": f"Bearer {self.entry.token}"}
        try:
            resp = self._http.request(method, self.entry.url + path, headers=headers, **kwargs)
        except requests.RequestException as e:
            raise BoardError("連不到這台掃碼機（板子沒開機、沒連上 Tailscale，或掃碼機沒有執行）") from e
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if resp.status_code >= 400:
            raise BoardError(body.get("error") or f"掃碼機回應錯誤（HTTP {resp.status_code}）", resp.status_code)
        return body

    def status(self) -> dict:
        return self._call("GET", "/api/status")

    def config(self) -> dict:
        return self._call("GET", "/api/config")

    def put_config(self, body: dict) -> dict:
        # 修改設定時板子要實際登入主系統確認，時間給長一點
        return self._call("PUT", "/api/config", json=body, timeout=max(self.timeout, 20))

    def scans(self, params: dict) -> list[dict]:
        return self._call("GET", "/api/scans", params=params)["items"]

    def restart(self) -> dict:
        return self._call("POST", "/api/restart")


def gather(boards: list[BoardClient], fn) -> list[tuple[Any, str | None]]:
    """同時對每台板子做 fn，回傳 [(結果, 錯誤訊息)]；一台沒回應不影響其他台。"""
    def one(b: BoardClient):
        try:
            return fn(b), None
        except BoardError as e:
            return None, e.message

    if not boards:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(boards))) as pool:
        return list(pool.map(one, boards))
