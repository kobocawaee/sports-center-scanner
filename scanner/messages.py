"""錯誤 code → 畫面上顯示的中文。只依 code 判斷，不使用後端的 message 文字。"""

from __future__ import annotations

from typing import Any

# 後端錯誤 code
MESSAGES: dict[str, str] = {
    # 入場／出場
    "NO_VALID_TICKET": "沒有可用的票券",
    "TICKET_EXPIRED": "票券已過期",
    "TICKET_EXHAUSTED": "票券次數已用完",
    "VENUE_FULL": "場內人數已滿",
    "ALREADY_INSIDE": "已在場內，請勿重複入場",
    "VENUE_CLOSED": "場地目前未開放",
    "NO_ENTRY_RECORD": "查無入場紀錄",
    "TICKET_VENUE_NOT_ENTRY": "此場地不是入場制",
    # 預約點交
    "NO_CHECKIN_CANDIDATE": "查無本場地今天待點交的預約",
    "CHECKIN_WINDOW_CLOSED": "不在可點交時間內",
    "RESERVATION_NOT_CONFIRMED": "預約尚未確認，無法點交",
    # 課程點名
    "ROLL_CALL_NOT_OPEN": "尚未開放點名（開始前 30 分鐘開放）",
    "ROLL_CALL_CLOSED": "本場次點名已截止",
    "ENROLLMENT_NOT_ROLLCALLABLE": "這筆報名無法點名",
    "SESSION_NOT_OPEN": "這個場次已停課",
    # 共通
    "NOT_FOUND": "查無此會員",
    "UNAUTHENTICATED": "掃碼機登入失敗",
    "INVALID_CREDENTIALS": "掃碼機帳號或密碼錯誤",
    "FORBIDDEN": "掃碼機帳號沒有權限",
    "VALIDATION_ERROR": "會員編號格式不正確",
    "INTERNAL_ERROR": "系統發生錯誤，請洽櫃台",
    # 掃碼機自己產生的 code
    "NETWORK_ERROR": "無法連線到主系統",
    "BAD_RESPONSE": "主系統回應格式錯誤",
    "NOT_ON_ROSTER": "不在本場次名單內",
    "NO_CURRENT_SESSION": "目前沒有可點名的場次",
}

UNKNOWN = "無法處理，請洽櫃台"


def _hhmm(value: Any) -> str:
    """'06:00:00' → '06:00'；其他格式原樣回傳。"""
    text = str(value)
    return text[:5] if len(text) >= 5 and text[2] == ":" else text


def describe(code: str, details: dict[str, Any] | None = None) -> tuple[str, str]:
    """回傳 (主訊息, 補充說明)。補充說明可能是空字串。"""
    details = details or {}
    title = MESSAGES.get(code, UNKNOWN)
    detail = ""
    if code == "VENUE_FULL" and "current" in details and "capacity" in details:
        detail = f"在場 {details['current']} / {details['capacity']} 人"
    elif code == "VENUE_CLOSED":
        # reason：outside_hours＝不在開放時間；其他值（例如 maintenance）＝場地狀態不是開放中
        if details.get("reason") == "outside_hours":
            title = "不在開放時間內"
        elif details.get("reason"):
            title = "場地暫停開放"
        if details.get("open_time") and details.get("close_time"):
            detail = f"開放時間 {_hhmm(details['open_time'])}–{_hhmm(details['close_time'])}"
    elif code == "CHECKIN_WINDOW_CLOSED":
        # reason：too_early＝還沒到；too_late＝已超過。window_* 為台北時間 ISO 字串
        if details.get("reason") == "too_early":
            title = "還沒到點交時間"
        elif details.get("reason") == "too_late":
            title = "已超過點交時間"
        ws, we = details.get("window_start"), details.get("window_end")
        if ws and we:
            detail = f"可點交時間 {str(ws)[11:16]}–{str(we)[11:16]}"
    elif code == "NO_CURRENT_SESSION":
        detail = details.get("next", "")
    elif code == "NOT_ON_ROSTER":
        detail = details.get("session", "")
    elif code == "RESERVATION_NOT_CONFIRMED" and details.get("reservation_status") == "in_use":
        title = "這筆預約已點交過"
    elif code not in MESSAGES:
        detail = f"錯誤代碼 {code}"
    return title, detail
