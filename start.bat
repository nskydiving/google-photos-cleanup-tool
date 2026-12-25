@echo off
chcp 65001 >nul
rem Googleフォト整理ツール 起動用（Windows）
rem ダブルクリックでサーバーを起動し、ブラウザで画面を開く。
cd /d %~dp0

if not exist .venv\Scripts\python.exe (
  echo まだセットアップが終わっていません。
  echo Muse に「Googleフォトを整理したい」と頼んで、セットアップをしてもらってください。
  echo.
  pause
  exit /b 1
)

curl -s --max-time 3 http://127.0.0.1:8765/api/runs >nul 2>&1
if %errorlevel% equ 0 (
  echo サーバーは既に起動しています。画面を開きます。
  start http://127.0.0.1:8765/
  exit /b 0
)

echo サーバーを起動します...
start /min "" .venv\Scripts\python.exe app\server.py

for /L %%i in (1,1,30) do (
  curl -s --max-time 2 http://127.0.0.1:8765/api/runs >nul 2>&1
  if not errorlevel 1 goto opened
  timeout /t 1 /nobreak >nul
)

echo サーバーが起動しませんでした。Muse に相談してください。
pause
exit /b 1

:opened
start http://127.0.0.1:8765/
echo 画面を開きました。
echo （サーバーは動き続けます。PCを再起動したら、もう一度このファイルをダブルクリックしてください）
timeout /t 5 >nul
