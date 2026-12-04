@echo off
REM Spotvervanger starten.
REM Met de map "python" erbij (de zip onder Releases) hoeft er niets geinstalleerd te worden.
REM Anders maakt hij de eerste keer een eigen omgeving (.venv) met de benodigde pakketten.
cd /d "%~dp0"
if exist python\python.exe (
    python\python.exe -m spotapp %*
    goto einde
)
if not exist .venv (
    echo Eerste keer: virtuele omgeving aanmaken... / First run: creating a virtual environment...
    py -3 -m venv .venv 2>nul || python -m venv .venv
    .venv\Scripts\python -m pip install --upgrade pip >nul
    .venv\Scripts\python -m pip install -r requirements.txt
)
.venv\Scripts\python -m spotapp %*
:einde
pause
