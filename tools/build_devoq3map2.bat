@echo off
rem Builds DevoQ3Map2's mapcompiler.exe (DevoGI BSP lightmap bake, DevoJK by Devoted, GPL-2.0).
rem   tools\build_devoq3map2.bat <DevoQ3Map2 source folder>
rem Needs CMake and Visual Studio 2022 (Build Tools). The source is copied into work\build\devoq3map2_src first
rem (its CMakeLists writes the binaries into <source>\build), so the source folder is left as it is.
rem Result: work\bin\mapcompiler.exe; set it as "DevoQ3Map2 mapcompiler" in the tool's Settings.
setlocal
if "%~1"=="" ( echo usage: %~nx0 ^<DevoQ3Map2 source folder^> & exit /b 1 )
set W=%~dp0..\work
robocopy "%~1" "%W%\build\devoq3map2_src" /MIR /XD .git build /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 exit /b 1
cmake -S "%W%\build\devoq3map2_src" -B "%W%\build\devoq3map2" -G "Visual Studio 17 2022" -A x64 || exit /b 1
cmake --build "%W%\build\devoq3map2" --config Release --target mapcompiler -- /m || exit /b 1
if not exist "%W%\bin" mkdir "%W%\bin"
copy /y "%W%\build\devoq3map2_src\build\Release\mapcompiler.exe" "%W%\bin\mapcompiler.exe" >nul || exit /b 1
echo built: %W%\bin\mapcompiler.exe
