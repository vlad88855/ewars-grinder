@echo off
rem Встановлення залежностей на Windows (один раз на пристрої).
chcp 65001 >nul
cd /d "%~dp0"
if exist "..\..\python\python.exe" (
  echo WinPython знайдено — ставлю залежності в нього
  "..\..\python\python.exe" -m pip install -r requirements.txt
  goto :done
)
where py >nul 2>nul && (py -3 -m venv .venv) || (python -m venv .venv)
if not exist ".venv\Scripts\python.exe" (
  echo Не знайшов Python 3. Встановіть його з python.org ^(галочка "Add to PATH"^) і запустіть знову.
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt
:done
if not exist config.yaml copy config.example.yaml config.yaml >nul
if not exist .env copy .env.example .env >nul
echo.
echo Готово. Далі: впишіть TG_API_ID/TG_API_HASH у .env, потім  run.bat --login  і  run.bat --dry-run -v
