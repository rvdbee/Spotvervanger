**Nederlands** | [English](linux-macos.en.md) | [Terug naar de README](../README.md)

# Spotvervanger op Linux en macOS

Vanaf versie 10.0 is er voor Linux en macOS een kant-en-klaar pakket, net als de zip voor Windows. Python en alle
benodigde pakketten zitten erin. Je hoeft niets te installeren en je hebt geen beheerdersrechten (root) nodig:
uitpakken en starten. Het is dezelfde app als onder Windows, en hij werkt zichzelf op dezelfde manier bij.

Wat anders is dan onder Windows:

- Je start met `start.sh` in plaats van `start.bat`. Op een Mac kun je ook dubbelklikken op `start.command`.
- Er is geen pictogram in het systeemvak en geen bureaubladsnelkoppeling. De app draait zolang het terminalvenster
  openstaat, of als dienst op de achtergrond (zie [Automatisch starten](#automatisch-starten-met-systemd-linux)).
- Op een Linux-computer zonder scherm gaat er geen browser open. Je opent de app dan vanaf een andere computer of je
  telefoon, zie [Server zonder scherm](#server-zonder-scherm).

Liever Docker (bijvoorbeeld op een NAS)? Dat blijft gewoon bestaan, zie [Spotvervanger in Docker](docker.md).

## Wat heb je nodig

- **Linux**: een 64-bits systeem met glibc 2.28 of nieuwer. Dat is zo bij Debian 10 en nieuwer, Ubuntu 20.04 en
  nieuwer, Linux Mint 20 en nieuwer, Fedora, openSUSE Leap 15, RHEL, AlmaLinux en Rocky Linux 8 en nieuwer, en
  Raspberry Pi OS (64-bits) vanaf Bullseye. Niet: Alpine Linux (dat gebruikt musl in plaats van glibc) en 32-bits
  systemen, zoals het oude 32-bits Raspberry Pi OS. Gebruik daar Docker of [de broncode](#vanaf-de-broncode).
- **macOS**: macOS 12 (Monterey) of nieuwer, op een Mac met Apple Silicon (M1 en nieuwer) of een Intel-Mac. De tests
  draaien op macOS 15.
- Ongeveer 150 MB schijfruimte voor het programma (na bijwerken blijft de vorige versie bewaard). De database komt
  daar nog bij: met de hele geschiedenis ruim 1 GB, zie de [README](../README.md#snelheid).
- Een Usenet-abonnement en een downloadprogramma, zoals onder Windows.

## Welk bestand

Onder **Releases** staat bij elke versie een pakket per soort computer. `10.0` is hier een voorbeeld: neem het
nummer van de versie die je downloadt.

10.0 is op dit moment een bèta. De pakketten staan daarom bij de nieuwste versie met het label *Pre-release* op de
pagina [Releases](https://github.com/rvdbee/Spotvervanger/releases), nog niet bij *Latest*.

| Computer | Bestand |
| --- | --- |
| Linux-pc of server (Intel of AMD) | `Spotvervanger-10.0-linux-x64.tar.gz` |
| Linux op ARM, zoals een Raspberry Pi 4 of 5 met een 64-bits systeem | `Spotvervanger-10.0-linux-arm64.tar.gz` |
| Mac met Apple Silicon (M1 en nieuwer) | `Spotvervanger-10.0-macos-arm64.tar.gz` |
| Mac met een Intel-processor | `Spotvervanger-10.0-macos-x64.tar.gz` |

Weet je het niet? Onder Linux geeft `uname -m` het antwoord: `x86_64` is x64, `aarch64` is arm64. Op een Mac staat
het onder het Apple-menu → *Over deze Mac*: staat er *Chip: Apple M...*, dan is het Apple Silicon; staat er
*Processor: ... Intel*, dan is het Intel. Kies niet *Source code*: dat is alleen de broncode, zonder Python.

## Installeren en starten onder Linux

1. Download het pakket voor jouw computer en zet het op de plek waar je de app wilt hebben, bijvoorbeeld je
   thuismap.
2. Pak het uit en start de app:

   ```sh
   tar xzf Spotvervanger-10.0-linux-x64.tar.gz
   cd Spotvervanger-10.0
   ./start.sh
   ```

3. Je browser opent `http://127.0.0.1:8765`. Gebeurt dat niet, typ het adres dan zelf in.
4. Vul bij **Instellingen** je Usenet-server en je downloadprogramma in en klik op **Vernieuwen**, zoals in de
   [README](../README.md#installeren-en-starten-windows) staat.

Stoppen doe je met Ctrl+C in het terminalvenster, of door het venster te sluiten. De app sluit dan netjes af.

Eerst even rondkijken zonder iets in te stellen? Start `./start-demo.sh` (verzonnen voorbeeldspots op poort 8766,
er wordt niets echt verstuurd).

## Installeren en starten op een Mac

Het pakket is niet ondertekend bij Apple: daar is een betaald ontwikkelaarsaccount op naam voor nodig. macOS kent de
maker dus niet en vraagt je één keer om het zelf toe te staan. Daarna niet meer, ook niet na bijwerken vanuit de app.
Of het bestand echt van dit project komt, controleer je met de SHA-256 die in het manifest bij de release staat; de
app zelf installeert een nieuwe versie alleen als de handtekening klopt (zie [SECURITY.md](../SECURITY.md)).

### Met de Terminal (zonder melding van macOS)

1. Download het pakket voor jouw Mac. Het komt in de map *Downloads*.
2. Open **Terminal** (via Spotlight: Cmd+spatie en typ *Terminal*) en pak het uit in je thuismap:

   ```sh
   cd ~
   tar xzf ~/Downloads/Spotvervanger-10.0-macos-arm64.tar.gz
   sh Spotvervanger-10.0/start.sh
   ```

   Vraagt macOS of Terminal bij de map *Downloads* mag, kies dan *Sta toe*. Heeft Safari het bestand al uitgepakt
   (je ziet dan een map `Spotvervanger-10.0` in *Downloads*), sleep die map dan naar je thuismap en typ alleen de
   laatste regel.
3. Je browser opent `http://127.0.0.1:8765`. Ga verder bij stap 4 van [Linux](#installeren-en-starten-onder-linux).

De eerste start duurt een paar seconden langer: `start.sh` haalt dan het kenmerk *van internet gedownload* van de map
`app` en van de startscripts af. Daarna kun je ook dubbelklikken op `start.command`.

### Met dubbelklikken in Finder

1. Dubbelklik op het gedownloade bestand om het uit te pakken en sleep de map `Spotvervanger-10.0` naar de plek waar
   je hem wilt hebben, bijvoorbeeld je thuismap.
2. Dubbelklik op `start.command`. macOS meldt dat het bestand niet geopend kan worden omdat Apple het niet kan
   controleren. Klik op *Gereed*.
3. Open **Systeeminstellingen → Privacy en beveiliging**, schuif naar beneden tot de regel over `start.command` en
   klik op **Open toch**. Bevestig met je wachtwoord of Touch ID.
4. Er opent een Terminal-venster en de app start. Vanaf nu werkt dubbelklikken op `start.command` zonder melding.

Stoppen doe je met Ctrl+C in het Terminal-venster, of door het venster te sluiten.

## Server zonder scherm

Op een Linux-computer zonder grafische omgeving (een server, een Raspberry Pi zonder scherm, of als je via SSH bent
ingelogd) gaat er geen browser open. De app zegt dat bij het starten en legt uit wat je doet:

```sh
./start.sh --set-password        # kies een wachtwoord voor de app
./start.sh --host 0.0.0.0        # ook bereikbaar vanaf andere apparaten in je netwerk
```

Open daarna op je pc of telefoon `http://<ip-van-de-server>:8765` en log in met dat wachtwoord. Op de computer zelf
(`127.0.0.1`) vraagt de app standaard geen wachtwoord; via het netwerk altijd, tenzij je dat zelf uitzet. Alles over
het wachtwoord, HTTPS en een reverse proxy staat in de
[README](../README.md#vanaf-telefoon-of-laptop); lees daar `start.sh` waar `start.bat` staat.

Wil je de app niet aan het netwerk hangen, dan kan een SSH-tunnel ook: `ssh -L 8765:127.0.0.1:8765 naam@server` en
dan op je eigen pc `http://127.0.0.1:8765` openen.

## Automatisch starten met systemd (Linux)

Zo draait de app op de achtergrond en start hij mee met de computer. Maak het bestand
`/etc/systemd/system/spotvervanger.service` (vervang de gebruikersnaam en het pad door die van jou):

```ini
[Unit]
Description=Spotvervanger
After=network-online.target
Wants=network-online.target

[Service]
User=jouwnaam
WorkingDirectory=/home/jouwnaam/Spotvervanger-10.0
ExecStart=/home/jouwnaam/Spotvervanger-10.0/start.sh --no-browser --host 0.0.0.0
Restart=on-failure
KillMode=mixed
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
```

Stel eerst een wachtwoord in (`./start.sh --set-password`) en zet de dienst dan aan:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now spotvervanger
journalctl -u spotvervanger -f     # het log bekijken
```

Laat `--host 0.0.0.0` weg als je de app alleen op de computer zelf gebruikt. Draai de dienst als gewone gebruiker,
niet als root. Bijwerken vanuit de app en *Nu herstarten* werken ook zo: `start.sh` start de nieuwe versie zelf. De
map mag je een andere naam geven (bijvoorbeeld `spotvervanger`), als de app maar niet draait terwijl je dat doet.

## Bijwerken

Bijwerken gaat vanuit de app, zoals onder Windows: rechtsboven staat het als er een nieuwe versie is. Klik erop en
dan op **Nu bijwerken**. De app downloadt het pakket voor jouw soort computer, controleert de handtekening en of het
bestand klopt, probeert de nieuwe versie uit en start zichzelf opnieuw. Werkt de nieuwe versie niet, dan gaat de app
terug naar de vorige; die blijft bewaard. Meer in de [README](../README.md#bijwerken-naar-een-nieuwe-versie).

- Elke versie staat in een eigen map onder `app`, met zijn eigen Python; `app/current.txt` zegt welke `start.sh`
  start. De naam van de hoofdmap (`Spotvervanger-10.0`) verandert niet bij bijwerken.
- `start.sh`, `start-demo.sh` en `start.command` blijven bij bijwerken staan, met wat je er zelf in hebt aangepast.
- Bijwerken vanuit de app werkt alleen met het pakket, niet met de broncode.

## Je gegevens

Alles staat in de map `data`, naast `start.sh`: je instellingen, de spots en je geschiedenis. Een reservekopie maak
je door die map te kopiëren terwijl de app niet draait. Kom je van Windows of Docker, of wil je naar een andere
computer? Gebruik *Database exporteren* en *importeren*, zie
[Naar een ander apparaat overzetten](../README.md#naar-een-ander-apparaat-overzetten). Welke bestanden er in `data`
staan, lees je in de [README](../README.md#bestanden).

Verwijderen: stop de app en gooi de map `Spotvervanger-...` weg. Er is verder niets geïnstalleerd (behalve de
systemd-dienst, als je die zelf hebt gemaakt).

## Als het niet werkt

- **De meegeleverde Python start niet op deze computer.** Je hebt het pakket voor een andere soort computer, of een
  Linux zonder glibc (Alpine). Kijk bij [Welk bestand](#welk-bestand).
- **De map app/... is niet compleet.** Het uitpakken is afgebroken. Pak het pakket opnieuw uit in een lege map.
- **Poort 8765 is al in gebruik.** Meestal draait Spotvervanger dan al; de app opent die in je browser. Gebruikt een
  ander programma de poort, start dan met een andere: `./start.sh --port 8770`.
- **macOS blijft het programma tegenhouden.** Start het één keer vanuit de Terminal met `sh` en dan het pad van
  `start.sh` (typ `sh` en een spatie, sleep `start.sh` uit Finder in het Terminal-venster en druk op Enter).
- **De browser opent niet.** Typ zelf `http://127.0.0.1:8765` in de adresbalk. Onder Linux opent de browser alleen
  als er een grafische omgeving is.

Kom je er niet uit, meld het dan via een [issue](https://github.com/rvdbee/Spotvervanger/issues), met de tekst uit
het terminalvenster erbij (haal je wachtwoorden en API-keys eruit).

## Vanaf de broncode

Zonder het pakket kan ook, met de Python van je computer (3.10 of nieuwer): download of kloon de broncode en start
`./start.sh`. Die maakt de eerste keer zelf een omgeving (`.venv`) met de benodigde pakketten; dat duurt ongeveer
een minuut. Onder Debian en Ubuntu is daar het pakket `python3-venv` voor nodig. Bijwerken doe je dan zelf (een
nieuwe broncode ophalen); de app meldt wel dat er een nieuwe versie is.
