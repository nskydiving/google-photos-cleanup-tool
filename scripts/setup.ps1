# Googleフォト整理ツール セットアップスクリプト（Windows）
# 使い方:
#   powershell -ExecutionPolicy Bypass -File scripts\setup.ps1           導入する（済んだ段階は飛ばす。再実行で続きから進む）
#   powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Check    診断だけを行う（何も変更しない）
# 結果は最後の SETUP_RESULT 行で示す: SUCCESS / NEEDS_USER_ACTION / FAILED / CHECK_DONE
# モデルの入手元・照合値の正本は README.md のセットアップ節の表。このファイルの値と一致させること。
param([switch]$Check)
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')

$PyInstallerUrl = 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe'
$ClipUrl = 'https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/main/onnx/vision_model_quantized.onnx'
$ClipFile = 'models\clip-vit-b32-vision-quantized.onnx'
$ClipSha = '583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299'
$ClipSize = 89117001
$YunetUrl = 'https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx'
$YunetFile = 'models\face_detection_yunet_2023mar.onnx'
$YunetSha = '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4'
$YunetSize = 232589

function Ok($m) { Write-Host "[OK] $m" }
function Ng($m) { Write-Host "[NG] $m" }
function Info($m) { Write-Host "[..] $m" }
function Finish($r, $code) { Write-Host "SETUP_RESULT: $r"; exit $code }
function Refresh-Path {
  $env:Path = [System.Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [System.Environment]::GetEnvironmentVariable('Path', 'User')
}
function Has-Py312 {
  try {
    $v = & py -3.12 --version 2>$null
    return ($v -match '3\.12')
  } catch {
    return $false
  }
}
function Test-ServerUp {
  try {
    $null = Invoke-WebRequest -Uri 'http://127.0.0.1:8765/api/runs' -TimeoutSec 3 -UseBasicParsing
    return $true
  } catch {
    return $false
  }
}
function Fetch-Model($url, $file, $sha, $size, $label) {
  if (Test-Path $file) {
    $h = (Get-FileHash $file -Algorithm SHA256).Hash.ToLower()
    if ($h -eq $sha) { Ok "${label}: 既にあります（照合済み）"; return $true }
  }
  Info "${label} をダウンロードします"
  try { Invoke-WebRequest -Uri $url -OutFile "$file.tmp" } catch { return $false }
  if ((Get-Item "$file.tmp").Length -ne $size) { return $false }
  $h = (Get-FileHash "$file.tmp" -Algorithm SHA256).Hash.ToLower()
  if ($h -ne $sha) { return $false }
  Move-Item -Force "$file.tmp" $file
  Ok "${label} を配置しました"
  return $true
}

# --- 診断 ---
Info '診断を開始します'
$driveName = $env:SystemDrive.TrimEnd(':')
$freeGb = [math]::Floor((Get-PSDrive -Name $driveName).Free / 1GB)
Info "空き容量: 約 ${freeGb}GB"
if ($freeGb -lt 3) {
  Ng '空き容量が不足しています（3GB以上必要）'
  Finish 'FAILED: disk' 1
}
if (Has-Py312) { Ok "Python 3.12: $(& py -3.12 --version)" } else { Info 'Python 3.12 は未導入です' }
if (Test-ServerUp) { Info 'サーバーは既に起動しています（http://127.0.0.1:8765/）' }

if ($Check) {
  if (Test-Path '.venv\Scripts\python.exe') { Ok '仮想環境: あり' } else { Info '仮想環境: なし' }
  if (Test-Path $ClipFile) { Ok 'CLIPモデル: あり' } else { Info 'CLIPモデル: なし' }
  if (Test-Path $YunetFile) { Ok '顔検出モデル: あり' } else { Info '顔検出モデル: なし' }
  Finish 'CHECK_DONE' 0
}

# --- Python 3.12 の導入 ---
if (-not (Has-Py312)) {
  if (Get-Command winget -ErrorAction SilentlyContinue) {
    Info 'winget で Python 3.12 を入れます（許可の画面が出たらユーザーが「はい」を押します）'
    & winget install --id Python.Python.3.12 -e --accept-source-agreements --accept-package-agreements
    Refresh-Path
  }
  if (-not (Has-Py312)) {
    Info 'python.org のインストーラーをダウンロードして実行します'
    $installer = Join-Path $env:TEMP 'python-3.12.10-amd64.exe'
    Invoke-WebRequest -Uri $PyInstallerUrl -OutFile $installer
    Start-Process -FilePath $installer -ArgumentList '/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1' -Wait
    Refresh-Path
  }
  if (-not (Has-Py312)) {
    Write-Host 'SETUP_RESULT: NEEDS_USER_ACTION: Python を入れた直後は、この画面に設定が反映されないことがあります。新しいターミナル（PowerShell）を開いて、このスクリプトをもう一度実行してください'
    exit 0
  }
}
Ok "Python: $(& py -3.12 --version)"

# --- 仮想環境 ---
if (Test-Path '.venv\Scripts\python.exe') {
  Ok '仮想環境: 既にあります'
} else {
  Info '仮想環境を作ります'
  & py -3.12 -m venv .venv
  if (-not (Test-Path '.venv\Scripts\python.exe')) {
    Ng '仮想環境の作成に失敗しました'
    Finish 'FAILED: venv' 1
  }
  Ok '仮想環境を作成しました'
}

# --- 依存パッケージ ---
Info '依存パッケージを入れます（数分かかることがあります）'
& .venv\Scripts\python.exe -m pip install --quiet --upgrade pip
if ($LASTEXITCODE -ne 0) { Ng 'pip の更新に失敗しました'; Finish 'FAILED: pip' 1 }
& .venv\Scripts\python.exe -m pip install -r requirements.txt
if ($LASTEXITCODE -ne 0) { Ng '依存パッケージの導入に失敗しました'; Finish 'FAILED: pip' 1 }
Ok '依存パッケージを入れました'

# --- モデル ---
New-Item -ItemType Directory -Force -Path models | Out-Null
if (-not (Fetch-Model $ClipUrl $ClipFile $ClipSha $ClipSize 'CLIPモデル')) {
  Ng 'CLIPモデルの取得・照合に失敗しました'
  Finish 'FAILED: model-clip' 1
}
if (-not (Fetch-Model $YunetUrl $YunetFile $YunetSha $YunetSize '顔検出モデル')) {
  Ng '顔検出モデルの取得・照合に失敗しました'
  Finish 'FAILED: model-yunet' 1
}

# --- 起動確認 ---
if (Test-ServerUp) {
  Ok 'サーバーは起動中です'
} else {
  Info 'サーバーを起動して確認します'
  $proc = Start-Process -FilePath '.venv\Scripts\python.exe' -ArgumentList 'app\server.py' -PassThru -WindowStyle Hidden
  $started = $false
  for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 1
    if (Test-ServerUp) { $started = $true; break }
  }
  Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
  if ($started) {
    Ok 'サーバーの起動を確認しました'
  } else {
    Ng 'サーバーが起動しませんでした'
    Finish 'FAILED: server' 1
  }
}

Write-Host '導入が完了しました。起動は start.bat からできます: http://127.0.0.1:8765/'
Finish 'SUCCESS' 0
