"""各模式的掃碼處理：只負責呼叫對應的 API 並整理顯示內容，票券與規則全部由後端判斷。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Sequence

from .api import ApiClient, ApiError
from .messages import describe

log = logging.getLogger(__name__)

TAIPEI = timezone(timedelta(hours=8))  # 主系統以台北時間為準（台灣沒有日光節約時間）


def _as_list(apis: ApiClient | Sequence[ApiClient]) -> list[ApiClient]:
    return [apis] if isinstance(apis, ApiClient) else list(apis)


@dataclass
class ScanResult:
    ok: bool
    title: str          # 主訊息（例如會員姓名、錯誤原因）
    detail: str = ""    # 補充說明（例如在場人數），可用 \n 分成多行
    member_no: str = ""
    code: str = ""      # 失敗時的錯誤 code，成功時為空字串
    warn: bool = False  # 成功但需要提醒（例如出場時次數不足），畫面用橘色


Handler = Callable[[ApiClient, int, str], ScanResult]


def entry(api: ApiClient, venue_id: int, member_no: str) -> ScanResult:
    out = api.post(f"/venues/{venue_id}/entry-scan", json={"member_no": member_no})
    return ScanResult(
        ok=True,
        title=f"{out['member_name']} 歡迎入場",
        detail=f"在場 {out['occupancy']} / {out['capacity']} 人",
        member_no=member_no,
    )


def exit_(api: ApiClient, venue_id: int, member_no: str) -> ScanResult:
    """出場：時數計算、加扣次數都由後端處理，這裡只把結果整理成畫面文字。"""
    out = api.post(f"/venues/{venue_id}/exit-scan", json={"member_no": member_no})
    ticket = out.get("ticket") or {}
    lines = [f"停留 {out['stay_minutes']} 分鐘，計 {out['billable_hours']} 小時"]
    if out.get("deducted"):
        lines.append(f"超過 1 小時，加扣 {out['deducted']} 次")
    if ticket.get("kind") == "punch_card":
        lines.append(f"票券剩餘 {ticket.get('remaining_uses', 0)} 次")
    shortfall = out.get("shortfall_hours") or 0
    if shortfall > 0:
        lines.append(f"次數不足，還差 {shortfall} 小時，請洽櫃台")
    return ScanResult(
        ok=True,
        title=f"{out['member_name']} 出場成功",
        detail="\n".join(lines),
        member_no=member_no,
        warn=shortfall > 0,
    )


def _hhmm(iso: str) -> str:
    """'2026-11-22T13:00:00+08:00' → '13:00'（後端回傳的已是台北時間）。"""
    return iso[11:16] if len(iso) >= 16 else iso


def _pick_candidate(candidates: list[dict], venue_id: int, server_now: str) -> dict | None:
    """從會員今天的預約中挑出要點交的那一筆：只看這台機器所在的場地；
    優先選在點交時間內的，否則選開始時間離現在最近的（交給後端回覆為什麼不能點交）。"""
    mine = [c for c in candidates if c["venue"]["id"] == venue_id]
    if not mine:
        return None
    in_window = sorted((c for c in mine if c.get("in_window")), key=lambda c: c["start_at"])
    if in_window:
        return in_window[0]
    now = datetime.fromisoformat(server_now)
    return min(mine, key=lambda c: abs(datetime.fromisoformat(c["start_at"]) - now))


def checkin(api: ApiClient, venue_id: int, member_no: str) -> ScanResult:
    """預約點交：查會員今天的預約，挑本場地的那一筆呼叫 check-in；時間窗等規則由後端判斷。"""
    found = api.get("/counter/checkin-candidates", params={"member_no": member_no})
    target = _pick_candidate(found["candidates"], venue_id, found["server_now"])
    if target is None:
        # 會員今天有預約，但不是這個場地的
        raise ApiError("NO_CHECKIN_CANDIDATE")
    out = api.post(f"/reservations/{target['id']}/check-in")
    return ScanResult(
        ok=True,
        title=f"{found['member']['name']} 點交完成",
        detail=f"{out['venue']['name']} {_hhmm(out['start_at'])}–{_hhmm(out['end_at'])}",
        member_no=member_no,
    )


# course 模式「現在的場次」：開始前幾分鐘起算（與後端開放點名的時間一致），到場次結束為止
ROLL_CALL_OPEN_BEFORE = timedelta(minutes=30)


def _today_sessions(sessions: list[dict], classroom_id: int, now: datetime) -> tuple[list[dict], list[dict]]:
    """回傳 (現在可點名的場次, 今天這間教室還沒開始的場次)。

    「可點名」是開始前 30 分鐘到結束為止，所以前後兩堂課交接時可能同時有兩場。
    """
    today = [s for s in sessions
             if s["classroom_id"] == classroom_id and datetime.fromisoformat(s["start_at"]).date() == now.date()]
    current = [s for s in today
               if datetime.fromisoformat(s["start_at"]) - ROLL_CALL_OPEN_BEFORE <= now
               <= datetime.fromisoformat(s["end_at"])]
    upcoming = [s for s in today if datetime.fromisoformat(s["start_at"]) > now]
    return current, upcoming


# 教練帳號本身有問題（帳密錯、停用、沒權限）：跳過這位教練，改試下一位
_ACCOUNT_ERRORS = {"INVALID_CREDENTIALS", "UNAUTHENTICATED", "FORBIDDEN"}


def course(apis: ApiClient | Sequence[ApiClient], classroom_id: int, member_no: str,
           now: datetime | None = None) -> ScanResult:
    """課程點名：在所有教練帳號中找這間教室現在的場次，用名單找到會員的報名，標成出席。

    主系統只讓教練看到自己授課的場次，所以一間教室有多位教練時，板子要存每位教練的帳號，
    逐一查詢；會員在哪一場的名單上，就用那位教練的帳號點名。
    絕對不送 absent（缺席會自動記違規）：送出的 result 寫死為 "attended"。
    """
    apis = _as_list(apis)
    now = (now or datetime.now(TAIPEI)).astimezone(TAIPEI)

    current: list[tuple[ApiClient, dict]] = []
    upcoming: list[dict] = []
    account_errors: list[ApiError] = []
    for api in apis:
        try:
            sessions = api.get("/coach/sessions")
        except ApiError as e:
            if e.code not in _ACCOUNT_ERRORS:
                raise
            log.warning("教練帳號 %s 無法查詢場次：%s", api.username, e.code)
            account_errors.append(e)
            continue
        cur, up = _today_sessions(sessions, classroom_id, now)
        current.extend((api, s) for s in cur)
        upcoming.extend(up)

    if not current:
        if account_errors and len(account_errors) == len(apis):
            raise account_errors[0]  # 每個帳號都有問題：顯示帳號錯誤，而不是「沒有場次」
        err = ApiError("NO_CURRENT_SESSION")
        if upcoming:
            nxt = min(upcoming, key=lambda s: s["start_at"])
            err.details = {"next": f"下一場 {_hhmm(nxt['start_at'])} {nxt['course_name']}"}
        raise err

    current.sort(key=lambda pair: pair[1]["start_at"])
    first_where = ""
    for api, session in current:
        roster = api.get(f"/sessions/{session['id']}/roster")
        where = f"{roster['course_name']} {_hhmm(roster['start_at'])}–{_hhmm(roster['end_at'])}"
        first_where = first_where or where
        row = next((m for m in roster["members"] if m["member_no"] == member_no), None)
        if row is None:
            continue
        if row["status"] == "attended":
            return ScanResult(True, f"{row['name']} 已點過名", where, member_no)
        api.post(f"/sessions/{session['id']}/roll-call",
                 json={"marks": [{"enrollment_id": row["enrollment_id"], "result": "attended"}]})
        return ScanResult(True, f"{row['name']} 點名完成", where, member_no)

    err = ApiError("NOT_ON_ROSTER")
    err.details = {"session": first_where}
    raise err


HANDLERS: dict[str, Handler] = {
    "entry": entry,
    "exit": exit_,
    "checkin": checkin,
    "course": course,
}

MODE_LABELS = {"entry": "入場", "exit": "出場", "checkin": "預約點交", "course": "課程點名"}


class SetupError(Exception):
    """設定錯誤（例如場地 id 不對），掃碼機無法啟動。"""


def location_name(mode: str, api: ApiClient, venue_id: int) -> str:
    """啟動時查這台機器所在場地的名稱，順便確認 venue_id 填對。"""
    if mode in ("entry", "exit"):
        for v in api.get("/venues/occupancy"):
            if v["venue_id"] == venue_id:
                return v["name"]
        raise SetupError(f"venue_id={venue_id} 不是入場制場地（可用 GET /api/v1/venues/occupancy 查詢）")
    usage_mode, label = {"checkin": ("reservation", "預約制場地"), "course": ("course", "教室")}[mode]
    for v in api.get("/venues", params={"usage_mode": usage_mode}):
        if v["id"] == venue_id:
            return v["name"]
    raise SetupError(f"venue_id={venue_id} 不是{label}，或場地目前未開放（可用 GET /api/v1/venues 查詢）")


def process(mode: str, apis: ApiClient | Sequence[ApiClient], venue_id: int, member_no: str) -> ScanResult:
    """執行一次掃碼，任何錯誤都轉成要顯示的 ScanResult（不往外丟例外）。

    apis：這台機器的帳號。course 模式會用到全部教練帳號，其他模式只用第一個。
    """
    apis = _as_list(apis)
    try:
        if mode == "course":
            result = course(apis, venue_id, member_no)
        else:
            result = HANDLERS[mode](apis[0], venue_id, member_no)
    except ApiError as e:
        title, detail = describe(e.code, e.details)
        result = ScanResult(False, title, detail, member_no, e.code)
    except Exception:  # 後端回應欄位缺漏等意外狀況，不讓掃碼機整個停掉
        log.exception("處理 %s 時發生未預期的錯誤", member_no)
        result = ScanResult(False, "掃碼機發生錯誤", "請洽櫃台", member_no, "SCANNER_ERROR")
    log.info("%s %s → %s %s %s", mode, member_no, "成功" if result.ok else result.code,
             result.title, result.detail)
    return result
