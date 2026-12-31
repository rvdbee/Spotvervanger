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
REM Staat het programma er helemaal? Bij een afgebroken uitpakken ontbreekt de Python of de map spotapp, en dan
REM kwam er een onduidelijke fout (No module named spotapp). Sinds 10.0 een melding wat je moet doen.
if not exist "app\%SPOTAPP_V%\python\python.exe" goto niet_af
if not exist "app\%SPOTAPP_V%\spotapp\__main__.py" goto niet_af
REM Een downloadprogramma kan het pakket na het downloaden veranderd hebben. SABnzbd zet met zijn
REM standaardinstellingen een extensie achter elk bestand waarvan hij de extensie niet kent: python314._pth heet
REM dan python314._pth.txt, en zonder dat bestand vindt de meegeleverde Python de app niet (No module named
REM spotapp). Hier alleen die ene naam terugzetten; de app zet daarna bij het starten zelf de rest terug
REM (spotapp\filenames.py). Lukt dat niet, dan een melding wat je moet doen. Sinds 10.0.
if not exist "app\%SPOTAPP_V%\python\python3*._pth" for %%F in (app\%SPOTAPP_V%\python\python3*._pth.*) do ren "%%F" "%%~nF"
if not exist "app\%SPOTAPP_V%\python\python3*._pth" goto veranderd
REM Meteen iets laten zien: de app schrijft pas wat als hij helemaal geladen is. Op een pc waar hij nog nooit draaide,
REM kan een virusscanner eerst elk bestand nakijken, en dan bleef dit venster lang zwart (sinds 10.1).
echo Spotvervanger wordt gestart. De eerste keer kan dat een paar minuten duren: een virusscanner kijkt
echo dan vaak eerst alle bestanden na. Laat dit venster open.
echo.
echo Starting Spotvervanger. The first time this can take a few minutes: a virus scanner often checks
echo all files first. Keep this window open.
"app\%SPOTAPP_V%\python\python.exe" -m spotapp %*
if errorlevel 76 if not errorlevel 77 goto systeemvak
if errorlevel 75 if not errorlevel 76 goto opnieuw
goto einde

:niet_af
echo.
echo De map app\%SPOTAPP_V% ontbreekt of is niet compleet (zie app\current.txt). Waarschijnlijk is het
echo uitpakken van de zip niet afgemaakt, of heeft een virusscanner bestanden tegengehouden.
echo Pak de zip opnieuw uit in een lege map (rechtsklik op de zip, Alles uitpakken), wacht tot het
echo uitpakken helemaal klaar is en dubbelklik dan op start.bat. Je gegevens staan in de map data:
echo die kun je daarna terugzetten.
echo.
echo Folder app\%SPOTAPP_V% is missing or incomplete (see app\current.txt). Unzipping the zip probably
echo did not finish, or a virus scanner held files back.
echo Unzip the zip again into an empty folder (right-click the zip, Extract All), wait until it has
echo finished completely and then double-click start.bat. Your data is in the data folder: you can
echo put that back afterwards.
echo.
goto einde

:veranderd
echo.
echo De map app\%SPOTAPP_V%\python is niet meer zoals in het pakket: het bestand python3xx._pth ontbreekt.
echo Waarschijnlijk heeft je downloadprogramma (zoals SABnzbd) het pakket na het downloaden veranderd, of
echo heeft een virusscanner bestanden tegengehouden. Download Spotvervanger-...-windows.zip van
echo.
echo     https://github.com/rvdbee/Spotvervanger/releases
echo.
echo pak die uit met Windows (rechtsklik op de zip, Alles uitpakken) en dubbelklik daar op start.bat.
echo Je gegevens staan in de map data: die kun je daarna overzetten.
echo.
echo Folder app\%SPOTAPP_V%\python is no longer as it was in the package: the file python3xx._pth is missing.
echo Your download program (such as SABnzbd) probably changed the package after downloading, or a virus
echo scanner held files back. Download Spotvervanger-...-windows.zip from the address above, unzip it with
echo Windows (right-click the zip, Extract All) and double-click start.bat there. Your data is in the data
echo folder: you can move that over afterwards.
echo.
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
