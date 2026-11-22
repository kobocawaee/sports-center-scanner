import pytest
import requests

from conftest import LOGIN_OK, error, make_response
from scanner.app import HeaderRefresher, fallback_header, startup
from scanner.config import AppConfig
from scanner.modes import SetupError

OCCUPANCY = make_response(200, [{"venue_id": 4, "name": "健身房", "current": 0, "capacity": 60}])


def cfg(venue_id=4):
    c = AppConfig()
    c.scanner.mode = "entry"
    c.scanner.venue_id = venue_id
    return c


def test_startup_ok(api, fake):
    fake.add("GET", "/venues/occupancy", OCCUPANCY)
    assert startup(cfg(), api) == "入場 · 健身房"


def test_startup_offline_returns_none(api, fake):
    fake.routes[("POST", "/auth/staff/login")] = [requests.ConnectionError("refused")]
    assert startup(cfg(), api) is None
    assert fallback_header(cfg()) == "入場 · 場地 #4"


def test_startup_bad_credentials_raise(api, fake):
    fake.routes[("POST", "/auth/staff/login")] = [error(401, "INVALID_CREDENTIALS")]
    with pytest.raises(SetupError):
        startup(cfg(), api)


def test_refresher_updates_header_after_connection_returns(api, fake):
    headers = []
    r = HeaderRefresher(cfg(), api, headers.append)
    fake.routes[("POST", "/auth/staff/login")] = [requests.ConnectionError("refused")]
    assert r.try_once() is False            # 還連不到：之後再試
    assert headers == []
    fake.routes[("POST", "/auth/staff/login")] = [LOGIN_OK]
    fake.add("GET", "/venues/occupancy", OCCUPANCY)
    assert r.try_once() is True             # 連上了：更新標題、不再重試
    assert headers == ["入場 · 健身房"]


def test_refresher_stops_on_config_error(api, fake):
    headers = []
    fake.add("GET", "/venues/occupancy", OCCUPANCY)
    r = HeaderRefresher(cfg(venue_id=99), api, headers.append)
    assert r.try_once() is True             # 場地 id 錯誤：再試也沒用，只記 log
    assert headers == []
