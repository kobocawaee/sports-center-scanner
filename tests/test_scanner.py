import time

import cv2
import numpy as np
import qrcode

from scanner.app import Scanner
from scanner.config import AppConfig
from scanner.decoder import Deduper, MemberNoFilter, QrDecoder
from scanner.modes import ScanResult


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_deduper_window_counts_from_last_seen():
    clock = Clock()
    d = Deduper(5, clock)
    assert d.accept("M000001")
    clock.t += 3
    assert not d.accept("M000001")      # 5 秒內重複
    assert d.accept("M000002")          # 不同編號不受影響
    clock.t += 3
    assert not d.accept("M000001")      # 一直放在鏡頭前，持續不處理
    clock.t += 5.1
    assert d.accept("M000001")          # 移開超過 5 秒後再掃


def test_member_no_filter():
    f = MemberNoFilter(r"^M\d{6}$")
    assert f.is_member_no("M000001")
    assert not f.is_member_no("https://example.com")
    assert not f.is_member_no("M0000011")


def test_decoder_reads_generated_qr():
    img = np.array(qrcode.make("M000001", box_size=8, border=4).convert("RGB"))[:, :, ::-1].copy()
    frame = np.full((720, 1280, 3), 255, np.uint8)
    frame[100:100 + img.shape[0], 300:300 + img.shape[1]] = img
    text, points = QrDecoder().decode(frame)
    assert text == "M000001"
    assert points is not None and len(points) == 4


def test_decoder_empty_frame():
    text, points = QrDecoder().decode(np.zeros((480, 640, 3), np.uint8))
    assert text == "" and points is None


def _scanner(calls, clock):
    cfg = AppConfig()
    cfg.scanner.venue_id = 4
    cfg.scanner.dedupe_sec = 5
    cfg.display.result_sec = 4

    def fake_process(mode, api, venue_id, member_no):
        calls.append((mode, venue_id, member_no))
        return ScanResult(True, "王小明 歡迎入場", "在場 1 / 60 人", member_no)

    return Scanner(cfg, apis=None, clock=clock, process_fn=fake_process)


def _wait_for(pred, timeout=2.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


def test_scanner_processes_once_and_shows_result():
    calls, clock = [], Clock()
    s = _scanner(calls, clock)
    s.start()
    try:
        assert s.feed("M000001")
        assert not s.feed("M000001")       # 重複掃到
        assert _wait_for(lambda: s.status.state == "ok")
        assert calls == [("entry", 4, "M000001")]
        assert s.status.title == "王小明 歡迎入場"
        clock.t += 4.1
        assert s.status.state == "idle"    # 結果顯示 result_sec 秒後消失
    finally:
        s.stop()


def test_scanner_rejects_non_member_qr():
    calls, clock = [], Clock()
    s = _scanner(calls, clock)
    assert not s.feed("hello")
    assert s.status.state == "fail" and s.status.title == "不是會員 QR code"
    assert calls == []
