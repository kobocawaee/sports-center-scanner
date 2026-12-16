import pytest
import requests

pytest.importorskip("flask")  # 總頁面的套件只裝在跑總頁面的電腦上，板子上跳過這些測試

from conftest import make_response  # noqa: E402
from manager.app import create_app
from manager.config import BoardEntry, ManagerConfig, load_manager_config

BOARD_A = "http://board-a:8080"
BOARD_B = "http://board-b:8080"


class FakeMain:
    """假的主系統 requests.Session：依帳號回不同角色。"""
    roles = {"ops": "ops_manager", "admin": "sys_admin", "front": "front_desk", "coach": "coach"}

    def __init__(self):
        self.logged_in = None

    def post(self, url, json, timeout):
        if url.endswith("/auth/staff/login"):
            if json["password"] != "pw" or json["username"] not in self.roles:
                return make_response(401, {"error": {"code": "INVALID_CREDENTIALS"}})
            self.logged_in = json["username"]
            return make_response(200, {"kind": "staff", "id": 1, "role": self.roles[json["username"]]})
        raise AssertionError(url)

    def get(self, url, params=None, timeout=None):
        assert self.logged_in
        if url.endswith("/venues"):
            data = {"entry": [{"id": 4, "name": "健身房", "usage_mode": "entry"}],
                    "course": [{"id": 6, "name": "瑜伽教室", "usage_mode": "course"}]}[params["usage_mode"]]
            return make_response(200, data)
        raise AssertionError(url)


class FakeBoards:
    """假的板子管理 API：board-a 正常、board-b 連不到。"""

    def __init__(self):
        self.calls = []

    def request(self, method, url, headers=None, **kw):
        self.calls.append((method, url, headers, kw))
        if url.startswith(BOARD_B):
            raise requests.ConnectionError("down")
        assert headers["Authorization"] == "Bearer token-a"
        path = url[len(BOARD_A):]
        if path == "/api/status":
            return make_response(200, {"name": "健身房入口", "mode": "entry", "mode_label": "入場", "venue_id": 4,
                                       "venue_name": "健身房", "accounts": ["front"], "camera_ok": True,
                                       "main_system": {"url": "x", "ok": True}, "last_scan": None,
                                       "started_at": "2026-11-23T10:00:00+08:00"})
        if path == "/api/config":
            if method == "PUT":
                if kw["json"].get("venue_id") == 99:
                    return make_response(400, {"error": "venue_id=99 不是入場制場地"})
                return make_response(200, {"ok": True, "message": "已儲存"})
            return make_response(200, {"name": "健身房入口", "mode": "entry", "venue_id": 4,
                                       "accounts": [{"username": "front"}]})
        if path == "/api/scans":
            return make_response(200, {"items": [
                {"id": 2, "at": "2026-11-23T10:05:00+08:00", "member_no": "M000001", "ok": True, "warn": False},
                {"id": 1, "at": "2026-11-23T10:01:00+08:00", "member_no": "M000002", "ok": False, "warn": False}]})
        raise AssertionError(path)


@pytest.fixture
def client():
    cfg = ManagerConfig(secret_key="test", boards=[BoardEntry(BOARD_A, "token-a", "A"),
                                                   BoardEntry(BOARD_B, "token-b", "B")])
    boards = FakeBoards()
    app = create_app(cfg, http=boards, session_factory=FakeMain)
    app.testing = True
    c = app.test_client()
    c.boards = boards
    return c


def login(c, username="ops", password="pw"):
    return c.post("/login", data={"username": username, "password": password})


FETCH = {"X-Requested-With": "fetch"}


def test_pages_require_login(client):
    assert client.get("/").status_code == 302
    assert client.get("/api/boards").status_code == 401


@pytest.mark.parametrize("username,ok", [("ops", True), ("admin", True), ("front", False), ("coach", False)])
def test_only_ops_and_admin_can_login(client, username, ok):
    r = login(client, username)
    assert (r.status_code == 302) == ok
    if not ok:
        assert "只有營運主管與系統管理員" in r.get_data(as_text=True)


def test_wrong_password(client):
    r = login(client, password="nope")
    assert r.status_code == 401 and "帳號或密碼錯誤" in r.get_data(as_text=True)


def test_board_list_tolerates_offline_board(client):
    login(client)
    boards = client.get("/api/boards").get_json()
    assert boards[0]["online"] and boards[0]["name"] == "健身房入口"
    assert not boards[1]["online"] and boards[1]["name"] == "B" and "連不到" in boards[1]["error"]


def test_index_and_board_pages_render(client):
    login(client)
    assert "掃碼機" in client.get("/").get_data(as_text=True)
    html = client.get("/boards/0").get_data(as_text=True)
    assert BOARD_A + "/stream" in html and "課程點名" in html
    assert client.get("/boards/9").status_code == 404
    scans = client.get("/scans").get_data(as_text=True)
    assert "掃碼紀錄" in scans and "<option value=\"0\">A</option>" in scans


def test_put_config_needs_fetch_header(client):
    login(client)
    body = {"mode": "entry", "venue_id": 4, "accounts": [{"username": "front"}]}
    assert client.put("/api/boards/0/config", json=body).status_code == 403    # 跨站表單送不出這個標頭
    r = client.put("/api/boards/0/config", json=body, headers=FETCH)
    assert r.status_code == 200 and r.get_json()["message"] == "已儲存"


def test_put_config_passes_board_validation_error(client):
    login(client)
    r = client.put("/api/boards/0/config", json={"mode": "entry", "venue_id": 99, "accounts": []}, headers=FETCH)
    assert r.status_code == 400 and "不是入場制" in r.get_json()["error"]
    r = client.put("/api/boards/1/config", json={}, headers=FETCH)
    assert r.status_code == 502                                              # 板子連不到：不是 401


def test_venues_use_logged_in_user(client):
    login(client)
    assert client.get("/api/venues?usage_mode=course").get_json() == [{"id": 6, "name": "瑜伽教室"}]
    assert client.get("/api/venues?usage_mode=bogus").status_code == 400


def test_scans_merge_and_report_offline(client):
    login(client)
    data = client.get("/api/scans?member_no=M000001").get_json()
    assert [r["id"] for r in data["items"]] == [2, 1]
    assert data["items"][0]["board_name"] == "A"
    assert data["errors"] and data["errors"][0].startswith("B：")
    sent = [kw["params"] for m, url, h, kw in client.boards.calls if url.endswith("/api/scans")]
    assert sent[0]["member_no"] == "M000001"


def test_logout(client):
    login(client)
    client.post("/logout")
    assert client.get("/api/boards").status_code == 401


def test_load_manager_config(tmp_path):
    p = tmp_path / "manager.toml"
    p.write_text('[main_system]\nbase_url = "http://x:8001/"\n\n[[boards]]\nurl = "http://b:8080/"\ntoken = "t"\n',
                 encoding="utf-8")
    cfg = load_manager_config(p)
    assert cfg.main_system_url == "http://x:8001"
    assert cfg.boards == [BoardEntry("http://b:8080", "t", "")]
    p.write_text('[[boards]]\nurl = "http://b:8080"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="token"):
        load_manager_config(p)


def test_login_cookie_does_not_clash_with_main_system(client):
    # 主系統的登入 cookie 叫 session；同在 localhost 時名字一樣會互相覆蓋、互相登出
    r = login(client)
    names = [h.split("=", 1)[0] for h in r.headers.getlist("Set-Cookie")]
    assert names == ["scanner_manager_session"]
    client.set_cookie("session", "main-system-token", domain="localhost")   # 主系統的 cookie 不影響總頁面
    assert client.get("/api/boards").status_code == 200
