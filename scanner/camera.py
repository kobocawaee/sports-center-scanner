"""攝影機來源（webcam／樹莓派排線相機／影片檔／網路串流）。

做法參考 kneo-roi-line-alert 的 camera.py：
  auto                 Linux 上第一台 USB webcam；沒有 USB webcam 時改用樹莓派排線相機（Picamera2）。
                       /dev/videoN 的編號重開機可能會變，板子上建議用 auto 或 by-id 路徑。
  picamera2            樹莓派排線（CSI）相機模組，透過 Picamera2／libcamera 讀取
  /dev/v4l/by-id/...   以 udev 固定名稱指定某台 webcam（也可填 /dev/videoN）
  0, 1, ...            webcam 編號
  "video.mp4"          影片檔
  "rtsp://..."         網路串流

樹莓派上 /dev/video* 大多不是攝影機（bcm2835-codec、bcm2835-isp、rpi-hevc-dec、pispbe 這些硬體編解碼器，
以及排線相機的 unicam-image／rp1-cfe 原始影像節點，OpenCV 讀不到正常畫面），所以 auto 只選 USB 裝置。
"""

from __future__ import annotations

import logging
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable

import cv2

from .config import CameraConfig

log = logging.getLogger(__name__)

SYS_V4L = Path("/sys/class/video4linux")
SKIP_NAMES = ("vpl_voc",)  # Kneo Pi 的影像輸出通道，不是攝影機
PICAMERA2 = "picamera2"
PICAMERA2_ALIASES = ("picamera2", "picamera", "csi")
READ_TIMEOUT_SEC = 5


def _is_usb(d: Path) -> bool:
    """/sys/class/video4linux/videoN 是指向實際裝置的連結，USB 裝置的路徑裡會有 /usb。"""
    return "/usb" in os.path.realpath(d).replace("\\", "/")


def find_webcam_index(sys_dir: Path = SYS_V4L, is_usb: Callable[[Path], bool] = _is_usb) -> int | None:
    """第一個 USB 攝影機的擷取節點：index 為 0（UVC webcam 的第二個節點 index 1 是 metadata），
    是 USB 裝置，且名稱不是已知的非攝影機裝置。"""
    candidates = []
    for d in sys_dir.glob("video*"):
        m = re.fullmatch(r"video(\d+)", d.name)
        if not m:
            continue
        name = (d / "name").read_text(errors="replace").strip() if (d / "name").exists() else ""
        index = (d / "index").read_text().strip() if (d / "index").exists() else "0"
        if index != "0" or name.startswith(SKIP_NAMES) or not is_usb(d):
            continue
        candidates.append((int(m.group(1)), name))
    if not candidates:
        return None
    num, name = min(candidates)
    log.info("camera.source auto → /dev/video%d（%s）", num, name)
    return num


def picamera2_available() -> bool:
    """有安裝 Picamera2，而且 libcamera 偵測得到排線相機。"""
    try:
        from picamera2 import Picamera2
    except Exception:  # 沒裝，或 libcamera 載入失敗
        return False
    try:
        return bool(Picamera2.global_camera_info())
    except Exception:
        return False


def resolve_source(source: Any) -> Any:
    """把 "auto"、/dev/... 路徑和數字字串轉成 OpenCV 可以開啟的值；排線相機回傳 "picamera2"。"""
    if isinstance(source, str):
        if source.isdigit():
            return int(source)
        if source.lower() in PICAMERA2_ALIASES:
            return PICAMERA2
        if source.lower() == "auto":
            if not sys.platform.startswith("linux"):
                return 0
            idx = find_webcam_index()
            if idx is not None:
                return idx
            if picamera2_available():
                log.info("camera.source auto → 樹莓派排線相機（Picamera2）")
                return PICAMERA2
            raise RuntimeError("camera.source = auto：找不到 USB 攝影機，也沒有偵測到排線相機")
        if source.startswith("/dev/"):
            real = os.path.realpath(source)
            m = re.fullmatch(r"/dev/video(\d+)", real)
            if not m:
                raise RuntimeError(f"camera.source {source!r} → {real!r} 不是 /dev/videoN 裝置")
            return int(m.group(1))
    return source


class Picamera2Capture:
    """把 Picamera2 包成和 cv2.VideoCapture 一樣的 read()／release()／isOpened() 介面。"""

    def __init__(self, width: int | None, height: int | None):
        from picamera2 import Picamera2

        self._cam = Picamera2()
        try:
            # Picamera2 的 RGB888 實際的位元組順序是 BGR，剛好是 OpenCV 要的格式
            main = {"format": "RGB888", "size": (width or 1280, height or 720)}
            self._cam.configure(self._cam.create_video_configuration(main=main))
            self._cam.start()
        except Exception:
            self._cam.close()
            raise

    def isOpened(self) -> bool:
        return self._cam is not None

    def read(self):
        if self._cam is None:
            return False, None
        try:
            # 要設逾時：排線接觸不良時相機會「啟動成功」但永遠收不到影像，不設的話會卡住不會重試
            return True, self._cam.capture_array("main", wait=READ_TIMEOUT_SEC)
        except TimeoutError:
            log.warning("排線相機 %d 秒沒有收到影像：請檢查排線是否插緊、方向是否正確", READ_TIMEOUT_SEC)
            return False, None
        except Exception as e:
            log.warning("排線相機讀取失敗：%s", e)
            return False, None

    def release(self) -> None:
        if self._cam is None:
            return
        try:
            self._cam.stop()
        finally:
            self._cam.close()
            self._cam = None


class _ClosedCapture:
    """攝影機開不起來時的替代品：read() 一律失敗，讓主迴圈照常每隔幾秒重試。"""

    def isOpened(self) -> bool:
        return False

    def read(self):
        return False, None

    def release(self) -> None:
        pass


def open_camera(cfg: CameraConfig):
    try:
        source = resolve_source(cfg.source)
    except RuntimeError as e:
        log.warning("%s", e)
        return _ClosedCapture()

    if source == PICAMERA2:
        try:
            return Picamera2Capture(cfg.width, cfg.height)
        except Exception as e:
            log.warning("無法開啟排線相機（Picamera2）：%s", e)
            return _ClosedCapture()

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
