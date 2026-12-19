@echo off
call "C:\Program Files (x86)\Microsoft Visual Studio\2019\BuildTools\VC\Auxiliary\Build\vcvars32.bat" >NUL
cl /nologo /O2 /LD /MT hook.c /Fe:zlib.dll /link ws2_32.lib kernel32.lib
