# 會員 QR code 掃碼機（sports-center-scanner）

搭配運動中心整合管理系統（sports-center）使用的掃碼機。用 webcam 掃會員 QR code（內容只有會員編號，例如 `M000001`），
透過 HTTP 呼叫主系統 API，在畫面上顯示結果。有沒有票、能不能進場等規則全部由後端判斷，掃碼機只負責送出編號並顯示結果。

先在 Windows 筆電上用 webcam 開發測試，之後搬到 Kneo Pi（Kneron KL730，aarch64 Linux）＋ USB webcam。
QR code 解碼用 OpenCV 內建的 `QRCodeDetector`（CPU），不需要 NPU。

## 模式

一台機器只跑一種模式，在 `config.toml` 的 `scanner.mode` 設定：

| 模式 | 用途 | 登入帳號 | 呼叫的 API | 狀態 |
| --- | --- | --- | --- | --- |
| `entry` | 入場制場地（健身房、泳池）入場 | 工作人員 | `POST /api/v1/venues/{venue_id}/entry-scan` | 完成 |
| `exit` | 入場制場地出場 | 工作人員 | `POST /api/v1/venues/{venue_id}/exit-scan` | 完成 |
| `checkin` | 預約制場地點交 | 工作人員 | `GET /api/v1/counter/checkin-candidates` → `POST /api/v1/reservations/{id}/check-in` | 完成 |
| `course` | 教室課程點名（只會標 attended） | 教練 | `GET /api/v1/coach/sessions` → `GET /api/v1/sessions/{id}/roster` → `POST /api/v1/sessions/{id}/roll-call` | 完成 |

`scanner.venue_id` 填的場地必須符合模式：主系統的每個場地有使用方式（`usage_mode`），
入場制（`entry`，例如健身房、泳池）用 `entry`／`exit`，預約制（`reservation`，例如羽球場、桌球室）用 `checkin`，
課程制（`course`，教室）用 `course`。同類型的場地只要改 `venue_id`；填錯類型時掃碼機啟動會直接報錯結束。
場地清單可用 `GET /api/v1/venues` 查詢（需登入）。

checkin 模式掃到會員後，先查他今天已確認的預約，只取這台機器所在場地的預約：
優先點交在點交時間內的那一筆，都不在時間內時送出開始時間最接近現在的那一筆，由後端回覆「還沒到／已超過點交時間」。
會員今天沒有這個場地的預約時顯示「查無本場地今天待點交的預約」。點交時間（預設開始前後各 15 分鐘）由主系統的規則參數決定。

course 模式掃到會員後：

1. 用教練帳號查他的課表，找出這間教室（`venue_id` 填教室 id）今天、「現在」的場次：
   開始前 30 分鐘（後端開放點名的時間）到場次結束為止。沒有的話顯示「目前沒有可點名的場次」，並提示今天的下一場。
2. 查該場次名單，用會員編號找到他的報名；不在名單內（含候補、待繳費）顯示「不在本場次名單內」。
3. 送出點名，只標這位會員、只標 `attended`。**程式裡沒有任何送出 `absent` 的路徑**（缺席會自動記違規）。
   已經是出席就不再送出，顯示「已點過名」；先前被教練標成缺席的會員掃碼後會改成出席，後端會自動撤銷那筆違規。

這台機器只能看到 `.env` 裡那位教練授課的場次，所以教室的掃碼機要用該堂課教練的帳號。
判斷「現在」用的是機器本身的時鐘（換算成台北時間），板子上要確認時間正確（NTP 校時）。

入口和出口可以各放一台機器（各自的 `config.toml` 分別設 `entry`、`exit`，填同一個場地 id），
也可以同一台用 `--mode` 切換。同一台 webcam 一次只能被一個程式開啟，所以同一台機器一次只跑一種模式。

## 安裝

需要 Python 3.10 以上（3.10 會自動安裝 `tomli`）。

### Windows（開發用）

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

### Kneo Pi（Arch Linux ARM，已實測）

`kneo-pi-1` 是 Arch Linux ARM（aarch64，Python 3.14），系統已內建 OpenCV、numpy、Pillow 和中文字型（`noto-fonts-cjk`），
所以用 `--system-site-packages` 建 venv 沿用系統的 OpenCV，只需要另外安裝 requests 和 python-dotenv：

```bash
cd /root/sports-center-scanner
python3 -m venv --system-site-packages .venv
.venv/bin/pip install requests python-dotenv
```

板子上沒有 rsync，從筆電複製專案可用 tar 經 SSH（PowerShell 或 Git Bash 都可以）：

```bash
tar --exclude=.venv --exclude=.git --exclude=__pycache__ --exclude=.pytest_cache -cf - . | ssh root@100.97.70.7 "mkdir -p /root/sports-center-scanner && tar -xf - -C /root/sports-center-scanner"
```

板子上的 `config.toml` 要把 `camera.source` 改成 `"auto"`（webcam 是 `/dev/video8`，前面的 video0–7 是板子自己的影像輸出）、
`display.window` 改成 `false`。

**時鐘**：這塊板子沒有 RTC，開機後要靠 NTP（systemd-timesyncd）校時。
course 模式用本機時鐘判斷「現在」的場次，時間不對會找不到場次，所以要先確認 `timedatectl` 顯示 `System clock synchronized: yes`。

曾遇過的狀況：timesyncd 在開機時把 `time.google.com` 解析成閘道 `192.168.168.254`（不回應 NTP），之後一直重試這個位址，
時間停在 8 天前。網路正常後重新啟動服務讓它重新解析即可：

```bash
systemctl restart systemd-timesyncd
timedatectl timesync-status   # Server 應該是 216.239.35.x（time.google.com）
```

#### 連到主系統：SSH 反向通道

主系統的 `docker-compose.yml` 把 API 綁在筆電的 `127.0.0.1:8000`，板子直接連不到。
開發測試時在**筆電**開一個 SSH 反向通道（不需要改 sports-center，也不需要開 Windows 防火牆）：

```powershell
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -R 8000:127.0.0.1:8000 root@100.97.70.7
```

通道開著的期間，板子上的 `http://localhost:8000` 就是筆電的主系統，所以 `api.base_url` 維持 `http://localhost:8000`。
這個視窗關掉，掃碼機就會顯示「無法連線到主系統」。筆電和板子透過 Tailscale 連線（`100.x.x.x` 位址）。

在板子上執行（從筆電另開一個視窗）：

```powershell
ssh -t root@100.97.70.7 "cd /root/sports-center-scanner && .venv/bin/python -m scanner --stream"
```

畫面用筆電瀏覽器開 `http://100.97.70.7:8080/`。

#### 開機自動啟動（systemd）

[deploy/sports-center-scanner.service](deploy/sports-center-scanner.service) 讓板子開機就自動執行掃碼機（`--no-window --stream`），
程式當掉或設定錯誤結束時 5 秒後自動重試。安裝一次即可：

```bash
cd /root/sports-center-scanner
cp deploy/sports-center-scanner.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now sports-center-scanner
```

- 模式、場地在 `config.toml`，帳密在 `.env`（course 模式就把教練帳密放進 `.env`）。改完執行 `systemctl restart sports-center-scanner`。
- 看 log（含每次掃碼結果）：`journalctl -u sports-center-scanner -f`
- 要手動執行掃碼機（例如臨時用 `--mode` 切換）前，先 `systemctl stop sports-center-scanner`，否則 webcam 和 8080 port 會被占用；
  用完再 `systemctl start sports-center-scanner`。
- 取消開機自動啟動：`systemctl disable --now sports-center-scanner`

服務只負責掃碼機本身。板子要連到主系統，筆電這邊的 SSH 反向通道仍要另外開著；
通道還沒開時掃碼機照樣會啟動，掃碼時顯示「無法連線到主系統」，通道開了之後下一次掃碼就會正常。
這段期間畫面標題先顯示「入場 · 場地 #4」這類暫時名稱，掃碼機每 10 秒在背景重試，連上後自動換回場地名稱。

### 其他 Linux（Debian／Ubuntu 系）

系統套件：

```bash
sudo apt-get update
sudo apt-get install -y python3-venv python3-pip fonts-noto-cjk v4l-utils
```

- `fonts-noto-cjk`：畫面上的中文字型，沒裝的話中文會變成方框。
- `v4l-utils`：用 `v4l2-ctl --list-devices` 查看 webcam（除錯用，非必要）。

建立 venv 並安裝 Python 套件。板子通常沒接螢幕，用不含 GUI 的 `opencv-python-headless`（不需要 libGL）：

```bash
python3 -m venv .venv
. .venv/bin/activate
grep -v -i '^opencv' requirements.txt > /tmp/req.txt
pip install opencv-python-headless -r /tmp/req.txt
```

如果 pip 沒有 aarch64 的 OpenCV wheel，改裝系統的 `python3-opencv`，並用 `python3 -m venv --system-site-packages .venv` 建立 venv。
如果板子有接螢幕、要開 OpenCV 視窗，改裝 `opencv-python`（另需 `libgl1`）。

## 設定

```powershell
copy config.example.toml config.toml
copy .env.example .env
```

- `config.toml`（不提交）：API 網址、這台機器所在的場地／教室 id（`scanner.venue_id`）、模式、攝影機、畫面等，說明見檔案內註解。
  入場制場地的 id 可以用 `GET http://localhost:8000/api/v1/venues/occupancy` 查詢（免登入）。
- `.env`（不提交）：登入帳密 `SCANNER_USERNAME`、`SCANNER_PASSWORD`。entry／exit／checkin 用工作人員帳號，course 用教練帳號。
  同一台機器要切換身分時，可以另外放一個 `.env.coach`（`.env.*` 都已加入 `.gitignore`），執行時用 `--env .env.coach` 指定。

## 執行

```powershell
python -m scanner
```

常用參數：

| 參數 | 說明 |
| --- | --- |
| `--config 路徑` | 設定檔（預設 `config.toml`） |
| `--env 路徑` | 帳密檔（預設 `.env`） |
| `--mode 模式` | 覆寫 `scanner.mode`，例如 `--mode exit` |
| `--venue id` | 覆寫 `scanner.venue_id` |
| `--stream` | 開瀏覽器畫面 `http://<機器 IP>:8080/`（port 見 `display.stream_port`） |
| `--no-window` | 不開 OpenCV 視窗（板子沒接螢幕時使用） |
| `--camera 值` | 覆寫 `camera.source`，例如 `1`、`auto`、`/dev/v4l/by-id/...`、影片檔 |
| `-v` | 顯示除錯訊息 |

在 OpenCV 視窗按 `q` 或 `Esc` 結束；沒有視窗時按 `Ctrl+C`。

Kneo Pi 上（沒接螢幕）：

```bash
.venv/bin/python -m scanner --no-window --stream --camera auto
```

瀏覽器頁面沒有帳密也沒有 TLS，只能在信任的區網內使用。

### 行為說明

- 只處理符合 `scanner.member_no_pattern`（預設 `^M\d{6}$`）的 QR code，其他內容顯示「不是會員 QR code」，不送後端。
- 同一個編號在 `scanner.dedupe_sec` 秒內重複掃到只處理一次。時間從「最後一次看到」起算，
  所以 QR code 一直放在鏡頭前不會重複處理，要移開超過這個秒數後再掃才算新的一次。
- API 在背景執行緒呼叫，等待後端回應時畫面不會卡住。
- 登入狀態存在 cookie（`requests.Session`）；收到 401（登入過期）時自動重新登入一次再重送。
- 啟動時會先登入並確認場地 id；帳密或場地 id 錯誤會直接結束。連不到主系統時只會警告，掃碼時再試。

## 顯示的結果

成功時顯示會員姓名，入場模式另外顯示在場人數／容量。
出場模式顯示停留時間、計費時數、加扣次數與計次卡剩餘次數（計算都由後端依原本的規則處理）；
次數不足時（`shortfall_hours` > 0）用橘色顯示「還差 N 小時，請洽櫃台」。失敗時依後端回傳的錯誤 `code` 顯示中文（不比對 `message` 文字），
對照表在 [scanner/messages.py](scanner/messages.py)，未列出的 code 會顯示「無法處理，請洽櫃台」和錯誤代碼。

## 測試

```powershell
python -m pytest
```

測試用假的 HTTP session，不需要主系統在執行。

用手機顯示 QR code 對著 webcam 測試：

```powershell
python tools/make_qr.py M000001
```

會產生 `qr_M000001.png`（已加入 `.gitignore`）。

## 專案結構

```
scanner/
  __main__.py   命令列進入點
  app.py        主迴圈（攝影機 → 解碼 → 背景呼叫 API → 顯示）
  api.py        主系統 API 用戶端（登入、401 自動重新登入、錯誤 code 解析）
  modes.py      各模式要呼叫的 API
  messages.py   錯誤 code → 中文
  decoder.py    QR code 解碼、重複掃碼過濾、會員編號格式檢查
  display.py    用 Pillow 在畫面上畫中文
  camera.py     攝影機來源（含 Kneo Pi 的 auto 偵測）
  stream.py     瀏覽器畫面（MJPEG）
  config.py     讀 config.toml 與 .env
tools/make_qr.py  產生測試用 QR code
tests/            pytest
```
