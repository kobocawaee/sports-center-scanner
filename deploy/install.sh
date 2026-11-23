#!/usr/bin/env bash
# 掃碼機一鍵安裝：在板子（樹莓派、Kneo Pi）上的專案資料夾執行
#
#   sudo bash deploy/install.sh
#
# 會做的事（可以重複執行；已存在的 config.toml／.env 不會被覆蓋，只補上缺少的東西）：
#   1. 安裝系統套件：Python venv、OpenCV、Pillow、中文字型（apt 或 pacman）；樹莓派另外裝排線相機用的 Picamera2
#   2. 建立 .venv（沿用系統的 OpenCV），安裝 requests、python-dotenv
#   3. 第一次安裝時建立 config.toml 與 .env（會詢問主系統網址、名稱、模式、場地、帳密），並產生管理密鑰
#   4. 安裝並啟動開機自動執行的 systemd 服務
#   5. 印出要加進總頁面 manager.toml 的設定
#
# 不想被詢問時可以用參數指定（缺少的會用預設值）：
#   sudo bash deploy/install.sh -y --api-url http://100.70.23.111:8001 --name 泳池入口 --mode entry --venue 5 --username scanner_pool
#   密碼用環境變數給：sudo SCANNER_PASSWORD='...' bash deploy/install.sh -y ...

set -euo pipefail

DEFAULT_API_URL="http://100.70.23.111:8001"
SERVICE_NAME="sports-center-scanner"

info() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m ✓\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m !\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m ✗ %s\033[0m\n' "$*" >&2; exit 1; }

usage() {
  sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
  cat <<'EOF'
參數：
  -y, --yes            不詢問，缺少的值用預設值（第一次安裝時仍需要 --username 與 SCANNER_PASSWORD）
  --api-url URL        主系統網址（預設 http://100.70.23.111:8001，筆電的 tailscale serve）
  --name 名稱          顯示在總頁面的名稱（預設主機名稱）
  --mode 模式          entry／exit／checkin／course（預設 entry）
  --venue ID           場地 id（預設 4）
  --username 帳號      掃碼機登入主系統用的帳號
  --user 使用者        服務以哪個 Linux 使用者執行（預設執行 sudo 的人）
  --no-service         不安裝 systemd 服務
  -h, --help           顯示說明
EOF
}

# ---- 參數 ----
ORIG_ARGS=("$@")
YES=0; API_URL=""; NAME=""; MODE=""; VENUE=""; USERNAME=""; RUN_USER=""; NO_SERVICE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    -y|--yes) YES=1 ;;
    --api-url) API_URL="${2:?}"; shift ;;
    --name) NAME="${2:?}"; shift ;;
    --mode) MODE="${2:?}"; shift ;;
    --venue) VENUE="${2:?}"; shift ;;
    --username) USERNAME="${2:?}"; shift ;;
    --user) RUN_USER="${2:?}"; shift ;;
    --no-service) NO_SERVICE=1 ;;
    -h|--help) usage; exit 0 ;;
    *) usage; die "不認得的參數：$1" ;;
  esac
  shift
done

if [[ $EUID -ne 0 ]]; then
  info "需要系統管理員權限，改用 sudo 重新執行"
  exec sudo -E bash "$0" "${ORIG_ARGS[@]+"${ORIG_ARGS[@]}"}"
fi

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_USER="${RUN_USER:-${SUDO_USER:-root}}"
id "$RUN_USER" >/dev/null 2>&1 || die "找不到使用者 $RUN_USER"
[[ -f "$APP_DIR/scanner/__main__.py" ]] || die "$APP_DIR 不是掃碼機專案資料夾"
cd "$APP_DIR"
info "專案資料夾：$APP_DIR（服務以 $RUN_USER 執行）"

INTERACTIVE=0
[[ $YES -eq 0 && -t 0 ]] && INTERACTIVE=1

ask() {  # ask 變數名 提示 預設值
  local __var="$1" __prompt="$2" __default="$3" __answer=""
  if [[ $INTERACTIVE -eq 1 ]]; then
    read -r -p "$__prompt [$__default]: " __answer || true
  fi
  printf -v "$__var" '%s' "${__answer:-$__default}"
}

# ---- 1. 系統套件 ----
info "檢查系統套件"
if command -v apt-get >/dev/null; then PM=apt
elif command -v pacman >/dev/null; then PM=pacman
else PM=""; warn "不認得這個系統的套件管理工具，請自行安裝 Python 3、OpenCV、Pillow 與中文字型"
fi

pkgs=()
need() {  # need 檢查指令 apt套件 pacman套件
  # 不用 [[ ]] && ...：最後一個判斷不成立時函式會回傳 1，set -e 下整個腳本會無聲結束
  if ! eval "$1" >/dev/null 2>&1; then
    case "$PM" in
      apt) pkgs+=("$2") ;;
      pacman) pkgs+=("$3") ;;
    esac
  fi
  return 0
}
need "python3 -c 'import ensurepip, venv'"   python3-venv    python
need "python3 -c 'import cv2'"                python3-opencv  python-opencv
need "python3 -c 'import PIL, numpy'"         python3-pil     python-pillow
# 只認 Noto CJK：樹莓派預裝的 fonts-droid-fallback 也算「有中文」，但字比較細、不是粗體，畫面上不好讀
need 'test -n "$(fc-list :lang=zh family | grep -i cjk)"' fonts-noto-cjk noto-fonts-cjk   # 不用 grep -q：pipefail 下會誤判
need "command -v fc-list"                     fontconfig      fontconfig
# 樹莓派的排線（CSI）相機要用 Picamera2 讀取（Raspberry Pi OS Lite 預設沒有裝）
if [[ $PM == apt ]] && grep -qs "Raspberry Pi" /proc/device-tree/model; then
  need "python3 -c 'import picamera2'"        python3-picamera2  ""
fi

if [[ ${#pkgs[@]} -gt 0 && -n $PM ]]; then
  info "安裝：${pkgs[*]}"
  if [[ $PM == apt ]]; then
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y "${pkgs[@]}"
  else
    pacman -S --needed --noconfirm "${pkgs[@]}"
  fi
fi
ok "系統套件"

if ! command -v tailscale >/dev/null; then
  warn "這台還沒有安裝 Tailscale：總頁面和主系統要透過 Tailscale 連線"
  warn "安裝方式：curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up"
fi

# ---- 2. Python 虛擬環境 ----
info "建立 Python 虛擬環境"
PY="$APP_DIR/.venv/bin/python"
if [[ ! -x $PY ]]; then
  python3 -m venv --system-site-packages "$APP_DIR/.venv"
fi
"$PY" -m pip install --quiet --disable-pip-version-check requests python-dotenv 'tomli; python_version < "3.11"'
if ! "$PY" -c 'import cv2' 2>/dev/null; then
  info "系統的 OpenCV 不能用，改裝 opencv-python-headless"
  "$PY" -m pip install --quiet --disable-pip-version-check opencv-python-headless
fi
"$PY" -c 'import cv2, PIL, numpy, requests, dotenv' || die "Python 套件安裝不完整"
ok "Python $("$PY" -c 'import sys; print(sys.version.split()[0])')、OpenCV $("$PY" -c 'import cv2; print(cv2.__version__)')"

# ---- 3. 設定檔 ----
NEW_CONFIG=0
if [[ ! -f config.toml ]]; then
  NEW_CONFIG=1
  info "第一次安裝：建立 config.toml"
  cp config.example.toml config.toml
  ask API_URL "主系統網址" "${API_URL:-$DEFAULT_API_URL}"
  ask NAME    "顯示在總頁面的名稱" "${NAME:-$(hostname)}"
  ask MODE    "模式（entry／exit／checkin／course）" "${MODE:-entry}"
  ask VENUE   "場地 id" "${VENUE:-4}"
fi
case "${MODE:-entry}" in entry|exit|checkin|course) ;; *) die "模式必須是 entry／exit／checkin／course：$MODE" ;; esac
[[ -z $VENUE || $VENUE =~ ^[1-9][0-9]*$ ]] || die "場地 id 必須是正整數：$VENUE"

# 板子固定用的值（第一次安裝）＋這次參數有指定的值
API_URL="$API_URL" NAME="$NAME" MODE="$MODE" VENUE="$VENUE" NEW_CONFIG="$NEW_CONFIG" "$PY" - <<'EOF'
import os
from pathlib import Path
from scanner.settings_store import set_toml_values

path = Path("config.toml")
text = path.read_text(encoding="utf-8")
env = os.environ
if env["NEW_CONFIG"] == "1":
    text = set_toml_values(text, "camera", {"source": "auto"})
    text = set_toml_values(text, "display", {"window": False})
if env["API_URL"]:
    text = set_toml_values(text, "api", {"base_url": env["API_URL"]})
scanner = {}
if env["MODE"]:
    scanner["mode"] = env["MODE"]
if env["VENUE"]:
    scanner["venue_id"] = int(env["VENUE"])
if scanner:
    text = set_toml_values(text, "scanner", scanner)
if env["NAME"]:
    text = set_toml_values(text, "agent", {"name": env["NAME"]})
path.write_text(text, encoding="utf-8")
EOF
ok "config.toml"

if [[ ! -f .env ]]; then
  info "第一次安裝：建立 .env（掃碼機登入主系統用的帳號）"
  ask USERNAME "帳號（entry／exit／checkin 用工作人員帳號，course 用教練帳號）" "${USERNAME:-}"
  PASSWORD="${SCANNER_PASSWORD:-}"
  if [[ -z $PASSWORD && $INTERACTIVE -eq 1 ]]; then
    read -r -s -p "密碼: " PASSWORD; echo
  fi
  [[ -n $USERNAME && -n $PASSWORD ]] || die "需要帳號與密碼（-y 模式請用 --username 與環境變數 SCANNER_PASSWORD）"
  USERNAME="$USERNAME" PASSWORD="$PASSWORD" "$PY" - <<'EOF'
import os
from scanner.config import Account
from scanner.settings_store import write_env_file
write_env_file(".env", [Account(os.environ["USERNAME"], os.environ["PASSWORD"])])
EOF
  unset PASSWORD
fi

# 管理密鑰：沒有就產生一組（總頁面用）
"$PY" - <<'EOF'
import secrets
from pathlib import Path
from dotenv import dotenv_values
from scanner.config import accounts_from_env
from scanner.settings_store import write_env_file

values = {k: v for k, v in dotenv_values(".env").items() if v is not None}
if not values.get("SCANNER_AGENT_TOKEN"):
    with Path(".env").open("a", encoding="utf-8") as f:
        f.write(f'SCANNER_AGENT_TOKEN="{secrets.token_urlsafe(32)}"\n')
# 用 write_env_file 重寫一次，統一格式並把權限設成只有擁有者可讀
write_env_file(".env", accounts_from_env(dotenv_values(".env")))
EOF
ok ".env（帳號：$(sed -n 's/^SCANNER_USERNAME="\{0,1\}\([^"]*\)"\{0,1\}$/\1/p' .env | head -1)）"

# ---- 4. 權限 ----
if [[ $RUN_USER != root ]]; then
  chown -R "$RUN_USER:$(id -gn "$RUN_USER")" "$APP_DIR"
  if getent group video >/dev/null && ! id -nG "$RUN_USER" | grep -qw video; then
    usermod -aG video "$RUN_USER"
    ok "已把 $RUN_USER 加入 video 群組（才能使用 webcam）"
  fi
fi
chmod 600 .env

# ---- 5. systemd 服務 ----
if [[ $NO_SERVICE -eq 0 ]]; then
  info "安裝開機自動啟動的服務"
  sed -e "s#@APP_DIR@#$APP_DIR#g" -e "s#@APP_USER@#$RUN_USER#g" \
    deploy/sports-center-scanner.service > "/etc/systemd/system/$SERVICE_NAME.service"
  systemctl daemon-reload
  systemctl enable "$SERVICE_NAME" >/dev/null 2>&1
  systemctl restart "$SERVICE_NAME"
  sleep 8
  if systemctl is-active --quiet "$SERVICE_NAME" && ! journalctl -u "$SERVICE_NAME" --since "-10s" -o cat | grep -q "啟動失敗"; then
    ok "服務已啟動"
    journalctl -u "$SERVICE_NAME" --since "-10s" -o cat | grep -E "模式|攝影機|camera" | tail -3 || true
  else
    warn "服務沒有正常啟動，最近的 log："
    journalctl -u "$SERVICE_NAME" -n 15 --no-pager -o cat || true
    warn "修正 config.toml／.env 後執行：sudo systemctl restart $SERVICE_NAME"
  fi
fi

# ---- 6. 給總頁面的設定 ----
TS_IP="$(tailscale ip -4 2>/dev/null | head -1 || true)"
PORT="$("$PY" -c 'import tomllib; print(tomllib.load(open("config.toml","rb")).get("display",{}).get("stream_port",8080))' 2>/dev/null || echo 8080)"
TOKEN="$("$PY" -c 'from dotenv import dotenv_values; print(dotenv_values(".env")["SCANNER_AGENT_TOKEN"])')"
SHOW_NAME="$("$PY" -c 'import tomllib; print(tomllib.load(open("config.toml","rb")).get("agent",{}).get("name","") or __import__("socket").gethostname())' 2>/dev/null || hostname)"

echo
info "完成！把下面這段加進總頁面電腦的 manager.toml，然後重新啟動總頁面（python -m manager）："
cat <<EOF

[[boards]]
url = "http://${TS_IP:-<這台的 Tailscale IP>}:$PORT"
token = "$TOKEN"
name = "$SHOW_NAME"

EOF
[[ -n $TS_IP ]] || warn "這台還沒連上 Tailscale，url 請填它的 Tailscale IP（tailscale ip -4）"
echo "即時畫面：http://${TS_IP:-<這台的 IP>}:$PORT/　　看 log：journalctl -u $SERVICE_NAME -f"
