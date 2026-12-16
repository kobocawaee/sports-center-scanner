# 筆電端一鍵啟動：Docker Desktop → 主系統（docker compose up -d）→ 掃碼機總頁面 → 瀏覽器
# 平常直接點兩下「啟動系統.bat」即可。主系統資料夾記在 main_dir.txt（不提交）。
# 注意：本檔要存成 UTF-8（含 BOM），Windows PowerShell 5.1 才能正確讀中文。
param(
    [string]$MainDir,     # 主系統（sports-center）資料夾；指定後會記下來
    [switch]$NoBrowser    # 不自動開瀏覽器
)

Set-Location -LiteralPath $PSScriptRoot

function Stop-WithError($message) {
    Write-Host "啟動失敗：$message" -ForegroundColor Red
    exit 1
}

function Test-Url($url) {
    try {
        Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3 | Out-Null
        return $true
    } catch {
        return $false
    }
}

function Wait-Until([scriptblock]$check, [int]$seconds) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        if (& $check) { return $true }
        Start-Sleep -Seconds 2
    }
    return $false
}

# ---- 找主系統資料夾 ----
$saved = Join-Path $PSScriptRoot "main_dir.txt"
if (-not $MainDir -and (Test-Path -LiteralPath $saved)) {
    $MainDir = (Get-Content -LiteralPath $saved -Encoding UTF8 -TotalCount 1).Trim()
}
if (-not $MainDir) {
    $sibling = Join-Path (Split-Path $PSScriptRoot -Parent) "sports-center"
    if (Test-Path -LiteralPath $sibling) { $MainDir = $sibling }
}
if (-not $MainDir) {
    $MainDir = (Read-Host "請輸入主系統（sports-center）的資料夾路徑").Trim().Trim('"')
}
if (-not $MainDir -or -not (Test-Path -LiteralPath (Join-Path $MainDir "docker-compose.yml"))) {
    Stop-WithError "「$MainDir」裡找不到 docker-compose.yml。請修改或刪除 main_dir.txt 後重試。"
}
$MainDir = (Resolve-Path -LiteralPath $MainDir).Path
Set-Content -LiteralPath $saved -Value $MainDir -Encoding UTF8

# ---- 1. Docker Desktop ----
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Stop-WithError "找不到 docker，請先安裝 Docker Desktop。" }
docker info 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) {
    $desktop = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
    if (-not (Test-Path -LiteralPath $desktop)) { Stop-WithError "Docker 沒有在執行，請先手動開啟 Docker Desktop。" }
    Write-Host "正在開啟 Docker Desktop（可能要一兩分鐘）..."
    Start-Process -FilePath $desktop
    if (-not (Wait-Until { docker info 2>&1 | Out-Null; $LASTEXITCODE -eq 0 } 180)) {
        Stop-WithError "Docker Desktop 一直沒有準備好。"
    }
}

# ---- 2. 主系統 ----
Write-Host "啟動主系統：$MainDir"
docker compose --project-directory $MainDir up -d
if ($LASTEXITCODE -ne 0) { Stop-WithError "docker compose up -d 失敗，請看上面的訊息。" }
Write-Host "等主系統回應..."
if (-not (Wait-Until { Test-Url "http://localhost:8000/api/v1/health" } 120)) {
    docker compose --project-directory $MainDir logs --tail 5 api
    Stop-WithError "主系統沒有回應，api 最後幾行紀錄在上面。"
}
Write-Host "主系統已啟動：http://localhost:5173" -ForegroundColor Green

# ---- 3. 掃碼機總頁面 ----
if (-not (Test-Path -LiteralPath "manager.toml")) {
    Stop-WithError "沒有 manager.toml。請複製 manager.example.toml 成 manager.toml 並填好板子設定。"
}
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    Stop-WithError "沒有 .venv。請先執行 python -m venv .venv 再 .venv\Scripts\pip install -r requirements-manager.txt"
}
& $python -c "import flask, requests, dotenv" 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) { Stop-WithError "套件不齊。請執行 .venv\Scripts\pip install -r requirements-manager.txt" }

$port = & $python -c "from manager.config import load_manager_config as load; print(load('manager.toml').port)"
if ($LASTEXITCODE -ne 0) { Stop-WithError "manager.toml 讀取失敗，請看上面的訊息。" }
$url = "http://localhost:$port/"

if (Test-Url "${url}login") {
    Write-Host "總頁面已經開著了：$url" -ForegroundColor Green
    if (-not $NoBrowser) { Start-Process $url }
    exit 0
}

$manager = Start-Process -FilePath $python -ArgumentList "-m", "manager" -NoNewWindow -PassThru
$null = $manager.Handle   # 先取得 handle，結束後才讀得到 ExitCode
if (-not (Wait-Until { $manager.HasExited -or (Test-Url "${url}login") } 30) -or $manager.HasExited) {
    if (-not $manager.HasExited) { $manager.Kill() }
    Stop-WithError "總頁面沒有啟動，請看上面的訊息。"
}
Write-Host "總頁面已啟動：$url（關掉這個視窗就會停止總頁面，主系統會繼續執行）" -ForegroundColor Green
if (-not $NoBrowser) { Start-Process $url }
$manager.WaitForExit()
exit $manager.ExitCode
