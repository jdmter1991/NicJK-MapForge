@echo off
rem Builds the bake tools in bin\ from the copies in src\ (copied unchanged from devogi_src\tools\naboo\pipeline,
rem branch devogi-experiment). bake_devogi_tworld: DevoGI light transport from DevoJK by Devoted (GPLv2).
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat" >nul
if not exist "%~dp0bin" mkdir "%~dp0bin"
cl /nologo /O2 /arch:AVX2 /EHsc /W3 /Fo"%TEMP%\\" /Fe"%~dp0bin\shadow_raster.exe" "%~dp0src\shadow_raster.cpp" || exit /b 1
cl /nologo /O2 /fp:fast /arch:AVX2 /EHsc /W3 /Fo"%TEMP%\\" /Fe"%~dp0bin\bake_vertex_ao.exe" "%~dp0src\bake_vertex_ao.cpp" || exit /b 1
cl /nologo /O2 /fp:fast /arch:AVX2 /EHsc /W3 /Fo"%TEMP%\\" /Fe"%~dp0bin\bake_vertex_gi.exe" "%~dp0src\bake_vertex_gi.cpp" || exit /b 1
cl /nologo /O2 /fp:fast /arch:AVX2 /EHsc /W3 /Fo"%TEMP%\\" /Fe"%~dp0bin\bake_devogi_tworld.exe" "%~dp0src\bake_devogi_tworld.cpp" || exit /b 1
