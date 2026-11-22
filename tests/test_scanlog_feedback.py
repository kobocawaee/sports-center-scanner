import time
from datetime import datetime, timedelta

from scanner.app import Scanner
from scanner.agent import Runtime
from scanner.config import AppConfig, FeedbackConfig
from scanner.feedback import CommandFeedback, NoFeedback, make_feedback
from scanner.modes import TAIPEI, ScanResult
from scanner.scanlog import ScanLog


def test_scanlog_add_and_query(tmp_path):
    log = ScanLog(tmp_path / "data" / "scans.sqlite3")
    log.add(ScanResult(True, "王小明 歡迎入場", "在場 1 / 60 人", "M000001"), "entry", 4, "健身房")
    log.add(ScanResult(False, "沒有可用的票券", "", "M000002", "NO_VALID_TICKET"), "entry", 4, "健身房")
    log.add(ScanResult(True, "王小明 出場成功", "", "M000001", warn=True), "exit", 4, "健身房")

    items = log.query()
    assert [i["member_no"] for i in items] == ["M000001", "M000002", "M000001"]   # 新的在前
    assert items[0]["warn"] is True and items[1]["ok"] is False
    assert items[1]["code"] == "NO_VALID_TICKET"
    assert [i["mode"] for i in log.query(member_no="M000001")] == ["exit", "entry"]
    page2 = log.query(limit=1, before_id=items[0]["id"])
    assert page2[0]["id"] == items[1]["id"]
    log.close()


def test_scanlog_prunes_old_rows(tmp_path):
    log = ScanLog(tmp_path / "s.sqlite3", keep_days=30)
    old = datetime.now(TAIPEI) - timedelta(days=31)
    log.add(ScanResult(True, "舊的", "", "M000001"), "entry", 4, "健身房", at=old)
    log.add(ScanResult(True, "新的", "", "M000001"), "entry", 4, "健身房")
    assert log.prune() == 1
    assert [i["title"] for i in log.query()] == ["新的"]
    log.close()


def test_make_feedback():
    assert isinstance(make_feedback(FeedbackConfig()), NoFeedback)
    assert isinstance(make_feedback(FeedbackConfig(on_fail="beep")), CommandFeedback)


def test_command_feedback_runs_matching_command():
    calls = []
    fb = CommandFeedback(FeedbackConfig(on_ok="beep short", on_fail="beep long"),
                         popen=lambda cmd, **kw: calls.append((cmd, kw["env"]["SCAN_STATE"], kw["env"]["SCAN_CODE"])))
    fb.notify("ok", ScanResult(True, "x", member_no="M000001"))
    fb.notify("warn", ScanResult(True, "x", member_no="M000001", warn=True))   # 沒設定 on_warn：不執行
    fb.notify("fail", ScanResult(False, "x", member_no="M000001", code="NO_VALID_TICKET"))
    assert calls == [("beep short", "ok", ""), ("beep long", "fail", "NO_VALID_TICKET")]


def test_scanner_logs_and_notifies(tmp_path):
    cfg = AppConfig()
    cfg.scanner.venue_id = 4
    log = ScanLog(tmp_path / "s.sqlite3")
    notified = []

    class Rec(NoFeedback):
        def notify(self, state, result):
            notified.append(state)

    runtime = Runtime(venue_name="健身房")
    s = Scanner(cfg, apis=None, scanlog=log, feedback=Rec(), runtime=runtime,
                process_fn=lambda mode, apis, venue_id, no: ScanResult(False, "沒有可用的票券", "", no,
                                                                        "NO_VALID_TICKET"))
    s.start()
    try:
        assert s.feed("M000001")
        end = time.time() + 2
        while time.time() < end and not log.query():
            time.sleep(0.01)
        item = log.query()[0]
        assert (item["venue_name"], item["code"], item["ok"]) == ("健身房", "NO_VALID_TICKET", False)
        assert notified == ["fail"]
    finally:
        s.stop()
        log.close()
