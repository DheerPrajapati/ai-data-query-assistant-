@echo off
rem Double-click to start the app. The first run also installs what it needs.
cd /d "%~dp0"

set "PY=py"
where py >nul 2>nul || set "PY=python"
if not exist ".venv\Scripts\python.exe" %PY% -m venv .venv
if not exist ".venv\Scripts\python.exe" goto nopython

if exist ".venv\installed.txt" goto env
echo Installing packages. This can take a few minutes the first time...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto failed
echo done> ".venv\installed.txt"

:env
if defined ANTHROPIC_API_KEY echo Using the API key already set in Windows.
if defined ANTHROPIC_API_KEY goto run
if exist ".env" goto run
copy ".env.example" ".env" >nul
echo.
echo Paste your Anthropic API key after ANTHROPIC_API_KEY= in Notepad, save, then close Notepad.
echo You can also just close it: uploads will work, but questions will not.
start /wait notepad ".env"

:run
echo.
echo Starting. Your browser will open http://127.0.0.1:8000
echo Keep this window open. Press Ctrl+C here to stop the app.
start "" /min powershell -NoProfile -Command "foreach ($i in 1..60) { try { $null = Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000/; Start-Process http://127.0.0.1:8000; break } catch { Start-Sleep 1 } }"
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000
goto end

:nopython
echo Python was not found. Install it from https://www.python.org/downloads/ and run this again.
goto end

:failed
echo Installing the packages failed. The error is shown above.

:end
pause
