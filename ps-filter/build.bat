@echo off
setlocal
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\Common7\Tools\VsDevCmd.bat" -arch=x64 -no_logo
cd /d D:\02-Projects\dshplace\affinity-plugin\ps-filter
if not exist build mkdir build
set SDK=D:\02-Projects\dshplace\affinity-plugin\ps-sdk-sample
set INC=/I "%SDK%\photoshopapi\photoshop" /I "%SDK%\photoshopapi\pica_sp" /I "%SDK%\samplecode\common\includes" /I "%SDK%\samplecode\common\resources" /I "%SDK%\photoshopapi\resources"
echo === 1 preprocess pipl ===
cl /nologo /EP /DMSWindows=1 /DWIN32=1 /DWIN64 /D_WIN64 %INC% /Tc src\pipl.r > build\pipl.rr
if errorlevel 1 exit /b 1
echo === 2 cnvtpipl ===
"%SDK%\samplecode\resources\Cnvtpipl.exe" build\pipl.rr build\pipl.rc
if errorlevel 1 exit /b 2
echo === 2.5 strip Adobe sample stringtable ===
powershell -NoProfile -Command "$p='build\pipl.rc'; $s=[IO.File]::ReadAllText($p); $s=[regex]::Replace($s,'(?s)STRINGTABLE\s+DISCARDABLE\s+BEGIN.*?END\r?\n',''); [IO.File]::WriteAllText($p,$s)"
if errorlevel 1 exit /b 2
echo === 3 rc ===
rc /nologo /fo build\pipl.res build\pipl.rc
if errorlevel 1 exit /b 3
echo === 4 compile main ===
cl /nologo /c /EHsc /W3 /MD /DMSWindows=1 /DWIN32=1 /DWIN64 /D_WIN64 %INC% /Fobuild\main.obj src\main.cpp
if errorlevel 1 exit /b 4
echo === 5 link ===
link /DLL /NOLOGO /OUT:build\AffinityBridge.8bf build\main.obj build\pipl.res user32.lib kernel32.lib
if errorlevel 1 exit /b 5
echo BUILD OK
dir build\AffinityBridge.8bf
endlocal
