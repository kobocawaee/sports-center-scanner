"""測試用的假 HTTP session：依序回傳事先排好的回應，並記錄每次送出的請求。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def make_response(status: int, body=None) -> requests.Response:
    resp = requests.Response()
    resp.status_code = status
    resp._content = b"" if body is None else json.dumps(body).encode("utf-8")
    resp.headers["Content-Type"] = "application/json"
    return resp


def error(status: int, code: str, details=None) -> requests.Response:
    return make_response(status, {"error": {"code": code, "message": "（不應被使用）", "details": details or {}}})


class FakeSession:
    def __init__(self):
        self.routes: dict[tuple[str, str], list] = {}
        self.calls: list[tuple[str, str, dict]] = []

    def add(self, method: str, path: str, *responses) -> None:
        self.routes.setdefault((method, path), []).extend(responses)

    def request(self, method, url, **kwargs):
        path = url.split("/api/v1", 1)[1]
        self.calls.append((method, path, kwargs))
        queue = self.routes.get((method, path))
        if not queue:
            raise AssertionError(f"沒有預先設定的回應：{method} {path}")
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    def paths(self) -> list[str]:
        return [f"{m} {p}" for m, p, _ in self.calls]


LOGIN_OK = make_response(200, {"kind": "staff", "id": 2, "role": "front_desk",
                                "permissions": ["entry_scan", "venue_checkin", "take_attendance"]})


@pytest.fixture
def fake():
    s = FakeSession()
    s.add("POST", "/auth/staff/login", LOGIN_OK)
    return s


@pytest.fixture
def api(fake):
    from scanner.api import ApiClient
    return ApiClient("http://test", "user", "pw", session=fake)
