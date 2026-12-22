@echo off
chcp 65001 >nul
setlocal
rem Vacuum: двойной щелчок запускает Vacuum и встроенный Home Assistant в фоне
rem и открывает браузер. Это окно закроется само.
cd /d "%~dp0app"
title Vacuum
if exist ".venv\Scripts\pythonw.exe" (
  ".venv\Scripts\python.exe" launch.py --background
  if not errorlevel 1 exit /b 0
)
for %%V in (3.13 3.12 3.11) do (
  py -%%V -c "import sys; assert sys.version_info[:2] == tuple(map(int,'%%V'.split('.')))" >nul 2>nul
  if not errorlevel 1 (
    py -%%V launch.py --background
    if errorlevel 1 goto failed
    exit /b 0
  )
)
for %%V in (313 312 311) do (
  if exist "%LocalAppData%\Programs\Python\Python%%V\python.exe" (
    "%LocalAppData%\Programs\Python\Python%%V\python.exe" launch.py --background
    if errorlevel 1 goto failed
    exit /b 0
  )
)
where winget >nul 2>nul
if errorlevel 1 goto missing
echo.
echo   Для Vacuum нужен Python 3.13. Сейчас он установится (бесплатно, пару минут).
echo.
winget install --id Python.Python.3.13 --exact --source winget --scope user --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto missing
if exist "%LocalAppData%\Programs\Python\Python313\python.exe" (
  "%LocalAppData%\Programs\Python\Python313\python.exe" launch.py --background
  if errorlevel 1 goto failed
  exit /b 0
)
echo Python установлен. Снова дважды щёлкните «Запустить Vacuum».
pause
exit /b 0
:missing
echo Для Vacuum нужен Python 3.11–3.13: https://www.python.org/downloads/
echo Установите его и снова дважды щёлкните «Запустить Vacuum».
start "" "https://www.python.org/downloads/windows/"
pause
exit /b 1
:failed
echo Vacuum не запустился. Подробности: app\.vacuum-runtime\vacuum.log
pause
exit /b 1
