@echo off
rem Запуск гріндера на Windows. Приклади:  run.bat --dry-run -v   |   run.bat --live   |   run.bat --login
rem Якщо гріндер аварійно завершився (код 1) — перезапуск через 60 с. Штатна зупинка (0) і
rem помилка налаштувань (2) — без перезапуску.
chcp 65001 >nul
cd /d "%~dp0"
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY if exist "..\..\python\python.exe" set "PY=..\..\python\python.exe"
if not defined PY (where py >nul 2>nul && set "PY=py -3")
if not defined PY set "PY=python"
:loop
%PY% -m grinder %*
if errorlevel 2 goto :end
if errorlevel 1 (
  echo.
  echo [run.bat] Гріндер аварійно завершився — перезапуск через 60 с. Закрийте вікно, щоб скасувати.
  timeout /t 60 /nobreak >nul
  goto :loop
)
:end
