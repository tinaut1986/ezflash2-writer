@echo off
rem Removes the EZ-Writer USB driver that this app installed (asks for administrator rights).
rem Quita el driver USB del EZ-Writer que instalo esta app (pide permiso de administrador).
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process powershell -Verb RunAs -Wait -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File \"%~dp0driver\ezdriver.ps1\" -Uninstall -Log \"%~dp0driver\ezdriver.log\"')"
if exist "%~dp0driver\ezdriver.log" type "%~dp0driver\ezdriver.log"
pause
