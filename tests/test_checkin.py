import pytest

from conftest import error, make_response
from scanner.modes import SetupError, location_name, process

NOW = "2026-11-22T12:58:00+08:00"


def cand(id_, venue_id, start, end, in_window, venue_name="羽球場A"):
    return {
        "id": id_, "venue": {"id": venue_id, "name": venue_name}, "use_date": "2026-11-22",
        "start_at": f"2026-11-22T{start}:00+08:00", "end_at": f"2026-11-22T{end}:00+08:00",
        "window_start": "", "window_end": "", "in_window": in_window,
    }


def candidates(*items):
    return make_response(200, {"member": {"id": 1, "member_no": "M000001", "name": "王小明"},
                               "server_now": NOW, "candidates": list(items)})


def checkin_ok(id_, start, end, venue_name="羽球場A"):
    return make_response(200, {"id": id_, "status": "in_use", "venue": {"id": 1, "name": venue_name},
                               "start_at": f"2026-11-22T{start}:00+08:00", "end_at": f"2026-11-22T{end}:00+08:00"})


def test_checkin_success(api, fake):
    fake.add("GET", "/counter/checkin-candidates", candidates(cand(10, 1, "13:00", "14:00", True)))
    fake.add("POST", "/reservations/10/check-in", checkin_ok(10, "13:00", "14:00"))
    r = process("checkin", api, 1, "M000001")
    assert r.ok
    assert (r.title, r.detail) == ("王小明 點交完成", "羽球場A 13:00–14:00")
    assert fake.calls[1][2]["params"] == {"member_no": "M000001"}


def test_only_this_venue_is_checked_in(api, fake):
    # 會員同時在羽球場B（id 2）也有預約，這台在羽球場A（id 1），只能點交 A 的
    fake.add("GET", "/counter/checkin-candidates", candidates(
        cand(20, 2, "13:00", "14:00", True, "羽球場B"), cand(10, 1, "13:00", "14:00", True)))
    fake.add("POST", "/reservations/10/check-in", checkin_ok(10, "13:00", "14:00"))
    assert process("checkin", api, 1, "M000001").ok
    assert "POST /reservations/20/check-in" not in fake.paths()


def test_other_venue_only_means_no_candidate(api, fake):
    fake.add("GET", "/counter/checkin-candidates", candidates(cand(20, 2, "13:00", "14:00", True, "羽球場B")))
    r = process("checkin", api, 1, "M000001")
    assert not r.ok and r.code == "NO_CHECKIN_CANDIDATE"
    assert not any("check-in" in p for p in fake.paths())


def test_backend_no_candidate(api, fake):
    fake.add("GET", "/counter/checkin-candidates", error(404, "NO_CHECKIN_CANDIDATE"))
    r = process("checkin", api, 1, "M000001")
    assert not r.ok and r.title == "查無本場地今天待點交的預約"


def test_prefers_reservation_in_window(api, fake):
    fake.add("GET", "/counter/checkin-candidates", candidates(
        cand(11, 1, "18:00", "19:00", False), cand(10, 1, "13:00", "14:00", True)))
    fake.add("POST", "/reservations/10/check-in", checkin_ok(10, "13:00", "14:00"))
    assert process("checkin", api, 1, "M000001").ok


def test_outside_window_lets_backend_explain(api, fake):
    # 都不在時間窗內：選開始時間最接近現在的那筆送出，由後端回覆原因
    fake.add("GET", "/counter/checkin-candidates", candidates(
        cand(11, 1, "18:00", "19:00", False), cand(10, 1, "14:00", "15:00", False)))
    fake.add("POST", "/reservations/10/check-in", error(422, "CHECKIN_WINDOW_CLOSED", {
        "reason": "too_early", "window_start": "2026-11-22T13:50:00+08:00", "window_end": "2026-11-22T14:10:00+08:00"}))
    r = process("checkin", api, 1, "M000001")
    assert not r.ok and r.code == "CHECKIN_WINDOW_CLOSED"
    assert (r.title, r.detail) == ("還沒到點交時間", "可點交時間 13:50–14:10")


def test_too_late_message(api, fake):
    fake.add("GET", "/counter/checkin-candidates", candidates(cand(10, 1, "12:00", "13:00", False)))
    fake.add("POST", "/reservations/10/check-in", error(422, "CHECKIN_WINDOW_CLOSED", {
        "reason": "too_late", "window_start": "2026-11-22T11:50:00+08:00", "window_end": "2026-11-22T12:10:00+08:00"}))
    assert process("checkin", api, 1, "M000001").title == "已超過點交時間"


def test_location_checks_reservation_venue(api, fake):
    fake.add("GET", "/venues", make_response(200, [{"id": 1, "name": "羽球場A", "usage_mode": "reservation"}]))
    assert location_name("checkin", api, 1) == "羽球場A"
    assert fake.calls[-1][2]["params"] == {"usage_mode": "reservation"}
    with pytest.raises(SetupError):
        location_name("checkin", api, 4)
