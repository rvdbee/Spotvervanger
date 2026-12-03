@echo off
REM Proberen met voorbeeldspots (aparte database, niets wordt echt naar SABnzbd gestuurd)
cd /d "%~dp0"
call start.bat --demo --data data-demo --port 8766
