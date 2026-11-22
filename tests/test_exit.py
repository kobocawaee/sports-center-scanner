from conftest import error, make_response
from scanner.modes import location_name, process


def exit_out(**over):
    base = {
        "entry_id": 1, "member_no": "M000001", "member_name": "王小明", "venue_id": 4, "venue_name": "健身房",
        "entry_at": "2026-11-22T13:25:00+08:00", "exit_at": "2026-11-22T14:10:00+08:00",
        "stay_minutes": 45, "billable_hours": 1, "deducted": 0, "shortfall_hours": 0,
        "occupancy": 3, "capacity": 60,
        "ticket": {"id": 1, "kind": "punch_card", "remaining_uses": 9, "end_date": "2027-02-19"},
    }
    base.update(over)
    return base


def test_exit_within_one_hour(api, fake):
    fake.add("POST", "/venues/4/exit-scan", make_response(200, exit_out()))
    r = process("exit", api, 4, "M000001")
    assert r.ok and not r.warn
    assert r.title == "王小明 出場成功"
    assert r.detail.split("\n") == ["停留 45 分鐘，計 1 小時", "票券剩餘 9 次"]
    assert fake.calls[-1][1] == "/venues/4/exit-scan"
    assert fake.calls[-1][2]["json"] == {"member_no": "M000001"}


def test_exit_extra_hours_deducted(api, fake):
    fake.add("POST", "/venues/4/exit-scan", make_response(200, exit_out(
        stay_minutes=150, billable_hours=3, deducted=2,
        ticket={"id": 1, "kind": "punch_card", "remaining_uses": 7, "end_date": "2027-02-19"})))
    r = process("exit", api, 4, "M000001")
    assert r.ok and not r.warn
    assert "超過 1 小時，加扣 2 次" in r.detail
    assert "票券剩餘 7 次" in r.detail


def test_exit_shortfall_is_warning(api, fake):
    fake.add("POST", "/venues/4/exit-scan", make_response(200, exit_out(
        stay_minutes=200, billable_hours=4, deducted=1, shortfall_hours=2,
        ticket={"id": 1, "kind": "punch_card", "remaining_uses": 0, "end_date": "2027-02-19"})))
    r = process("exit", api, 4, "M000001")
    assert r.ok and r.warn
    assert "次數不足，還差 2 小時，請洽櫃台" in r.detail


def test_exit_monthly_ticket_hides_remaining(api, fake):
    fake.add("POST", "/venues/5/exit-scan", make_response(200, exit_out(
        venue_id=5, ticket={"id": 3, "kind": "monthly", "remaining_uses": None, "end_date": "2026-12-22"})))
    r = process("exit", api, 5, "M000001")
    assert r.ok
    assert r.detail == "停留 45 分鐘，計 1 小時"


def test_exit_without_entry(api, fake):
    fake.add("POST", "/venues/4/exit-scan", error(404, "NO_ENTRY_RECORD"))
    r = process("exit", api, 4, "M000001")
    assert not r.ok and r.code == "NO_ENTRY_RECORD"
    assert r.title == "查無入場紀錄"


def test_exit_location_uses_occupancy(api, fake):
    fake.add("GET", "/venues/occupancy", make_response(200, [{"venue_id": 4, "name": "健身房", "current": 0, "capacity": 60}]))
    assert location_name("exit", api, 4) == "健身房"
