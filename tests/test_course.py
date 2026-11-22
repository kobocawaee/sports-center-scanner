from datetime import datetime, timezone

import pytest

from conftest import error, make_response
from scanner.api import ApiError
from scanner.messages import describe
from scanner.modes import SetupError, course, location_name, process


def at(hhmm: str, day: str = "2026-11-22") -> datetime:
    return datetime.fromisoformat(f"{day}T{hhmm}:00+08:00")


def sess(id_, classroom_id, start, end, name="瑜伽入門", day="2026-11-22"):
    return {"id": id_, "course_id": 1, "course_name": name, "classroom_id": classroom_id, "classroom_name": "瑜伽教室",
            "session_date": day, "start_at": f"{day}T{start}:00+08:00", "end_at": f"{day}T{end}:00+08:00",
            "status": "open", "enrolled_count": 1, "seat_limit": 10, "waitlist_count": 0}


def roster(session_id, members, start="19:00", end="20:00"):
    return make_response(200, {
        "session_id": session_id, "course_name": "瑜伽入門", "classroom_name": "瑜伽教室",
        "start_at": f"2026-11-22T{start}:00+08:00", "end_at": f"2026-11-22T{end}:00+08:00", "status": "open",
        "enrolled_count": len(members), "seat_limit": 10, "waitlist_count": 0, "roll_call_open": True,
        "members": members})


def member(enrollment_id, member_no="M000001", status="enrolled", name="王小明"):
    return {"enrollment_id": enrollment_id, "member_no": member_no, "name": name, "status": status}


ROLL_OK = make_response(200, {"session_id": 7, "revoked_enrollment_ids": []})


def test_roll_call_marks_attended_only(api, fake):
    fake.add("GET", "/coach/sessions", make_response(200, [sess(7, 6, "19:00", "20:00")]))
    fake.add("GET", "/sessions/7/roster", roster(7, [member(30, "M000002", name="李小華"), member(31)]))
    fake.add("POST", "/sessions/7/roll-call", ROLL_OK)
    r = course(api, 6, "M000001", now=at("18:40"))
    assert r.ok
    assert (r.title, r.detail) == ("王小明 點名完成", "瑜伽入門 19:00–20:00")
    sent = fake.calls[-1][2]["json"]
    assert sent == {"marks": [{"enrollment_id": 31, "result": "attended"}]}  # 只送這位會員、只送 attended


def test_never_sends_absent(api, fake):
    # 會員先前被標缺席，掃碼代表人到了：送 attended（後端會自動撤銷違規），絕不送 absent
    fake.add("GET", "/coach/sessions", make_response(200, [sess(7, 6, "19:00", "20:00")]))
    fake.add("GET", "/sessions/7/roster", roster(7, [member(31, status="absent")]))
    fake.add("POST", "/sessions/7/roll-call", ROLL_OK)
    assert course(api, 6, "M000001", now=at("19:10")).ok
    for method, path, kwargs in fake.calls:
        if path.endswith("/roll-call"):
            assert all(m["result"] == "attended" for m in kwargs["json"]["marks"])


def test_already_attended_does_not_post(api, fake):
    fake.add("GET", "/coach/sessions", make_response(200, [sess(7, 6, "19:00", "20:00")]))
    fake.add("GET", "/sessions/7/roster", roster(7, [member(31, status="attended")]))
    r = course(api, 6, "M000001", now=at("19:10"))
    assert r.ok and r.title == "王小明 已點過名"
    assert not any(p.endswith("/roll-call") for p in fake.paths())


def test_not_on_roster(api, fake):
    fake.add("GET", "/coach/sessions", make_response(200, [sess(7, 6, "19:00", "20:00")]))
    fake.add("GET", "/sessions/7/roster", roster(7, [member(30, "M000002")]))
    with pytest.raises(ApiError) as e:
        course(api, 6, "M000001", now=at("19:00"))
    assert e.value.code == "NOT_ON_ROSTER"
    assert describe(e.value.code, e.value.details) == ("不在本場次名單內", "瑜伽入門 19:00–20:00")
    assert not any(p.endswith("/roll-call") for p in fake.paths())


@pytest.mark.parametrize("now,expect_id", [
    ("18:29", None),   # 開始前 30 分鐘以前
    ("18:30", 7),      # 開始前 30 分鐘
    ("20:00", 7),      # 結束時間（含）
    ("20:01", None),   # 已結束
])
def test_current_session_window(api, fake, now, expect_id):
    fake.add("GET", "/coach/sessions", make_response(200, [sess(7, 6, "19:00", "20:00")]))
    fake.add("GET", "/sessions/7/roster", roster(7, [member(31)]))
    fake.add("POST", "/sessions/7/roll-call", ROLL_OK)
    if expect_id is None:
        with pytest.raises(ApiError) as e:
            course(api, 6, "M000001", now=at(now))
        assert e.value.code == "NO_CURRENT_SESSION"
    else:
        assert course(api, 6, "M000001", now=at(now)).ok


def test_ignores_other_classroom_and_other_day(api, fake):
    fake.add("GET", "/coach/sessions", make_response(200, [
        sess(8, 9, "19:00", "20:00"),                         # 別間教室
        sess(9, 6, "19:00", "20:00", day="2026-11-23"),       # 明天
    ]))
    with pytest.raises(ApiError) as e:
        course(api, 6, "M000001", now=at("19:00"))
    assert e.value.code == "NO_CURRENT_SESSION"
    assert e.value.details == {}


def test_no_current_session_shows_next(api, fake):
    fake.add("GET", "/coach/sessions", make_response(200, [sess(7, 6, "19:00", "20:00")]))
    with pytest.raises(ApiError) as e:
        course(api, 6, "M000001", now=at("17:00"))
    assert describe(e.value.code, e.value.details) == ("目前沒有可點名的場次", "下一場 19:00 瑜伽入門")


def test_process_uses_real_clock_without_crashing(api, fake):
    fake.add("GET", "/coach/sessions", make_response(200, []))
    r = process("course", api, 6, "M000001")
    assert not r.ok and r.code == "NO_CURRENT_SESSION"


def test_backend_roll_call_errors(api, fake):
    fake.add("GET", "/coach/sessions", make_response(200, [sess(7, 6, "19:00", "20:00")]))
    fake.add("GET", "/sessions/7/roster", roster(7, [member(31)]))
    fake.add("POST", "/sessions/7/roll-call", error(422, "ROLL_CALL_CLOSED"))
    with pytest.raises(ApiError) as e:
        course(api, 6, "M000001", now=at("19:10"))
    assert e.value.code == "ROLL_CALL_CLOSED"


def test_utc_clock_is_converted(api, fake):
    # 板子的系統時區若是 UTC，傳進來的時間也要換成台北時間比較
    fake.add("GET", "/coach/sessions", make_response(200, [sess(7, 6, "19:00", "20:00")]))
    fake.add("GET", "/sessions/7/roster", roster(7, [member(31)]))
    fake.add("POST", "/sessions/7/roll-call", ROLL_OK)
    utc_now = at("19:10").astimezone(timezone.utc)
    assert utc_now.hour == 11
    assert course(api, 6, "M000001", now=utc_now).ok


def test_location_checks_classroom(api, fake):
    fake.add("GET", "/venues", make_response(200, [{"id": 6, "name": "瑜伽教室", "usage_mode": "course"}]))
    assert location_name("course", api, 6) == "瑜伽教室"
    assert fake.calls[-1][2]["params"] == {"usage_mode": "course"}
    with pytest.raises(SetupError):
        location_name("course", api, 1)
