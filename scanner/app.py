"""主程式：讀攝影機 → 解 QR code → 背景執行緒呼叫 API → 在畫面上顯示結果。"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable

import cv2
import numpy as np

from .agent import Agent, Runtime
from .api import NETWORK_ERROR, ApiClient, ApiError
from .camera import open_camera
from .config import AppConfig
from .decoder import Deduper, MemberNoFilter, QrDecoder
from .display import BLUE, DARK, GREEN, ORANGE, RED, Banner, TextRenderer, draw_qr_box, find_font, paste
from .feedback import Feedback, NoFeedback, make_feedback
from .messages import describe
from .modes import MODE_LABELS, ScanResult, SetupError, location_name, process
from .scanlog import ScanLog

log = logging.getLogger(__name__)

WINDOW = "member-scanner"


@dataclass
class Status:
    state: str              # idle／busy／ok／warn／fail
    title: str
    detail: str = ""
    member_no: str = ""

    def as_dict(self) -> dict:
        return {"state": self.state, "title": self.title, "detail": self.detail, "member_no": self.member_no}


class Scanner:
    """掃碼流程（不含攝影機與畫面，方便測試）。

    feed() 由主迴圈在每次解出 QR code 時呼叫；通過格式檢查與重複過濾的會員編號
    交給背景執行緒送 API，結果存在 status，result_sec 秒後回到待機。
    """

    def __init__(self, cfg: AppConfig, apis: list[ApiClient] | None, clock: Callable[[], float] = time.monotonic,
                 process_fn=process, scanlog: ScanLog | None = None, feedback: Feedback | None = None,
                 runtime: Runtime | None = None):
        self.cfg = cfg
        self.apis = apis
        self._clock = clock
        self._process = process_fn
        self._scanlog = scanlog
        self._feedback = feedback or NoFeedback()
        self._runtime = runtime or Runtime()
        self._filter = MemberNoFilter(cfg.scanner.member_no_pattern)
        self._dedupe = Deduper(cfg.scanner.dedupe_sec, clock)
        self._queue: queue.Queue[str] = queue.Queue(maxsize=8)
        self._lock = threading.Lock()
        self._status = Status("idle", "")
        self._status_until = 0.0
        self._stop = threading.Event()
        self._worker = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._worker.start()

    def stop(self) -> None:
        self._stop.set()

    # ---- 主迴圈呼叫 ----

    def feed(self, text: str) -> bool:
        """回傳這次是否有送出處理。"""
        if not self._dedupe.accept(text):
            return False
        if not self._filter.is_member_no(text):
            log.info("忽略不是會員編號的 QR code：%r", text[:40])
            self._set(Status("fail", "不是會員 QR code"), self.cfg.display.result_sec)
            return False
        try:
            self._queue.put_nowait(text)
        except queue.Full:
            log.warning("待處理的掃碼太多，略過 %s", text)
            return False
        self._set(Status("busy", "處理中…", member_no=text), 0)
        return True

    @property
    def status(self) -> Status:
        with self._lock:
            if self._status.state != "idle" and self._status_until and self._clock() >= self._status_until:
                self._status = Status("idle", "")
                self._status_until = 0.0
            return self._status

    # ---- 背景執行緒 ----

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                member_no = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            result: ScanResult = self._process(self.cfg.scanner.mode, self.apis, self.cfg.scanner.venue_id,
                                               member_no)
            state = ("warn" if result.warn else "ok") if result.ok else "fail"
            self._set(Status(state, result.title, result.detail, member_no), self.cfg.display.result_sec)
            self._feedback.notify(state, result)
            if self._scanlog:
                venue_name = self._runtime.venue_name or f"場地 #{self.cfg.scanner.venue_id}"
                try:
                    self._scanlog.add(result, self.cfg.scanner.mode, self.cfg.scanner.venue_id, venue_name)
                except Exception:  # 紀錄寫不進去（例如磁碟滿）不能影響掃碼
                    log.exception("寫入掃碼紀錄失敗")

    def _set(self, status: Status, seconds: float) -> None:
        with self._lock:
            self._status = status
            self._status_until = self._clock() + seconds if seconds else 0.0


class DecodeWorker:
    """在背景執行緒解 QR code，讓畫面讀取與顯示不必等解碼。

    板子 CPU 上解一張畫面要 0.1～0.3 秒；如果在主迴圈裡照順序解碼，畫面每秒只剩幾張，
    webcam 的緩衝區還會越積越多，畫面越來越落後現場。這裡只保留「最新的一張」畫面：
    解碼期間進來的畫面會蓋掉還沒處理的舊畫面，不排隊。
    """

    POINTS_TTL_SEC = 0.5  # QR 框在最後一次偵測到後保留多久（避免一閃一閃）

    def __init__(self, decoder: QrDecoder, on_text: Callable[[str], object],
                 clock: Callable[[], float] = time.monotonic):
        self._decoder = decoder
        self._on_text = on_text
        self._clock = clock
        self._cond = threading.Condition()
        self._frame: np.ndarray | None = None
        self._stopped = False
        self._points: np.ndarray | None = None
        self._points_at = 0.0
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        with self._cond:
            self._stopped = True
            self._cond.notify()
        self._thread.join(timeout=2)

    def submit(self, frame: np.ndarray) -> None:
        """交一張畫面給背景解碼（會複製一份，呼叫端之後可以在原圖上畫字）。"""
        with self._cond:
            self._frame = frame.copy()
            self._cond.notify()

    @property
    def points(self) -> np.ndarray | None:
        if self._points is not None and self._clock() - self._points_at <= self.POINTS_TTL_SEC:
            return self._points
        return None

    def _run(self) -> None:
        while True:
            with self._cond:
                self._cond.wait_for(lambda: self._stopped or self._frame is not None)
                if self._stopped:
                    return
                frame, self._frame = self._frame, None
            text, points = self._decoder.decode(frame)
            if points is not None:
                self._points, self._points_at = points, self._clock()
            if text:
                try:
                    self._on_text(text)
                except Exception:
                    log.exception("處理解碼結果時發生錯誤")


class Overlay:
    """把待機提示與掃碼結果畫在影格上。"""

    COLORS = {"busy": BLUE, "ok": GREEN, "warn": ORANGE, "fail": RED}

    def __init__(self, renderer: TextRenderer, header: str):
        self.renderer = renderer
        self.set_header(header)

    def set_header(self, header: str) -> None:
        """可從其他執行緒呼叫：整個物件一次換掉，主迴圈不會讀到改到一半的內容。"""
        self.header = Banner((header, "請將會員 QR code 對準鏡頭"), DARK)

    def draw(self, frame: np.ndarray, status: Status, points: np.ndarray | None) -> None:
        w = frame.shape[1]
        draw_qr_box(frame, points)
        paste(frame, self.renderer.render(self.header, w), top=True, alpha=0.7)
        if status.state == "idle":
            return
        lines = [status.title]
        if status.detail:
            lines.extend(status.detail.split("\n"))
        if status.member_no:
            lines.append(status.member_no)
        paste(frame, self.renderer.render(Banner(tuple(lines), self.COLORS[status.state]), w), top=False)


def make_header(cfg: AppConfig, venue_name: str | None) -> str:
    """畫面上方的標題；還查不到場地名稱時（連不到主系統）暫時顯示場地 id。"""
    return f"{MODE_LABELS[cfg.scanner.mode]} · {venue_name or f'場地 #{cfg.scanner.venue_id}'}"


def fallback_header(cfg: AppConfig) -> str:
    return make_header(cfg, None)


def make_clients(cfg: AppConfig) -> list[ApiClient]:
    return [ApiClient(cfg.api.base_url, a.username, a.password, cfg.api.timeout_sec) for a in cfg.api.accounts]


# 各模式需要的主系統權限（登入回應的 permissions）
REQUIRED_PERMISSION = {"entry": "entry_scan", "exit": "entry_scan", "checkin": "venue_checkin",
                       "course": "take_attendance"}


def startup(cfg: AppConfig, apis: ApiClient | list[ApiClient]) -> str | None:
    """登入所有帳號、確認權限並查場地名稱，回傳場地名稱。

    帳密錯誤、權限不足或場地 id 不符合模式時丟 SetupError；
    連不到主系統時回傳 None（掃碼機照樣啟動，之後由 HeaderRefresher 在背景重試）。
    """
    apis = [apis] if isinstance(apis, ApiClient) else apis
    mode, venue_id = cfg.scanner.mode, cfg.scanner.venue_id
    permission = REQUIRED_PERMISSION[mode]
    current = apis[0]
    try:
        for api in apis:
            current = api
            me = api.login()
            if permission not in (me or {}).get("permissions", []):
                raise SetupError(f"帳號 {api.username} 沒有{MODE_LABELS[mode]}的權限（需要 {permission}）")
        current = apis[0]
        return location_name(mode, apis[0], venue_id)
    except ApiError as e:
        if e.code == NETWORK_ERROR:
            log.warning("目前連不到主系統 %s，先繼續執行，掃碼時會再試", cfg.api.base_url)
            return None
        title, detail = describe(e.code, e.details)
        if e.code == "INVALID_CREDENTIALS":
            title = "帳號或密碼錯誤"   # 這裡是設定問題，不是現場掃碼，不用「掃碼機…」的說法
        raise SetupError(f"帳號 {current.username}：{title}（{e.code}）{detail}") from e


class HeaderRefresher:
    """啟動時連不到主系統的話，在背景每隔 interval 秒重查一次場地名稱，查到就更新畫面標題。

    例如板子開機時主系統還沒啟動：標題先顯示「入場 · 場地 #4」，連上之後自動變回「入場 · 健身房」。
    """

    def __init__(self, cfg: AppConfig, apis: ApiClient | list[ApiClient], on_venue_name: Callable[[str], None],
                 interval: float = 10.0):
        self.cfg = cfg
        self.apis = apis
        self.on_venue_name = on_venue_name
        self.interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def try_once(self) -> bool:
        """查一次；回傳 True 表示不用再試（成功，或設定錯誤再試也沒用）。"""
        try:
            venue_name = startup(self.cfg, self.apis)
        except SetupError as e:
            log.error("%s", e)
            return True
        if venue_name is None:
            return False
        log.info("已連上主系統，模式：%s", make_header(self.cfg, venue_name))
        self.on_venue_name(venue_name)
        return True

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            if self.try_once():
                return


def run(cfg: AppConfig, stream: bool = False, config_path: str = "config.toml", env_path: str = ".env") -> bool:
    """執行掃碼機。回傳 True 表示要重新啟動（管理頁面改了設定），由 __main__ 重新載入設定再執行。"""
    apis = make_clients(cfg)
    runtime = Runtime()
    runtime.venue_name = startup(cfg, apis)
    log.info("模式：%s", make_header(cfg, runtime.venue_name))

    scanlog = ScanLog(cfg.agent.scan_log_path, cfg.agent.scan_log_keep_days)
    scanner = Scanner(cfg, apis, scanlog=scanlog, feedback=make_feedback(cfg.feedback), runtime=runtime)
    scanner.start()
    overlay = Overlay(TextRenderer(find_font(cfg.display.font)), make_header(cfg, runtime.venue_name))
    refresher = None
    if runtime.venue_name is None:
        def on_venue_name(name: str) -> None:
            runtime.venue_name = name
            overlay.set_header(make_header(cfg, name))

        refresher = HeaderRefresher(cfg, apis, on_venue_name)
        refresher.start()
    decoder = QrDecoder()

    server = None
    if stream:
        from .stream import StreamServer
        agent = Agent(cfg, config_path, env_path, runtime, scanlog, make_clients, startup)
        if not cfg.agent.token:
            log.info("沒有設定 SCANNER_AGENT_TOKEN：總頁面無法管理這台掃碼機")
        try:
            server = StreamServer(cfg.display.stream_port, lambda: scanner.status.as_dict(), agent=agent)
        except OSError as e:
            scanner.stop()
            raise SetupError(
                f"瀏覽器畫面的 port {cfg.display.stream_port} 無法使用（{e.strerror}）："
                "可能已經有另一個掃碼機在執行（例如開機自動啟動的 systemd 服務），請先停掉它"
            ) from e
        server.start()

    decode_worker = DecodeWorker(decoder, scanner.feed)
    decode_worker.start()

    cap = open_camera(cfg.camera)
    frame_idx = 0
    log.info("開始掃碼（%s）", "按 q 或 Esc 結束" if cfg.display.window else "按 Ctrl+C 結束")
    try:
        while not runtime.restart.is_set():
            ok, frame = cap.read()
            runtime.camera_ok = bool(ok and frame is not None)
            if not runtime.camera_ok:
                log.warning("讀取攝影機失敗，%.1f 秒後重新開啟", cfg.camera.reconnect_delay_sec)
                cap.release()
                if runtime.restart.wait(cfg.camera.reconnect_delay_sec):
                    break
                cap = open_camera(cfg.camera)
                continue

            if frame_idx % max(1, cfg.camera.decode_every_n_frames) == 0:
                decode_worker.submit(frame)
            frame_idx += 1

            overlay.draw(frame, scanner.status, decode_worker.points)
            if server:
                server.publish(frame)
            if cfg.display.window:
                cv2.imshow(WINDOW, frame)
                key = cv2.waitKey(1) & 0xFF
                if key in (ord("q"), 27):
                    break
                if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:  # 視窗被按 X 關掉
                    break
    except KeyboardInterrupt:
        pass
    finally:
        if refresher:
            refresher.stop()
        decode_worker.stop()
        scanner.stop()
        cap.release()
        if server:
            server.stop()
        scanlog.close()
        if cfg.display.window:
            cv2.destroyAllWindows()
        log.info("掃碼機%s", "重新啟動中" if runtime.restart.is_set() else "已結束")
    return runtime.restart.is_set()
