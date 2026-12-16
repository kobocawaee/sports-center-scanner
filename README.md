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

主系統只讓教練看到**自己授課**的場次，所以一間教室有多位教練上課時，掃碼機要存每位教練的帳號
（`.env` 的 `SCANNER_USERNAME`／`_2`／`_3`…，或從總頁面新增）。掃碼時會查所有教練帳號，
會員在哪一場的名單上，就用那位教練的帳號點名；前後兩堂課交接時（後一堂已開放點名、前一堂還沒結束）也會找對場次。
某位教練的帳號有問題（密碼錯、停用）只會略過他，不影響其他教練的課。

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

### 板子（樹莓派、Kneo Pi）：一鍵安裝

板子要先加入同一個 Tailscale 網路（樹莓派：`curl -fsSL https://tailscale.com/install.sh | sh && sudo tailscale up`）。

**1. 把專案放到板子上**，二選一：

- 從 GitHub：`git clone https://github.com/kobocawaee/sports-center-scanner.git`（私人 repo 要先在板子上設定 GitHub 登入）
- 從筆電複製（板子不一定有 rsync，用 tar 經 SSH；PowerShell 或 Git Bash 都可以）：

  ```bash
  tar --exclude=.venv --exclude=.git --exclude=__pycache__ --exclude=.pytest_cache --exclude=config.toml --exclude=.env --exclude=manager.toml --exclude=data -cf - . | ssh pi@<板子 IP> "mkdir -p ~/sports-center-scanner && tar -xf - -C ~/sports-center-scanner"
  ```

**2. 在板子上執行安裝腳本：**

```bash
cd ~/sports-center-scanner
sudo bash deploy/install.sh
```

[deploy/install.sh](deploy/install.sh) 會：

1. 安裝缺少的系統套件（Python venv、OpenCV、Pillow、中文字型；樹莓派用 apt，Kneo Pi 的 Arch Linux 用 pacman）
2. 建立 `.venv`（沿用系統的 OpenCV），安裝 requests、python-dotenv
3. 第一次安裝時詢問主系統網址（預設筆電的 `http://100.70.23.111:8001`）、顯示名稱、模式、場地、帳密，
   建立 `config.toml`（攝影機 `auto`、不開視窗）與 `.env`，並產生管理密鑰
4. 安裝並啟動開機自動執行的 systemd 服務（自動填入這台的專案資料夾與執行身分）
5. 印出要加進總頁面 `manager.toml` 的 `[[boards]]` 設定

可以重複執行（例如更新程式後）：已存在的 `config.toml`／`.env` 不會被覆蓋。不想被詢問時可以全部用參數指定，
`bash deploy/install.sh --help` 看說明，例如：

```bash
sudo SCANNER_PASSWORD='密碼' bash deploy/install.sh -y --name 泳池入口 --mode entry --venue 5 --username scanner_pool
```

**3. 加進總頁面：** 把腳本最後印出的 `[[boards]]` 貼到總頁面電腦的 `manager.toml`，重新啟動總頁面。
之後模式、場地、帳號都可以在總頁面上改。

已實測：Kneo Pi（Arch Linux ARM，aarch64，Python 3.14，系統內建 OpenCV 4.13）。樹莓派（Raspberry Pi OS）還沒實測。

webcam 的裝置編號重開機後會變（Kneo Pi 實測出現過 `/dev/video8` 和 `/dev/video0`），`camera.source = "auto"` 只選 USB 裝置，
會略過板子自己的影像節點（Kneo Pi 的 `vpl_voc`、樹莓派的 `bcm2835-codec`／`bcm2835-isp`／`unicam-image` 等）找到 USB webcam；
萬一找錯，改成 `/dev/v4l/by-id/...` 這種固定名稱。

**樹莓派排線（CSI）相機模組**：沒有 USB webcam 時 `auto` 會改用排線相機，透過 Picamera2（libcamera）讀取，
也可以直接設 `camera.source = "picamera2"`。安裝腳本會在樹莓派上補裝 `python3-picamera2`。
確認相機有被偵測到：`rpicam-hello --list-cameras`。

**時鐘**：這塊板子沒有 RTC，開機後要靠 NTP（systemd-timesyncd）校時。
course 模式用本機時鐘判斷「現在」的場次，時間不對會找不到場次，所以要先確認 `timedatectl` 顯示 `System clock synchronized: yes`。

曾遇過的狀況：timesyncd 在開機時把 `time.google.com` 解析成閘道 `192.168.168.254`（不回應 NTP），之後一直重試這個位址，
時間停在 8 天前。網路正常後重新啟動服務讓它重新解析即可：

```bash
systemctl restart systemd-timesyncd
timedatectl timesync-status   # Server 應該是 216.239.35.x（time.google.com）
```

#### 連到主系統：tailscale serve

主系統的 `docker-compose.yml` 把 API 綁在筆電的 `127.0.0.1:8000`，板子直接連不到。
筆電和板子都在同一個 Tailscale 網路，所以在**筆電**執行一次（不需要改 sports-center，也不需要開 Windows 防火牆）：

```powershell
tailscale serve --bg --tcp 8001 tcp://127.0.0.1:8000
```

意思是把筆電的主系統開放給 Tailscale 網路裡的裝置，從 8001 port 連進來；設定會保留，筆電重開機後也不用再執行。
只有你 Tailscale 網路裡的裝置連得到。板子的 `config.toml` 填筆電的 Tailscale IP：

```toml
[api]
base_url = "http://100.70.23.111:8001"
```

- 查看：`tailscale serve status`；取消：`tailscale serve --tcp=8001 off`
- 不論幾台板子都連同一個網址，不需要每台各開通道。
- 舊做法（SSH 反向通道，要一直開著視窗）：`ssh -N -R 8000:127.0.0.1:8000 root@100.97.70.7`，板子的 `base_url` 填 `http://localhost:8000`。

手動在板子上執行掃碼機（要先停掉開機自動啟動的服務，見下一節）：

```powershell
ssh -t root@100.97.70.7 "cd /root/sports-center-scanner && .venv/bin/python -m scanner --stream"
```

畫面用筆電瀏覽器開 `http://100.97.70.7:8080/`。

#### 開機自動啟動（systemd）

安裝腳本會依 [deploy/sports-center-scanner.service](deploy/sports-center-scanner.service) 範本（`@APP_DIR@`、`@APP_USER@` 自動換成
這台的專案資料夾與執行身分）安裝服務：開機就自動執行掃碼機（`--no-window --stream`），程式當掉或設定錯誤結束時 5 秒後自動重試。

- 模式、場地、帳密建議從[總頁面](#總頁面管理所有掃碼機)修改，存檔後掃碼機會自動重新啟動套用。
  也可以直接改板子上的 `config.toml`／`.env`，改完執行 `systemctl restart sports-center-scanner`。
- 看 log（含每次掃碼結果）：`journalctl -u sports-center-scanner -f`
- 要手動執行掃碼機（例如臨時用 `--mode` 切換）前，先 `systemctl stop sports-center-scanner`，否則 webcam 和 8080 port 會被占用；
  用完再 `systemctl start sports-center-scanner`。
- 取消開機自動啟動：`systemctl disable --now sports-center-scanner`

主系統還沒啟動（或筆電還沒開機）時掃碼機照樣會啟動，掃碼時顯示「無法連線到主系統」，主系統起來之後下一次掃碼就會正常。
這段期間畫面標題先顯示「入場 · 場地 #4」這類暫時名稱，掃碼機每 10 秒在背景重試，連上後自動換回場地名稱。

所以日常使用只需要：**筆電啟動主系統（`docker compose up -d`）→ 板子插電**。

### 不用安裝腳本時（手動安裝）

```bash
sudo apt-get install -y python3-venv python3-opencv python3-pil fonts-noto-cjk   # Arch：pacman -S python-opencv python-pillow noto-fonts-cjk
python3 -m venv --system-site-packages .venv
.venv/bin/pip install requests python-dotenv
cp config.example.toml config.toml   # 把 camera.source 改成 "auto"、display.window 改成 false
cp .env.example .env                 # 填帳密與管理密鑰
```

- `fonts-noto-cjk`：畫面上的中文字型，沒裝的話中文會變成方框。
- 系統的 OpenCV 不能用時，改在 venv 裡 `pip install opencv-python-headless`（板子沒接螢幕，不需要含 GUI 的版本）。
- 服務檔要自己把範本裡的 `@APP_DIR@`、`@APP_USER@` 換掉再複製到 `/etc/systemd/system/`。

## 設定

```powershell
copy config.example.toml config.toml
copy .env.example .env
```

- `config.toml`（不提交）：API 網址、這台機器所在的場地／教室 id（`scanner.venue_id`）、模式、攝影機、畫面等，說明見檔案內註解。
  入場制場地的 id 可以用 `GET http://localhost:8000/api/v1/venues/occupancy` 查詢（免登入）。
- `.env`（不提交）：
  - 登入帳密 `SCANNER_USERNAME`、`SCANNER_PASSWORD`。entry／exit／checkin 用一組工作人員帳號；
    course 用教練帳號，多位教練依序加 `SCANNER_USERNAME_2`／`SCANNER_PASSWORD_2` … 最多 9 位。
  - 管理密鑰 `SCANNER_AGENT_TOKEN`：給總頁面用，留空表示不開放管理功能。
  - 用總頁面改設定時，這個檔案會被重寫（只有擁有者可讀）。
  - 同一台機器要切換身分時，可以另外放一個 `.env.coach`（`.env.*` 都已加入 `.gitignore`），執行時用 `--env .env.coach` 指定。
- `config.toml` 的 `[agent]`：顯示在總頁面的名稱、掃碼紀錄位置與保留天數；`[feedback]`：蜂鳴器／LED 等提示（見下方）。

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
| `--camera 值` | 覆寫 `camera.source`，例如 `1`、`auto`、`picamera2`、`/dev/v4l/by-id/...`、影片檔 |
| `-v` | 顯示除錯訊息 |

在 OpenCV 視窗按 `q` 或 `Esc` 結束；沒有視窗時按 `Ctrl+C`。

Kneo Pi 上（沒接螢幕）：

```bash
.venv/bin/python -m scanner --no-window --stream --camera auto
```

瀏覽器畫面（`/`、`/stream`）不需要登入，只能在信任的網路（例如 Tailscale）內使用；
同一個 port 上的管理 API（`/api/...`）需要管理密鑰，見[總頁面](#總頁面管理所有掃碼機)。

### 掃碼紀錄

每次掃碼的時間、會員編號、成功或失敗、原因都存在板子上的 SQLite 檔（`[agent] scan_log_path`，預設 `data/scans.sqlite3`），
保留 `scan_log_keep_days` 天（預設 90 天）。包含失敗的掃碼（例如沒有票、不在名單內），可以在總頁面查詢。
主系統本來就有入場、點交、點名紀錄；這裡補上「哪台機器、什麼時間、掃到誰、結果如何」，方便現場排查。

### 蜂鳴器／LED

`config.toml` 的 `[feedback]` 可以設定成功、警告（例如出場次數不足）、失敗時各執行一行指令，留空表示不做事：

```toml
[feedback]
on_ok = "python3 tools/beep.py short"
on_fail = "python3 tools/beep.py long"
```

指令在背景執行，不會拖慢掃碼，會收到環境變數 `SCAN_STATE`（ok／warn／fail）、`SCAN_MEMBER_NO`、`SCAN_CODE`。
控制硬體的小程式（例如 `tools/beep.py`）等接好蜂鳴器、確定 GPIO 腳位後再寫；樹莓派和 Kneo Pi 控制 GPIO 的方式不同，
要直接在程式裡控制時，在 [scanner/feedback.py](scanner/feedback.py) 新增一個有 `notify(state, result)` 的類別即可替換。
這些設定只能在板子上改，總頁面不能改（避免能從網頁讓板子執行任意指令）。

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

## 總頁面（管理所有掃碼機）

`manager/` 是一個獨立的小網站，集中管理所有掃碼機（Kneo Pi、之後的樹莓派）：

- **登入**：用主系統的工作人員帳號，只允許**營運主管**（`ops_manager`）與**系統管理員**（`sys_admin`）。
  帳密交給主系統驗證，總頁面不另存帳號。
- **掃碼機列表**：每台的名稱、在線與否、目前模式與場地、主系統連線、攝影機、最近一次掃碼，每 5 秒更新。
- **單台頁面**：即時畫面、最近掃碼、設定表單。設定時先選模式，場地下拉選單只列出符合這個模式的場地；
  course 模式可以新增多位教練。按「儲存並套用」後，板子會先用這些帳號實際登入主系統、確認權限與場地類型，
  通過才寫入 `config.toml`／`.env` 並自動重新啟動掃碼機（約幾秒）；沒通過會顯示原因（例如「帳號 xxx：帳號或密碼錯誤」），設定不變。
  密碼欄留空表示沿用原本的密碼（只限帳號沒有改名時）。
- **掃碼紀錄**：合併所有板子的紀錄，可以依掃碼機、會員編號篩選。

### 架設

只需要裝在跑總頁面的電腦上（目前是筆電），板子不用裝 Flask：

```powershell
pip install -r requirements-manager.txt
copy manager.example.toml manager.toml
```

每台板子用[安裝腳本](#板子樹莓派kneo-pi一鍵安裝)安裝後，把它最後印出的 `[[boards]]` 貼進 `manager.toml` 即可
（腳本會自動產生管理密鑰，`token` 與板子 `.env` 的 `SCANNER_AGENT_TOKEN` 是同一組）。

手動設定的話：產生一組密鑰（`python -c "import secrets; print(secrets.token_urlsafe(32))"`），
填進板子 `.env` 的 `SCANNER_AGENT_TOKEN` 並重新啟動服務，再在 `manager.toml` 加 `[[boards]]`（`url` 填板子的 Tailscale IP 加 8080 port）。

啟動總頁面，然後用瀏覽器開 http://localhost:8090/ ：

```powershell
python -m manager
```

### 筆電一鍵啟動（Windows）

點兩下 `啟動系統.bat`，會依序開啟 Docker Desktop（還沒開的話）、啟動主系統（`docker compose up -d`）、
啟動總頁面，最後打開瀏覽器。關掉那個視窗只會停止總頁面，主系統的容器會繼續執行
（要停止就在主系統資料夾執行 `docker compose stop`）。

- 需要先照上面建好 `manager.toml`，並在本專案的 `.venv` 裝好 `requirements-manager.txt`。
- 第一次執行會找旁邊的 `sports-center` 資料夾，找不到就詢問路徑，之後記在 `main_dir.txt`（不提交）。

### 安全性

- 板子的管理 API 需要管理密鑰才能使用；帳密只能寫入、不能讀出，總頁面只看得到帳號名稱。
- 總頁面預設只聽 `127.0.0.1`（只有這台電腦能開）。要給其他工作人員用，可以用 Tailscale 分享
  （`tailscale serve --bg --tcp 8090 tcp://127.0.0.1:8090`，對方也要在同一個 Tailscale 網路），不建議直接改成 `0.0.0.0`。
- 即時畫面是瀏覽器直接向板子讀取，看的人的電腦也要在同一個 Tailscale 網路。
- 總頁面重新啟動後（`secret_key` 留空時）大家要重新登入。

## 測試

```powershell
python -m pytest
```

測試用假的 HTTP session，不需要主系統或板子在執行。總頁面的測試需要 Flask，在沒裝 Flask 的板子上會自動略過。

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
  camera.py     攝影機來源（auto 偵測 USB webcam、樹莓派排線相機）
  stream.py     瀏覽器畫面（MJPEG）與管理 API 的 HTTP 伺服器
  agent.py      管理 API（狀態、設定、掃碼紀錄、重新啟動），給總頁面用
  settings_store.py  把總頁面送來的設定寫回 config.toml／.env
  scanlog.py    掃碼紀錄（SQLite）
  feedback.py   掃碼結果提示（蜂鳴器／LED）
  config.py     讀 config.toml 與 .env
manager/          總頁面（Flask）
  app.py        登入、頁面與 JSON API
  boards.py     呼叫各板子的管理 API
  config.py     讀 manager.toml
  templates/    網頁
deploy/
  install.sh    板子一鍵安裝（系統套件、venv、設定檔、systemd 服務）
  sports-center-scanner.service  systemd 服務範本
tools/make_qr.py  產生測試用 QR code
tests/            pytest
```
