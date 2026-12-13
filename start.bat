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
if exist .venv\Scripts\python.exe goto opnieuw_venv
REM De broncode (Source code op GitHub) heeft Python nodig. Staat dat niet op deze pc, dan kwam hier een
REM onduidelijke melding van Windows over de Microsoft Store. Daarom eerst kijken of er een Python is (sinds 9.5).
set "SPOTAPP_PY="
py -3 -c "import sys" >nul 2>nul
if not errorlevel 1 set "SPOTAPP_PY=py -3"
if defined SPOTAPP_PY goto venv_maken
python -c "import sys" >nul 2>nul
if not errorlevel 1 set "SPOTAPP_PY=python"
if not defined SPOTAPP_PY goto geen_python
:venv_maken
echo Eerste keer: virtuele omgeving aanmaken... / First run: creating a virtual environment...
%SPOTAPP_PY% -m venv .venv
if not exist .venv\Scripts\python.exe goto geen_venv
.venv\Scripts\python -m pip install --upgrade pip >nul
.venv\Scripts\python -m pip install -r requirements.txt
:opnieuw_venv
.venv\Scripts\python -m spotapp %*
if errorlevel 76 if not errorlevel 77 goto systeemvak
if errorlevel 75 if not errorlevel 76 goto opnieuw_venv
goto einde

:geen_python
echo.
echo Dit is de broncode van Spotvervanger. Om die te starten is Python nodig, en dat staat niet op deze pc.
echo Download in plaats daarvan de Windows-zip: daar zit Python al in en hoef je niets te installeren.
echo.
echo     https://github.com/rvdbee/Spotvervanger/releases/latest
echo.
echo Kies daar onder Assets het bestand Spotvervanger-...-windows.zip (niet Source code), pak het uit
echo en dubbelklik in die map op start.bat.
echo.
echo This is the source code of Spotvervanger. Starting it needs Python, which is not installed on this PC.
echo Download the Windows zip instead: it includes Python, so there is nothing to install.
echo Under Assets pick the file Spotvervanger-...-windows.zip (not Source code), unzip it
echo and double-click start.bat in that folder.
echo.
goto einde

:geen_venv
echo.
echo De virtuele omgeving (.venv) kon niet worden gemaakt. Staat Python 3.10 of nieuwer goed op deze pc?
echo Makkelijker: download de Windows-zip, daar zit Python al in:
echo     https://github.com/rvdbee/Spotvervanger/releases/latest
echo.
echo The virtual environment (.venv) could not be created. Is Python 3.10 or newer installed correctly?
echo Easier: download the Windows zip, which includes Python (see the address above).
echo.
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
