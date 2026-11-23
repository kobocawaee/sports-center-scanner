from pathlib import Path

import pytest

from scanner import camera
from scanner.config import CameraConfig


def make_v4l(tmp_path: Path, devices: dict[str, tuple[str, str]]) -> Path:
    """devices：{"video0": (name, index)}"""
    for dev, (name, index) in devices.items():
        d = tmp_path / dev
        d.mkdir()
        (d / "name").write_text(name + "\n")
        (d / "index").write_text(index + "\n")
    return tmp_path


# 樹莓派 4 接排線相機時實際看到的節點（沒有 USB webcam）
PI4_NODES = {
    "video0": ("unicam-image", "0"),
    "video10": ("bcm2835-codec-decode", "0"),
    "video11": ("bcm2835-codec-encode", "0"),
    "video13": ("bcm2835-isp-output0", "0"),
    "video14": ("bcm2835-isp-capture0", "1"),
    "video19": ("rpi-hevc-dec", "0"),
    "video31": ("bcm2835-codec-encode_image", "0"),
}


def test_auto_skips_non_usb_nodes(tmp_path):
    sys_dir = make_v4l(tmp_path, PI4_NODES)
    assert camera.find_webcam_index(sys_dir, is_usb=lambda d: False) is None


def test_auto_picks_usb_webcam_capture_node(tmp_path):
    sys_dir = make_v4l(tmp_path, {**PI4_NODES, "video1": ("USB Camera", "0"), "video2": ("USB Camera", "1")})
    assert camera.find_webcam_index(sys_dir, is_usb=lambda d: d.name in ("video1", "video2")) == 1


def test_auto_skips_kneo_output_node(tmp_path):
    sys_dir = make_v4l(tmp_path, {"video0": ("vpl_voc0", "0"), "video8": ("HD Webcam", "0")})
    assert camera.find_webcam_index(sys_dir, is_usb=lambda d: True) == 8


@pytest.fixture
def linux(monkeypatch):
    monkeypatch.setattr(camera.sys, "platform", "linux")


def test_auto_falls_back_to_picamera2(linux, monkeypatch):
    monkeypatch.setattr(camera, "find_webcam_index", lambda: None)
    monkeypatch.setattr(camera, "picamera2_available", lambda: True)
    assert camera.resolve_source("auto") == camera.PICAMERA2


def test_auto_prefers_usb_over_picamera2(linux, monkeypatch):
    monkeypatch.setattr(camera, "find_webcam_index", lambda: 3)
    monkeypatch.setattr(camera, "picamera2_available", lambda: True)
    assert camera.resolve_source("auto") == 3


@pytest.mark.parametrize("value", ["picamera2", "PiCamera2", "csi"])
def test_picamera2_aliases(value):
    assert camera.resolve_source(value) == camera.PICAMERA2


def test_no_camera_returns_closed_capture_instead_of_crashing(linux, monkeypatch):
    monkeypatch.setattr(camera, "find_webcam_index", lambda: None)
    monkeypatch.setattr(camera, "picamera2_available", lambda: False)
    cap = camera.open_camera(CameraConfig(source="auto"))
    assert cap.read() == (False, None)
    cap.release()


def test_picamera2_open_failure_returns_closed_capture(monkeypatch):
    def boom(*args):
        raise RuntimeError("Camera __init__ sequence did not complete")

    monkeypatch.setattr(camera, "Picamera2Capture", boom)
    cap = camera.open_camera(CameraConfig(source="picamera2"))
    assert cap.read() == (False, None)
