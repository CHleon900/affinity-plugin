@echo off
call "C:\Program Files (x86)\Microsoft Visual Studio\2022\BuildTools\Common7\Tools\VsDevCmd.bat" -arch=x64 -no_logo
dumpbin /nologo /EXPORTS "D:\02-Projects\dshplace\affinity-plugin\ps-filter\build\AffinityBridge.8bf"
dumpbin /nologo /HEADERS "D:\02-Projects\dshplace\affinity-plugin\ps-filter\build\AffinityBridge.8bf" | findstr /i "machine subsystem dll characteristics"
dumpbin /nologo /RAWDATA "D:\02-Projects\dshplace\affinity-plugin\ps-filter\build\AffinityBridge.8bf" | findstr /i "PiPL AffinityBridge" | more +0
