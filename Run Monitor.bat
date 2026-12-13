@echo off
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3.11 or newer, then try again.
  pause
  exit /b 4
)

set PYTHONPATH=%~dp0src
echo.
echo Network Health Monitor
echo ======================
echo 1. Quick daily check
echo 2. Check all configured targets
echo 3. Quick check one website
echo 4. Deep diagnosis for a website
echo 5. Open saved results folder
echo 6. Quick check with each step shown
echo.
choice /c 123456 /n /m "Choose 1 to 6: "
if errorlevel 6 goto verbose
if errorlevel 5 goto results
if errorlevel 4 goto diagnose
if errorlevel 3 goto one
if errorlevel 2 goto all
if errorlevel 1 goto quick

:quick
python -m network_health_monitor --settings settings.yaml check
goto done

:verbose
python -m network_health_monitor --settings settings.yaml check --verbose
goto done

:all
python -m network_health_monitor --settings settings.yaml check_all
goto done

:one
set /p HOST=Enter website host, for example www.youtube.com: 
if "%HOST%"=="" goto done
python -m network_health_monitor --settings settings.yaml check --host "%HOST%"
goto done

:diagnose
set /p HOST=Enter website host for deep diagnosis: 
if "%HOST%"=="" goto done
python -m network_health_monitor --settings settings.yaml diagnose "%HOST%"
goto done

:results
if not exist results mkdir results
start "" "%~dp0results"
goto done

:done
echo.
echo Reports are saved in: %~dp0results
echo Open the newest .json file there to inspect this run.
pause
endlocal
