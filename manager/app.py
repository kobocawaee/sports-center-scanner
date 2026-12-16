"""掃碼機總頁面（Flask）：登入、板子列表、單台設定、掃碼紀錄。

登入用主系統的工作人員帳號，只允許營運主管與系統管理員。帳密交給主系統驗證，總頁面不另存帳號；
登入後保留這位使用者在主系統的登入狀態（只放在伺服器記憶體裡），用來查場地清單。
"""

from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field
from functools import wraps
from typing import Any

import requests
from flask import Flask, abort, g, jsonify, redirect, render_template, request, session, url_for

from .boards import BoardClient, BoardError, gather
from .config import ManagerConfig

ALLOWED_ROLES = {"ops_manager": "營運主管", "sys_admin": "系統管理員"}

MODES = [
    {"value": "entry", "label": "入場", "usage_mode": "entry", "multi_account": False},
    {"value": "exit", "label": "出場", "usage_mode": "entry", "multi_account": False},
    {"value": "checkin", "label": "預約點交", "usage_mode": "reservation", "multi_account": False},
    {"value": "course", "label": "課程點名", "usage_mode": "course", "multi_account": True},
]
USAGE_MODES = {m["usage_mode"] for m in MODES}


@dataclass
class UserSession:
    username: str
    role: str
    main: requests.Session          # 這位使用者在主系統的登入狀態
    expires_at: float
    lock: threading.Lock = field(default_factory=threading.Lock)


class SessionStore:
    def __init__(self, hours: float):
        self.seconds = hours * 3600
        self._items: dict[str, UserSession] = {}
        self._lock = threading.Lock()

    def create(self, username: str, role: str, main: requests.Session) -> str:
        sid = secrets.token_urlsafe(32)
        with self._lock:
            now = time.time()
            self._items = {k: v for k, v in self._items.items() if v.expires_at > now}   # 順便清掉過期的
            self._items[sid] = UserSession(username, role, main, now + self.seconds)
        return sid

    def get(self, sid: str | None) -> UserSession | None:
        if not sid:
            return None
        with self._lock:
            user = self._items.get(sid)
            if user and user.expires_at > time.time():
                return user
            self._items.pop(sid, None)
            return None

    def delete(self, sid: str | None) -> None:
        with self._lock:
            self._items.pop(sid or "", None)


def create_app(cfg: ManagerConfig, http: Any = requests, session_factory=requests.Session) -> Flask:
    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=cfg.secret_key or secrets.token_hex(32),
        # 不能用 Flask 預設的 "session"：主系統的登入 cookie 也叫 session，而瀏覽器的 cookie 不分 port，
        # 同在 localhost 時兩邊會互相覆蓋，切換視窗時（頁面重新抓資料）就會被對方「登出」
        SESSION_COOKIE_NAME="scanner_manager_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        JSON_AS_ASCII=False,
    )
    app.json.ensure_ascii = False
    store = SessionStore(cfg.session_hours)
    boards = [BoardClient(b, cfg.board_timeout_sec, http) for b in cfg.boards]
    main_url = cfg.main_system_url + "/api/v1"

    def board_or_404(index: int) -> BoardClient:
        if not 0 <= index < len(boards):
            abort(404)
        return boards[index]

    # ---- 登入 ----

    def login_required(api: bool = False):
        def deco(fn):
            @wraps(fn)
            def wrapper(*args, **kwargs):
                user = store.get(session.get("sid"))
                if user is None:
                    if api:
                        return jsonify(error="登入已過期，請重新登入"), 401
                    return redirect(url_for("login", next=request.path))
                if api and request.method not in ("GET", "HEAD") and request.headers.get("X-Requested-With") != "fetch":
                    # 防跨站請求：只有本站的 JavaScript 會帶這個標頭
                    return jsonify(error="請求來源不正確"), 403
                g.user = user
                return fn(*args, **kwargs)
            return wrapper
        return deco

    @app.get("/login")
    def login():
        return render_template("login.html", error=None, username="")

    @app.post("/login")
    def login_post():
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        main = session_factory()
        error = None
        try:
            resp = main.post(main_url + "/auth/staff/login", json={"username": username, "password": password},
                             timeout=5)
        except requests.RequestException:
            error = "連不到主系統，請確認主系統已啟動"
        else:
            if resp.status_code == 200:
                role = resp.json().get("role")
                if role not in ALLOWED_ROLES:
                    error = "只有營運主管與系統管理員可以登入掃碼機管理"
            elif resp.status_code in (401, 400):
                error = "帳號或密碼錯誤"
            elif resp.status_code == 429:
                error = "登入失敗次數太多，請稍後再試"
            else:
                error = "主系統暫時無法登入，請稍後再試"
        if error:
            return render_template("login.html", error=error, username=username), 401
        old = session.get("sid")
        store.delete(old)
        session.clear()
        session["sid"] = store.create(username, role, main)
        nxt = request.args.get("next", "")
        return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("index"))

    @app.post("/logout")
    def logout():
        store.delete(session.get("sid"))
        session.clear()
        return redirect(url_for("login"))

    @app.context_processor
    def inject_user():
        user = getattr(g, "user", None)
        return {"user": user, "role_label": ALLOWED_ROLES.get(user.role, "") if user else ""}

    # ---- 頁面 ----

    @app.get("/")
    @login_required()
    def index():
        return render_template("index.html")

    @app.get("/boards/<int:index>")
    @login_required()
    def board_page(index: int):
        board = board_or_404(index)
        return render_template("board.html", index=index, board_url=board.entry.url, modes=MODES)

    @app.get("/scans")
    @login_required()
    def scans_page():
        names = [b.entry.name or b.entry.url for b in boards]
        return render_template("scans.html", board_names=names)

    # ---- JSON API（給頁面上的 JavaScript 用） ----

    @app.get("/api/boards")
    @login_required(api=True)
    def api_boards():
        out = []
        for i, (b, (status, error)) in enumerate(zip(boards, gather(boards, lambda b: b.status()))):
            out.append({"index": i, "url": b.entry.url, "name": (status or {}).get("name") or b.entry.name or b.entry.url,
                        "online": status is not None, "status": status, "error": error})
        return jsonify(out)

    @app.get("/api/boards/<int:index>")
    @login_required(api=True)
    def api_board(index: int):
        b = board_or_404(index)
        try:
            return jsonify(status=b.status(), config=b.config())
        except BoardError as e:
            return jsonify(error=e.message), 502

    @app.put("/api/boards/<int:index>/config")
    @login_required(api=True)
    def api_board_config(index: int):
        b = board_or_404(index)
        try:
            return jsonify(b.put_config(request.get_json(silent=True) or {}))
        except BoardError as e:
            # 板子回 400 是設定內容有問題（例如帳密錯誤、場地類型不符），原樣轉給頁面；
            # 其他（連不到板子、管理密鑰錯誤）一律當成 502，避免頁面誤以為是自己登入過期
            return jsonify(error=e.message), 400 if e.status == 400 else 502

    @app.post("/api/boards/<int:index>/restart")
    @login_required(api=True)
    def api_board_restart(index: int):
        b = board_or_404(index)
        try:
            return jsonify(b.restart())
        except BoardError as e:
            return jsonify(error=e.message), 502

    @app.get("/api/venues")
    @login_required(api=True)
    def api_venues():
        usage_mode = request.args.get("usage_mode", "")
        if usage_mode not in USAGE_MODES:
            return jsonify(error="usage_mode 不正確"), 400
        user: UserSession = g.user
        try:
            with user.lock:
                resp = user.main.get(main_url + "/venues", params={"usage_mode": usage_mode}, timeout=5)
        except requests.RequestException:
            return jsonify(error="連不到主系統"), 502
        if resp.status_code == 401:
            store.delete(session.get("sid"))
            return jsonify(error="主系統的登入已過期，請重新登入"), 401
        if resp.status_code != 200:
            return jsonify(error="主系統查詢場地失敗"), 502
        return jsonify([{"id": v["id"], "name": v["name"]} for v in resp.json()])

    @app.get("/api/scans")
    @login_required(api=True)
    def api_scans():
        params = {"limit": min(int(request.args.get("limit", 100) or 100), 500)}
        member_no = request.args.get("member_no", "").strip()
        if member_no:
            params["member_no"] = member_no
        board_arg = request.args.get("board", "")
        targets = list(enumerate(boards))
        if board_arg != "":
            i = int(board_arg)
            targets = [(i, board_or_404(i))]
        results = gather([b for _, b in targets], lambda b: b.scans(params))
        items, errors = [], []
        for (i, b), (rows, error) in zip(targets, results):
            name = b.entry.name or b.entry.url
            if error:
                errors.append(f"{name}：{error}")
                continue
            for row in rows:
                items.append({**row, "board_index": i, "board_name": name})
        items.sort(key=lambda r: r["at"], reverse=True)   # 各板子合併後依時間排序
        return jsonify(items=items[: params["limit"]], errors=errors)

    return app
