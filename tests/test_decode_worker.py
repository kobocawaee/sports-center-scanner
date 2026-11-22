import threading
import time

import numpy as np

from scanner.app import DecodeWorker


class SlowDecoder:
    """假的解碼器：每張畫面要花 delay 秒，回傳畫面左上角像素值當作內容。"""

    def __init__(self, delay: float):
        self.delay = delay
        self.seen: list[int] = []
        self.started = threading.Event()

    def decode(self, frame):
        self.started.set()
        time.sleep(self.delay)
        value = int(frame[0, 0, 0])
        self.seen.append(value)
        return f"M{value:06d}", np.array([[0, 0], [1, 0], [1, 1], [0, 1]])


def frame(value: int) -> np.ndarray:
    return np.full((4, 4, 3), value, np.uint8)


def wait_for(pred, timeout=2.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


def test_only_latest_frame_is_decoded():
    dec = SlowDecoder(0.2)
    got = []
    w = DecodeWorker(dec, got.append)
    w.start()
    try:
        w.submit(frame(1))
        assert dec.started.wait(1)        # 第 1 張開始解碼
        for v in (2, 3, 4):               # 解碼期間又來了 3 張
            w.submit(frame(v))
        assert wait_for(lambda: len(got) >= 2)
        time.sleep(0.3)
        assert dec.seen == [1, 4]         # 中間的 2、3 被丟掉，不排隊
        assert got == ["M000001", "M000004"]
    finally:
        w.stop()


def test_submit_copies_frame():
    dec = SlowDecoder(0.0)
    got = []
    w = DecodeWorker(dec, got.append)
    f = frame(7)
    w.submit(f)
    f[:] = 99                             # 呼叫端之後在原圖上畫字，不影響要解碼的那張
    w.start()
    try:
        assert wait_for(lambda: got)
        assert got == ["M000007"]
    finally:
        w.stop()


def test_points_expire():
    clock = [100.0]
    dec = SlowDecoder(0.0)
    w = DecodeWorker(dec, lambda text: None, clock=lambda: clock[0])
    w.start()
    try:
        w.submit(frame(1))
        assert wait_for(lambda: w.points is not None)
        clock[0] += 0.6
        assert w.points is None
    finally:
        w.stop()


def test_callback_error_does_not_kill_worker():
    dec = SlowDecoder(0.0)
    calls = []

    def boom(text):
        calls.append(text)
        raise RuntimeError("boom")

    w = DecodeWorker(dec, boom)
    w.start()
    try:
        w.submit(frame(1))
        assert wait_for(lambda: len(calls) == 1)
        w.submit(frame(2))
        assert wait_for(lambda: len(calls) == 2)
    finally:
        w.stop()
