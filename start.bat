@echo off
REM Spotvervanger starten.
REM In de zip onder Releases staat het programma met Python in app\<versie>; app\current.txt zegt welke.
REM Bijwerken vanuit de app zet current.txt om en stopt met code 75: dan start hier de nieuwe versie.
REM Zonder map app (broncode van GitHub) maakt hij de eerste keer een eigen omgeving (.venv).
REM Code 76: Spotvervanger draait nu in het systeemvak (vanaf 9.3b9), dan is er hier niets meer te zien: geen pause.
setlocal
cd /d "%~dp0"
:opnieuw
if not exist app\current.txt goto zonder_app
set "SPOTAPP_V="
set /p SPOTAPP_V=<app\current.txt
if not exist "app\%SPOTAPP_V%\python\python.exe" goto kwijt
"app\%SPOTAPP_V%\python\python.exe" -m spotapp %*
if errorlevel 76 if not errorlevel 77 goto systeemvak
if errorlevel 75 if not errorlevel 76 goto opnieuw
goto einde

:kwijt
echo De map app\%SPOTAPP_V% ontbreekt (zie app\current.txt). / Folder app\%SPOTAPP_V% is missing (see app\current.txt).
goto einde

:zonder_app
REM Ook hier: code 75 = opnieuw starten (bijvoorbeeld na het importeren van een database)
set "SPOTAPP_RESTART=1"
if exist python\python.exe goto met_python
if not exist .venv (
    echo Eerste keer: virtuele omgeving aanmaken... / First run: creating a virtual environment...
    py -3 -m venv .venv 2>nul || python -m venv .venv
    .venv\Scripts\python -m pip install --upgrade pip >nul
    .venv\Scripts\python -m pip install -r requirements.txt
)
:opnieuw_venv
.venv\Scripts\python -m spotapp %*
if errorlevel 76 if not errorlevel 77 goto systeemvak
if errorlevel 75 if not errorlevel 76 goto opnieuw_venv
goto einde

:met_python
python\python.exe -m spotapp %*
if errorlevel 76 if not errorlevel 77 goto systeemvak
if errorlevel 75 if not errorlevel 76 goto met_python
:einde
pause
goto :eof

:systeemvak
exit /b 0
