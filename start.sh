#!/bin/sh
# Spotvervanger starten onder Linux en macOS (sinds 10.0). Onder Windows: start.bat.
#
# In het pakket onder Releases staat het programma met een eigen Python in app/<versie>; app/current.txt zegt
# welke. Bijwerken vanuit de app zet current.txt om en stopt met code 75: dan start hier de nieuwe versie.
# Zonder map app (de broncode van GitHub) maakt dit script de eerste keer een eigen omgeving (.venv) met de
# Python van je computer (3.10 of nieuwer).
#
#   ./start.sh                   starten; de browser gaat open als er een scherm is
#   ./start.sh --no-browser      zonder browser
#   ./start.sh --host 0.0.0.0    ook bereikbaar vanaf telefoon of laptop (stel eerst een wachtwoord in)
#   ./start.sh --set-password    een wachtwoord instellen zonder browser (server zonder scherm)
#
# Stoppen: Ctrl+C, het venster sluiten, of een stopsignaal (TERM) naar dit script. De app sluit dan netjes af.
# Dit bestand blijft bij bijwerken staan, met wat je er zelf in hebt aangepast.

# De map van dit script, ook als het via een snelkoppeling (symlink) is gestart
self=$0
while [ -L "$self" ]; do
    link=$(readlink "$self")
    case $link in
        /*) self=$link ;;
        *) self=$(dirname "$self")/$link ;;
    esac
done
cd "$(dirname "$self")" || exit 1

child=""
stopping=0
code=0

# Een stopsignaal gaat als TERM door naar de app, die dan netjes stopt (het ophalen en de databases).
on_signal() {
    stopping=1
    if [ -n "$child" ]; then
        kill -TERM "$child" 2>/dev/null
    fi
}
trap on_signal TERM HUP INT

# run <opdracht...>: starten en wachten tot hij stopt, ook als er intussen een signaal binnenkomt. De code komt
# in $code. Op de achtergrond gestart (met het toetsenbord erbij), anders ziet dit script een signaal pas na afloop.
run() {
    "$@" <&0 &
    child=$!
    while :; do
        wait "$child"
        code=$?
        kill -0 "$child" 2>/dev/null || break
    done
    child=""
}

# Klaar na een stopsignaal: dat is geen fout.
stopped() {
    case $code in
        0|130|143) exit 0 ;;
        *) exit "$code" ;;
    esac
}

# Start de app steeds meteen opnieuw (vijf keer binnen tien seconden), dan klopt er iets niet: stoppen.
quick=0
again() {
    if [ $(($(date +%s) - began)) -lt 10 ]; then
        quick=$((quick + 1))
    else
        quick=0
    fi
    if [ "$quick" -ge 5 ]; then
        echo "Spotvervanger start steeds opnieuw; gestopt. / Spotvervanger keeps restarting; stopped." >&2
        exit 1
    fi
}

if [ -f app/current.txt ]; then
    # Het pakket: de Python en het programma van de versie uit app/current.txt
    while :; do
        v=$(tr -d ' \r\n' < app/current.txt)
        py="app/$v/python/bin/python3"
        if [ -z "$v" ] || [ ! -f "$py" ] || [ ! -f "app/$v/spotapp/__main__.py" ]; then
            echo
            echo "De map app/$v is niet compleet (zie app/current.txt). Is het uitpakken afgebroken?"
            echo "Pak het pakket opnieuw uit in een lege map, wacht tot het uitpakken klaar is en start"
            echo "dan start.sh. Je gegevens staan in de map data: die kun je daarna terugzetten."
            echo
            echo "Folder app/$v is incomplete (see app/current.txt). Was unpacking interrupted?"
            echo "Unpack the package again into an empty folder, wait until it has finished and then"
            echo "run start.sh. Your data is in the data folder: you can put that back afterwards."
            echo
            exit 1
        fi
        # macOS: met de browser gedownload? Dan hangt aan elk onderdeel het kenmerk "van internet gedownload" en
        # houdt macOS de Python en elke bibliotheek apart tegen. Je hebt dit script zelf gestart, dus dat kenmerk
        # gaat van het programma af: de map app en de startscripts (daarna werkt dubbelklikken op start.command
        # ook), niet van je gegevens. Bijwerken vanuit de app zet het er niet op.
        if [ "$(uname -s)" = Darwin ] && command -v xattr > /dev/null 2>&1 \
                && xattr -p com.apple.quarantine "$py" > /dev/null 2>&1; then
            echo "macOS: eerste start na het downloaden, even geduld... / first start after downloading, one moment..."
            xattr -dr com.apple.quarantine app 2> /dev/null
            for script in start.sh start-demo.sh start.command; do
                xattr -d com.apple.quarantine "$script" 2> /dev/null
            done
        fi
        began=$(date +%s)
        run "$py" -I -u -m spotapp "$@"
        if [ "$stopping" = 1 ]; then
            stopped
        fi
        if [ "$code" -eq 126 ] || [ "$code" -eq 127 ]; then
            echo
            echo "De meegeleverde Python start niet op deze computer ($(uname -s) $(uname -m))."
            echo "Heb je het goede pakket? linux-x64 is voor een gewone pc of server, linux-arm64 voor ARM"
            echo "(zoals een Raspberry Pi met een 64-bits systeem), macos-arm64 voor een Mac met Apple"
            echo "Silicon en macos-x64 voor een Intel-Mac. Linux moet glibc gebruiken (niet Alpine): daar"
            echo "werkt Docker, of de broncode met je eigen Python."
            echo
            echo "The bundled Python does not start on this computer ($(uname -s) $(uname -m))."
            echo "Do you have the right package? linux-x64 is for a regular PC or server, linux-arm64 for"
            echo "ARM (such as a Raspberry Pi with a 64-bit system), macos-arm64 for a Mac with Apple"
            echo "Silicon and macos-x64 for an Intel Mac. Linux must use glibc (not Alpine): use Docker"
            echo "there, or the source code with your own Python."
            echo
            exit "$code"
        fi
        if [ "$code" -ne 75 ]; then
            exit "$code"
        fi
        again
    done
fi

# De broncode: een eigen omgeving (.venv) met de Python van deze computer. Ook hier: code 75 = opnieuw starten
# (bijvoorbeeld na het importeren van een database).
SPOTAPP_RESTART=1
export SPOTAPP_RESTART
if [ ! -f .venv/spotvervanger-klaar ] && [ -x .venv/bin/python ] \
        && .venv/bin/python -c 'import fastapi, uvicorn, httpx, defusedxml, argon2' 2> /dev/null; then
    : > .venv/spotvervanger-klaar  # een omgeving die je zelf al had gemaakt
fi
if [ ! -f .venv/spotvervanger-klaar ]; then
    found=""
    for name in python3 python; do
        if command -v "$name" > /dev/null 2>&1 \
                && "$name" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2> /dev/null; then
            found=$name
            break
        fi
    done
    if [ -z "$found" ]; then
        echo
        echo "Dit is de broncode van Spotvervanger. Om die te starten is Python 3.10 of nieuwer nodig, en"
        echo "dat staat niet op deze computer. Download in plaats daarvan het pakket voor Linux of macOS:"
        echo "daar zit Python al in en hoef je niets te installeren."
        echo
        echo "    https://github.com/rvdbee/Spotvervanger/releases/latest"
        echo
        echo "Kies daar onder Assets het bestand Spotvervanger-...-linux-x64.tar.gz (of linux-arm64,"
        echo "macos-arm64, macos-x64), niet Source code. Pak het uit en start daarin start.sh."
        echo
        echo "This is the source code of Spotvervanger. Starting it needs Python 3.10 or newer, which is"
        echo "not installed on this computer. Download the package for Linux or macOS instead: it"
        echo "includes Python, so there is nothing to install. Under Assets pick the file"
        echo "Spotvervanger-...-linux-x64.tar.gz (or linux-arm64, macos-arm64, macos-x64), not Source"
        echo "code. Unpack it and run start.sh in that folder."
        echo
        exit 1
    fi
    echo "Eerste keer: virtuele omgeving aanmaken... / First run: creating a virtual environment..."
    rm -rf .venv
    if ! "$found" -m venv .venv || [ ! -x .venv/bin/python ]; then
        echo
        echo "De virtuele omgeving (.venv) kon niet worden gemaakt. Onder Debian en Ubuntu is daar een"
        echo "extra pakket voor nodig: sudo apt install python3-venv"
        echo "Makkelijker: download het pakket voor Linux of macOS, daar zit Python al in:"
        echo "    https://github.com/rvdbee/Spotvervanger/releases/latest"
        echo
        echo "The virtual environment (.venv) could not be created. Debian and Ubuntu need an extra"
        echo "package for that: sudo apt install python3-venv"
        echo "Easier: download the package for Linux or macOS, which includes Python (see above)."
        echo
        exit 1
    fi
    .venv/bin/python -m pip install --upgrade pip > /dev/null 2>&1
    if ! .venv/bin/python -m pip install -r requirements.txt; then
        echo
        echo "De pakketten konden niet worden geinstalleerd (zie hierboven). / The packages could not be installed (see above)."
        echo
        exit 1
    fi
    : > .venv/spotvervanger-klaar
fi
while :; do
    began=$(date +%s)
    run .venv/bin/python -u -m spotapp "$@"
    if [ "$stopping" = 1 ]; then
        stopped
    fi
    if [ "$code" -ne 75 ]; then
        exit "$code"
    fi
    again
done
