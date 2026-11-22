"""讀取 config.toml（一般設定）與 .env（帳號密碼、管理密鑰）。"""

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

from dotenv import dotenv_values

MODES = ("entry", "exit", "checkin", "course")
SECTIONS = ("api", "scanner", "camera", "display", "agent", "feedback")
MAX_ACCOUNTS = 9  # SCANNER_USERNAME、SCANNER_USERNAME_2 … SCANNER_USERNAME_9


@dataclass
class Account:
    username: str
    password: str


@dataclass
class ApiConfig:
    base_url: str = "http://localhost:8000"
    timeout_sec: float = 5.0
    # 從 .env 讀入：entry／exit／checkin 只用第一組（工作人員）；course 可以有多位教練
    accounts: list[Account] = field(default_factory=list)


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
class AgentConfig:
    """給總頁面用的管理功能。"""
    name: str = ""                              # 顯示在總頁面的名稱；空白用主機名稱
    scan_log_path: str = "data/scans.sqlite3"   # 掃碼紀錄
    scan_log_keep_days: int = 90
    token: str = ""                             # 管理密鑰（從 .env 的 SCANNER_AGENT_TOKEN 讀入）


@dataclass
class FeedbackConfig:
    """掃碼結果的提示（蜂鳴器／LED 等）。每個欄位是一行指令，空白表示不做事。"""
    on_ok: str = ""
    on_warn: str = ""
    on_fail: str = ""


@dataclass
class AppConfig:
    api: ApiConfig = field(default_factory=ApiConfig)
    scanner: ScannerConfig = field(default_factory=ScannerConfig)
    camera: CameraConfig = field(default_factory=CameraConfig)
    display: DisplayConfig = field(default_factory=DisplayConfig)
    agent: AgentConfig = field(default_factory=AgentConfig)
    feedback: FeedbackConfig = field(default_factory=FeedbackConfig)


def _fill(obj: Any, values: dict[str, Any], section: str) -> None:
    for key, value in values.items():
        if not hasattr(obj, key) or key in ("accounts", "token"):
            raise ValueError(f"設定檔 [{section}] 有不認得的欄位：{key}")
        setattr(obj, key, value)


def read_env(env_file: str | Path | None) -> dict[str, str]:
    """讀 .env 檔；檔案沒有的值再看環境變數。

    不用 load_dotenv：它不會覆蓋已存在的環境變數，管理頁面改完 .env、掃碼機自己重新啟動時
    （os.execv 會沿用舊的環境變數）就會讀到舊帳密。
    """
    values: dict[str, str] = {}
    if env_file and Path(env_file).is_file():
        values = {k: v for k, v in dotenv_values(env_file).items() if v is not None}
    for key, value in os.environ.items():
        if key.startswith("SCANNER_"):
            values.setdefault(key, value)
    return values


def accounts_from_env(env: dict[str, str]) -> list[Account]:
    accounts = []
    for i in range(1, MAX_ACCOUNTS + 1):
        suffix = "" if i == 1 else f"_{i}"
        username = env.get(f"SCANNER_USERNAME{suffix}", "")
        password = env.get(f"SCANNER_PASSWORD{suffix}", "")
        if username and password:
            accounts.append(Account(username, password))
    return accounts


def load_config(path: str | Path, env_file: str | Path | None = ".env") -> AppConfig:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"找不到設定檔 {path}，請先複製 config.example.toml 成 config.toml")
    with path.open("rb") as f:
        data = tomllib.load(f)

    cfg = AppConfig()
    for section in SECTIONS:
        _fill(getattr(cfg, section), data.get(section, {}), section)
    unknown = set(data) - set(SECTIONS)
    if unknown:
        raise ValueError(f"設定檔有不認得的區段：{', '.join(sorted(unknown))}")

    # 帳密與管理密鑰只從 .env／環境變數讀，不放在設定檔
    env = read_env(env_file)
    cfg.api.accounts = accounts_from_env(env)
    cfg.agent.token = env.get("SCANNER_AGENT_TOKEN", "")
    cfg.api.base_url = cfg.api.base_url.rstrip("/")

    validate(cfg)
    return cfg


def validate(cfg: AppConfig) -> None:
    if cfg.scanner.mode not in MODES:
        raise ValueError(f"scanner.mode 必須是 {'/'.join(MODES)} 之一，目前是 {cfg.scanner.mode!r}")
    if not isinstance(cfg.scanner.venue_id, int) or isinstance(cfg.scanner.venue_id, bool) or cfg.scanner.venue_id < 1:
        raise ValueError("scanner.venue_id 必須是正整數")
    if not cfg.api.accounts:
        raise ValueError("請在 .env 設定 SCANNER_USERNAME 與 SCANNER_PASSWORD（可參考 .env.example）")
