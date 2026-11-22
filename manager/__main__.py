"""執行方式：python -m manager [--config manager.toml]

在筆電上執行後用瀏覽器開 http://localhost:8090/。
"""

from __future__ import annotations

import argparse
import logging
import sys

from .app import create_app
from .config import load_manager_config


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
    app = create_app(cfg)
    logging.info("掃碼機總頁面：http://%s:%d/（%d 台板子）",
                 "localhost" if cfg.host in ("127.0.0.1", "0.0.0.0") else cfg.host, cfg.port, len(cfg.boards))
    # 內部管理用、使用人數少：用 Flask 內建伺服器即可
    app.run(host=cfg.host, port=cfg.port, threaded=True, debug=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
