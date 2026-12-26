# Googleフォト整理ツール セットアップスクリプト（Windows）
# 使い方:
#   powershell -ExecutionPolicy Bypass -File scripts\setup.ps1           導入する（済んだ段階は飛ばす。再実行で続きから進む）
#   powershell -ExecutionPolicy Bypass -File scripts\setup.ps1 -Check    診断だけを行う（何も変更しない）
# 役割: Python 3.12 を用意し、後半（仮想環境・依存パッケージ・モデル・起動確認）は
#   OS 共通の scripts/setup.py に任せる。
# 結果は最後の SETUP_RESULT 行で示す: SUCCESS / NEEDS_USER_ACTION / FAILED / CHECK_DONE
param([switch]$Check)
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '..')

$PyInstallerUrl = 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe'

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

if ($Check -and -not (Has-Py312)) {
  # Python が無い場合は setup.py を呼べないため、ここで簡易診断だけ行う
  Info '診断を開始します'
  $driveName = $env:SystemDrive.TrimEnd(':')
  $freeGb = [math]::Floor((Get-PSDrive -Name $driveName).Free / 1GB)
  Info "空き容量: 約 ${freeGb}GB"
  if ($freeGb -lt 3) {
    Ng '空き容量が不足しています（3GB以上必要）'
    Finish 'FAILED: disk' 1
  }
  Info 'Python 3.12 は未導入です'
  if (Test-Path '.venv\Scripts\python.exe') { Ok '仮想環境: あり' } else { Info '仮想環境: なし' }
  if ((Test-Path "$env:SystemRoot\System32\msvcp140.dll") -or (Test-Path "$env:SystemRoot\SysWOW64\msvcp140.dll")) { Ok 'VC++ ランタイム: あり' } else { Info 'VC++ ランタイム: なし（導入時に自動で入れます）' }
  foreach ($line in Get-Content 'scripts\models.txt' -Encoding UTF8) {
    if ($line -match '^\s*#' -or $line -match '^\s*$') { continue }
    $parts = $line.Split('|')
    $label = $parts[0].Trim()
    $fname = $parts[1].Trim()
    if (Test-Path "models\$fname") { Ok "${label}: あり" } else { Info "${label}: なし" }
  }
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

# --- VC++ ランタイム（解析部品 onnxruntime の動作に必要） ---
function Has-VCRuntime {
  return (Test-Path "$env:SystemRoot\System32\msvcp140.dll") -or (Test-Path "$env:SystemRoot\SysWOW64\msvcp140.dll")
}
if (Has-VCRuntime) {
  Ok 'VC++ ランタイム: あり'
} elseif ($Check) {
  Info 'VC++ ランタイム: なし（導入時に自動で入れます）'
} else {
  Info 'VC++ ランタイムを入れます（解析部品の動作に必要です）'
  $vcInstaller = Join-Path $env:TEMP 'vc_redist.x64.exe'
  Invoke-WebRequest -Uri 'https://aka.ms/vs/17/release/vc_redist.x64.exe' -OutFile $vcInstaller
  Start-Process -FilePath $vcInstaller -ArgumentList '/install /quiet /norestart' -Wait
  if (Has-VCRuntime) { Ok 'VC++ ランタイムを入れました' } else { Info 'VC++ ランタイムの確認ができませんでした（後半の読み込み確認で判定します）' }
}

# --- 後半は OS 共通の setup.py へ ---
if ($Check) {
  & py -3.12 scripts\setup.py --check
} else {
  & py -3.12 scripts\setup.py
}
exit $LASTEXITCODE
