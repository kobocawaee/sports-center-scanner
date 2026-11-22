"""把管理頁面送來的設定寫回 config.toml 與 .env。

config.toml 只改指定欄位那一行，保留其他內容與註解；.env 整個重寫（帳密與管理密鑰）。
寫入時先寫暫存檔再改名，避免寫到一半斷電留下壞掉的檔案。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

from .config import MAX_ACCOUNTS, Account


def toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)  # JSON 字串的跳脫規則與 TOML basic string 相容
    raise TypeError(f"不支援的設定值型別：{type(value).__name__}")


_SECTION_RE = re.compile(r"^\s*\[([A-Za-z0-9_.-]+)\]\s*(#.*)?$")


def set_toml_values(text: str, section: str, values: dict[str, Any]) -> str:
    """在 [section] 裡把 key = ... 換成新值；沒有這個欄位就加在區段最後，沒有這個區段就加在檔案最後。"""
    lines = text.splitlines()
    start = end = None
    for i, line in enumerate(lines):
        m = _SECTION_RE.match(line)
        if not m:
            continue
        if start is not None:
            end = i
            break
        if m.group(1) == section:
            start = i
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"[{section}]")
        lines.extend(f"{k} = {toml_value(v)}" for k, v in values.items())
        return "\n".join(lines) + "\n"
    if end is None:
        end = len(lines)

    remaining = dict(values)
    for i in range(start + 1, end):
        m = re.match(r"^(\s*)([A-Za-z0-9_-]+)(\s*=\s*)", lines[i])
        if m and m.group(2) in remaining:
            lines[i] = f"{m.group(1)}{m.group(2)}{m.group(3)}{toml_value(remaining.pop(m.group(2)))}"
    if remaining:
        insert_at = end
        while insert_at > start + 1 and not lines[insert_at - 1].strip():  # 接在區段最後一個非空行後面
            insert_at -= 1
        for offset, (k, v) in enumerate(remaining.items()):
            lines.insert(insert_at + offset, f"{k} = {toml_value(v)}")
    return "\n".join(lines) + "\n"


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def update_config_file(path: str | Path, mode: str, venue_id: int, name: str | None = None) -> None:
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    text = set_toml_values(text, "scanner", {"mode": mode, "venue_id": venue_id})
    if name is not None:
        text = set_toml_values(text, "agent", {"name": name})
    _atomic_write(path, text)


def _env_quote(value: str) -> str:
    """python-dotenv 的雙引號字串：跳脫反斜線與雙引號。"""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def write_env_file(path: str | Path, accounts: list[Account]) -> None:
    """重寫帳密；保留檔案中其他 SCANNER_ 以外的設定與管理密鑰。"""
    if len(accounts) > MAX_ACCOUNTS:
        raise ValueError(f"最多 {MAX_ACCOUNTS} 組帳號")
    path = Path(path)
    old = {k: v for k, v in dotenv_values(path).items() if v is not None} if path.is_file() else {}
    keep = {k: v for k, v in old.items() if not re.fullmatch(r"SCANNER_(USERNAME|PASSWORD)(_\d+)?", k)}

    lines = ["# 由掃碼機管理頁面寫入。entry／exit／checkin 用第一組（工作人員）；course 可以有多位教練。"]
    for i, acc in enumerate(accounts, start=1):
        suffix = "" if i == 1 else f"_{i}"
        lines.append(f"SCANNER_USERNAME{suffix}={_env_quote(acc.username)}")
        lines.append(f"SCANNER_PASSWORD{suffix}={_env_quote(acc.password)}")
    for k, v in keep.items():
        lines.append(f"{k}={_env_quote(v)}")
    _atomic_write(path, "\n".join(lines) + "\n")
    try:
        os.chmod(path, 0o600)  # 只有擁有者能讀
    except OSError:
        pass
