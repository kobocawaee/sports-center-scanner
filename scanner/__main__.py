"""執行方式：python -m scanner [--config config.toml] [--stream] [--no-window] [--camera 1]"""

from __future__ import annotations

import argparse
import logging
import signal
import sys

from .app import run
from .config import MODES, load_config, validate
from .modes import SetupError


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scanner", description="會員 QR code 掃碼機")
    ap.add_argument("--config", default="config.toml", help="設定檔路徑（預設 config.toml）")
    ap.add_argument("--env", default=".env", help="帳密檔路徑（預設 .env）")
    ap.add_argument("--stream", action="store_true", help="開啟瀏覽器畫面（port 見 display.stream_port）")
    ap.add_argument("--no-window", action="store_true", help="不開 OpenCV 視窗（板子沒接螢幕時使用）")
    ap.add_argument("--mode", choices=MODES, help="覆寫 scanner.mode（同一台機器切換模式用）")
    ap.add_argument("--venue", type=int, help="覆寫 scanner.venue_id")
    ap.add_argument("--camera",help="覆寫 camera.source（編號、auto、裝置路徑、影片檔或網址）")
    ap.add_argument("-v", "--verbose", action="store_true", help="顯示除錯訊息")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    # systemd 停止服務時送 SIGTERM：當成 Ctrl+C 處理，讓主迴圈正常收尾（釋放 webcam、關閉瀏覽器畫面）
    def _on_sigterm(signum, frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _on_sigterm)

    first = True
    try:
        while True:
            cfg = load_config(args.config, args.env)
            # --mode／--venue 只在第一次啟動時套用；管理頁面改完設定重新啟動後以設定檔為準
            if first and args.mode:
                cfg.scanner.mode = args.mode
            if first and args.venue is not None:
                cfg.scanner.venue_id = args.venue
            validate(cfg)
            if args.camera is not None:
                cfg.camera.source = args.camera
            if args.no_window:
                cfg.display.window = False
            first = False
            if not run(cfg, stream=args.stream, config_path=args.config, env_path=args.env):
                return 0
            logging.info("重新載入設定")
    except (FileNotFoundError, ValueError, SetupError) as e:
        logging.error("啟動失敗：%s", e)
        return 1
    except KeyboardInterrupt:  # 啟動過程中（還沒進主迴圈）就被停止
        return 0


if __name__ == "__main__":
    sys.exit(main())
