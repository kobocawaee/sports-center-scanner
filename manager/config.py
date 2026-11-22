"""讀取總頁面的設定檔 manager.toml（含各板子的管理密鑰，不提交）。"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib


@dataclass
class BoardEntry:
    url: str            # 板子的管理網址，例如 http://100.97.70.7:8080
    token: str          # 板子 .env 裡的 SCANNER_AGENT_TOKEN
    name: str = ""      # 板子沒回應時顯示的名稱；有回應時以板子自己的名稱為準


@dataclass
class ManagerConfig:
    host: str = "127.0.0.1"
    port: int = 8090
    secret_key: str = ""            # 簽登入 cookie 用；留空每次啟動隨機產生（重啟後要重新登入）
    session_hours: float = 8
    main_system_url: str = "http://localhost:8000"
    board_timeout_sec: float = 3
    boards: list[BoardEntry] = field(default_factory=list)


def load_manager_config(path: str | Path) -> ManagerConfig:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"找不到設定檔 {path}，請先複製 manager.example.toml 成 manager.toml")
    with path.open("rb") as f:
        data = tomllib.load(f)

    cfg = ManagerConfig()
    for key, value in data.get("manager", {}).items():
        if key not in ("host", "port", "secret_key", "session_hours", "board_timeout_sec"):
            raise ValueError(f"manager.toml [manager] 有不認得的欄位：{key}")
        setattr(cfg, key, value)
    cfg.main_system_url = data.get("main_system", {}).get("base_url", cfg.main_system_url).rstrip("/")

    for i, b in enumerate(data.get("boards", []), start=1):
        if not b.get("url") or not b.get("token"):
            raise ValueError(f"manager.toml 第 {i} 個 [[boards]] 缺少 url 或 token")
        cfg.boards.append(BoardEntry(url=b["url"].rstrip("/"), token=b["token"], name=b.get("name", "")))
    return cfg
