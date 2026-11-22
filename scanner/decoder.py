"""QR code 解碼與重複掃碼過濾（CPU，OpenCV 內建 QRCodeDetector）。"""

from __future__ import annotations

import re
import time
from typing import Callable

import cv2
import numpy as np


class QrDecoder:
    def __init__(self) -> None:
        self._detector = cv2.QRCodeDetector()

    def decode(self, frame: np.ndarray) -> tuple[str, np.ndarray | None]:
        """回傳 (內容, 四個角點)。沒有 QR code 時內容為空字串。"""
        try:
            text, points, _ = self._detector.detectAndDecode(frame)
        except cv2.error:
            return "", None
        text = (text or "").strip()
        if not text or points is None:
            return text, None
        return text, points.reshape(-1, 2).astype(int)


class Deduper:
    """同一個值在 window_sec 秒內只放行一次。

    以「最後一次看到」的時間計算：會員一直把 QR code 放在鏡頭前，不會每 N 秒又處理一次，
    要移開超過 N 秒後再掃才算新的一次。
    """

    def __init__(self, window_sec: float, clock: Callable[[], float] = time.monotonic):
        self.window_sec = window_sec
        self._clock = clock
        self._last_seen: dict[str, float] = {}

    def accept(self, value: str) -> bool:
        now = self._clock()
        last = self._last_seen.get(value)
        self._last_seen[value] = now
        # 清掉過期的紀錄，避免一直長大
        if len(self._last_seen) > 256:
            self._last_seen = {k: t for k, t in self._last_seen.items() if now - t < self.window_sec}
        return last is None or now - last >= self.window_sec


class MemberNoFilter:
    def __init__(self, pattern: str):
        self._re = re.compile(pattern)

    def is_member_no(self, text: str) -> bool:
        return bool(self._re.fullmatch(text))
