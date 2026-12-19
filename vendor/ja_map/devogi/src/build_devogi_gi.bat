@echo off
rem DevoGI experiment: builds bake_devogi_tworld.exe next to this file (like build_gi.bat for bake_vertex_gi)
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\VC\Auxiliary\Build\vcvars64.bat" >nul
cl /nologo /O2 /fp:fast /arch:AVX2 /EHsc /W3 /Fo"%TEMP%\\" /Fe"%~dp0bake_devogi_tworld.exe" "%~dp0bake_devogi_tworld.cpp"
