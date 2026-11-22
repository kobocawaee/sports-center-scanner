import pytest
import requests

from conftest import LOGIN_OK, error, make_response
from scanner.api import ApiError


def test_logs_in_before_first_request(api, fake):
    fake.add("GET", "/venues/occupancy", make_response(200, []))
    assert api.get("/venues/occupancy") == []
    assert fake.paths() == ["POST /auth/staff/login", "GET /venues/occupancy"]
    login_call = fake.calls[0]
    assert login_call[2]["json"] == {"username": "user", "password": "pw"}


def test_relogins_once_on_401_then_retries(api, fake):
    api.login()
    fake.add("POST", "/venues/4/entry-scan",
             error(401, "UNAUTHENTICATED"), make_response(201, {"member_name": "王小明"}))
    assert api.post("/venues/4/entry-scan", json={"member_no": "M000001"}) == {"member_name": "王小明"}
    assert fake.paths() == ["POST /auth/staff/login", "POST /venues/4/entry-scan",
                            "POST /auth/staff/login", "POST /venues/4/entry-scan"]


def test_gives_up_after_second_401(api, fake):
    api.login()
    fake.add("GET", "/x", error(401, "UNAUTHENTICATED"))
    with pytest.raises(ApiError) as e:
        api.get("/x")
    assert e.value.code == "UNAUTHENTICATED"
    assert fake.paths().count("GET /x") == 2


def test_bad_credentials_raise(fake):
    from scanner.api import ApiClient
    fake.routes[("POST", "/auth/staff/login")] = [error(401, "INVALID_CREDENTIALS")]
    api = ApiClient("http://test", "u", "wrong", session=fake)
    with pytest.raises(ApiError) as e:
        api.get("/x")
    assert e.value.code == "INVALID_CREDENTIALS"


def test_error_code_and_details_are_parsed(api, fake):
    fake.add("POST", "/venues/4/entry-scan", error(409, "VENUE_FULL", {"current": 60, "capacity": 60}))
    with pytest.raises(ApiError) as e:
        api.post("/venues/4/entry-scan", json={"member_no": "M000001"})
    assert (e.value.code, e.value.status, e.value.details) == ("VENUE_FULL", 409, {"current": 60, "capacity": 60})


def test_non_json_error(api, fake):
    resp = make_response(502)
    resp._content = b"<html>Bad Gateway</html>"
    fake.add("GET", "/x", resp)
    with pytest.raises(ApiError) as e:
        api.get("/x")
    assert e.value.code == "HTTP_502"


def test_network_error(api, fake):
    fake.routes[("POST", "/auth/staff/login")] = [requests.ConnectionError("refused")]
    with pytest.raises(ApiError) as e:
        api.get("/x")
    assert e.value.code == "NETWORK_ERROR"
    assert api.me is None  # 下次請求會再試著登入
    fake.routes[("POST", "/auth/staff/login")] = [LOGIN_OK]
    fake.add("GET", "/x", make_response(200, {"ok": True}))
    assert api.get("/x") == {"ok": True}
