@echo off
setlocal
set "root=%APPDATA%\Pulsar"
set "installed="
call :install Legacy
if errorlevel 1 goto :failed
call :install Interim
if errorlevel 1 goto :failed
if not defined installed (
    echo Start Space Engineers through Pulsar once, then run this file again.
    pause
    exit /b 1
)
echo Open Pulsar and enable the local SentisGMenuPulsar plugin.
pause
exit /b 0

:install
if not exist "%root%\Libraries\%~1\0Harmony.dll" exit /b 0
set "target=%root%\%~1\Local"
if not exist "%target%\" mkdir "%target%"
if not exist "%target%\" exit /b 1
copy /y "%~dp0pulsar\install\%~1\SentisGMenuPulsar.dll" "%target%\SentisGMenuPulsar.dll" >nul
if errorlevel 1 exit /b 1
echo Installed for %~1.
set "installed=1"
exit /b 0

:failed
echo Could not copy the plugin. Close the game and Pulsar, then try again.
pause
exit /b 1