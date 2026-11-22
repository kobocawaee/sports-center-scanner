"""攝影機來源（webcam／影片檔／網路串流），透過 cv2.VideoCapture 開啟。

做法參考 kneo-roi-line-alert 的 camera.py：
  auto                 Linux 上第一台 USB webcam（略過 Kneo Pi 自己的 vpl_voc 影像輸出節點）。
                       /dev/videoN 的編號重開機可能會變，板子上建議用 auto 或 by-id 路徑。
  /dev/v4l/by-id/...   以 udev 固定名稱指定某台 webcam（也可填 /dev/videoN）
  0, 1, ...            webcam 編號
  "video.mp4"          影片檔
  "rtsp://..."         網路串流
"""

from __future__ import annotations

import logging
import os
import re
import sys
from pathlib import Path
from typing import Any

import cv2

from .config import CameraConfig

log = logging.getLogger(__name__)

SYS_V4L = Path("/sys/class/video4linux")
SKIP_NAMES = ("vpl_voc",)  # Kneo Pi 的影像輸出通道，不是攝影機


def find_webcam_index(sys_dir: Path = SYS_V4L) -> int | None:
    """第一個 USB 攝影機的擷取節點：index 為 0（UVC webcam 的第二個節點 index 1 是 metadata），
    且名稱不是已知的非攝影機裝置。"""
    candidates = []
    for d in sys_dir.glob("video*"):
        m = re.fullmatch(r"video(\d+)", d.name)
        if not m:
            continue
        name = (d / "name").read_text(errors="replace").strip() if (d / "name").exists() else ""
        index = (d / "index").read_text().strip() if (d / "index").exists() else "0"
        if index != "0" or name.startswith(SKIP_NAMES):
            continue
        candidates.append((int(m.group(1)), name))
    if not candidates:
        return None
    num, name = min(candidates)
    log.info("camera.source auto → /dev/video%d（%s）", num, name)
    return num


def resolve_source(source: Any) -> Any:
    """把 "auto"、/dev/... 路徑和數字字串轉成 OpenCV 可以開啟的值。"""
    if isinstance(source, str):
        if source.isdigit():
            return int(source)
        if source.lower() == "auto":
            if not sys.platform.startswith("linux"):
                return 0
            idx = find_webcam_index()
            if idx is None:
                raise RuntimeError("camera.source = auto：在 /sys/class/video4linux 找不到 USB 攝影機")
            return idx
        if source.startswith("/dev/"):
            real = os.path.realpath(source)
            m = re.fullmatch(r"/dev/video(\d+)", real)
            if not m:
                raise RuntimeError(f"camera.source {source!r} → {real!r} 不是 /dev/videoN 裝置")
            return int(m.group(1))
    return source


def open_camera(cfg: CameraConfig) -> cv2.VideoCapture:
    source = resolve_source(cfg.source)
    cap = None
    if isinstance(source, int) and sys.platform.startswith("linux"):
        cap = cv2.VideoCapture(source, cv2.CAP_V4L2)  # Linux 上優先用 V4L2
    if cap is None or not cap.isOpened():
        cap = cv2.VideoCapture(source)
    if cfg.width:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg.width)
    if cfg.height:
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg.height)
    if not cap.isOpened():
        log.warning("無法開啟攝影機 %r", cfg.source)
    return cap
