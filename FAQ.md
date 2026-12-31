**Nederlands** | [English](FAQ.en.md) | [Handleiding](README.md) | [Website](https://rvdbee.github.io/Spotvervanger/)

# Veelgestelde vragen

Antwoorden op vragen die gebruikers vaak stellen. Staat je vraag er niet bij, kijk dan in de
[handleiding](README.md) of [neem contact op](#hoe-neem-ik-contact-op-of-meld-ik-een-fout).

**Installeren en starten**
- [Welke zip moet ik downloaden?](#welke-zip-moet-ik-downloaden)
- [Ik zie alleen een zwart venster](#ik-zie-alleen-een-zwart-venster)
- [Windows zegt dat het mijn pc heeft beschermd](#windows-zegt-dat-het-mijn-pc-heeft-beschermd)
- [Mijn Mac wil start.command niet openen](#mijn-mac-wil-startcommand-niet-openen)
- [Moet ik Python installeren?](#moet-ik-python-installeren)
- [Hoe lang duurt het voordat alle spots er zijn?](#hoe-lang-duurt-het-voordat-alle-spots-er-zijn)

**SABnzbd en downloaden**
- [Hoe werkt de ingebouwde SABnzbd?](#hoe-werkt-de-ingebouwde-sabnzbd)
- [Waar vind ik de API-key van SABnzbd?](#waar-vind-ik-de-api-key-van-sabnzbd)
- [Kan ik de SABnzbd van Spotnet 3 gebruiken?](#kan-ik-de-sabnzbd-van-spotnet-3-gebruiken)
- [Ik krijg de melding SABnzbd draait niet](#ik-krijg-de-melding-sabnzbd-draait-niet)
- [Werkt het met NZBGet of een ander downloadprogramma?](#werkt-het-met-nzbget-of-een-ander-downloadprogramma)

**Overig**
- [Werkt het op Linux, een Mac of een NAS?](#werkt-het-op-linux-een-mac-of-een-nas)
- [Docker geeft een fout over rechten op de map data](#docker-geeft-een-fout-over-rechten-op-de-map-data)
- [Kan ik het op mijn telefoon gebruiken?](#kan-ik-het-op-mijn-telefoon-gebruiken)
- [Hoe werk ik bij naar een nieuwe versie?](#hoe-werk-ik-bij-naar-een-nieuwe-versie)
- [Hoe verwijder ik Spotvervanger?](#hoe-verwijder-ik-spotvervanger)
- [Verzamelt Spotvervanger gegevens over mij?](#verzamelt-spotvervanger-gegevens-over-mij)
- [Hoe neem ik contact op of meld ik een fout?](#hoe-neem-ik-contact-op-of-meld-ik-een-fout)

## Installeren en starten

### Welke zip moet ik downloaden?

Op de pagina [Releases](https://github.com/rvdbee/Spotvervanger/releases/latest) staat onder **Assets** het
bestand `Spotvervanger-<versie>-windows.zip`, bijvoorbeeld `Spotvervanger-9.4-windows.zip`. Die moet je hebben:
daar zit Python al in. Pak hem uit (rechtsklik → *Alles uitpakken*) en dubbelklik in de nieuwe map op `start.bat`.

Voor Linux en de Mac staat er vanaf 10.0 een eigen pakket bij, ook met Python erin: `...-linux-x64.tar.gz` (gewone
pc of server), `...-linux-arm64.tar.gz` (ARM, zoals een Raspberry Pi), `...-macos-arm64.tar.gz` (Mac met Apple
Silicon) en `...-macos-x64.tar.gz` (Intel-Mac). Zie [Spotvervanger op Linux en macOS](docs/linux-macos.md).

Daaronder zet GitHub bij elke release vanzelf *Source code (zip)* en *Source code (tar.gz)*. Dat is alleen de
broncode, zonder Python. Start je die op een pc zonder Python, dan zie je een melding als *Python was not found* of
een verwijzing naar de Microsoft Store, en start Spotvervanger niet.

### Ik zie alleen een zwart venster

Dat zwarte venster is Spotvervanger zelf: het programma draait daarin, en je gebruikt het in je browser. Na een paar
seconden opent je browser vanzelf `http://127.0.0.1:8765`. Gebeurt dat niet, typ dat adres dan zelf in je browser
(en zet het in je favorieten). Laat het venster open: sluit je het, dan stopt Spotvervanger.

- Als het goed is, staat in het venster *Spotvervanger 9.4 draait op http://127.0.0.1:8765* (met jouw versie).
  Vanaf 9.5 staat er ook bij wat je moet doen: *Open in je browser: http://127.0.0.1:8765* en *Laat dit venster
  open zolang je Spotvervanger gebruikt*.
- Staat er nog niets, of alleen *Spotvervanger wordt gestart* (vanaf 10.1)? De eerste keer op een pc kan het starten
  een paar minuten duren: een virusscanner kijkt dan vaak eerst alle bestanden na. De volgende keer gaat het sneller.
  Zet de map ook liever niet in OneDrive, want dan wordt alles ook nog geüpload.
- Staat er iets anders, zoals *Python was not found*, dan heb je waarschijnlijk de broncode gedownload in plaats van
  de Windows-zip: zie [Welke zip moet ik downloaden?](#welke-zip-moet-ik-downloaden) Vanaf 9.5 zegt `start.bat`
  dat zelf, met een verwijzing naar de Windows-zip.
- Staat er een andere foutmelding, stuur die tekst dan op (zie [contact](#hoe-neem-ik-contact-op-of-meld-ik-een-fout)).
- Liever geen zwart venster? Zet bij Instellingen → *Windows-integratie* het pictogram in het systeemvak aan (vanaf
  9.4). Spotvervanger draait dan zonder venster, met een pictogram rechtsonder bij de klok.

### Windows zegt dat het mijn pc heeft beschermd

Zie je bij `start.bat` de melding *Windows heeft uw pc beschermd*, klik dan op *Meer informatie* en daarna op
*Toch uitvoeren*. Windows laat die melding zien bij bestanden van internet die het nog niet vaak heeft gezien.
Spotvervanger is open source: de zip wordt op GitHub zelf gebouwd uit de broncode die je hier ziet.

### Mijn Mac wil start.command niet openen

Het pakket voor de Mac (vanaf 10.0) is niet ondertekend bij Apple, dus macOS vraagt je één keer om het zelf toe te
staan. Klik in de melding op *Gereed*, open **Systeeminstellingen → Privacy en beveiliging**, schuif naar beneden en
klik bij `start.command` op **Open toch**. Daarna vraagt macOS het niet meer, ook niet na bijwerken vanuit de app.
Zonder melding kan ook, via de Terminal: zie
[Installeren en starten op een Mac](docs/linux-macos.md#installeren-en-starten-op-een-mac).

### Moet ik Python installeren?

Nee. De Windows-zip heeft zijn eigen Python (de losse versie van python.org) in de map `app`. Die wordt niet
geïnstalleerd, komt niet in het menu Start of in `PATH` en doet niets met een Python die je al hebt. Spotvervanger
gebruikt alleen die eigen Python, en je eigen Python merkt er niets van. Bij de pakketten voor Linux en macOS
(vanaf 10.0) is dat net zo; daar komt de Python van
[Python Build Standalone](https://github.com/astral-sh/python-build-standalone).

Wil je toch je eigen Python gebruiken, download dan de broncode; zie
[Installeren en starten](README.md#installeren-en-starten-windows).

### Hoe lang duurt het voordat alle spots er zijn?

De eerste keer haalt Spotvervanger na *Vernieuwen* eerst de nieuwste spots op en vult daarna op de achtergrond de
hele geschiedenis aan: ruim 2 miljoen spots, reken op 5 tot 15 minuten. Je kunt de app intussen gewoon gebruiken;
bovenin zie je hoe ver hij is. Daarna haalt hij alleen nog de nieuwe spots op: bij elke start en elk half uur
zolang hij draait. Wil je minder geschiedenis, zet dan bij Instellingen het aantal dagen.

## SABnzbd en downloaden

### Hoe werkt de ingebouwde SABnzbd?

Vanaf 10.0 kan Spotvervanger onder Windows zelf voor een downloadprogramma zorgen. Handig als je nog geen SABnzbd
hebt. Vul eerst bij Instellingen je Usenet-server in. Kies daarna bij *Downloadprogramma* → *Spots versturen naar*
voor *Ingebouwde SABnzbd (Spotvervanger regelt het)* en klik op *SABnzbd ophalen en instellen*. Spotvervanger haalt
dan de officiële SABnzbd voor Windows op (ruim 40 MB, van het SABnzbd-team op GitHub), kijkt na of het bestand klopt,
en stelt hem in met je Usenet-gegevens. Een adres of API-key hoef je niet in te vullen.

- **Starten en stoppen**: SABnzbd start samen met Spotvervanger en stopt als je Spotvervanger afsluit. Wat nog niet
  klaar was, gaat verder zodra je Spotvervanger weer start. Wil je dat een download doorloopt terwijl Spotvervanger
  dicht is, zet dan het vinkje *SABnzbd laten doordraaien als Spotvervanger stopt* aan.
- **Waar staan mijn downloads?** In je map Downloads, in `Spotvervanger\complete`. Waar hij nog mee bezig is, staat
  in `Spotvervanger\incomplete`. Een andere map kies je in SABnzbd zelf: klik op *SABnzbd openen* en ga naar
  Config → Folders.
- **Verbindingen**: SABnzbd gebruikt 12 verbindingen met je Usenet-server. Mag je abonnement er meer of minder,
  verander dat dan in SABnzbd bij Config → Servers. Wat je zelf in SABnzbd instelt, blijft staan; Spotvervanger past
  alleen de server, de gebruikersnaam en het wachtwoord aan als je die bij Instellingen verandert.
- **Nieuwe versie van SABnzbd**: die komt mee met een nieuwe versie van Spotvervanger. Je ziet dan in
  het menu *update* achter *Downloads*, en op dat scherm de knop *SABnzbd bijwerken* (tot en met 10.0 staat die bij
  Instellingen). SABnzbd kijkt zelf niet of er iets nieuws is.
- **Ik heb al een eigen SABnzbd**: dan verandert er niets. Je eigen adres en API-key blijven bewaard, ook als je de
  ingebouwde probeert. Teruggaan is bij *Spots versturen naar* weer *SABnzbd* kiezen.
- **Weghalen**: met de knop *Verwijderen* haalt Spotvervanger SABnzbd en zijn instellingen weer weg. Je downloads
  blijven staan.

Onder Linux, op een Mac en in Docker is er geen ingebouwde SABnzbd: het SABnzbd-team maakt daar geen pakket voor dat
zonder installeren werkt. Installeer SABnzbd daar zelf en vul het adres en de API-key in.

### Waar vind ik de API-key van SABnzbd?

Open SABnzbd in je browser (meestal `http://127.0.0.1:8080`), klik rechtsboven op het tandwiel (*Config*) en kies
*General*. Onder *Security* staat de *API Key*; kopieer die. Vul in Spotvervanger bij Instellingen → *SABnzbd*
(vanaf 9.5: *Downloadprogramma*) het adres en de API-key in en klik op *Test SABnzbd*.

Nog geen SABnzbd? Onder Windows kan Spotvervanger hem vanaf 10.0 zelf voor je ophalen en instellen, zie
[hierboven](#hoe-werkt-de-ingebouwde-sabnzbd). Of download hem gratis van [sabnzbd.org](https://sabnzbd.org/). Vink
bij het installeren *Run at startup* aan, dan start hij voortaan vanzelf met Windows.

### Kan ik de SABnzbd van Spotnet 3 gebruiken?

Ja, maar een losse SABnzbd werkt prettiger. Spotnet 3 heeft een eigen SABnzbd ingebouwd, op `http://127.0.0.1:8090`.
Die start pas als je in Spotnet een download begint, en stopt weer als je Spotnet afsluit. Spotvervanger kan er dus
alleen iets naartoe sturen zolang Spotnet draait en die SABnzbd al gestart is; anders krijg je de melding
*SABnzbd draait niet*.

Wil je het toch: begin in Spotnet een download, open `http://127.0.0.1:8090` in je browser en neem de API-key over
zoals [hierboven](#waar-vind-ik-de-api-key-van-sabnzbd). Werkt het na een herstart van Spotnet niet meer, kijk dan of
de API-key nog dezelfde is.

### Ik krijg de melding SABnzbd draait niet

Spotvervanger krijgt dan geen verbinding met het adres van SABnzbd bij Instellingen. Meestal is SABnzbd gewoon niet
gestart: start SABnzbd en probeer het opnieuw. Kijk anders of het adres en de poort kloppen (meestal
`http://127.0.0.1:8080`; de ingebouwde SABnzbd van Spotnet 3 gebruikt `8090`, zie hierboven) en klik bij
Instellingen op *Test SABnzbd*. In Docker is `127.0.0.1` de container zelf: zie [SABnzbd in Docker](docs/docker.md#sabnzbd).

### Werkt het met NZBGet of een ander downloadprogramma?

Ja, vanaf versie 9.5. Kies bij Instellingen → *Downloadprogramma* → *Spots versturen naar*:

- **NZBGet**: vul het adres in (meestal `http://127.0.0.1:6789`) en de gebruikersnaam en het wachtwoord waarmee je
  NZBGet opent (NZBGet → Settings → SECURITY: *ControlUsername* en *ControlPassword*), en klik op *Test NZBGet*.
- **NZB opslaan in een map**: voor NewsLeecher, Newsbin Pro, GrabIt, Download Station en elk ander programma dat een
  map in de gaten houdt. Vul de map in en stel in je downloadprogramma dezelfde map in als *watch folder*.

Meer uitleg staat in de README bij [Downloadprogramma kiezen](README.md#downloadprogramma-kiezen).

In 9.4 en ouder stuurt Spotvervanger alleen naar SABnzbd. Daar kan het zo: open de spot, klik op *NZB downloaden* en
sla het bestand op in de map die je downloadprogramma in de gaten houdt. Bij NZBGet is dat de map `nzb` (instelling *NzbDir*); NZBGet pakt het bestand
daar vanzelf op. Je kunt de NZB ook toevoegen via de webinterface van NZBGet. Bij andere programma's (zoals
NewsLeecher of GrabIt) open je het NZB-bestand met dat programma.

## Overig

### Werkt het op Linux, een Mac of een NAS?

- **NAS, Raspberry Pi, server of Linux-pc**: ja, met Docker (vanaf 9.4, AMD64 en ARM64). Zie
  [Spotvervanger in Docker](docs/docker.md).
- **Linux en macOS zonder Docker**: ja, vanaf 10.0 met een kant-en-klaar pakket voor Linux (x64 en ARM64) en de
  Mac (Apple Silicon en Intel), met Python erin. Zie [Spotvervanger op Linux en macOS](docs/linux-macos.md).
  Met een oudere versie, of op een systeem waar het pakket niet op werkt (zoals Alpine Linux): vanaf de broncode
  met je eigen Python 3.10 of nieuwer, zie [Linux en macOS](README.md#linux-en-macos).

### Docker geeft een fout over rechten op de map data

In Docker draait de app als gebruiker `1000:1000`, of als de gebruiker die je bij `user:` in het compose-bestand zet
(bijvoorbeeld `568:568`, de gebruiker *apps* op TrueNAS). Die gebruiker moet eigenaar zijn van de map die je als
`/data` koppelt, en van alles wat erin staat. Werkt het alleen als *Others* (iedereen) schrijfrechten heeft, dan zijn
de bestanden vrijwel zeker van een andere gebruiker. Meestal heeft de container eerst als 1000 gedraaid; wat hij toen
aanmaakte, zoals de database, is dan nog van 1000.

Kies een van deze twee:

- **Het eenvoudigst: alles op 1000.** Zet geen `user:` in het compose-bestand (of haal hem weg), en maak de map en
  alles erin van 1000: `sudo chown -R 1000:1000 /pad/naar/data`. Op een Linux-pc of Raspberry Pi is 1000 meestal je
  eigen account. Op TrueNAS maak je een aparte gebruiker en groep met ID 1000 aan, zonder inlog- of beheerrechten,
  maak je die eigenaar van de dataset (*Edit Permissions*, met *Apply permissions recursively*) en maak je de
  container opnieuw aan.
- **Een eigen nummer houden**, bijvoorbeeld `568:568` (*apps* op TrueNAS): zet `user: "568:568"` in het
  compose-bestand en maak de map en alles erin van dat nummer: `sudo chown -R 568:568 /pad/naar/data`. Op TrueNAS kan
  dat bij de dataset → *Edit Permissions*: zet gebruiker en groep op *apps* en vink *Apply permissions recursively*
  aan.

In beide gevallen zijn rechten voor *Others* daarna niet nodig; zet die weer uit. Dat is ook voor de veiligheid
belangrijk: in de map `data` staan je Usenet-wachtwoord en de API-key van SABnzbd, en met *Others* aan kan iedereen met
toegang tot de NAS die lezen en aanpassen. Laat de container ook nooit als root draaien (`user: "0:0"`) om een
rechtenprobleem op te lossen. Heeft de dataset een ACL (NFSv4), geef de gebruiker daar dan ook volledige rechten.
Herstart daarna de container.

Controleren: `docker exec spotvervanger id` laat zien als welke gebruiker de app draait, en
`docker exec spotvervanger ls -ln /data` van wie de bestanden zijn. Die nummers moeten gelijk zijn.

Vanaf 9.5 kijkt de app daar bij het starten zelf naar: zijn de database of andere bestanden in `/data` van een andere
gebruiker, dan stopt de container meteen met een melding in het log die zegt om welk bestand het gaat en met welk
`chown`-commando je het oplost. Rechten geven in de schermen van je NAS is daarbij niet genoeg: de app maakt zijn
bestanden alleen toegankelijk voor de eigenaar, dus de eigenaar zelf moet veranderen.

Blijft de container op `1000:1000` staan, wat je ook instelt? `PUID` en `PGID` werken niet in dit image, omdat het nooit
als root start. Gebruik `user:`, op dezelfde hoogte als `image:` in het compose-bestand en niet onder `environment:`, en
maak de container daarna opnieuw aan (`docker compose up -d`, of het project opnieuw bouwen op een Synology).

Meer uitleg, ook stap voor stap voor een Synology, staat bij
[Rechten op de map data](docs/docker.md#rechten-op-de-map-data).

### Kan ik het op mijn telefoon gebruiken?

Ja, als Spotvervanger op je pc of in Docker draait. Zet op de pc bij Instellingen → *Beveiliging* *Ook bereikbaar
vanaf telefoon en laptop in je netwerk* aan, stel een wachtwoord in en start Spotvervanger opnieuw. Open daarna op je
telefoon `http://<ip-van-je-pc>:8765`. Zie [Vanaf telefoon of laptop](README.md#vanaf-telefoon-of-laptop).

### Hoe werk ik bij naar een nieuwe versie?

Vanaf 9.0 werkt Spotvervanger zichzelf bij. Is er een nieuwe versie, dan staat dat rechtsboven in de app. Klik erop
en dan op *Nu bijwerken*; je instellingen en spots blijven staan. Heb je een versie van voor 9.0, dan werk je één
keer met de hand bij: zie [Bijwerken naar een nieuwe versie](README.md#bijwerken-naar-een-nieuwe-versie). In Docker
haal je het nieuwe image op: zie [Bijwerken in Docker](docs/docker.md#bijwerken). Onder Linux en macOS werkt het
pakket (vanaf 10.0) zichzelf bij zoals onder Windows.

### Hoe verwijder ik Spotvervanger?

Er wordt niets geïnstalleerd, dus verwijderen is de map weggooien. Heb je bij Instellingen → *Windows-integratie*
een snelkoppeling op het bureaublad gemaakt of *Automatisch starten bij het aanmelden in Windows* aangezet, haal die
dan eerst weg. Sluit daarna Spotvervanger en gooi de map `Spotvervanger-...` weg. Je spots en instellingen staan in de
map `data` daarin; wil je die bewaren voor later, zet die map dan eerst ergens anders neer. De ingebouwde SABnzbd
(vanaf 10.0) staat ook in die map `data` en gaat dus mee weg; wat je ermee hebt gedownload, blijft in je map
Downloads staan.

### Verzamelt Spotvervanger gegevens over mij?

Nee. Er is geen account, en de app stuurt geen statistieken of andere gegevens over jou of je gebruik naar de maker of
naar anderen. Spotvervanger maakt alleen verbinding met:

- je eigen Usenet-server, om spots, reacties en NZB's op te halen (en om te plaatsen als je zelf reageert of een spot
  plaatst);
- je eigen SABnzbd;
- GitHub, bij het opstarten en daarna elke dag, om te kijken of er een nieuwe versie is. Er gaat niets van jou mee;
  uitzetten kan bij Instellingen → *Updates*. Kies je voor de ingebouwde SABnzbd (vanaf 10.0, Windows), dan haalt de
  app die ook van GitHub, alleen op het moment dat je op de knop klikt;
- `spotlist.store` (vanaf 10.1), één keer per dag, voor de blacklist en de whitelist die Spotnet ook gebruikt. Er gaat
  niets van jou mee; uitzetten kan bij Instellingen → *Black- en whitelists*. Voeg je daar zelf een lijst toe en zet je
  hem aan, dan haalt de app die op bij het adres dat je hebt ingevuld.

De ingebouwde SABnzbd is de gewone SABnzbd van het SABnzbd-team. Spotvervanger zet daarin het zoeken naar nieuwe
versies uit; verder maakt hij alleen verbinding met je Usenet-server. Open je SABnzbd zelf, dan werkt hij zoals elke
SABnzbd: zijn statusvenster vraagt bijvoorbeeld je internetadres op bij sabnzbd.org.

Afbeeldingen van andere websites laadt de app standaard niet, zodat die websites niet zien welke spots je bekijkt
(Instellingen → *Afbeeldingen bij spots*). Je instellingen, wachtwoorden en spots blijven op je eigen pc.

### Hoe neem ik contact op of meld ik een fout?

- **Een fout of een idee**: maak een [issue op GitHub](https://github.com/rvdbee/Spotvervanger/issues) (daar heb je
  een gratis GitHub-account voor nodig). Zet erbij welke versie je hebt (rechtsboven in de app), of het Windows of
  Docker is, en de precieze foutmelding uit het zwarte venster of uit `data\logs\spotvervanger.log`. Een issue is
  openbaar: zet er geen wachtwoorden, API-keys of je mailadres in.
- **Een beveiligingsprobleem**: niet in een openbaar issue, maar via **Security → Report a vulnerability**
  ([formulier](https://github.com/rvdbee/Spotvervanger/security/advisories/new)). Alleen jij en de maker zien het.
  Zie [SECURITY.md](SECURITY.md).
- **Liever niet op GitHub**: stuur een privébericht aan **rvdbee** op [spotnet.forum](https://spotnet.forum/).

Spotvervanger is een los hobbyproject en niet verbonden aan Spotnet of Spotweb. Met vragen over Spotvervanger kun je
dus niet bij Spotnet terecht.
