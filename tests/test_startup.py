import pytest
import requests

from conftest import LOGIN_OK, error, make_response
from scanner.api import ApiClient
from scanner.app import HeaderRefresher, fallback_header, make_header, startup
from scanner.config import AppConfig
from scanner.modes import SetupError

OCCUPANCY = make_response(200, [{"venue_id": 4, "name": "健身房", "current": 0, "capacity": 60}])


def cfg(venue_id=4, mode="entry"):
    c = AppConfig()
    c.scanner.mode = mode
    c.scanner.venue_id = venue_id
    return c


def test_startup_ok(api, fake):
    fake.add("GET", "/venues/occupancy", OCCUPANCY)
    assert startup(cfg(), api) == "健身房"
    assert make_header(cfg(), "健身房") == "入場 · 健身房"


def test_startup_offline_returns_none(api, fake):
    fake.routes[("POST", "/auth/staff/login")] = [requests.ConnectionError("refused")]
    assert startup(cfg(), api) is None
    assert fallback_header(cfg()) == "入場 · 場地 #4"


def test_startup_bad_credentials_raise(api, fake):
    fake.routes[("POST", "/auth/staff/login")] = [error(401, "INVALID_CREDENTIALS")]
    with pytest.raises(SetupError):
        startup(cfg(), api)


def test_startup_checks_permission(api, fake):
    # 教練帳號拿去跑入場模式：沒有 entry_scan 權限
    fake.routes[("POST", "/auth/staff/login")] = [make_response(200, {
        "kind": "staff", "id": 3, "role": "coach", "permissions": ["take_attendance", "view_own_schedule"]})]
    with pytest.raises(SetupError, match="沒有入場的權限"):
        startup(cfg(), api)


def test_startup_logs_in_every_coach(fake):
    a = ApiClient("http://test", "coach_a", "pw", session=fake)
    b = ApiClient("http://test", "coach_b", "pw", session=fake)
    fake.add("GET", "/venues", make_response(200, [{"id": 6, "name": "瑜伽教室"}]))
    assert startup(cfg(6, "course"), [a, b]) == "瑜伽教室"
    logins = [kw["json"]["username"] for m, p, kw in fake.calls if p == "/auth/staff/login"]
    assert logins == ["coach_a", "coach_b"]


def test_refresher_updates_header_after_connection_returns(api, fake):
    names = []
    r = HeaderRefresher(cfg(), api, names.append)
    fake.routes[("POST", "/auth/staff/login")] = [requests.ConnectionError("refused")]
    assert r.try_once() is False            # 還連不到：之後再試
    assert names == []
    fake.routes[("POST", "/auth/staff/login")] = [LOGIN_OK]
    fake.add("GET", "/venues/occupancy", OCCUPANCY)
    assert r.try_once() is True             # 連上了：更新場地名稱、不再重試
    assert names == ["健身房"]


def test_refresher_stops_on_config_error(api, fake):
    names = []
    fake.add("GET", "/venues/occupancy", OCCUPANCY)
    r = HeaderRefresher(cfg(venue_id=99), api, names.append)
    assert r.try_once() is True             # 場地 id 錯誤：再試也沒用，只記 log
    assert names == []


def test_startup_names_the_bad_account():
    from conftest import FakeSession
    fake = FakeSession()
    good = ApiClient("http://test", "demo_coach", "pw", session=fake)
    bad = ApiClient("http://test", "no_such_coach", "x", session=fake)
    fake.add("POST", "/auth/staff/login", LOGIN_OK, error(401, "INVALID_CREDENTIALS"))
    with pytest.raises(SetupError, match="帳號 no_such_coach：帳號或密碼錯誤"):
        startup(cfg(6, "course"), [good, bad])
