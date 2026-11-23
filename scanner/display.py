"""在影像上疊中文文字。OpenCV 的 putText 不支援中文，所以用 Pillow 畫字。

為了不拖慢畫面，文字區塊只在內容改變時用 Pillow 重畫一次，之後每張影格只做貼圖。
"""

from __future__ import annotations

import glob
import logging
import os
import subprocess
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

log = logging.getLogger(__name__)

FONT_CANDIDATES = [
    # Windows
    r"C:\Windows\Fonts\msjhbd.ttc",
    r"C:\Windows\Fonts\msjh.ttc",
    r"C:\Windows\Fonts\mingliu.ttc",
    # Linux（Debian／Ubuntu 的 fonts-noto-cjk 套件）
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    # Arch Linux（含 Kneo Pi 的 Arch Linux ARM）的 noto-fonts-cjk 套件
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    # macOS
    "/System/Library/Fonts/PingFang.ttc",
]
FONT_GLOBS = ["/usr/share/fonts/**/*CJK*.tt[cf]", "/usr/share/fonts/**/*cjk*.tt[cf]"]

# BGR 顏色
GREEN = (60, 160, 40)
RED = (40, 40, 200)
ORANGE = (0, 130, 230)
BLUE = (160, 100, 30)
DARK = (40, 40, 40)
WHITE = (255, 255, 255)


def fontconfig_chinese_font() -> str | None:
    """問 fontconfig 有哪些支援中文的字型（例如樹莓派預裝的 fonts-droid-fallback），回傳 Pillow 能開的第一個。"""
    try:
        out = subprocess.run(["fc-list", ":lang=zh", "file"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    paths = sorted(line.strip().rstrip(":") for line in out.splitlines() if line.strip())
    for path in paths:
        if path.lower().endswith((".ttf", ".ttc", ".otf")) and os.path.isfile(path):
            return path
    return None


def find_font(preferred: str = "") -> str | None:
    if preferred:
        if os.path.isfile(preferred):
            return preferred
        log.warning("找不到設定的字型 %s，改用自動尋找", preferred)
    for path in FONT_CANDIDATES:
        if os.path.isfile(path):
            return path
    for pattern in FONT_GLOBS:
        found = sorted(glob.glob(pattern, recursive=True))
        if found:
            return found[0]
    found = fontconfig_chinese_font()
    if found:
        log.info("使用 fontconfig 找到的中文字型：%s", found)
        return found
    log.warning("找不到中文字型，畫面上的中文會變成方框（Linux 請安裝 fonts-noto-cjk）")
    return None


@dataclass(frozen=True)
class Banner:
    lines: tuple[str, ...]   # 第一行用大字，其餘用小字
    bg: tuple[int, int, int]


class TextRenderer:
    def __init__(self, font_path: str | None):
        self.font_path = font_path
        self._fonts: dict[int, ImageFont.ImageFont] = {}
        self._cache: dict[tuple[Banner, int], np.ndarray] = {}

    def _font(self, size: int) -> ImageFont.ImageFont:
        if size not in self._fonts:
            if self.font_path:
                self._fonts[size] = ImageFont.truetype(self.font_path, size)
            else:
                self._fonts[size] = ImageFont.load_default(size)
        return self._fonts[size]

    def render(self, banner: Banner, width: int) -> np.ndarray:
        """把一個橫幅畫成 BGR 圖（寬度＝影格寬度）。結果會快取。"""
        key = (banner, width)
        if key in self._cache:
            return self._cache[key]
        big = max(20, width // 18)
        small = max(14, width // 34)
        pad = big // 3
        sizes = [big] + [small] * (len(banner.lines) - 1)
        height = pad * 2 + sum(int(s * 1.3) for s in sizes)

        img = Image.new("RGB", (width, height), banner.bg[::-1])
        draw = ImageDraw.Draw(img)
        y = pad
        for text, size in zip(banner.lines, sizes):
            font = self._font(size)
            text_w = draw.textlength(text, font=font)
            draw.text(((width - text_w) / 2, y), text, font=font, fill=WHITE[::-1])
            y += int(size * 1.3)
        out = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)

        if len(self._cache) > 64:
            self._cache.clear()
        self._cache[key] = out
        return out


def paste(frame: np.ndarray, block: np.ndarray, top: bool, alpha: float = 0.85) -> None:
    """把橫幅半透明貼到影格的頂端或底端（就地修改 frame）。"""
    h = min(block.shape[0], frame.shape[0])
    w = min(block.shape[1], frame.shape[1])
    region = frame[:h, :w] if top else frame[frame.shape[0] - h:, :w]
    cv2.addWeighted(block[:h, :w], alpha, region, 1 - alpha, 0, dst=region)


def draw_qr_box(frame: np.ndarray, points: np.ndarray | None) -> None:
    if points is not None and len(points) >= 4:
        cv2.polylines(frame, [points.reshape(-1, 1, 2)], True, (0, 220, 255), 3)
