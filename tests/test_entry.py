import pytest

from conftest import error, make_response
from scanner.messages import MESSAGES, describe
from scanner.modes import SetupError, location_name, process

ENTRY_OK = {
    "entry_id": 1, "member_no": "M000001", "member_name": "王小明", "venue_id": 4, "venue_name": "健身房",
    "entry_at": "2026-11-22T10:00:00+08:00", "occupancy": 12, "capacity": 60, "ticket": {},
}


def test_entry_success_shows_name_and_occupancy(api, fake):
    fake.add("POST", "/venues/4/entry-scan", make_response(201, ENTRY_OK))
    r = process("entry", api, 4, "M000001")
    assert r.ok
    assert "王小明" in r.title
    assert r.detail == "在場 12 / 60 人"
    assert fake.calls[-1][2]["json"] == {"member_no": "M000001"}


@pytest.mark.parametrize("status,code", [
    (422, "NO_VALID_TICKET"), (422, "TICKET_EXPIRED"), (422, "TICKET_EXHAUSTED"),
    (409, "ALREADY_INSIDE"), (404, "NOT_FOUND"),
])
def test_entry_errors_use_code_not_message(api, fake, status, code):
    fake.add("POST", "/venues/4/entry-scan", error(status, code))
    r = process("entry", api, 4, "M000001")
    assert not r.ok
    assert r.code == code
    assert r.title == MESSAGES[code]


def test_venue_full_shows_counts(api, fake):
    fake.add("POST", "/venues/4/entry-scan", error(409, "VENUE_FULL", {"current": 60, "capacity": 60}))
    r = process("entry", api, 4, "M000001")
    assert (r.title, r.detail) == ("場內人數已滿", "在場 60 / 60 人")


def test_venue_closed_outside_hours():
    assert describe("VENUE_CLOSED", {"reason": "outside_hours", "open_time": "06:00", "close_time": "22:00"}) \
        == ("不在開放時間內", "開放時間 06:00–22:00")
    assert describe("VENUE_CLOSED", {"reason": "maintenance", "open_time": "06:00", "close_time": "22:00"})[0] \
        == "場地暫停開放"


def test_unknown_code_shows_code():
    title, detail = describe("SOMETHING_NEW")
    assert "SOMETHING_NEW" in detail


def test_unexpected_response_does_not_crash(api, fake):
    fake.add("POST", "/venues/4/entry-scan", make_response(201, {"unexpected": True}))
    r = process("entry", api, 4, "M000001")
    assert not r.ok and r.code == "SCANNER_ERROR"


def test_location_name(api, fake):
    fake.add("GET", "/venues/occupancy", make_response(200, [
        {"venue_id": 4, "name": "健身房", "current": 0, "capacity": 60},
        {"venue_id": 5, "name": "泳池", "current": 0, "capacity": 40}]))
    assert location_name("entry", api, 5) == "泳池"
    with pytest.raises(SetupError):
        location_name("entry", api, 99)
