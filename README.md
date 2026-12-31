**Nederlands** | [English](README.en.md) | [Website](https://rvdbee.github.io/Spotvervanger/) | [Filmpje](https://rvdbee.github.io/Spotvervanger/#filmpje) | [Veelgestelde vragen](FAQ.md)

# Spotvervanger

Een snelle vervanger voor de Spotnet-client: spots bekijken in je browser en met één klik (of in bulk) naar
SABnzbd sturen (vanaf 9.5 ook naar NZBGet, of als NZB-bestand in een map). Series worden herkend, zodat je een heel seizoen of alle seizoenen in één keer kunt versturen.
De app draait op je eigen pc en haalt de spots op met je eigen Usenet-account; er is geen server of website nodig.

![Spotvervanger met voorbeeldspots](docs/schermafbeelding.png)

## Wat heb je nodig

- Een Windows-pc, een Linux-pc of server (vanaf 10.0, x64 en ARM64) of een Mac (vanaf 10.0, Apple Silicon en
  Intel), zie [Linux en macOS](#linux-en-macos). Of Docker (vanaf 9.4, AMD64 en ARM64: een NAS, Raspberry Pi of
  server), zie [Spotvervanger in Docker](docs/docker.md).
- Een Usenet-abonnement, bijvoorbeeld bij Eweka, en een downloadprogramma: [SABnzbd](https://sabnzbd.org/), of
  vanaf 9.5 [NZBGet](https://nzbget.com/) of een programma dat een map met NZB-bestanden in de gaten houdt (zoals
  NewsLeecher, Newsbin Pro, GrabIt of Download Station), zie [Downloadprogramma kiezen](#downloadprogramma-kiezen).
- Python hoef je niet te installeren: dat zit in de zip en in de pakketten voor Linux en macOS.

## Installeren en starten (Windows)

1. Download onder **Releases** (rechts op deze pagina) de nieuwste `Spotvervanger-...-windows.zip` en pak hem uit,
   bijvoorbeeld in `Documenten`. Je krijgt dan een map `Spotvervanger-...` met daarin `start.bat`.
2. Dubbelklik op **`start.bat`**. Er hoeft niets geïnstalleerd te worden: Python en de benodigde pakketten
   zitten in de map `app`. Zie je *Windows heeft uw pc beschermd*, klik dan op *Meer informatie* en
   *Toch uitvoeren*.
3. Je browser opent `http://127.0.0.1:8765` (zet die in je favorieten; dat is op Windows sneller dan `localhost`).
4. Klik op **Instellingen** en vul in:
   - **Usenet-server**: kies je provider in de lijst, bijvoorbeeld Eweka, en vul je gebruikersnaam en wachtwoord in.
     Staat je provider er niet bij, kies dan *Anders…* en vul de server zelf in (meestal poort `563` met SSL aan).
     Klik op *Test verbinding*.
   - **SABnzbd** (vanaf 9.5 onder *Downloadprogramma*): adres `http://localhost:8080` (of de poort die jij
     gebruikt) en de API-key (SABnzbd → Config → General → API Key). Klik op *Test SABnzbd*; je ziet dan ook je
     SAB-categorieën. Vul bij *Categorie films/series* de namen in zoals ze in SABnzbd heten; vanaf 10.0 kan dat
     ook voor boeken, muziek, spellen, applicaties en erotiek (zie
     [Een eigen categorie of submap per soort spot](#een-eigen-categorie-of-submap-per-soort-spot)).
     Heb je nog geen downloadprogramma? Vanaf 10.0 kies je onder Windows *Ingebouwde SABnzbd*: Spotvervanger haalt
     SABnzbd dan zelf voor je op en stelt hem in. Gebruik je NZBGet of een ander programma? Zie
     [Downloadprogramma kiezen](#downloadprogramma-kiezen).
5. Klik op **Vernieuwen**. Hij haalt eerst de nieuwste spots op en vult daarna op de achtergrond de hele
   geschiedenis aan (ruim 2 miljoen spots, reken op 5 tot 15 minuten). Je kunt de app intussen gewoon gebruiken;
   bovenin zie je hoe ver hij is. Stopt hij halverwege, dan gaat hij de volgende keer verder waar hij was.
   Daarna haalt hij bij elke start meteen de nieuwe spots op, en elk half uur zolang hij draait.
   Wil je minder geschiedenis, zet dan bij Instellingen het aantal dagen.

Liever zonder de meegeleverde Python? Download dan via de groene knop **Code** → **Download ZIP** alleen de
broncode en installeer Python 3.10 of nieuwer van [python.org](https://www.python.org/downloads/).
`start.bat` maakt de eerste keer dan zelf een omgeving met de benodigde pakketten (ongeveer een minuut).

Eerst even rondkijken zonder iets in te stellen? Dubbelklik op **`start-demo.bat`**
(verzonnen voorbeeldspots op poort 8766, er wordt niets echt naar SABnzbd gestuurd).

Lukt iets niet, of zie je alleen een zwart venster? Kijk bij de [veelgestelde vragen](#veelgestelde-vragen).

## Veelgestelde vragen

Alle vragen en antwoorden staan in [FAQ.md](FAQ.md). De meest gestelde:

- [Welke zip moet ik downloaden?](FAQ.md#welke-zip-moet-ik-downloaden)
- [Ik zie alleen een zwart venster](FAQ.md#ik-zie-alleen-een-zwart-venster)
- [Moet ik Python installeren?](FAQ.md#moet-ik-python-installeren)
- [Waar vind ik de API-key van SABnzbd?](FAQ.md#waar-vind-ik-de-api-key-van-sabnzbd)
- [Kan ik de SABnzbd van Spotnet 3 gebruiken?](FAQ.md#kan-ik-de-sabnzbd-van-spotnet-3-gebruiken)
- [Werkt het met NZBGet of een ander downloadprogramma?](FAQ.md#werkt-het-met-nzbget-of-een-ander-downloadprogramma)
- [Docker geeft een fout over rechten op de map data](FAQ.md#docker-geeft-een-fout-over-rechten-op-de-map-data)
- [Hoe werk ik bij naar een nieuwe versie?](FAQ.md#hoe-werk-ik-bij-naar-een-nieuwe-versie)

## Wat kan het

- **Eén klik**: de knop **⬇ SAB** op iedere regel stuurt de NZB direct naar SABnzbd. Openklikken is niet meer nodig.
  Met NZBGet heet de knop **⬇ NZBGet**, met een map **⬇ Opslaan** (vanaf 9.5, zie
  [Downloadprogramma kiezen](#downloadprogramma-kiezen)).
- **Bulk**: vink regels aan (Shift-klik selecteert een reeks) en klik op *Verstuur naar SABnzbd*.
- **Varianten samengevoegd**: alle versies van dezelfde film of aflevering staan op één regel; de versie
  die het best bij je voorkeur past (standaard 2160p, NL-ondertitels) staat bovenaan. Klik op
  *andere versies* om ze allemaal te zien.
- **Series per seizoen**: per serie zie je welke afleveringen er zijn (en welke ontbreken).
  *Seizoen naar SAB* stuurt de beste versie van iedere aflevering, of een seizoenpakket als dat
  minstens zo goed is. *Alles naar SABnzbd* doet dat voor S01 t/m de laatste.
- **Slimme suggestie**: stuur je één aflevering, dan vraagt hij of je de rest van het seizoen of alle seizoenen wilt.
- **Geen dubbele downloads**: wat je al verstuurd hebt krijgt een vinkje, en wordt bij een seizoen overgeslagen.
- **Filters**: periode, minimale kwaliteit, alleen NL-ondertitels, verberg wat je al hebt.
  Zoeken met `-woord` sluit iets uit (bijv. `-cam`). Druk op `/` om te zoeken.
- **Mijn filters** (vanaf 9.4): eigen filters met een naam en pictogram, op categorie, genre, formaat, taal, zoekwoorden, afzender, spotter-ID en grootte, met het aantal nieuwe spots erbij. Sorteren op een kolom en verder laden onderaan de lijst. Vanaf 9.6 zet je filters
  in mappen (📁 naast *Mijn filters*), en neem je je filters over uit Spotweb (*Download your filters*) of Spotnet
  (`filters.xml` in `C:\ProgramData\Spotnet`) met *Importeren* bij Instellingen → *Mijn filters*. Je ziet eerst wat
  er overkomt en kiest zelf welke filters je toevoegt.
- **Zoeken in omschrijvingen** (vanaf 9.4, standaard uit): zet het aan bij Instellingen → *Zoeken in
  omschrijvingen* en kies hoe ver terug (30 dagen tot alles, standaard 90 dagen). De app haalt dan op de achtergrond
  de omschrijvingen op, nieuwste eerst, via eigen verbindingen met je Usenet-server (standaard 2), en zet ze in een
  aparte zoekdatabase. Het gewone ophalen van spots en downloads in SABnzbd gaan altijd voor. In de zoekbalk staat
  dan het vinkje *Ook zoeken in omschrijvingen*; zonder dat vinkje zoekt hij zoals altijd op titel, afzender en tag,
  en net zo snel. Accenten maken niet uit (*cafe* vindt *café*), en met een sterretje zoek je op het begin van een
  woord (`seizoen*` vindt ook *seizoenen*). Bij Instellingen zie je de voortgang, kun je pauzeren (blijft na een
  herstart gepauzeerd) en kun je de zoekdatabase wissen. Afbeeldingen en NZB's worden niet opgehaald.
- **Wachtrij**: rechtsboven zie je hoeveel er in SABnzbd (of NZBGet) staat en hoe snel het gaat.
- **Nieuw is dikgedrukt**: spots die erbij kwamen sinds je het programma de vorige keer open had, staan
  vetgedrukt (net als in Spotnet). Laat je het programma openstaan, dan komen er elk half uur nieuwe
  vetgedrukte spots bij en blijft alles vet tot je het programma afsluit en opnieuw start.
  Links zie je per categorie hoeveel er nieuw zijn (`+12`), en met *Alleen nieuwe spots* zie je alleen die.
  Ook in *Series per seizoen* staan series en afleveringen met iets nieuws vetgedrukt.
  Liever bij elke klik op *Vernieuwen* opnieuw beginnen? Vink dan bij Instellingen → *Ophalen en weergave*
  *Nieuw-markeringen wissen bij Vernieuwen* aan (vanaf 9.5, standaard uit): wat al nieuw was, is dan niet meer
  vetgedrukt, en alleen wat bij dat Vernieuwen binnenkomt, is nieuw.
- **Afbeelding**: klik op een titel en je ziet de afbeelding en de beschrijving. Bij Instellingen → *Afbeeldingen
  bij spots* kies je alle afbeeldingen, alleen die van Usenet (standaard) of geen. Een plaatje op een andere website
  haalt je browser daar zelf op, en die website ziet dan je IP-adres en welke spot je opent. Laadt de app zo'n
  plaatje niet, dan zie je de naam van de website met een link om het toch te bekijken.
- **Reacties op verzoek**: in een geopende spot klik je op *Reacties ophalen*; hij zoekt dan alleen de reacties
  op die ene spot (met waardering). Daarna staan ze bewaard en zie je op de regel 💬 met het aantal.
  Later kun je op *Opnieuw ophalen* klikken voor nieuwe reacties. De app zoekt in de eerste maand na de spot,
  en bij een oudere spot ook in de laatste 30 dagen, zodat een nieuwe reactie (zoals je eigen) erbij komt.
  Bij Instellingen wist *Opgeslagen reacties wissen* ze allemaal. Smileys uit Spotnet, zoals `[img=klappen]`,
  zie je als emoji, en citaten (ook een citaat in een citaat) als citaat.
- **Zelf reageren**: onder de reacties van een geopende spot typ je je reactie en je naam, en klik je op
  *Plaatsen* (of Ctrl+Enter). Je reactie staat dan net als een reactie uit Spotnet in de nieuwsgroep, en is
  in Spotnet, Spotweb en Spotvervanger te lezen. Met *Beantwoorden* en *Citeren* bij een reactie zet je
  `@naam: ` of het citaat in je reactie, op dezelfde manier als Spotnet Modern (`[quote="naam"]…[/quote]`,
  met `[br]` voor een nieuwe regel). Een reactie is hooguit 900 tekens. Let op: een reactie is openbaar en kan
  niet meer worden verwijderd. Je reacties worden ondertekend met een eigen sleutel, die de app de eerste keer
  maakt en in `data/spots.db` bewaart; neem je de map `data` mee naar een nieuwe versie, dan blijf je dezelfde
  schrijver.
  Bij Eweka gaat plaatsen via `post.eweka.nl`; dat regelt de app zelf. Heeft een andere provider daar een aparte
  server voor, vul die dan in bij Instellingen onder *Reacties*.
  Spotnet 3.0 verbergt standaard reacties van programma's die het niet herkent. Daarom krijgen je reacties
  (vanaf 9.4) de programmakop die Spotnet herkent (`X-Newsreader: Spotnet 3.0`), met in `User-Agent` dat ze uit
  Spotvervanger komen. Uit te zetten bij Instellingen onder *Reacties* (*Mijn reacties zichtbaar maken in Spotnet 3.0*).
- **Erotiek**: standaard niet onder *Alles*, alleen onder de categorie Erotiek. Bij Instellingen kun je erotiek
  ook helemaal verbergen (dan verdwijnt ook de categorie links, en zoeken vindt het niet meer).
- **Afzender blokkeren**: klik op 🚫 bij de naam van de afzender (of op *Blokkeren* in een geopende spot). Al zijn
  spots verdwijnen dan overal: lijst, zoeken, tellers en series, ook spots die hij later nog plaatst. Mis geklikt?
  Kies *Ongedaan maken* in de melding. Bij Instellingen → *Afzenders* staat de lijst, met *Verwijderen* om iemand
  terug te halen. Blokkeren gaat op naam (hoofdletters maken niet uit).
- **Spotter-ID en spotter blokkeren** (vanaf 9.4): in een geopende spot staat het spotter-ID, met ✓ als de
  handtekening klopt (de spot komt dan echt van de eigenaar van die sleutel) of een waarschuwing als die niet klopt.
  Met *Blokkeren* naast het spotter-ID verberg je al zijn spots, ook als hij een andere afzendernaam gebruikt. Voor
  spots die er al stonden, vult de app het spotter-ID één keer op de achtergrond aan (Instellingen → *Spotteridentiteit
  van oudere spots*, uit te zetten en te pauzeren).
- **Black- en whitelists** (vanaf 10.1): Spotvervanger gebruikt de blacklist en de whitelist die Spotnet ook gebruikt.
  Spots van spotters op de blacklist zie je niet; bij spotters op de whitelist staat in een geopende spot *vertrouwde
  spotter*. Bij Instellingen → *Black- en whitelists* zet je elke lijst apart aan of uit, zie je hoeveel spots hij
  verbergt en voeg je andere lijsten toe. Er wordt niets gewist: zet je een lijst uit, dan staan de spots er meteen weer.
  Wat je zelf kiest gaat altijd voor: met *Vertrouwen* naast het spotter-ID blijven zijn spots zichtbaar, ook als hij op
  een blacklist staat. De twee lijsten van Spotnet staan standaard aan. De app haalt ze één keer per dag op bij
  `spotlist.store` en stuurt niets over jou mee; lukt dat niet, dan blijft de vorige versie gelden.
- **Nieuwe afzenders verbergen**: een vinkje bij Instellingen → *Afzenders*, standaard uit. Spam komt meestal van
  wegwerpnamen; met het vinkje aan verdwijnen spots van afzenders met minder dan 10 spots of die korter dan een
  maand actief zijn. Zodra iemand dat niet meer is, komen zijn spots vanzelf terug.
- **Ingetrokken spots**: vervangt een spotter zijn spot, of haalt een moderator van Spotnet spam weg, dan plaatst
  die een intrekbericht (een bericht dat met *DISPOSE* begint). De app verbergt dan de oude spot en toont het
  intrekbericht zelf niet, net als Spotweb en Spotnet. Alleen als de handtekening klopt: van de
  moderator, of van de spotter zelf (dezelfde sleutel als de spot, binnen 5 dagen); zo kan niet iedereen spots laten
  verdwijnen. Het aantal staat bij Instellingen → *Afzenders*. Kom je van een versie van voor 9.0, dan ruimt de app
  de intrekberichten die al in je database staan één keer op de achtergrond op.
- **Geschiedenis wissen**: bij *Verstuurd* wis je de lijst van wat je naar SABnzbd hebt gestuurd: alles, of één
  categorie (bijvoorbeeld alleen series). De bewaarde NZB-bestanden gaan mee. Daarna weet de app niet meer wat je
  verstuurde: geen vinkje meer, en iets kan opnieuw worden verstuurd. De geschiedenis in SABnzbd zelf wis je in SABnzbd.
- **Zelf een spot plaatsen**: bij *Mijn spots* klik je op *Spot plaatsen…*. Je kiest de soort (film, serie, boek,
  erotiek, muziek, spel of applicatie), vult titel, beschrijving en eventueel tag en website in, kiest formaat,
  bron, taal en genre, en voegt een afbeelding (JPG, PNG of GIF, hooguit 1 MB) en een NZB-bestand toe. De app
  plaatst eerst de afbeelding en de NZB in `alt.binaries.ftd` en daarna de spot in `free.pt`, via je eigen
  Usenet-server en ondertekend met dezelfde eigen sleutel als je reacties. De spot is daarna te zien in Spotnet,
  Spotweb en Spotvervanger. Een spot is openbaar: plaats alleen wat je zelf mag delen.
- **Eigen spot intrekken**: bij *Mijn spots* staat *Intrekken* bij elke spot die je met de app hebt geplaatst, tot
  5 dagen na het plaatsen. De app plaatst dan een ondertekend intrekbericht (*DISPOSE*); Spotvervanger, Spotweb en
  Spotnet verbergen de spot dan. Het oude Spotnet 1.8 doet dat pas als je het opnieuw start.
- **Snelkoppeling op het bureaublad** (Windows): bij Instellingen → *Windows-integratie* maak je met één klik een
  snelkoppeling met het pictogram van Spotvervanger. Die start `start.bat` met het venster geminimaliseerd, en blijft
  werken na bijwerken. Dit kan alleen op de pc zelf.
- **Pictogram in het systeemvak** (Windows, vanaf 9.4, standaard uit): bij Instellingen → *Windows-integratie*.
  Spotvervanger draait dan zonder zwart venster, met een pictogram rechtsonder bij de klok (dubbelklikken opent de
  app, rechtsklikken geeft *Openen* en *Afsluiten*). Bij het starten is het venster er even; gaat er iets mis, dan
  blijft het open met de foutmelding. Meldingen staan in `data\logs\spotvervanger.log`. Daar kun je ook
  *Automatisch starten bij het aanmelden in Windows* aanzetten (zonder browservenster).
- **Nederlands of Engels**: de app volgt de taal van je browser (een browser in een andere taal krijgt Engels).
  Bij Instellingen → *Taal / Language* kun je een vaste taal kiezen. Zelf een taal toevoegen kan ook,
  zie [Een taal toevoegen](#een-taal-toevoegen).
- **Licht of donker** (vanaf 9.4): standaard volgt de app Windows of je telefoon. Bij Instellingen → *Ophalen en
  weergave* → *Thema* kies je ook *Altijd licht* of *Altijd donker*.

## Downloadprogramma kiezen

Vanaf 9.5 kies je bij Instellingen → *Downloadprogramma* → *Spots versturen naar* waar je spots heen gaan. De
knoppen en meldingen volgen je keuze: **⬇ SAB**, **⬇ NZBGet** of **⬇ Opslaan**.

- **SABnzbd** (standaard): zoals altijd, met het adres en de API-key van SABnzbd. Wie al SABnzbd gebruikt, hoeft
  niets te veranderen.
- **Ingebouwde SABnzbd** (vanaf 10.0, alleen onder Windows): voor wie nog geen downloadprogramma heeft. Klik op
  *SABnzbd ophalen en instellen*: Spotvervanger haalt de officiële SABnzbd voor Windows op (ruim 40 MB, van het
  SABnzbd-team op GitHub), stelt hem in met je Usenet-gegevens, en start en stopt hem samen met Spotvervanger. Je
  hoeft zelf niets te installeren en geen adres of API-key in te vullen. Je downloads komen in
  `Downloads\Spotvervanger\complete`. Openen, starten, stoppen en bijwerken doe je vanaf 10.1 bovenaan het scherm
  *Downloads*. Zie [Hoe werkt de ingebouwde SABnzbd?](FAQ.md#hoe-werkt-de-ingebouwde-sabnzbd)
- **NZBGet**: vul het adres in (meestal `http://localhost:6789`) en de gebruikersnaam en het wachtwoord waarmee je
  NZBGet opent (NZBGet → Settings → SECURITY: *ControlUsername* en *ControlPassword*). Klik op *Test NZBGet*; je
  ziet dan ook je categorieën. Vul bij *Categorie films/series* de namen in zoals ze in NZBGet heten. De wachtrij
  van NZBGet staat rechtsboven, net als bij SABnzbd.
- **NZB opslaan in een map**: voor elk ander downloadprogramma dat een map in de gaten houdt, zoals NewsLeecher,
  Newsbin Pro, GrabIt of Download Station op een Synology-NAS. Vul de volledige map in (bijvoorbeeld
  `C:\Downloads\NZB`) en stel in je downloadprogramma dezelfde map in als de map die het in de gaten houdt (*watch
  folder*). Spotvervanger zet elke NZB daar neer als `<titel>.nzb`, als je wilt in een aparte submap voor films en
  voor series. Een bestand dat er al staat wordt nooit overschreven. De map moet al bestaan; met *Test map* zie je
  of Spotvervanger erin kan schrijven. Een wachtrij is er bij deze keuze niet: die zie je in je downloadprogramma.

### Een eigen categorie of submap per soort spot

Bij elk downloadprogramma vul je in onder welke categorie films, series en al het overige binnenkomen (bij *NZB
opslaan in een map*: in welke submap). Vanaf 10.0 kan dat voor elke soort spot: klap *Meer categorieën* (of *Meer
submappen*) open voor boeken, muziek, spellen, applicaties en erotiek. Wat je leeg laat, doet wat het altijd deed:
die spots gaan naar *Categorie overig*, en bij de map zonder submap.

- **SABnzbd**: vul de namen in zoals de categorieën in SABnzbd heten (hoofdletters maken niet uit). Een naam die
  SABnzbd niet kent, slaat SABnzbd over: de download komt dan zonder categorie binnen. *Test SABnzbd* zegt welke van
  je ingevulde namen SABnzbd niet kent. Een categorie maak je in SABnzbd bij Config → Categories; daar kies je ook
  de map.
- **Ingebouwde SABnzbd**: een categorie die hij nog niet kent, maakt Spotvervanger voor je aan, met een eigen map
  onder `Downloads\Spotvervanger\complete` (vul je *Muziek* in, dan komt muziek in
  `Downloads\Spotvervanger\complete\Muziek`). Een categorie die er al is, blijft zoals hij is, ook als je de map
  daarna zelf in SABnzbd verandert.
- **NZBGet**: neemt elke naam aan. Staat de categorie niet in NZBGet zelf, dan komt de download in een map met die
  naam onder je downloadmap (zo staat NZBGet standaard ingesteld).
- **NZB opslaan in een map**: de submap wordt aangemaakt als hij er nog niet is.

Het wachtwoord van NZBGet wordt net zo bewaard als de API-key van SABnzbd: het staat alleen in je eigen database,
gaat niet mee in een export en staat nooit in een foutmelding. Verander je het adres, dan vul je het opnieuw in.
In Docker: zie [NZBGet](docs/docker.md#nzbget) en [NZB opslaan in een map](docs/docker.md#nzb-opslaan-in-een-map).

## Sonarr, Radarr en Prowlarr (Newznab)

Vanaf 9.6 kan Spotvervanger zich gedragen als een Newznab-indexer. Programma's als Sonarr, Radarr, Lidarr, Prowlarr
en NZBHydra2 zoeken dan in je spots en halen de NZB op via Spotvervanger. Zet bij Instellingen → *Newznab-API* het
vinkje *Newznab-API aanzetten* aan; je ziet dan de URL, het API-pad (`/api`) en een API-key. Voeg in Sonarr of
Radarr een indexer *Newznab* (Custom) toe en vul die drie in. Draait Sonarr op een andere computer, gebruik dan het IP-adres van deze
pc en zet *Ook bereikbaar vanaf telefoon en laptop* aan (zie hieronder).

- De API-key is de enige toegang: zonder (geldige) key geeft de API niets. Met *Nieuwe API-key maken* werkt de oude
  meteen niet meer. De key gaat niet mee in een export van de database.
- Ingetrokken spots, geblokkeerde afzenders en spotters, en erotiek als je die helemaal verbergt, komen nooit in de
  resultaten.
- *Ook zoeken op ID* (standaard uit): Sonarr en Radarr zoeken vaak op een ID (TVDB, TVMaze, IMDb). Spotnet kent
  geen ID's, dus Spotvervanger zoekt dan de titel op bij TVMaze (series) of IMDb (films) en zoekt daarop. Alleen
  het ID gaat naar buiten, en het antwoord wordt een dag onthouden. Staat dit uit, dan zoeken Sonarr en Radarr
  gewoon op titel.

## Vanaf telefoon of laptop

Standaard is de app alleen op je eigen pc bereikbaar. Zet bij Instellingen → *Beveiliging* *Ook bereikbaar vanaf
telefoon en laptop in je netwerk* aan en start Spotvervanger opnieuw (vanaf 9.4; dat geldt dan bij elke start, ook
met het pictogram in het systeemvak). Starten met `start.bat --host 0.0.0.0` kan ook en gaat voor die instelling.
Open daarna `http://<ip-van-je-pc>:8765` om hem ook op je telefoon of laptop te gebruiken. Op een telefoon (vanaf 9.4) zit het
menu met categorieën achter de knop ☰ linksboven en staat het zoekveld over de hele breedte.

**Wachtwoord** (vanaf 9.4). Op de pc zelf (`127.0.0.1`) blijft alles zoals het was: geen wachtwoord. Via het
netwerk vraagt de app standaard wel om een wachtwoord. Stel dat in op de pc zelf, bij Instellingen → *Beveiliging*;
zolang er geen wachtwoord is, krijgen telefoon en laptop alleen te zien dat dat nog moet. Daarna log je op je
telefoon één keer in en blijf je 30 dagen ingelogd (of korter: kies bij *Automatisch uitloggen* na hoe lang niet
gebruikt). Bij *Beveiliging* kun je ook:
- het wachtwoord ook op de pc zelf laten vragen (zet dit aan als je een reverse proxy op dezelfde pc gebruikt);
- **Overal uitloggen**, bijvoorbeeld nadat je op het apparaat van iemand anders bent ingelogd;
- het wachtwoord via het netwerk uitzetten. Dat kan alleen na een waarschuwing, want dan kan iedereen in je netwerk
  alles wat jij kunt, ook reacties en spots plaatsen onder jouw naam. Nooit doen als de app vanaf internet bereikbaar is.

Het wachtwoord wordt bewaard als Argon2id-hash in `data/auth.db`, nooit zelf. Te vaak een verkeerd wachtwoord: na 5
pogingen moet dat apparaat even wachten (1 minuut, dan 2, 4, ... tot een uur). Wachtwoord vergeten? Op de pc zelf
stel je bij *Beveiliging* een nieuw in zonder het oude (als daar geen wachtwoord gevraagd wordt). Anders: start op
de pc één keer `start.bat --reset-password` (of stel er meteen een nieuw in met `start.bat --set-password`).

**HTTPS** (vanaf 9.4, standaard uit). Zonder HTTPS gaat het wachtwoord onversleuteld door je thuisnetwerk. Zet bij
*Beveiliging* het vinkje *HTTPS gebruiken* aan en start de app opnieuw. De app maakt dan zelf een certificaat (in
`data\https`). Je browser kent de maker daarvan niet en waarschuwt de eerste keer; vergelijk dan de vingerafdruk
(SHA-256) die bij *Beveiliging* staat en ga verder. Ook op de pc zelf open je de app dan via
`https://127.0.0.1:8765`; typ je toch `http://` (of heb je een oude bladwijzer), dan stuurt de app je vanzelf door
naar `https://`. Heb je een eigen certificaat, zet het dan als `cert.pem` met de sleutel `key.pem` in
`data\https`; de app laat dat staan. Een reverse proxy met een eigen certificaat (Caddy, nginx, Nginx Proxy Manager)
kan ook: laat de app dan gewoon HTTP gebruiken, en laat de proxy `X-Forwarded-For` meesturen (Caddy en Nginx Proxy
Manager doen dat vanzelf, bij nginx met `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`). Zet voor
de zekerheid ook *Ook op deze pc om het wachtwoord vragen* aan. Gaat er met HTTPS iets mis, start dan één keer met
`start.bat --no-https`.

De app neemt alleen verzoeken aan via een IP-adres, `localhost` of de naam van je pc, en weigert opdrachten die
van een andere website komen (ook met een CSRF-token). Zo kan een website die je bezoekt de app niet stiekem bedienen
of je instellingen uitlezen. Open je hem via een andere naam (bijvoorbeeld achter een reverse proxy), start dan met
`--allow-host die-naam`. De bureaubladsnelkoppeling maken kan alleen op de pc zelf. Bijwerken kan vanaf 9.6 ook vanaf
je telefoon of een andere pc, maar alleen als je daar met een wachtwoord bent ingelogd; teruggaan naar de vorige
versie kan alleen op de pc zelf.

## Snelheid

De app is getest met 2,2 miljoen spots en 3 miljoen reacties: de lijst en het series-overzicht openen in ongeveer
0,01 seconde, zoeken op een woord duurt meestal 0,01 tot 0,15 seconde. Het ophalen draait in een apart proces, zodat de
interface ook tijdens het binnenhalen even snel blijft. De database wordt ruim 1 GB.
Reacties ophalen bij een spot kost een paar steekproeven en één zoekopdracht op de server, meestal 1 tot 3 seconden.

*Zoeken in omschrijvingen* (vanaf 9.4) is getest met 2,5 miljoen spots en testteksten van gemiddeld 100 woorden.
De zoekdatabase werd zo'n 50 MB per 100.000 spots: 200 MB voor de 412.000 spots van de laatste 90 dagen in de test,
1,2 GB voor alles. Hoe groot hij bij jou is, zie je bij Instellingen. Zoeken op hele woorden duurt ook met alles 0,01
tot 0,03 seconde; met een sterretje (`seizoen*`) 0,1 tot 0,5 seconde, bij een heel kort begin (`ka*`) tot
1,5 seconde. Vullen ging tegen een testserver op dezelfde pc met zo'n 1.350 spots per seconde (alles in een half uur)
en kostte ongeveer een vijfde van één processorkern; via internet hangt het af van je provider en je verbinding.
Het gewone zoeken bleef even snel, ook tijdens het vullen.
Echte cijfers van een gebruiker met Eweka (*Alles*, 8 verbindingen): zo'n 200 spots per seconde (25 per verbinding;
meer verbindingen is sneller), 2,3 miljoen spots in ongeveer 3 uur. Echte omschrijvingen zijn langer dan de
testteksten: zo'n 95 MB per 100.000 spots, voor alles dus rond de 2 GB.

## Bijwerken naar een nieuwe versie

Vanaf versie 9.0 werkt Spotvervanger zichzelf bij. Is er een nieuwe versie, dan staat dat rechtsboven in de app,
waar normaal het versienummer staat. Klik erop en dan op **Nu bijwerken**: de app downloadt de nieuwe versie van
GitHub, controleert de handtekening en of het bestand klopt (SHA-256), probeert hem uit en start zichzelf opnieuw.
De pagina laadt daarna vanzelf opnieuw. Je instellingen en spots blijven gewoon staan. Bijwerken kan op de pc
zelf, en vanaf 9.6 ook vanaf je telefoon of een andere pc als je daar met een wachtwoord bent ingelogd (zie
[Vanaf telefoon of laptop](#vanaf-telefoon-of-laptop)). Na het bijwerken laadt de pagina daar ook vanzelf opnieuw;
je blijft ingelogd.

- Vanaf 9.0b4 is elke versie ondertekend. De app installeert niets als de handtekening ontbreekt of niet klopt;
  zo kan iemand die een bestand op GitHub weet te vervangen, je geen andere app laten installeren. Zie
  [SECURITY.md](SECURITY.md).
- Werkt de nieuwe versie niet goed? Klik op het versienummer en dan op **Terug naar ...**: de vorige versie blijft
  bewaard. Start een nieuwe versie helemaal niet op, dan gaat de app vanzelf terug naar de vorige.
- Controleren gebeurt bij het opstarten en daarna elke dag. De app vraagt dan bij GitHub de lijst met versies op;
  je instellingen en gegevens gaan niet mee. Uitzetten kan bij **Instellingen → Updates**. Daar zet je ook
  **bètaversies** aan: die krijg je dan eerder, maar ze zijn minder getest. Gebruik je al een bètaversie, dan krijg
  je ook de volgende bèta.
- Elke versie staat in een eigen map onder `app`, met zijn eigen Python; `app\current.txt` zegt welke versie
  `start.bat` start. Een aanpassing in je eigen `start.bat` blijft bij bijwerken staan.
- Vanaf 10.0 werkt dit onder Linux en macOS net zo, met het pakket van Releases (`start.sh` in plaats van
  `start.bat`). De app kiest zelf het pakket voor jouw soort computer; elk pakket heeft een eigen ondertekend
  manifest.
- Wordt de database bij een nieuwe versie omgebouwd, dan maakt de app eerst een reservekopie in `data\backup`.
- Vanaf 9.1: lost een nieuwe versie een belangrijk beveiligingsprobleem op, dan krijg je een melding midden in beeld,
  met *Nu bijwerken* en *Later herinneren* (dan na 24 uur opnieuw). Bij een grote nieuwe versie (zoals 10.0) krijg je
  één keer een melding over wat er nieuw is. Er wordt nooit iets gedwongen geïnstalleerd, en deze meldingen komen
  alleen bij gewone versies, nooit bij een bèta.

### Van een versie van voor 9.0

Een oudere versie kan zichzelf nog niet bijwerken, dus dat doe je één keer met de hand. Je instellingen (ook je
Usenet- en SABnzbd-gegevens), geschiedenis en spots staan in de map `data`, naast `start.bat`. Die neem je mee naar
de nieuwe versie, dus opnieuw instellen is niet nodig.

1. Sluit het zwarte venster van de draaiende app.
2. Download onder **Releases** de nieuwe zip en pak hem uit. Je krijgt een nieuwe map, bijvoorbeeld `Spotvervanger-9.0`.
3. Kopieer de map `data` uit je oude map naar de nieuwe map, naast `start.bat`. Met de hele geschiedenis is die
   ruim 1 GB; het kopiëren duurt dan even.
4. Dubbelklik op `start.bat` in de nieuwe map. Een oudere database wordt bij het opstarten vanzelf omgezet (dat kan
   de eerste keer tien tot twintig seconden duren, in het zwarte venster staat dan *Database bijwerken*).

Werkt alles, dan kun je de oude map weggooien. Gebruik je de broncode met je eigen Python, dan maakt `start.bat`
in de nieuwe map de eerste keer zelf weer een `.venv` aan (ongeveer een minuut).

## Naar een ander apparaat overzetten

Vanaf 9.4 neem je je spotdatabase mee naar een andere pc of naar Docker ([uitleg](docs/docker.md#overzetten-van-windows-naar-docker)), zodat je daar niet de hele
geschiedenis opnieuw hoeft op te halen. Of alleen je spotteridentiteit: dan reageer en spot je op het andere
apparaat onder dezelfde naam en met hetzelfde spotter-ID. Je vindt het bij Instellingen → *Overzetten naar een
ander apparaat*. Dat kan op de pc zelf, of via het netwerk na inloggen.

- **Database exporteren** maakt een zip met je spots, ingetrokken spots (die blijven verborgen en worden niet
  gewist), geblokkeerde afzenders, opgehaalde reacties, je voorkeuren en je downloadgeschiedenis (uit te vinken).
  Je Usenet- en SABnzbd-gegevens en het wachtwoord van de app gaan nooit mee. Vink je *Ook mijn spotteridentiteit
  meenemen* aan, dan gaat je sleutel versleuteld mee, met een wachtwoord dat je zelf kiest. Klik daarna op
  *Downloaden* en zet het bestand op het andere apparaat.
- **Database importeren**: kies het bestand en laat het controleren. De app kijkt of het een export van
  Spotvervanger is, van welke versie, of er niets aan veranderd is (SHA-256) en of de database in orde is, en laat
  zien wat erin zit. Daarna vervangt hij de spotdatabase en start hij zichzelf opnieuw. Wat bij het apparaat hoort,
  blijft: je Usenet- en SABnzbd-gegevens, het wachtwoord van de app, de zoekdatabase voor omschrijvingen en je
  spotteridentiteit (tenzij je die uit het bestand kiest). Wil je de huidige database bewaren, vink dan *Eerst een
  reservekopie* aan; die komt in `data\backup`. Is op dit apparaat nog niets ingesteld, dan kun je aanvinken dat de
  app ook de Usenet-server uit het bestand instelt (zonder gebruikersnaam en wachtwoord); het ophalen sluit dan aan
  op de geïmporteerde spots. Daarna haalt hij gewoon de nieuwste spots op. Importeer alleen een exportbestand dat je
  zelf hebt gemaakt: de app neemt de spots en voorkeuren over zoals ze erin staan.
- **Spotteridentiteit exporteren** maakt een klein bestand met je spotternaam, je spotter-ID en je sleutelpaar,
  plus je eigen spots van de laatste 5 dagen (zodat je die ook op het andere apparaat kunt intrekken). Altijd
  versleuteld met een wachtwoord dat je zelf kiest. Met dat bestand en het wachtwoord kan iemand onder jouw naam
  reageren en spots plaatsen, dus bewaar het goed.
- **Spotteridentiteit importeren** controleert of de sleutels bij elkaar horen en of het spotter-ID klopt. Staat er
  al een andere identiteit op dit apparaat, dan vraagt de app eerst of je die wilt vervangen (exporteer hem eerst
  als je hem wilt houden). Een spot die je met de oude identiteit hebt geplaatst, kun je daarna alleen nog intrekken
  op een apparaat met die oude identiteit.

Met de hele geschiedenis (2,5 miljoen spots) wordt de zip zo'n 290 MB, en duren exporteren en importeren elk een
paar minuten.

## Bestanden

- `data/spots.db`: database met spots, instellingen (ook je wachtwoorden, alleen lokaal), geschiedenis en de sleutel
  waarmee je reacties en spots worden ondertekend (zonder die sleutel kun je een eigen spot niet meer intrekken).
  Verwijder je dit bestand, dan begint hij opnieuw (instellingen moet je dan ook opnieuw invullen).
- `data/nzb-cache/`: opgehaalde NZB's.
- `data/image-cache/`: afbeeldingen van spots die je hebt geopend.
- `data/descriptions.db`: de zoekdatabase voor *Zoeken in omschrijvingen* (alleen als je dat aanzet). Los te wissen
  bij Instellingen; de spots zelf staan in `spots.db` en blijven gewoon staan.
- `data/auth.db` (vanaf 9.4): het wachtwoord van de app (alleen als Argon2id-hash), de sessies van wie ingelogd is
  (alleen als hash) en de instellingen bij *Beveiliging*. Weggooien (met de app gesloten) wist het wachtwoord en
  logt iedereen uit.
- `data/https/` (vanaf 9.4, alleen met HTTPS aan): `cert.pem` en `key.pem`, zelfgemaakt of je eigen.
- `data/transfer/` (vanaf 9.4): je laatste database-export (na een dag opgeruimd) en tijdelijke bestanden bij
  importeren.
- `data/windows.json` (vanaf 9.4, alleen Windows): de keuze voor het pictogram in het systeemvak, alleen voor deze
  pc. `data/logs/spotvervanger.log`: de meldingen van de app als hij zonder venster draait.
- `data/backup/`: reservekopieën van de database, van vóór een nieuwe versie die hem ombouwt, of van vóór
  importeren (als je dat aanvinkt).

## Een taal toevoegen

De teksten staan in `spotapp/static/lang/`. Een taal toevoegen is één bestand: kopieer `en.json` naar de code van
de taal, bijvoorbeeld `de.json`, zet bij `_name` de naam van de taal (*Deutsch*) en vertaal de rechterkant van
elke regel. Links staat de Nederlandse tekst uit de app; die blijft zoals hij is. Laat `{plaatshouders}` en
HTML-tags als `<b>` staan. `_locale` bepaalt hoe de browser datums en getallen schrijft (bijvoorbeeld `de-DE`),
`_thousands` en `_date` doen dat voor meldingen van de server. Een regel die ontbreekt blijft Nederlands.
Start de app opnieuw: de taal staat dan bij Instellingen, en een browser in die taal krijgt hem vanzelf.
De tests controleren of elke regel nog gebruikt wordt en of de plaatshouders kloppen.

## Hoe het werkt

Spots staan op Usenet in de groep `free.pt`; titel, categorie en grootte zitten in de headers.
Pas als je iets verstuurt, haalt de app de volledige spot op, daarna de NZB uit `alt.binaries.ftd`,
pakt die uit en stuurt hem via de SABnzbd API (`mode=addfile`) door (bij NZBGet via zijn JSON-RPC-API, `append`;
bij een map als bestand). De afbeelding van een spot staat ook
in `alt.binaries.ftd` en wordt opgehaald als je de spot opent.

Reacties staan in `free.usenet` en verwijzen (References) naar hun spot. Klik je op *Reacties ophalen*, dan zoekt
de app met een paar steekproeven het stuk van die groep op van een dag voor tot 30 dagen na de spot, laat de server
daarin zoeken naar berichten die naar de spot verwijzen (XPAT, of anders XHDR/XOVER) en haalt alleen die op.
Een eigen reactie gaat naar `free.usenet`, opgemaakt zoals Spotnet het doet: ondertekend met een eigen
RSA-sleutel (384 bits, zoals Spotnet) over het message-id, met een 'hashcash' in het message-id tegen spam
(de SHA-1 ervan begint met 0000) en de tekst in ISO-8859-1.
Spotnet 3.0 herkent een programma alleen aan `X-Newsreader`: precies `Spotnet <versie>` (vanaf 1.8.4) of
`Spotlite <versie>`; reacties van andere programma's zet het standaard op de blacklist. Met de instelling
*Mijn reacties zichtbaar maken in Spotnet 3.0* (standaard aan) staat daar `Spotnet 3.0` en in `User-Agent`
`Spotvervanger <versie>`; uit staat er `X-Newsreader: Spotvervanger <versie>`. Spots houden altijd `Spotvervanger`.
Een eigen spot gaat zoals Spotweb en de nieuwere Spotnet-clients hem plaatsen: eerst de afbeelding en de
NZB (ingepakt met deflate) als losse berichten in `alt.binaries.ftd`, dan de spot in `free.pt`. De spot heeft
sleutelnummer 7 (zelf ondertekend): de From-header bevat je publieke sleutel, een handtekening over het message-id
en een over titel, categorie en afzender; de volledige spot staat als XML in de X-XML-headers, met nog een
handtekening. Intrekken is een bericht `DISPOSE <message-id> - <titel>` met sleutelnummer 2 en dezelfde sleutel.
De categorie komt uit de codes van de spot: type z3 of een erotisch genre (d23-d26, d72-d89) is erotiek,
verder z0 film, z1 serie, z2 boek.
"Nieuw" gaat op volgorde van binnenkomst op de server (artikelnummer), zodat ook een spot die wat later
binnenkomt dan zijn datum vet wordt.

## Docker (NAS, Raspberry Pi, server)

Vanaf 9.4 is er een Docker-image voor AMD64 en ARM64: `ghcr.io/rvdbee/spotvervanger`. Met
[docker/compose.yaml](docker/compose.yaml) is het `docker compose up -d`; het eerste wachtwoord stel je in met een
instellink uit het log. Alles over installeren, HTTPS, SABnzbd, bijwerken, reservekopieën en overzetten vanaf
Windows staat in [Spotvervanger in Docker](docs/docker.md). In Docker staan alle bestanden hieronder in `/data`.

## Linux en macOS

Vanaf 10.0 staat er onder **Releases** ook een pakket voor Linux (x64 en ARM64) en voor de Mac (Apple Silicon en
Intel), met Python erin. Uitpakken en starten, er hoeft niets geïnstalleerd te worden:

```sh
tar xzf Spotvervanger-10.0-linux-x64.tar.gz      # of linux-arm64, macos-arm64, macos-x64
cd Spotvervanger-10.0
./start.sh                                       # proberen met voorbeeldspots: ./start-demo.sh
```

Op een Mac kun je ook dubbelklikken op `start.command`; macOS vraagt de eerste keer om het toe te staan. De app werkt
zichzelf bij zoals onder Windows. Welk bestand je nodig hebt, de stappen voor de Mac, een server zonder scherm en
automatisch starten met systemd staan in [Spotvervanger op Linux en macOS](docs/linux-macos.md).

Vanaf de broncode kan ook, met je eigen Python 3.10 of nieuwer: `./start.sh` maakt de eerste keer zelf een omgeving
(`.venv`) met de benodigde pakketten. Met de hand:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m spotapp          # of: .venv/bin/python -m spotapp --demo --port 8766
```

## Tests

`.venv\Scripts\python -m pip install pytest` en dan `.venv\Scripts\python -m pytest`
(op Linux en macOS `.venv/bin/python`).

## Nieuwe versie uitbrengen

Verhoog het nummer in `VERSION` en zet de wijziging op `main`. GitHub Actions
([release.yml](.github/workflows/release.yml)) draait dan de tests, maakt de zip met de losse Python
van python.org uit `EMBED_PYTHON` in die workflow (een nieuwe Python: daar het versienummer en de SHA-256 van de
releasepagina op python.org invullen) en precies de pakketten uit `requirements.lock` erin, controleert die pakketten op bekende kwetsbaarheden (pip-audit),
probeert de zip op Windows uit (ook het bijwerken vanuit een vorige versie en weer terug), ondertekent hem en zet
hem onder Releases. Vanaf 10.0 maakt hij op dezelfde manier de pakketten voor Linux (x64, ARM64) en macOS (Apple
Silicon, Intel), elk op een eigen runner van die soort: met de Python van
[Python Build Standalone](https://github.com/astral-sh/python-build-standalone) uit `PBS_RELEASE` (een nieuwe
Python: daar de release en de vier SHA-256-waarden invullen, samen met `EMBED_PYTHON`), dezelfde pakketten uit
`requirements.lock`, een proefstart, alle tests met de Python uit het pakket, bijwerken en weer terug, en voor Linux
een start op een aantal distributies in een container. Elk pakket krijgt een eigen ondertekend manifest. Tegelijk
bouwt hij het Docker-image voor AMD64 en ARM64 (elk op een eigen runner van die
soort), test het als container, draait alle tests erin en zoekt bekende kwetsbaarheden (Grype); beide images komen, met een SBOM,
als bestand bij de release. Pas bij het publiceren van de release zet
[docker-publish.yml](.github/workflows/docker-publish.yml) precies die images op `ghcr.io/rvdbee/spotvervanger`,
ondertekend met cosign en met een herkomstverklaring. Een nummer met een letter, zoals `9.0b1`, wordt een bètaversie (*Pre-release*): die krijgt
alleen wie bètaversies aanzet, en op GitHub blijft de vorige gewone versie *Latest*. Staat er een bestand
`release-notes/<versie>.md` (bijvoorbeeld `release-notes/9.2b1.md`), dan komt die tekst bovenaan de release.

Lost een versie een belangrijk beveiligingsprobleem op, zet dan in `update-notice.json` bij `security_below` dat
versienummer (bijvoorbeeld `"9.1.1"`): iedereen met een oudere versie krijgt dan de melding midden in beeld, ook na
latere versies, tot je het weer leegmaakt. Bij `major` zet je een grote versie (zoals `"10.0"`) voor de eenmalige
melding over wat er nieuw is. Alleen gewone versienummers, niet nieuwer dan `VERSION`; de workflow zet ze in het
ondertekende manifest en weigert iets anders.

Ondertekenen gebeurt met de geheime sleutel in het secret `UPDATE_SIGNING_KEY`; zonder dat secret komt er geen
release. Het secret staat in de omgeving `release` (Settings → Environments → release → Environment secrets), niet
bij de repository, en die omgeving geldt alleen voor de branch `main` (Deployment branches). Zo krijgt alleen het
ondertekenen op `main` de sleutel; een pull request test hetzelfde pad met een wegwerpsleutel en kan de echte
sleutel niet lezen. De bijbehorende publieke sleutel staat in `UPDATE_KEYS` in `spotapp/update.py`. Een nieuwe sleutel nemen: zet de nieuwe publieke sleutel naast de oude in `UPDATE_KEYS` en
breng een versie uit; vervang daarna pas het secret.

## Plannen

Wat er gepland staat en welke ideeën er zijn, lees je in [ROADMAP.md](ROADMAP.md).

## Beveiliging

Een beveiligingsprobleem gevonden? Meld het zoals in [SECURITY.md](SECURITY.md) staat, niet in een openbaar issue.
Daar staat ook hoe de app je beschermt en wat bewuste keuzes zijn (zoals: op de pc zelf standaard geen wachtwoord).

## Verantwoordelijkheid

Spotvervanger host en verspreidt zelf niets. Het leest spots die al op Usenet staan en stuurt NZB's door naar je
eigen SABnzbd. Plaats je zelf een spot of reactie, dan gaat die via je eigen Usenet-provider, op jouw naam. Je bent
zelf verantwoordelijk voor wat je downloadt en deelt: download alleen wat je volgens de wet mag downloaden, en deel
alleen wat je mag delen. Spotvervanger is een los hobbyproject en niet verbonden aan Spotnet of Spotweb.

## Licentie

MIT, zie [LICENSE](LICENSE).
