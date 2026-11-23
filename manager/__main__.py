"""執行方式：python -m manager [--config manager.toml]

在筆電上執行後用瀏覽器開 http://localhost:8090/。
"""

from __future__ import annotations

import argparse
import logging
import socket
import sys

from .app import create_app
from .config import load_manager_config


def port_in_use(host: str, port: int) -> str:
    """試著綁定 port；被占用時回傳錯誤說明，可用時回傳空字串。

    Flask 內建伺服器綁不到 port 時只會安靜地結束（我們把它的訊息調成只顯示警告），所以先自己檢查。
    Windows 上別的程式只綁 127.0.0.1 時，綁 0.0.0.0 不一定會失敗，所以兩個都試。
    """
    hosts = {host, "127.0.0.1"} if host in ("0.0.0.0", "127.0.0.1", "localhost") else {host}
    for h in hosts:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if sys.platform == "win32":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                s.bind((h, port))
            except OSError as e:
                return e.strerror or str(e)
    return ""


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m manager", description="掃碼機總頁面")
    ap.add_argument("--config", default="manager.toml", help="設定檔路徑（預設 manager.toml）")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)  # 不要每個請求都印一行（頁面每幾秒就會自動更新）

    try:
        cfg = load_manager_config(args.config)
    except (FileNotFoundError, ValueError) as e:
        logging.error("%s", e)
        return 1
    busy = port_in_use(cfg.host, cfg.port)
    if busy:
        logging.error("port %d 已經被其他程式占用（%s），總頁面無法啟動。"
                      "請在 manager.toml 的 [manager] 把 port 改成別的數字（例如 8095），"
                      "或先關掉占用的程式（可能是已經開著的另一個總頁面）。", cfg.port, busy)
        return 1
    app = create_app(cfg)
    logging.info("掃碼機總頁面：http://%s:%d/（%d 台板子）",
                 "localhost" if cfg.host in ("127.0.0.1", "0.0.0.0") else cfg.host, cfg.port, len(cfg.boards))
    # 內部管理用、使用人數少：用 Flask 內建伺服器即可
    app.run(host=cfg.host, port=cfg.port, threaded=True, debug=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
