"""簡單的瀏覽器頁面（參考 kneo-roi-line-alert 的 --stream 做法）：

  http://<機器 IP>:<port>/             即時畫面（已疊上掃碼結果）
  http://<機器 IP>:<port>/stream       MJPEG 串流
  http://<機器 IP>:<port>/status.json  目前顯示的結果

沒有帳密也沒有 TLS，只能在信任的區網內使用，不要讓外網連得到這個 port。
只有在有瀏覽器觀看時才會做 JPEG 編碼。
"""

from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

import cv2
import numpy as np

log = logging.getLogger(__name__)

PAGE = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>會員掃碼機</title>
<style>body{margin:0;background:#111;color:#eee;font-family:sans-serif;text-align:center}
img{max-width:100%;height:auto;display:block;margin:0 auto}
#st{font-size:28px;padding:12px;min-height:1.4em}#st.ok{background:#285}#st.fail{background:#a22}
#st.busy{background:#246}#st.warn{background:#c70}#d{font-size:18px;white-space:pre-line}</style></head>
<body><div id="st"></div><img src="/stream">
<script>
const st=document.getElementById('st');
async function poll(){try{const r=await fetch('/status.json');const s=await r.json();
 st.className=s.state;st.innerHTML='';const t=document.createElement('div');t.textContent=s.title;st.append(t);
 if(s.detail){const d=document.createElement('div');d.id='d';d.textContent=s.detail;st.append(d);}}catch(e){}
 setTimeout(poll,500);}
poll();
</script></body></html>
""".encode("utf-8")


class StreamServer:
    def __init__(self, port: int, get_status: Callable[[], dict[str, Any]], host: str = "0.0.0.0"):
        self._get_status = get_status
        self._cond = threading.Condition()
        self._jpeg: bytes | None = None
        self._seq = 0
        self._clients = 0
        self._stopped = False
        self._httpd = ThreadingHTTPServer((host, port), self._handler())
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @property
    def has_clients(self) -> bool:
        return self._clients > 0

    def start(self) -> None:
        self._thread.start()
        log.info("瀏覽器畫面：http://localhost:%d/", self._httpd.server_address[1])

    def stop(self) -> None:
        with self._cond:
            self._stopped = True
            self._cond.notify_all()
        self._httpd.shutdown()
        self._httpd.server_close()

    def publish(self, frame: np.ndarray) -> None:
        if not self.has_clients:
            return
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
        if not ok:
            return
        with self._cond:
            self._jpeg = buf.tobytes()
            self._seq += 1
            self._cond.notify_all()

    def _handler(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):  # 不要每個請求都印一行
                pass

            def _send(self, code: int, body: bytes, ctype: str) -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = self.path.split("?", 1)[0]
                if path in ("/", "/index.html"):
                    self._send(200, PAGE, "text/html; charset=utf-8")
                elif path == "/status.json":
                    body = json.dumps(server._get_status(), ensure_ascii=False).encode("utf-8")
                    self._send(200, body, "application/json; charset=utf-8")
                elif path == "/stream":
                    self._stream()
                else:
                    self.send_error(404)

            def _stream(self):
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                with server._cond:
                    server._clients += 1
                last = -1
                try:
                    while True:
                        with server._cond:
                            server._cond.wait_for(lambda: server._stopped or server._seq != last, timeout=5)
                            if server._stopped:
                                return
                            if server._seq == last or server._jpeg is None:
                                continue
                            last, jpeg = server._seq, server._jpeg
                        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n")
                        self.wfile.write(f"Content-Length: {len(jpeg)}\r\n\r\n".encode())
                        self.wfile.write(jpeg)
                        self.wfile.write(b"\r\n")
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass
                finally:
                    with server._cond:
                        server._clients -= 1

        return Handler
