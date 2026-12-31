**Nederlands** | [English](docker.en.md) | [Terug naar de README](../README.md)

# Spotvervanger in Docker

Vanaf versie 9.4 draait Spotvervanger ook in Docker, op AMD64 (gewone pc's en servers, de meeste NAS'en met Intel of
AMD) en ARM64 (Raspberry Pi 4 en 5 met een 64-bit systeem, NAS'en met een ARM-processor). Het is dezelfde app als
de Windows-versie, met dezelfde Python en dezelfde pakketten. Je opent hem in je browser, op je pc, telefoon of
tablet.

Wat anders is dan onder Windows:

- Er is geen "pc zelf": ook op de NAS zelf vraagt de app om een wachtwoord. Het eerste wachtwoord stel je in met een
  instellink uit het log (zie hieronder).
- Bijwerken gaat met een nieuwe image (`docker compose pull`), niet vanuit de app.
- Geen systeemvakpictogram, snelkoppeling of vinkje voor het netwerk: de container luistert altijd op poort 8765,
  en jij bepaalt in het compose-bestand of en hoe die bereikbaar is.
- *Nu herstarten* heet hier `docker compose restart`.

## Wat heb je nodig

- Docker met Docker Compose (op een NAS: Synology *Container Manager*, QNAP *Container Station*, Unraid *Docker*,
  of `docker` op Linux / een Raspberry Pi).
- Een 64-bit systeem: AMD64 of ARM64. 32-bit ARM (oude Raspberry Pi OS) werkt niet.
- Schijfruimte op een lokale schijf van je NAS of server: met de hele geschiedenis (2,5 miljoen spots) ongeveer
  1,5 GB, plus ruim 1 GB als je *Zoeken in omschrijvingen* aanzet. Geen netwerkshare (SMB of NFS): de database
  (SQLite) heeft betrouwbare bestandsvergrendeling nodig.
- Geheugen: ongeveer 100 tot 300 MB.
- Een Usenet-abonnement en [SABnzbd](https://sabnzbd.org/), zoals onder Windows.

## Starten met Docker Compose

1. Maak een map voor Spotvervanger en ga erin, bijvoorbeeld:

   ```sh
   mkdir spotvervanger && cd spotvervanger
   mkdir data
   curl -fsSLO https://raw.githubusercontent.com/rvdbee/Spotvervanger/main/docker/compose.yaml
   ```

   Maak de map `data` echt zelf aan, vóór de eerste start. Anders maakt Docker hem als root en kan de app er niet in
   schrijven (de app draait als gebruiker 1000, zie [Rechten](#rechten-op-de-map-data)).
2. Kijk het [compose-bestand](../docker/compose.yaml) na. Meestal hoeft er niets te veranderen; wil je de app openen
   met een naam (zoals `nas.local`) in plaats van een IP-adres, haal dan het `#` weg voor `SPOTAPP_ALLOW_HOSTS` en
   vul je naam in.
3. Start hem:

   ```sh
   docker compose up -d
   docker compose logs
   ```

4. In het log staat een **instellink**, zoals
   `http://adres-van-je-NAS:8765/login#setup=...`. Vervang `adres-van-je-NAS` door het IP-adres of de naam van je
   NAS, open de link en kies een wachtwoord. Je bent dan meteen ingelogd.
5. Vul bij **Instellingen** je Usenet-server en SABnzbd in en klik op **Vernieuwen**, zoals in de
   [README](../README.md#installeren-en-starten-windows) staat.

Zonder Compose kan ook:

```sh
docker run -d --name spotvervanger --restart unless-stopped -p 8765:8765 -v "$PWD/data:/data" \
  -e TZ=Europe/Amsterdam --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true \
  --stop-timeout 30 ghcr.io/rvdbee/spotvervanger:latest
```

Op een Synology maak je in *Container Manager* een project aan met dit compose-bestand. Kies daarbij een map op een
volume (zoals `/volume1/docker/spotvervanger`), zet de map `data` erin, en kijk bij
[Rechten](#rechten-op-de-map-data) welk gebruikersnummer je nodig hebt.

Een logo op je dashboard krijg je vanzelf bij CasaOS en ZimaOS (uit het blok `x-casaos` onderaan het compose-bestand)
en bij Unraid (uit een label in het image, vanaf 9.6.4). Vraagt je NAS of dashboard zelf om een pictogram, vul dan dit
adres in: `https://raw.githubusercontent.com/rvdbee/Spotvervanger/main/docs/assets/icon-256.png`.

## Het eerste wachtwoord

Zolang er geen wachtwoord is, laat de app alleen de inlogpagina zien. Er zijn drie manieren om er een in te stellen:

- **De instellink uit het log** (`docker compose logs`). Hij werkt één keer en een uur lang. Verlopen? Herstart de
  container (`docker compose restart`); in het log staat dan een nieuwe. De code staat achter het `#` in de link,
  zodat hij niet in logboeken van een proxy terechtkomt.
- **In de terminal**: `docker exec -it spotvervanger spotvervanger --set-password`.
- **Met een Docker secret**, handig als je je compose-bestanden in Git bewaart. Het wachtwoord staat dan in een
  apart bestand; de app bewaart alleen de Argon2id-hash. Verander je het bestand, dan geldt bij de volgende start het
  nieuwe wachtwoord en moet iedereen opnieuw inloggen.

  ```yaml
  services:
    spotvervanger:
      environment:
        SPOTAPP_PASSWORD_FILE: /run/secrets/spotvervanger_wachtwoord
      secrets: [spotvervanger_wachtwoord]
  secrets:
    spotvervanger_wachtwoord:
      file: ./wachtwoord.txt
  ```

**Wachtwoord vergeten?** `docker exec spotvervanger spotvervanger --reset-password` wist het, logt iedereen uit en
zet een nieuwe instellink in de uitvoer.

## Instellingen via het compose-bestand

| Variabele | Waarvoor |
|---|---|
| `TZ` | Tijdzone voor het log, bijvoorbeeld `Europe/Amsterdam`. |
| `SPOTAPP_ALLOW_HOSTS` | Namen waarmee je de app opent, met komma's ertussen (`nas.local,spot.thuis`). IP-adressen werken altijd. Zonder deze instelling weigert de app een onbekende naam, zodat een website die je bezoekt hem niet via een truc met namen kan bedienen. |
| `SPOTAPP_HTTPS_NAMES` | Namen en IP-adressen voor het zelfgemaakte HTTPS-certificaat (`nas.local,192.168.1.10`). Deze namen mogen ook als `SPOTAPP_ALLOW_HOSTS`. |
| `SPOTAPP_TRUSTED_PROXIES` | Het adres of netwerk (`172.20.0.0/16`) van je reverse proxy. Alleen van daar gelooft de app `X-Forwarded-For`. Standaard niemand. |
| `SPOTAPP_PASSWORD_FILE` | Bestand met het wachtwoord (Docker secret, zie hierboven). |
| `SPOTAPP_PORT` | Een andere poort in de container dan 8765 (meestal niet nodig: verander liever de linkerkant van `ports:`). |

Alle andere instellingen (Usenet, SABnzbd, categorieën, HTTPS aan of uit) doe je gewoon in de app, en staan in `/data`.

## SABnzbd

In een container is `localhost` de container zelf, niet je NAS. Vul bij Instellingen → SABnzbd daarom het IP-adres
van de computer met SABnzbd in, bijvoorbeeld `http://192.168.1.10:8080`. Draait SABnzbd in hetzelfde
compose-bestand, dan kan ook de servicenaam: `http://sabnzbd:8080`. De app stuurt de NZB via de API van SABnzbd, dus
een gedeelde map is niet nodig.

## NZBGet

Vanaf 9.5. Kies bij Instellingen → *Downloadprogramma* → *Spots versturen naar* **NZBGet** en vul het adres van de
computer met NZBGet in, bijvoorbeeld `http://192.168.1.10:6789` (of de servicenaam als NZBGet in hetzelfde
compose-bestand staat: `http://nzbget:6789`), met de gebruikersnaam en het wachtwoord van NZBGet (*ControlUsername*
en *ControlPassword*). Ook hier is `localhost` de container zelf. De NZB gaat via de API van NZBGet, dus een gedeelde
map is niet nodig.

## NZB opslaan in een map

Vanaf 9.5, voor downloadprogramma's die een map in de gaten houden (bijvoorbeeld Download Station op een Synology).
De container kan alleen bij mappen die je eraan koppelt. Koppel daarom de map die je downloadprogramma in de gaten
houdt als extra volume, bijvoorbeeld op `/nzb`:

```yaml
    volumes:
      - ./data:/data
      - /volume1/downloads/nzb:/nzb
```

Doe daarna `docker compose up -d`, kies bij Instellingen → *Downloadprogramma* **NZB opslaan in een map**, vul bij
*Map voor de NZB-bestanden* `/nzb` in (het pad in de container, rechts van de dubbele punt) en klik op *Test map*.
De gebruiker van de container (standaard `1000:1000`, of wat je bij `user:` zet) moet in die map kunnen schrijven;
anders zegt *Test map* dat erbij. De rest van de container blijft alleen-lezen.

## Sonarr, Radarr en Prowlarr (Newznab)

Vanaf 9.6. Zet bij Instellingen → *Newznab-API* het vinkje *Newznab-API aanzetten* aan en voeg in Sonarr, Radarr of
Prowlarr een indexer *Newznab* toe met de URL, het API-pad (`/api`) en de API-key die daar staan. Staat Sonarr in
hetzelfde compose-bestand of Docker-netwerk, gebruik dan de servicenaam als adres: `http://spotvervanger:8765/newznab`.
Anders het IP-adres van de machine met Spotvervanger. Die naam hoeft niet in `SPOTAPP_ALLOW_HOSTS`: de API-key is
de toegang. Staat HTTPS aan met het certificaat van de app zelf, zet dan in Sonarr of Radarr (Settings → General)
*Certificate Validation* op *Disabled for Local Addresses*.

## HTTPS

Zonder HTTPS gaat je wachtwoord onversleuteld door je thuisnetwerk. Twee manieren:

- **Het certificaat van de app zelf.** Zet bij Instellingen → *Beveiliging* het vinkje *HTTPS gebruiken* aan en
  herstart de container (`docker compose restart`). Zet in `SPOTAPP_HTTPS_NAMES` de namen en IP-adressen waarmee je
  de app opent; die komen in het certificaat, en het certificaat blijft hetzelfde als de container een nieuw intern
  adres krijgt. Je browser waarschuwt de eerste keer omdat hij de maker niet kent: vergelijk de vingerafdruk bij
  *Beveiliging* en ga verder. Een eigen certificaat zet je als `cert.pem` en `key.pem` in `data/https`.
- **Een reverse proxy** met een echt certificaat (Caddy, Traefik, Nginx Proxy Manager, of de reverse proxy van je
  Synology). Laat de app dan HTTP gebruiken, zet de naam in `SPOTAPP_ALLOW_HOSTS` en het adres van de proxy in
  `SPOTAPP_TRUSTED_PROXIES`, en open poort 8765 alleen voor de proxy (bijvoorbeeld `127.0.0.1:8765:8765` als de
  proxy op dezelfde machine draait, of laat `ports:` weg als hij in hetzelfde Docker-netwerk zit).

Zet Spotvervanger niet zonder meer open op internet. Wil je erbij van buitenaf, gebruik dan een VPN (WireGuard,
Tailscale) naar je thuisnetwerk.

## Als app op je telefoon

Open Spotvervanger in de browser van je telefoon en log in. Daarna:

- **iPhone en iPad (Safari):** tik op de deelknop en kies *Zet op beginscherm*. Hij opent dan als een eigen app,
  zonder adresbalk. Laat bij het inloggen *Wachtwoorden* (iCloud-sleutelhanger) het wachtwoord bewaren, dan vult
  Face ID of Touch ID het voortaan in.
- **Android (Chrome):** tik op het menu (drie puntjes) en kies *Toevoegen aan startscherm* of *App installeren*.
  Google Wachtwoordmanager bewaart het wachtwoord.

Met HTTPS werkt het bewaren van wachtwoorden het best; sommige browsers bieden het zonder HTTPS niet aan. Je blijft
30 dagen ingelogd, of korter als je bij *Automatisch uitloggen* iets anders kiest. Dit werkt net zo met de
Windows-versie.

## Bijwerken

```sh
docker compose pull
docker compose up -d
```

De app meldt rechtsboven als er een nieuwe versie is, maar installeert die in Docker niet zelf: het image is de
installatie. Je gegevens in `data` blijven staan. Welke versie je krijgt, kies je met de tag in het compose-bestand:

- `latest`: de nieuwste stabiele versie (standaard);
- `beta`: ook bètaversies, en de stabiele versie zodra die nieuwer is;
- een vaste versie, zoals `10.1`: blijft staan tot je hem zelf verandert.

Een nieuwe versie kan de database bij de eerste start ombouwen; dat kan bij een grote database een paar minuten
duren (de healthcheck geeft daar 5 minuten voor). Van tevoren maakt de app een reservekopie in `data/backup`.
Terug naar een oudere versie: zet die versie als tag, en zet zo nodig de reservekopie terug (zie hieronder).

Watchtower en vergelijkbare programma's die images vanzelf bijwerken, werken ook. Gebruik dan liever een vaste
versie of `latest` dan `beta`.

## Reservekopie en herstel

Alles staat in de map `data`: de spots, je instellingen, het wachtwoord (als hash), je spotteridentiteit (de sleutel
waarmee je reacties en spots ondertekent) en het HTTPS-certificaat.

- **Reservekopie:** stop de container, kopieer de map en start weer:

  ```sh
  docker compose stop
  tar -czf spotvervanger-data-$(date +%F).tar.gz data
  docker compose start
  ```

  Op een NAS kan dat ook met de back-uptaak van de NAS zelf (Hyper Backup, HBS), het liefst terwijl de container
  gestopt is. Bewaar de kopie goed: je spotteridentiteit zit erin.
- **Herstellen:** stop de container, vervang de map `data` door de kopie en start weer. Klopt de eigenaar niet meer
  (bijvoorbeeld na terugzetten als root), zie [Rechten](#rechten-op-de-map-data).
- Alleen de spots en je voorkeuren, zonder wachtwoorden en zonder de rest: Instellingen → *Overzetten naar een ander
  apparaat* → *Database exporteren* (zie hieronder).

## Overzetten van Windows naar Docker

Zo neem je je spots mee en hoef je de geschiedenis niet opnieuw op te halen:

1. In Spotvervanger op Windows (9.4 of nieuwer): Instellingen → *Overzetten naar een ander apparaat* →
   **Database exporteren**. Vink *Ook mijn spotteridentiteit meenemen* aan als je in Docker onder dezelfde naam
   wilt reageren en spotten, en kies daarvoor een wachtwoord. Download het bestand (met de hele geschiedenis
   ongeveer 290 MB).
2. Start Spotvervanger in Docker zoals hierboven en stel het wachtwoord van de app in.
3. Instellingen → *Overzetten naar een ander apparaat* → **Database importeren**: kies het bestand. De app
   controleert het en laat zien wat erin zit. Vink *Ook de Usenet-server uit het bestand instellen* aan als het
   adres klopt (sinds 9.6.4 een vinkje): het ophalen sluit dan aan op wat je al had. De app zet de database neer en
   start zichzelf opnieuw (de container blijft draaien). Daarna haalt hij de nieuwste spots op.
4. Vul je Usenet-wachtwoord en de SABnzbd-gegevens opnieuw in: die gaan nooit mee in een export. Gebruik bij SABnzbd
   het IP-adres in plaats van `localhost` (zie [SABnzbd](#sabnzbd)).

Andersom (van Docker naar Windows, of naar een andere NAS) werkt het precies zo. Alleen je spotteridentiteit
overzetten kan ook, met *Spotteridentiteit exporteren* en *importeren*.

Je kunt ook de hele map `data` van Windows naar de NAS kopiëren (met Spotvervanger gesloten). Dan gaan ook je
instellingen en het wachtwoord van de app mee. Let dan op de eigenaar van de map (zie hieronder) en op het adres van
SABnzbd.

## Rechten op de map data

De app draait niet als root maar als gebruiker en groep `1000:1000`. Die moet in de map `data` kunnen schrijven.
Lukt dat niet, dan stopt de container meteen met een melding in het log zoals *Spotvervanger kan niet schrijven in
/data*. Twee oplossingen:

- Geef gebruiker 1000 de map: `sudo chown -R 1000:1000 data`.
- Of laat de app draaien als de eigenaar van de map: zet in het compose-bestand `user: "1026:100"` (met de nummers
  die `ls -ln` bij de map laat zien). Op een Synology is dat vaak `1026:100`, op Unraid `99:100`.

**PUID en PGID werken niet.** Images van LinuxServer en anderen starten als root en stappen daarna over naar de
gebruiker uit `PUID` en `PGID`. Dit image start nooit als root en kan dus niet zelf wisselen. Een andere gebruiker stel
je alleen in met `user:` in het compose-bestand (of met `--user` bij `docker run`). Blijft de container daarna toch op
1000 staan, dan is het meestal een van deze twee:

- `user:` staat op de verkeerde plek. Hij hoort op dezelfde hoogte als `image:`. Onder `environment:` wordt het zonder
  foutmelding een gewone variabele, en die doet niets:

  ```yaml
  services:
    spotvervanger:
      image: ghcr.io/rvdbee/spotvervanger:latest
      user: "1026:100"          # goed: op de hoogte van image:
      environment:
        TZ: Europe/Amsterdam    # hier dus geen user:
  ```

- De container is nog de oude. Een wijziging in het compose-bestand werkt pas als de container opnieuw is aangemaakt:
  `docker compose up -d`, of in *Container Manager* het project opnieuw bouwen. Alleen herstarten is niet genoeg.

Controleren: `docker inspect spotvervanger --format '{{.Config.User}}'` laat zien wat er is ingesteld, en
`docker exec spotvervanger id` als wie de app draait. Vanaf 10.1 staat het ook bij het starten in het log, met een
waarschuwing als er een `PUID`, `PGID` of verkeerd geplaatste `user` is.

Op een Synology, stap voor stap:

1. Zoek het nummer van je eigen gebruiker op: `id jouwnaam` via SSH, bijvoorbeeld `uid=1026` en `gid=100`.
2. Zet in het compose-bestand van het project `user: "1026:100"` op de hoogte van `image:`.
3. Heeft de container al als 1000 gedraaid, maak dan alles in de map van jezelf:
   `sudo chown -R 1026:100 /volume1/docker/spotvervanger/data`. Rechten geven in de schermen van je NAS is niet
   genoeg: de app maakt zijn bestanden alleen toegankelijk voor de eigenaar, dus de eigenaar zelf moet veranderen.
4. Bouw het project opnieuw in *Container Manager*.

Vanaf 9.5 kijkt de app bij het starten ook naar wat er al in `data` staat. Heeft de container eerst als een andere
gebruiker gedraaid (bijvoorbeeld eerst als 1000 en daarna met `user: "568:568"`), dan is de database nog van de
vorige gebruiker. De container stopt dan met een melding zoals *In /data staan bestanden waar Spotvervanger niet bij
kan, bijvoorbeeld spots.db (van gebruiker 1000:1000)*, met het `chown`-commando erbij. Gebruik `chown -R`, zodat ook
alles in de map van de nieuwe gebruiker wordt.

## Problemen oplossen

- **Wat doet hij?** `docker compose logs -f` toont het log, `docker compose ps` of hij *healthy* is.
- ***Geweigerd: Spotvervanger werkt alleen via een IP-adres of een naam die je toestaat*:** zet die naam in
  `SPOTAPP_ALLOW_HOSTS` en doe `docker compose up -d`.
- ***SABnzbd: In Docker is http://localhost:8080 de container zelf*:** vul het IP-adres van je NAS of pc in. Voor
  NZBGet geldt hetzelfde.
- ***De map /nzb bestaat niet in de container*:** de map is nog niet als volume gekoppeld, zie
  [NZB opslaan in een map](#nzb-opslaan-in-een-map).
- **De pagina laadt niet:** klopt de poort links in `ports:`? Staat HTTPS aan, gebruik dan `https://`; `http://`
  wordt doorgestuurd.
- **HTTPS kapot of certificaat kwijt:** verwijder `data/https/cert.pem` en `key.pem` en herstart; de app maakt een
  nieuw certificaat. Of zet HTTPS uit bij *Beveiliging* en herstart.
- **Erg traag of database-fouten:** staat `data` op een netwerkshare? Zet hem op een lokale schijf.

## Is het image echt van Spotvervanger?

Elk image op `ghcr.io/rvdbee/spotvervanger` is gebouwd en getest door GitHub Actions in deze repository, ondertekend
met [cosign](https://docs.sigstore.dev/) (zonder sleutel, op naam van de workflow) en heeft een herkomstverklaring van
GitHub, plus een SBOM: een lijst van alles wat erin zit (ook als bestand bij elke release). Controleren:

```sh
gh attestation verify oci://ghcr.io/rvdbee/spotvervanger:10.1 -R rvdbee/Spotvervanger
cosign verify ghcr.io/rvdbee/spotvervanger:10.1 \
  --certificate-identity-regexp '^https://github.com/rvdbee/Spotvervanger/.github/workflows/docker-publish.yml@' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

Het image bevat alleen Python (de officiële `python:3.14-slim`-basis op Debian, vast op een digest), de pakketten uit
[requirements.lock](../requirements.lock) (gecontroleerd op hash) en de app. De app verzamelt niets over jou. Hij
maakt alleen verbinding met je Usenet-server, SABnzbd, GitHub (om te kijken of er een nieuwe versie is), vanaf
10.1 `spotlist.store` (één keer per dag voor de black- en whitelist van Spotnet, uit te zetten) en, als je dat bij
Instellingen → *Afbeeldingen bij spots* kiest, de websites waar afbeeldingen van spots staan.
Hoe het gebouwd en getest wordt: [release.yml](../.github/workflows/release.yml) en
[tests/docker_image.py](../tests/docker_image.py).

Liever zelf bouwen? `docker build -t spotvervanger .` in de map van de broncode.
