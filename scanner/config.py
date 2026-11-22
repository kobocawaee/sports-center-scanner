"""讀取 config.toml（一般設定）與 .env（帳號密碼）。"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:  # Python 3.10 以下（例如板子內建的較舊 Python）
    import tomli as tomllib

from dotenv import load_dotenv

MODES = ("entry", "exit", "checkin", "course")


@dataclass
class ApiConfig:
    base_url: str = "http://localhost:8000"
    timeout_sec: float = 5.0
    username: str = ""
    password: str = ""


@dataclass
class ScannerConfig:
    mode: str = "entry"
    venue_id: int = 0
    dedupe_sec: float = 5.0
    member_no_pattern: str = r"^M\d{6}$"


@dataclass
class CameraConfig:
    source: Any = 0
    width: int | None = 1280
    height: int | None = 720
    decode_every_n_frames: int = 1
    reconnect_delay_sec: float = 3.0


@dataclass
class DisplayConfig:
    window: bool = True
    result_sec: float = 4.0
    font: str = ""
    stream_port: int = 8080


@dataclass
class AppConfig:
    api: ApiConfig = field(default_factory=ApiConfig)
    scanner: ScannerConfig = field(default_factory=ScannerConfig)
    camera: CameraConfig = field(default_factory=CameraConfig)
    display: DisplayConfig = field(default_factory=DisplayConfig)


def _fill(obj: Any, values: dict[str, Any], section: str) -> None:
    for key, value in values.items():
        if not hasattr(obj, key):
            raise ValueError(f"設定檔 [{section}] 有不認得的欄位：{key}")
        setattr(obj, key, value)


def load_config(path: str | Path, env_file: str | Path | None = ".env") -> AppConfig:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"找不到設定檔 {path}，請先複製 config.example.toml 成 config.toml")
    with path.open("rb") as f:
        data = tomllib.load(f)

    cfg = AppConfig()
    for section in ("api", "scanner", "camera", "display"):
        _fill(getattr(cfg, section), data.get(section, {}), section)
    unknown = set(data) - {"api", "scanner", "camera", "display"}
    if unknown:
        raise ValueError(f"設定檔有不認得的區段：{', '.join(sorted(unknown))}")

    # 帳密只從環境變數／.env 讀，不放在設定檔
    if env_file:
        load_dotenv(env_file)
    cfg.api.username = os.environ.get("SCANNER_USERNAME", "")
    cfg.api.password = os.environ.get("SCANNER_PASSWORD", "")
    cfg.api.base_url = cfg.api.base_url.rstrip("/")

    validate(cfg)
    return cfg


def validate(cfg: AppConfig) -> None:
    if cfg.scanner.mode not in MODES:
        raise ValueError(f"scanner.mode 必須是 {'/'.join(MODES)} 之一，目前是 {cfg.scanner.mode!r}")
    if not isinstance(cfg.scanner.venue_id, int) or cfg.scanner.venue_id < 1:
        raise ValueError("scanner.venue_id 必須是正整數")
    if not cfg.api.username or not cfg.api.password:
        raise ValueError("請在 .env 設定 SCANNER_USERNAME 與 SCANNER_PASSWORD（可參考 .env.example）")
