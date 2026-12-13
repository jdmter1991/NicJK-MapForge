@echo off
rem NicJK MapForge: starts the tool's local server and opens its window (Edge app window, or the default browser).
rem The Python used is the "python" setting of config.local.json if set, else "py -3", else "python".
cd /d "%~dp0"
set PYEXE=
for /f "usebackq delims=" %%p in (`powershell -NoProfile -Command "try { (Get-Content -Raw 'config.local.json' | ConvertFrom-Json).python } catch { '' }"`) do set PYEXE=%%p
if not "%PYEXE%"=="" if exist "%PYEXE%" goto run
where py >nul 2>nul && (set PYEXE=py -3) && goto run
set PYEXE=python
:run
title NicJK MapForge
%PYEXE% -m mapforge %*
if errorlevel 1 pause
