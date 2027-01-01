# Spotvervanger – Roadmap

Spotvervanger is een actief ontwikkeld hobbyproject waarbij gebruiksgemak, privacy, stabiliteit en veiligheid centraal staan.

## Versie 9.0 – Stabiliteit en onderhoud
- [x] Ingebouwde updatefunctie
- [x] Digitaal ondertekende updates
- [x] Automatisch terugvallen op de vorige versie als een update niet start
- [x] Stabiele en bèta-updatekanalen

## Versie 9.1 – Eigen spots, meldingen en Windows-integratie
- [x] Optionele bureaubladsnelkoppeling met icoon (Instellingen > Windows-integratie)
- [x] Meldingen bij belangrijke beveiligingsupdates: het ondertekende updatemanifest kan aangeven dat een update een beveiligingsupdate is voor alles ouder dan een bepaalde versie. Wie een oudere versie heeft, krijgt bij het opstarten een melding midden in beeld met *Nu bijwerken* en *Later herinneren* (na 24 uur opnieuw), en een link naar de release op GitHub met uitleg en eventuele CVE's. Er wordt nooit iets gedwongen geïnstalleerd. De melding blijft ook staan als er daarna een gewone release uitkomt. Deze melding komt alleen bij stabiele releases, nooit voor bèta's (ook niet met het bètakanaal aan); bèta's zie je alleen in de gewone updatemelding rechtsboven. Alleen voor echte risico's.
- [x] Melding bij grote updates (zoals 10.0): het manifest kan een update als grote update markeren. Je krijgt dan één keer een rustige melding *Wat is er nieuw* met *Bekijk wat er nieuw is* en *Nu bijwerken*; daarna alleen de gewone updatemelding rechtsboven.
- [x] Spots plaatsen vanuit de app: een eigen spot maken en plaatsen via je eigen Usenet-server, zoals dat nu al kan met reacties.
- [x] Eigen spots weer intrekken: een spot die je zelf hebt geplaatst verwijderen. De app plaatst dan een ondertekend intrekbericht met dezelfde sleutel als de spot. Spotvervanger herkent zulke ingetrokken spots al sinds 9.0b3; volgens de Spotnet-regels kan dit tot 5 dagen na het plaatsen.
- [x] Downloadgeschiedenis opschonen: een knop die de lijst wist van spots die je naar SABnzbd hebt verstuurd, alles in één keer of per categorie (bijvoorbeeld alleen series), voor je privacy. Gevolg: de app ziet daarna niet meer wat je al hebt gedownload, dus je kunt iets dubbel downloaden. De geschiedenis in SABnzbd zelf blijft apart bestaan en wis je in SABnzbd.
- [x] Beveiligingsverbeteringen uit de CodeQL-scan (onder meer: de SABnzbd API-key komt nooit meer in een foutmelding).
- Beide meldingen gelden alleen voor stabiele releases en werken vanaf 9.1; versie 9.0 kent deze nieuwe velden in het manifest nog niet.

## Versie 9.2 – Nieuwe Python, beveiliging en snelheid
- [x] Nieuwe Python-versie met bijgewerkte componenten: Python 3.14.11 met OpenSSL 3.5.10 en Expat 2.11.0, en de nieuwste versies van de pakketten.
- [x] Beveiligingsverbeteringen naar aanleiding van een externe review ([#23](https://github.com/rvdbee/Spotvervanger/issues/23) t/m [#27](https://github.com/rvdbee/Spotvervanger/issues/27)):
  - [x] Een spot wordt altijd echt naar SABnzbd gestuurd; alleen de demo-modus slaat dat over, niet de message-id van een spot.
  - [x] Bewaarde NZB's en afbeeldingen krijgen een unieke bestandsnaam, zodat spots elkaars bestanden niet kunnen krijgen.
  - [x] Afbeeldingen alleen ophalen voor spots die in de database staan.
  - [x] Een gewone spot met een titel als "Delete iemand@... - uitleg" wordt niet meer als intrekbericht gezien.
  - [x] Grenzen aan het geheugen voor geopende spots en aan de grootte van verzoeken.
  - [x] SECURITY.md aangevuld met zwaktes die uit het Spotnet-protocol zelf komen.
- [x] SABnzbd sneller bereiken: bij `localhost` direct 127.0.0.1 gebruiken (Windows probeert eerst IPv6 en verliest daar 2 seconden per aanroep) en de verbinding hergebruiken. Een ander ingesteld adres of andere naam blijft ongewijzigd.
- [x] Sneller openen: de zoekbalk is meteen te gebruiken, taal, status en lijst worden tegelijk opgehaald, en een lange lijst wordt in stukjes getekend (eerst wat in beeld staat).

## Versie 9.4 – Zoeken in omschrijvingen, beveiliging, overzetten en Docker
9.4 is de eerste gepubliceerde versie na 9.2: eerst als bèta's [9.4b1](https://github.com/rvdbee/Spotvervanger/releases/tag/v9.4b1) en 9.4b2, daarna als [stabiele 9.4](https://github.com/rvdbee/Spotvervanger/releases/tag/v9.4). Versie 9.3 (9.3b1, 9.3b2, enzovoort) bestaat alleen uit interne testversies en wordt niet gepubliceerd; alles daaruit komt in 9.4.

De onderdelen worden los van elkaar ontwikkeld en intern getest, zodat een probleem in het ene onderdeel makkelijk te herkennen en te isoleren is. Naar aanleiding van gebruikersfeedback komt Docker vóór de native Linux-versie: 9.4 verschijnt tegelijk voor Windows en als eerste Docker-release, onder hetzelfde versienummer. Eerst komen er openbare bèta's van 9.4; de stabiele 9.4 verschijnt pas als alle onderdelen volledig getest zijn.

**Zoeken in omschrijvingen.** Optioneel en standaard uit. Het gewone zoeken op titel, afzender en tag wordt er nooit trager van. Gebouwd als interne testversie 9.3b1.
- [x] Zoeken in de omschrijvingen van spots, niet alleen in titel, afzender en tag. Aan te zetten in Instellingen; daarna staat in de zoekbalk het vinkje *Ook zoeken in omschrijvingen*.
- [x] Eigen, aparte zoekdatabase. Die kun je los wissen zonder dat er iets uit de gewone database verdwijnt; de gewone database wordt er niet voor aangepast.
- [x] Zelf kiezen hoe ver terug: 30 dagen, 90 dagen (standaard bij aanzetten), 1, 3, 5 of 10 jaar, of alles. Bij een langere periode worden alleen de ontbrekende omschrijvingen opgehaald; bij een kortere periode worden de oudere uit de zoekdatabase gehaald.
- [x] Ophalen gebeurt op de achtergrond, nieuwste spots eerst, via eigen verbindingen met je Usenet-server (standaard 2, instelbaar). Het gewone ophalen van spots en je downloads gaan altijd voor, en de belasting van processor en schijf wordt beperkt.
- [x] Voortgang zichtbaar: aantal verwerkte spots, snelheid, resterende tijd en grootte van de zoekdatabase. Pauzeren en hervatten kan, en na afsluiten en opnieuw starten gaat het vanzelf verder.
- [x] Nieuwe spots worden automatisch meegenomen; ingetrokken spots verdwijnen ook uit de zoekdatabase.
- [x] Alleen tekst: afbeeldingen en NZB's worden niet opgehaald. Omschrijvingen die niet meer bij je Usenet-provider staan, worden onthouden en niet steeds opnieuw opgevraagd.
- [x] Technisch: SQLite FTS5 met accentongevoelig zoeken (bijvoorbeeld *cafe* vindt ook *café*) en zoeken op het begin van woorden.

**Beveiliging van de webinterface.** Nodig voor veilig gebruik via het netwerk en voor Docker. Lokaal gebruik onder Windows blijft net zo eenvoudig als nu. Bij netwerkgebruik en in Docker staat het wachtwoord standaard aan, maar het is nergens verplicht. Gebouwd als interne testversie 9.3b2.
- [x] Optionele wachtwoordbeveiliging bij lokaal gebruik (alleen op deze pc), standaard uit.
- [x] Bij gebruik via het netwerk staat wachtwoordbeveiliging standaard aan; uitzetten kan, maar alleen na een duidelijke veiligheidswaarschuwing. Zolang er geen wachtwoord is, is het netwerk dicht.
- [x] Veilige opslag van het wachtwoord met Argon2id.
- [x] Bescherming tegen brute-forceaanvallen: per adres steeds langer wachten (tot een uur), en een grens voor alle adressen samen.
- [x] Veilig sessiebeheer met veilige sessiecookies, en optioneel automatisch uitloggen. Ook: overal uitloggen.
- [x] CSRF-bescherming.
- [x] Alle relevante API-endpoints beveiligd zodra authenticatie aanstaat.
- [x] HTTPS: optioneel ingebouwd (eigen certificaat of een zelfgemaakt), of via een reverse proxy.
- [x] Uitgebreide beveiligings-, prestatie- en regressietests.
- [x] Wachtwoord vergeten: op de pc zelf een nieuw instellen, of `--reset-password`.
- [x] Een duidelijke melding als SABnzbd niet draait, in plaats van de foutmelding van Windows.

**Database overzetten (alle platformen)**
Het ophalen van de volledige geschiedenis (ruim 16 jaar, miljoenen spots) duurt lang, zeker op een NAS of Raspberry Pi. Daarom kun je je bestaande spotdatabase overzetten, bijvoorbeeld van Windows naar Docker of van de ene Windows-pc naar de andere. Er komt geen kant-en-klare database mee met de download. Gebouwd als interne testversie 9.3b3, samen met het overzetten van je spotteridentiteit.
- [x] Eenvoudige knoppen Exporteren en Importeren onder Instellingen, voor Windows en Docker.
- [x] De export bevat standaard geen geheimen: geen Usenet-wachtwoord, geen SABnzbd-API-sleutel en niet je eigen spotsleutel.
- [x] Optioneel je eigen spotsleutel meenemen, alleen met een wachtwoord op het exportbestand.
- [x] Ingetrokken spots blijven na het overzetten verborgen en worden niet gewist; handtekeningen en intrekkingen blijven geldig.
- [x] Bij importeren controleert de app eerst de versie en de integriteit van het bestand.
- [x] Optioneel eerst een back-up van de huidige database maken: niet standaard, maar aan te vinken bij het importeren.
- [x] Na het importeren vult de app gewoon aan met de nieuwste spots.
- [ ] Onderzoeken: op zwakke apparaten standaard een kortere periode ophalen (de app haalt nu al eerst de nieuwste spots op en vult daarna terug aan).

**Spotteridentiteit overzetten (alle platformen)**
Je spotteridentiteit kun je ook los overzetten, zonder de hele database. Zo reageer en spot je op een ander apparaat, bijvoorbeeld een tweede pc, Docker of later native Linux, onder dezelfde spotternaam en met hetzelfde spotter-ID.
- [x] Twee eenvoudige knoppen onder Instellingen: Spotteridentiteit exporteren en Spotteridentiteit importeren.
- [x] De export bevat alleen je spotternaam, je spotter-ID en je volledige sleutelpaar: geen Usenet- of SABnzbd-inloggegevens en geen database.
- [x] Het exportbestand is altijd versleuteld met een wachtwoord dat je zelf kiest.
- [x] Bij importeren controleert de app of de publieke en private sleutel bij elkaar horen en of het spotter-ID klopt. Een ongeldig of beschadigd bestand wordt geweigerd en je huidige identiteit blijft dan ongewijzigd.
- [x] Heeft het apparaat al een eigen identiteit, dan krijg je eerst een waarschuwing en moet je bevestigen voordat die wordt vervangen, met de mogelijkheid die eerst te exporteren.
- [x] Eén bestandsformaat voor Windows, Docker en later native Linux, met een versienummer en het sleuteltype, zodat later ook langere sleutels, meerdere sleuteltypen of een nieuwere versie van het Spotnet-protocol passen.
- [x] De optionele spotsleutel in de database-export gebruikt dezelfde versleuteling en dezelfde controles.
- [x] Beveiligings- en regressietests, onder meer voor een fout wachtwoord, een gewijzigd bestand en sleutels die niet bij elkaar horen.
- [x] Ook je eigen spots van de laatste 5 dagen gaan mee, zodat je ze op het nieuwe apparaat nog kunt intrekken.

**Telefoon en tablet.** Gebouwd in interne testversie 9.3b3. Op een computerscherm blijft alles zoals het was.
- [x] Op een smal scherm zit het menu met categorieën achter een knop (☰) en schuift het over de lijst, in plaats van de lijst weg te duwen.
- [x] Het zoekveld over de hele breedte, en een leesbare lijst: titel boven, afzender, grootte en datum eronder.
- [x] Vensters (spot, instellingen) vullen op een telefoon het hele scherm.

**Kleine verbeteringen.** Gebouwd in interne testversie 9.3b4, na het testen van 9.3b3.
- [x] Thema kiezen bij Instellingen: automatisch (zoals Windows of je telefoon, standaard), altijd licht of altijd donker.
- [x] Een andere periode bij *Geschiedenis ophalen* geldt meteen, ook als het ophalen al loopt: korter stopt en ruimt op, langer gaat meteen verder. Geen herstart meer nodig.

**Spotteridentiteit.** Gebouwd in interne testversie 9.3b5.
- [x] Bij elke spot het spotter-ID, een vingerafdruk van de sleutel (SHA-256) en of de handtekening klopt; te zien in een geopende spot.
- [x] Spots van vóór deze versie krijgen dat één keer op de achtergrond, van nieuw naar oud, met één verbinding. Standaard aan, uit te zetten en te pauzeren, met voortgang; nieuwe spots gaan voor.
- [x] Een spotter blokkeren op zijn sleutel: werkt ook als hij een andere afzendernaam gebruikt. Gaat mee bij het overzetten naar een ander apparaat.
- [x] Intrekken door de spotter zelf wordt gecontroleerd met de bewaarde sleutel, zonder de spot opnieuw op te vragen.
- [ ] Later: een gedeelde lijst met geblokkeerde spotters (blacklist) van buiten.

**Mijn filters, sorteren en verder laden.** Gebouwd in interne testversie 9.3b6.
- [x] Eigen filters links onder de categorieën, met een naam en een pictogram: op categorie, genre, formaat, bron, taal en ondertitels (moet erbij of juist niet), zoekwoorden, afzenders, spotter-ID's, grootte, periode en kwaliteit.
- [x] Maken, bewerken, verwijderen en de volgorde wijzigen; de huidige zoekopdracht bewaren als filter. Het aantal nieuwe spots per filter, zoals bij de categorieën.
- [x] Filters exporteren naar en importeren uit een bestand; ze gaan ook mee met de database bij overzetten en blijven bij bijwerken.
- [x] Sorteren door op een kolomkop te klikken (titel, genre, afzender, grootte, leeftijd).
- [x] Verder laden onderaan de lijst, per 1.000 spots.
- [x] Vernieuwen werkt ook terwijl de spotteridentiteit van oudere spots wordt aangevuld.
- Filters in mappen en filters overnemen uit Spotweb of Spotnet: zie versie 9.6.

**Windows: pictogram in het systeemvak.** Gebouwd in interne testversie 9.3b7.
Alleen voor Windows, niet in Docker. Optioneel en standaard uit; zonder deze instelling blijft alles zoals nu.
- [x] Optioneel een pictogram in het systeemvak (rechtsonder bij de klok), aan te zetten bij Instellingen > Windows-integratie. Het zwarte venster is dan uit beeld.
- [x] Een menu bij het pictogram met *Openen* (opent Spotvervanger in je browser) en *Afsluiten* (sluit de app netjes af). Dubbelklikken opent ook.
- [x] Betrouwbaar: een foutmelding bij het starten blijft zichtbaar, en na bijwerken komt het pictogram vanzelf terug.
- [x] Optioneel: automatisch starten bij het aanmelden in Windows, standaard uit.
- [x] Ook bereikbaar via het netwerk als instelling bij Beveiliging, in plaats van alleen `--host 0.0.0.0`: werkt ook met het pictogram en bij automatisch starten (9.3b9). Na het overgeven sluit het venster zonder "Druk op een toets" (9.3b9).

**Reactie-compatibiliteit met Spotnet.** Gebouwd in interne testversie 9.3b8.
- [x] Reacties uit Spotvervanger zijn standaard zichtbaar in Spotnet 3.0 (dat verbergt reacties van programma's die het niet herkent). Uit te zetten bij Instellingen > Reacties.

**Docker: images en platforms.** Sinds 9.4; uitleg in [docs/docker.md](docs/docker.md).
- [x] Docker-images voor AMD64 en ARM64.
- [ ] Beoogde ondersteuning voor Synology, QNAP, Unraid, Proxmox en Raspberry Pi (64-bits).
- [x] Voorbeeldconfiguratie voor Docker Compose.
- [x] Verspreiding via GitHub Container Registry (GHCR).
- [x] Automatische multi-architecture builds met GitHub Actions.
- [x] Digitaal ondertekende containerimages.

**Docker: veilig draaien**
- [x] Persistente opslag voor databases, instellingen, cache en cryptografische sleutels (zoals je spotsleutel).
- [x] De container draait standaard als gewone gebruiker (non-root), met minimale rechten en zonder privileged mode.
- [x] Wachtwoordbeveiliging standaard aan, maar uit te zetten (zie Beveiliging van de webinterface hierboven).
- [x] Geen universeel standaardwachtwoord.
- [x] Optionele ondersteuning voor Docker secrets.
- [x] Healthchecks en netjes afsluiten.

**Docker: samenwerking en updates**
- [x] Werkt met een bestaande SABnzbd-installatie of SABnzbd-container.
- [x] De ingebouwde updater staat in Docker uit; bijwerken gaat door een nieuwe containerimage op te halen.
- [x] Getest: compatibiliteit van de database, migratie en terugdraaien naar een vorige image. Migratie (database overzetten naar een container) wordt bij elke build getest.

**Documentatie**
- [x] Installatie en gebruik met Docker, in het Nederlands en Engels.

## Versie 9.5 – NZBGet en NZB opslaan in een map
Uitgebracht: eerst als bèta [9.5b1](https://github.com/rvdbee/Spotvervanger/releases/tag/v9.5b1), daarna als [stabiele 9.5](https://github.com/rvdbee/Spotvervanger/releases/tag/v9.5). Op verzoek van gebruikers: naast SABnzbd ook andere downloadprogramma's.

- [x] Bij Instellingen een keuze *Downloadprogramma*: SABnzbd (standaard, zoals nu), NZBGet of NZB opslaan in een map. Bestaande SABnzbd-instellingen blijven gewoon werken.
- [x] NZBGet via zijn eigen API: verbinding testen, categorieën ophalen, spots versturen en de wachtrij bovenin tonen, net als bij SABnzbd.
- [x] NZB opslaan in een map: de NZB komt in een map die je kiest, eventueel met aparte submappen voor films en series. Zo werkt elk programma dat een map in de gaten houdt, zoals NewsLeecher, Newsbin Pro, GrabIt of Download Station op een Synology-NAS.
- [x] De knoppen en meldingen volgen je keuze, bijvoorbeeld "⬇ SAB", "⬇ NZBGet" of "⬇ Opslaan", en "Alles naar NZBGet".
- [x] Het wachtwoord van NZBGet wordt net zo bewaard als nu de API-key van SABnzbd: niet in de export van de database en nooit in een foutmelding.
- [x] Werkt ook in Docker (de map moet dan als volume gekoppeld zijn).
- [x] README en de uitleg voor Docker bijgewerkt, in het Nederlands en Engels.

**Ook in 9.5**
- [x] Het zwarte venster bij het starten zegt duidelijk wat je moet doen: open je browser op het getoonde adres (bijvoorbeeld http://127.0.0.1:8765) als hij niet vanzelf opengaat, en laat het venster open zolang je Spotvervanger gebruikt. Zo denkt niemand meer dat alleen een zwart venster betekent dat het niet werkt.
- [x] Wie per ongeluk de broncode (*Source code*) start op een pc zonder Python, krijgt een begrijpelijke melding met een verwijzing naar de Windows-zip (met Python erin), in plaats van een onduidelijke melding van Windows of de Microsoft Store.
- [x] Een instelling om de nieuw-markeringen te wissen bij *Vernieuwen*: wat al nieuw was, is dan niet meer dikgedrukt en de +tellers bij de categorieën en filters beginnen opnieuw; alleen wat bij dat Vernieuwen binnenkomt, is nieuw. Standaard blijft het zoals nu: dikgedrukt tot je Spotvervanger opnieuw start.
- [x] Veelgestelde vragen in de README, in het Nederlands en Engels, op basis van de vragen van gebruikers (bijvoorbeeld: ik zie alleen een zwart venster; moet ik Python installeren; kan ik de SABnzbd van Spotnet gebruiken).

**Opgelost**
- [x] De welkomstmelding bij het openen noemt alleen wat echt nog ontbreekt. Nu vraagt hij bij elke start ook om de Usenet-gegevens als alleen de API-key van SABnzbd leeg is, terwijl de spots gewoon binnenkomen. Wie NZBGet of een map kiest, krijgt geen melding over SABnzbd.
- [x] Docker: de controle bij het starten kijkt ook naar de bestanden die al in `/data` staan, niet alleen naar de map zelf. Heeft de container eerst als een andere gebruiker gedraaid (bijvoorbeeld eerst als 1000 en daarna met `user: "568:568"`), dan zegt de app meteen dat die bestanden van een andere gebruiker zijn en met welk `chown`-commando je dat oplost, in plaats van later een onduidelijke fout van de database.
- [x] Telefoon: scrollen in het spotvenster werkt altijd. Nu pakt iOS soms de lijst achter het venster, vooral als de reacties net binnenkomen; die blijven dan uit beeld tot je ergens in het venster tikt. De lijst erachter staat voortaan stil zolang het spotvenster open is.
- [x] De API-key van SABnzbd komt niet meer in het logboek. Nu schrijft de app elke aanvraag aan SABnzbd met het volledige adres in het log (met het systeemvakpictogram in `data\logs\spotvervanger.log`, in Docker in `docker logs`), dus ook de API-key; wie zijn log deelt om hulp te vragen, geeft die key mee.
- [x] Spaties aan het begin of eind van de Usenet-gebruikersnaam en het wachtwoord worden bij het opslaan weggehaald. Die komen er makkelijk in bij plakken uit een wachtwoordmanager of mail, en dan weigert de server de inlog terwijl het wachtwoord goed lijkt. Mislukt het inloggen toch, dan geeft de app een korte tip: controleer je gebruikersnaam (bij Eweka je gebruikersnaam, niet je e-mailadres) en je wachtwoord.

## Versie 9.6 – Filters in mappen, filters overnemen uit Spotweb en Spotnet, en Newznab
Uitgebracht: eerst als bèta [9.6b2](https://github.com/rvdbee/Spotvervanger/releases/tag/v9.6b2) en [9.6b4](https://github.com/rvdbee/Spotvervanger/releases/tag/v9.6b4), daarna als [stabiele 9.6](https://github.com/rvdbee/Spotvervanger/releases/tag/v9.6). 9.6b1 en 9.6b3 waren interne testversies. Bouwt voort op Mijn filters uit 9.4. De Newznab-API zit in dezelfde versie, en de app is sneller bij lange lijsten.

**Filters in mappen**
- [x] Je filters groeperen in mappen onder Mijn filters, bijvoorbeeld een map "Series" met "NL-series" en "4K-series". Mappen kun je in- en uitklappen, een naam en een pictogram geven en van volgorde veranderen.
- [x] Een filter naar een andere map verplaatsen; een map verwijderen vraagt eerst wat er met de filters erin moet gebeuren.
- [x] Mappen gaan mee met het exporteren en importeren van filters en met het overzetten van de database. Filters uit een export van 9.4 of 9.5 komen gewoon zonder map binnen.

**Filters overnemen uit Spotweb en Spotnet**
- [x] Importeren uit Spotweb: het XML-bestand van *Download your filters*. Categorieën, subcategorieën, titel, afzender, tag, spotter-ID, grootte en leeftijd komen over. Spotweb berekent het spotter-ID op dezelfde manier als Spotvervanger, dus filters op spotter-ID werken meteen. De indeling in mappen uit Spotweb wordt zoveel mogelijk overgenomen.
- [x] Importeren uit Spotnet: het bestand `filters.xml` uit de instellingenmap van Spotnet. De gewone filters (categorie, subcategorie, titel, afzender, tag) worden omgezet.
- [x] Wat niet past, zoals sortering, meldingen of een ingewikkelde combinatie, wordt overgeslagen. Je ziet vooraf per filter wat er overkomt en wat niet, en kiest zelf welke je importeert.
- [x] Het bestand wordt veilig ingelezen: alleen gegevens, nooit uitvoerbare code of verwijzingen naar buiten.

**Newznab-API voor Sonarr, Radarr, Prowlarr en vergelijkbare programma's**
Op verzoek van een gebruiker: Spotvervanger (bijvoorbeeld in Docker) kan werken als Newznab-indexer, zoals Spotweb dat kan. Programma's als Sonarr, Radarr, Lidarr, Prowlarr en NZBHydra2 kunnen dan automatisch in je spots zoeken en de NZB ophalen.
- [x] Een Newznab-compatibele API, aan te zetten in Instellingen en standaard uit.
- [x] Altijd met een eigen API-key, ook als de wachtwoordbeveiliging van de webinterface uit staat. Sluit aan op de beveiliging van de webinterface uit 9.4.
- [x] Zoeken op tekst, en voor series op titel met seizoen en aflevering. De app herkent series nu al gedeeltelijk.
- [x] Spotnet-categorieën vertaald naar de standaardcategorieën van Newznab (films, series, muziek, boeken), en de NZB op te halen via de API.
- [x] Ingetrokken spots en afzenders die je hebt geblokkeerd komen niet in de resultaten.
- [x] Optioneel zoeken op ID (IMDb, TVDB), zoals Spotweb: de app zoekt dan bij TVMaze of IMDb de titel bij dat ID op. Dit is een aparte optie die standaard uit staat, omdat Spotvervanger verder alleen verbinding maakt met je Usenet-server, SABnzbd of NZBGet, GitHub en (als je dat kiest) externe afbeeldingen. Er gaat alleen het ID naar buiten. Zonder deze optie zoeken Sonarr en Radarr gewoon op titel.

**Ook in 9.6: bijwerken vanaf je telefoon**
Tot en met 9.5 kon bijwerken alleen op de pc waar Spotvervanger draait (via 127.0.0.1). Die regel stamde uit 9.0, toen de webinterface nog geen wachtwoord had.
- [x] Bijwerken naar een nieuwe versie kan ook vanaf je telefoon of een andere pc, maar alleen als je met een wachtwoord bent ingelogd (Instellingen > Beveiliging). Staat het netwerk open zonder wachtwoord, dan blijft bijwerken alleen op de pc zelf mogelijk.
- [x] Er wordt nog steeds alleen een officiële, ondertekende versie van GitHub geïnstalleerd, met eerst een proefstart en automatisch terugvallen op de vorige versie als de nieuwe niet goed start.
- [x] Op de telefoon zie je dat Spotvervanger opnieuw start, waarna de pagina vanzelf verdergaat. Je blijft ingelogd.
- [x] Teruggaan naar de vorige versie, *Nu herstarten* en de bureaubladsnelkoppeling blijven alleen op de pc zelf. Met terugzetten zou je anders vanaf het netwerk een oudere versie met een bekend lek kunnen terugzetten.
- [x] Docker verandert niet: daar werk je bij met een nieuwe image.

**Ook in 9.6: sneller bij lange lijsten en minder verkeer**
Uit een doorlichting van de code op snelheid. De app was niet traag, maar bij lange lijsten en op een telefoon viel er winst te halen.
- [x] Een vinkje zetten, alles selecteren, andere versies openklappen en verder laden onderaan tekenen niet meer de hele lijst opnieuw, maar alleen wat verandert. Bij 5.000 rijen duurde één vinkje 1,6 seconde op een pc; nu 0,06 seconde. Op een trage telefoon scheelt het seconden.
- [x] Apparaten die via het netwerk meekijken, zoals je telefoon, krijgen de lijst, het script en de opmaak verkleind (gzip). Een lijst van 1.000 spots gaat van 333 KB naar 67 KB. Op de pc zelf verandert er niets, en er is geen nieuw pakket voor nodig.
- [x] Een tabblad dat niet in beeld is (op de achtergrond, of een telefoon in je zak) vraagt de status en de wachtrij niet meer op. Dat waren 26 verzoeken per minuut. Kom je terug, dan is alles meteen weer bij.

**Opgelost**
- [x] Na het bijwerken kon de browser nog een tijd het script en de opmaak van de vorige versie gebruiken, tot Ctrl+F5. Nieuwe onderdelen ontbraken dan of deden niets. Het adres van het script en de opmaak volgt nu de inhoud van het bestand, en een tabblad dat nog openstond laadt zichzelf opnieuw.
- [x] Shift-klikken om een reeks te selecteren werkt ook goed nadat je andere versies hebt open- of dichtgeklapt.
- [x] iPhone met Spotvervanger als app op het beginscherm: de onderrand van het scherm kon buiten beeld vallen (in Safari zelf niet). Bij een filter kwam je dan niet bij *Opslaan*, en de balk om aangevinkte spots in één keer te versturen was niet te zien. Op de telefoon staan die balk en de meldingen nu bovenaan, en elk venster houdt onderaan ruimte vrij.
- [x] Safari op de iPhone (sinds bèta 9.6b4): een spot openen duurde daar tot bijna een seconde, vooral bij een lange lijst, terwijl hij er in andere browsers meteen stond. Safari bekijkt elk formulier dat in de pagina komt, en het reactievak onder een spot was zo'n formulier. Het reactievak is anders opgebouwd en een spot staat er weer meteen. Reageren werkt zoals voorheen.
- [x] De afbeelding van een spot opent groot binnen de app, over de spot heen (sinds bèta 9.6b4). Als app op het beginscherm van de iPhone kwam de afbeelding in de plaats van de app en kon je niet meer terug naar de spot. Een tik, het kruisje of Esc sluit de afbeelding; met Ctrl+klik opent hij nog in een nieuw tabblad.
- [x] Tikken reageert directer op de iPhone (sinds bèta 9.6b4): Safari wacht na een tik niet meer of er een tweede tik volgt. Dubbeltikken om in te zoomen vervalt; knijpen om in te zoomen blijft werken.

## Versie 9.7 – Kleine verbeteringen
Geen eigen versie meer. Het logo zit al in 9.6.4; de andere kleine wensen van gebruikers gaan mee in 10.0 (zie daar *Kleine verbeteringen*).

**Docker**
- [x] Een logo voor de container op je NAS-dashboard (al uitgebracht in 9.6.4). CasaOS haalt het uit het compose-bestand (`x-casaos`), Unraid uit een label in het image. Gewone Docker slaat die regels over. Het pictogram staat ook als groter plaatje (256 pixels) in de repository, en de Docker-uitleg zegt hoe je het bij CasaOS en Unraid instelt.

## Versie 10.0 – Native Linux-ondersteuning en een Mac-pakket
Uitgebracht: eerst als bèta [10.0b5](https://github.com/rvdbee/Spotvervanger/releases/tag/v10.0b5), daarna als [stabiele 10.0](https://github.com/rvdbee/Spotvervanger/releases/tag/v10.0). 10.0b1 tot en met 10.0b4 waren interne testversies. Bouwt voort op de platformonafhankelijke code uit de Docker-versie (9.4). Voor macOS is er een pakket zonder Apple-ondertekening, voor Macs met Apple Silicon en voorlopig ook voor Intel-Macs. Installeren en starten staat in [Spotvervanger op Linux en macOS](docs/linux-macos.md).

**Platforms**
- [x] Native Linux AMD64 (x64) en Linux ARM64, waaronder Raspberry Pi met een 64-bits besturingssysteem, naast Windows x64, met één gezamenlijke broncode.
- [x] macOS op Macs met Apple Silicon (ARM64) en Intel (x64), als kant-en-klaar pakket op dezelfde manier als onder Linux. Het pakket krijgt geen Apple-ondertekening, want daarvoor is een betaald Apple-ontwikkelaarsaccount nodig. De eerste keer sta je Spotvervanger zelf toe via *Systeeminstellingen > Privacy en beveiliging*, of je installeert met één opdracht in Terminal. Daarna werkt bijwerken vanuit de app zonder extra vragen van macOS. Gericht op recente macOS-versies die nog beveiligingsupdates van Apple krijgen; het pakket vraagt macOS 12 of nieuwer. De Intel-versie verschijnt zolang GitHub Intel-Macs heeft om op te testen (macOS 26 is de laatste macOS voor Intel-Macs; GitHub noemt nog geen einddatum). Daarna komen er geen nieuwe Intel-versies meer: de laatste Intel-versie blijft gewoon werken, maar krijgt geen updates meer.
- [x] Een kant-en-klaar pakket per platform, met Python erin (onder Linux en macOS bijvoorbeeld via Python Build Standalone). Geen aparte Python-installatie of rootrechten nodig.
- [x] Startscripts `start.sh` en `start-demo.sh` (Linux en macOS).
- [x] Te gebruiken op een Linux-desktop, op een Mac en op een server zonder scherm (headless).
- [x] Integratie met SABnzbd en NZBGet, en NZB opslaan in een map.
- [x] Windows-instellingen alleen zichtbaar onder Windows.
- [x] Bestaande Windows-installaties werken zonder herinstallatie bij naar 10.0.

**Updater voor alle platformen**, met behoud van de huidige beveiliging (Docker blijft bijwerken via een nieuwe image)
- [x] Herkent zelf het besturingssysteem en de processor en kiest het juiste pakket.
- [x] Ondertekende releasemanifesten, met dezelfde vertrouwde publieke sleutel.
- [x] Voordat er nieuwe code draait: controle van platform, processor, bestandsgrootte, SHA-256 en handtekening.
- [x] Stabiele en bèta-updates, een selftest vóór het activeren en automatisch terugvallen bij een mislukte update. Database, instellingen en gegevens blijven behouden.
- [x] Veilig uitpakken van ZIP en TAR.GZ: bescherming tegen path traversal, onveilige symlinks en te veel uitgepakte data.
- [x] Werkt samen met de updater van 9.x, zodat iedereen probleemloos naar 10.0 overstapt.

**Bouwen en uitbrengen met GitHub Actions**
- [x] Eén buildmatrix voor Windows x64, Linux x64, Linux ARM64, macOS ARM64 en macOS x64 (op de macOS-runners van GitHub; macOS x64 tot GitHub stopt met Intel-Macs).
- [x] Per platform automatisch: de Python-runtime ophalen en controleren, de vastgelegde afhankelijkheden installeren, het pakket samenstellen, selftests en beveiligings- en regressietests draaien, installeren, starten, bijwerken en terugvallen testen, en controleren op kwetsbaarheden in Python en de meegeleverde onderdelen.
- [x] SHA-256 en releasemanifesten maken, alle manifesten ondertekenen en pas publiceren als alle controles slagen.
- [x] Releasebestanden zoals `Spotvervanger-10.0-windows.zip`, `Spotvervanger-10.0-linux-x64.tar.gz`, `Spotvervanger-10.0-linux-arm64.tar.gz`, `Spotvervanger-10.0-macos-arm64.tar.gz` en `Spotvervanger-10.0-macos-x64.tar.gz`.
- [x] De private ondertekeningssleutel is alleen beschikbaar voor de bevoegde releaseworkflow, niet voor gewone tests, pull requests van buitenaf of andere workflows.
- Doel: elke nieuwe versie wordt voor alle platformen automatisch gebouwd, getest, ondertekend en gepubliceerd, zonder handwerk.

**Documentatie**
- [x] README in het Nederlands en Engels, met installeren en starten onder Linux en macOS (ook het eenmalig toestaan op de Mac), ondersteunde distributies en minimale systeemeisen.
- [x] SECURITY.md en een beschrijving van de updater voor alle platformen.

**Kleine verbeteringen** (wensen van gebruikers, voor alle platformen)
- [x] Op een breed scherm schuift de lijst in naast een geopende spot, zodat de kolommen rechts (zoals grootte en datum) zichtbaar blijven. De geopende spot is in de lijst gemarkeerd.
- [x] Nieuwe spots vallen beter op, ook in het donkere thema: een gekleurd streepje links en een iets andere achtergrond, naast de vette titel.
- [x] Windows: `start.bat` zegt het duidelijk als het uitpakken van de zip niet is afgemaakt (een onderdeel van het programma ontbreekt), in plaats van een kale foutmelding van Python.
- [x] Een kruisje in het zoekveld: één klik maakt het veld leeg en toont weer alles. In elke browser hetzelfde, ook op de telefoon.
- [x] Een eigen categorie of submap voor elke soort spot, ook voor boeken, muziek, spellen, applicaties en erotiek, bij SABnzbd, NZBGet en *NZB opslaan in een map*. Wat je leeg laat, doet wat het altijd deed.
- [x] *Varianten samenvoegen* blijft staan zoals je het zet, ook na het opnieuw laden van de pagina.
- [x] Het kruisje om een geopende spot te sluiten blijft in beeld terwijl je scrolt, en is op een telefoon groter.
- [x] Een afbeelding als je een titel aanwijst (een instelling, standaard uit): blijf je in de lijst met de muis even op een titel staan, dan verschijnt de afbeelding van die spot, zodat je niet elke spot hoeft te openen. Alleen afbeeldingen van Usenet, en niet met de keuze *Geen afbeeldingen*. Op een telefoon of tablet zonder muis verandert er niets.

**Ook in 10.0: sneller, zuiniger en steviger**
Na het bouwen van de ingebouwde SABnzbd is de hele code nagelopen op beveiliging, snelheid en geheugen.
- [x] Sorteren op titel of grootte gaat bij een grote database ongeveer een vijfde sneller (gemeten op 2,5 en 5 miljoen spots), en Series openen na het ophalen van nieuwe spots kijkt alleen nog naar de nieuwe spots.
- [x] Minder geheugen: elk onderdeel dat de database leest, houdt daar 16 MB voor vast in plaats van 64 MB, en geeft het vrij als het klaar is.
- [x] Het script en de opmaak blijven in de browser bewaard tot er een nieuwe versie van de app is, en de pagina vraagt op de achtergrond minder op.
- [x] Een zoekopdracht die te lang duurt, stopt met een melding. Vernieuwen, Opslaan en het automatische ophalen tegelijk starten samen nog maar één ophaalronde. De zoekindex voor omschrijvingen gaat verder na een onverwachte fout.
- [x] Het ophalen kan beter tegen een Usenet-server die iets onverwachts antwoordt of die bijna stilvalt, en kleine verbeteringen aan de beveiliging.
- [x] Meer bewaking bij elke bouw: een stijlcontrole, een snelheidstest op een grote database, de browsertests ook in WebKit (de motor van Safari) en een vaste proef met beschadigde invoer. Het gereedschap van de bouwstraat ligt vast met versies en hashes.

**Opgelost** (na meldingen van gebruikers van de bèta en van 9.6.4)
- [x] Windows: een pakket dat via een downloadprogramma als SABnzbd is binnengekomen, start weer. SABnzbd zet met zijn standaardinstellingen een extensie achter elk bestand waarvan het de soort niet kent, en pakt een zip in de download uit. De app startte daarna niet (*No module named spotapp*). Het pakket zet die namen bij het starten nu zelf terug, en de bibliotheek van Python zit er niet meer als zip in.
- [x] De pagina blijft niet meer leeg op een Windows-pc waar het systeem scripts en opmaak als gewone tekst aanmerkt. De browser weigerde ze dan, en je zag alleen het kader zonder spots. De app zegt nu zelf van elk onderdeel van de pagina wat voor soort bestand het is.
- [x] De pagina vraagt de stand niet opnieuw op zolang het vorige antwoord nog onderweg is. Op een trage computer stapelden de aanvragen zich op, en dan duurde bijvoorbeeld *Opslaan* bij Instellingen lang, vooral in Safari.
- [x] Kies je een andere categorie of een ander filter, of zoek je iets, dan begint de lijst weer bovenaan in plaats van op de hoogte waar je stond.
- [x] De knop *API-key kopiëren* bij de Newznab-API werkt ook als je de app via http op een IP-adres opent.
- [x] Safari: het vakje *Ook zoeken in omschrijvingen* in de zoekbalk is weer een gewoon vakje.

**SABnzbd (mogelijke uitbreidingen)**
- [x] Optioneel een ingebouwde SABnzbd onder Windows: op verzoek haalt Spotvervanger de officiële SABnzbd voor Windows op bij het SABnzbd-team, stelt hem in met je Usenet-gegevens, en start en stopt hem samen met Spotvervanger. Een nieuwe versie van SABnzbd komt mee met een update van Spotvervanger. Onder Linux en macOS is er geen ingebouwde SABnzbd: het SABnzbd-team maakt daar geen pakket voor dat zonder installeren werkt. Een bestaande SABnzbd blijft op alle platformen gewoon werken.

## Versie 10.1 – Downloads volgen, en wensen voor de lijst en de geopende spot
Uitgebracht als [stabiele 10.1](https://github.com/rvdbee/Spotvervanger/releases/tag/v10.1). 10.1b1, 10.1b2 en 10.1b3 waren interne testversies.

**Kolommen in de lijst zelf instellen**
In de lijst hebben de kolommen Genre, Afzender, Grootte en Leeftijd een vaste breedte; de titel krijgt wat overblijft. Op een tablet of een kleiner scherm wil je dat soms anders.
- [x] Bij Instellingen kiezen welke kolommen je in de lijst ziet.
- [x] De breedte van een kolom verslepen, ook op een aanraakscherm, met een knop die de standaardbreedtes terugzet.
- [x] Beide staan standaard uit: wie niets instelt, houdt de lijst zoals hij was. De keuze geldt per apparaat, zodat je op een tablet iets anders kunt instellen dan op je pc.

**Geopende spot**
- [x] Alle kenmerken die de afzender bij het plaatsen heeft aangevinkt: het formaat, de bron, de taal (ondertitels en gesproken taal) en alle genres, en bij muziek, spellen en applicaties wat daarbij hoort. Er wordt niets extra opgehaald.
- [x] Links in reacties zijn aan te klikken, net als in de omschrijving. Een los adres in de tekst wordt vanzelf een link.

**Downloads volgen in SABnzbd**
- [x] Een scherm *Downloads*: voortgang per download, pauzeren, hervatten en annuleren, en de laatste downloads uit de geschiedenis van SABnzbd met eventuele fouten. Ook met de ingebouwde SABnzbd.

**Een icoontje per categorie in de lijst**
In *Alles* staan films, series, boeken, muziek, spellen en applicaties door elkaar. Wat voor spot het is zag je alleen aan het genre en de labels.
- [x] In *Alles*, en in een filter zonder eigen categorie, bij elke spot een klein gekleurd icoontje van de categorie.
- [x] Aan te zetten bij Instellingen, per apparaat. Het staat standaard uit: wie niets instelt, houdt de lijst zoals hij was.

**Docker**
- [x] Het log zegt bij het starten als welke gebruiker de container draait. Staat er een `PUID` of `PGID`, of is `user:` per ongeluk onder `environment:` gezet, dan staat er ook hoe het wel moet. Meer uitleg in de documentatie, met de stappen voor een Synology.

**Externe black- en whitelists**
Spotnet verbergt spots van spotters op een blacklist die één keer per dag wordt bijgewerkt.
- [x] De blacklist en de whitelist van Spotnet, en andere lijsten die je zelf toevoegt. Elke lijst is apart aan en uit te zetten, het adres is te wijzigen, en je ziet hoeveel spots hij verbergt.
- [x] Je eigen keuze gaat voor: een spotter die je vertrouwt, blijft zichtbaar.
- [x] Verbergen, niet wissen. Er gaat niets over jou naar de website van een lijst.
- [x] Films en series met maar één kenmerk verbergen, zoals Spotnet: dat zijn testberichten.

**Kleine verbeteringen**
- [x] De ingebouwde SABnzbd bedienen op het scherm *Downloads* in plaats van bij Instellingen, en de laatste downloads leegmaken.
- [x] Een melding in plaats van een foutpagina als een NZB niet te downloaden is, en vooraf zien dat een spot geen NZB heeft.

## Ideeën
Nog niet ingepland en nog zonder versienummer. Een idee kan later in een nieuwe release terechtkomen.

**Reacties op de achtergrond ophalen**
Nu haalt de app de reacties pas op als je bij een spot op de knop drukt; bij oudere spots kan dat tien seconden of langer duren. Het idee: de reacties vooraf op de achtergrond verzamelen. Of dit er komt, hangt af van de vraag van gebruikers.
- [ ] Een instelling, standaard uit, met een periode die je zelf kiest (bijvoorbeeld 90 dagen, 1 jaar of alles).
- [ ] De reacties komen in een aparte database, net als bij zoeken in omschrijvingen. De hoofddatabase verandert niet, dus de lijst en het zoeken worden er niet trager van. Met een aparte wisknop.
- [ ] Ophalen met één eigen verbinding en lage voorrang. Het wacht zolang er spots worden opgehaald of SABnzbd downloadt.
- [ ] Op de achtergrond alleen de koppen (welke reactie bij welke spot hoort). De tekst komt pas binnen als je een spot opent, en dat gaat dan in tienden van een seconde.
- [ ] In de lijst een teller met het aantal reacties per spot.
- [ ] Vooraf meten hoeveel reacties er in de nieuwsgroep staan, om de standaardperiode te bepalen.

**De volgorde van de kolommen in de lijst zelf instellen**
Sinds 10.1 kies je bij Instellingen welke kolommen je in de lijst ziet en hoe breed ze zijn. De volgorde ligt nog vast. Het idee: ook die zelf kiezen.
- [ ] Bij Instellingen de volgorde van de kolommen in de lijst kiezen.
- [ ] Het staat standaard uit: wie niets instelt, houdt de lijst zoals hij nu is.

**De poort van de app bij Instellingen kiezen**
De app luistert op poort 8765. Een andere poort kies je nu alleen bij het starten, met de optie `--port`, of in Docker met `ports:` in het compose-bestand. Het idee: de poort ook bij Instellingen kunnen kiezen.
- [ ] Bij Instellingen de poort van de app kiezen.
- [ ] Wie niets instelt, houdt poort 8765.

## Doorlopend
- [ ] Periodieke Python- en dependency-updates
- [ ] Bugfixes en prestatieverbeteringen
- [ ] Verbeteringen op basis van gebruikersfeedback

## Mogelijk later
Niet gepland, alleen als er vraag naar is.
- [ ] Optionele versleuteling van opgeslagen inloggegevens

## Release- en versiebeleid
Spotvervanger blijft één product met meerdere distributievormen.

Releasevolgorde:
1. Interne testversies, niet gepubliceerd: 9.3b1 (zoeken in omschrijvingen), 9.3b2 (beveiliging van de webinterface), 9.3b3 (database en spotteridentiteit exporteren en importeren, en een weergave voor telefoon en tablet), 9.3b4 (thema kiezen, geschiedenis-instelling geldt meteen), 9.3b5 (spotteridentiteit), 9.3b6 (Mijn filters, sorteren en verder laden), 9.3b7 (pictogram in het systeemvak onder Windows), 9.3b8 (reactie-compatibiliteit met Spotnet), 9.3b9 (netwerk als instelling, venster van het systeemvak) 9.3b10 (Opslaan bewaart ook Beveiliging, knop Nu herstarten) en 9.4a1/9.4a2 (Docker).
2. Openbare bèta's van 9.4, de eerste gepubliceerde versies na 9.2: alles uit de interne testversies, plus Docker voor AMD64 en ARM64, naast de gewone Windows-release. Zo nodig extra bèta's voor bugfixes en beveiligingstests.
3. 9.4 stabiel: alle onderdelen volledig getest.
4. 9.5: NZBGet en NZB opslaan in een map. Eerst bèta 9.5b1, daarna 9.5 stabiel.
5. 9.6: filters in mappen, filters overnemen uit Spotweb en Spotnet, een Newznab-API, bijwerken vanaf je telefoon en een snellere lijst. Eerst de bèta's 9.6b2 en 9.6b4 (9.6b1 en 9.6b3 waren interne testversies), daarna 9.6 stabiel.
6. 9.7 komt er niet als eigen versie: het logo voor de container op je NAS-dashboard zit al in 9.6.4, de andere kleine verbeteringen gaan mee in 10.0.
7. 10.0: native Linux-ondersteuning en een Mac-pakket (Apple Silicon, en Intel zolang GitHub daarop kan testen), met de kleine verbeteringen die voor 9.7 gepland stonden en onder Windows een ingebouwde SABnzbd. Eerst bèta 10.0b5 (10.0b1 tot en met 10.0b4 waren interne testversies), daarna 10.0 stabiel.
8. 10.1: downloads volgen in SABnzbd, externe black- en whitelists, en wensen van gebruikers voor de lijst en de geopende spot. 10.1b1 tot en met 10.1b3 waren interne testversies, daarna 10.1 stabiel.

Verdere ontwikkeling blijft afhankelijk van feedback en belangstelling van gebruikers.

- Eén gezamenlijke broncode, één roadmap en één versienummer voor alle ondersteunde platformen.
- Eén Git-tag per release en één gezamenlijke changelog, met waar nodig platformspecifieke wijzigingen.
- Eén overzicht van GitHub Issues.
- Beveiligingsupdates verschijnen voor alle platformen tegelijk.
- Databases en instellingen blijven waar mogelijk platformonafhankelijk; platformspecifieke functies staan in aparte modules.
- Updates: Windows houdt de ingebouwde, digitaal ondertekende updater; Docker werkt bij via een nieuwe containerimage; native Linux en macOS krijgen in 10.0 dezelfde ondertekende updater, met een pakket per platform.
- Niet elke release hoeft voor elk platform nieuwe functies te bevatten. Zo verschijnt 9.4 zowel voor Windows als voor Docker.

## Blijvende uitgangspunten
- Geen telemetrie, tracking of reclame.
- Geen verplichte registratie en geen verplichte externe clouddiensten.
- Geen administratorrechten nodig.
- Geen aparte Python-installatie nodig.
- Nederlandstalige en Engelstalige interface.
- Veilige softwaredistributie.
- Bestaande gebruikersgegevens blijven behouden, en bestaande Windows-gebruikers merken geen achteruitgang.
- Security en privacy by design, zonder onnodige complexiteit: veilige standaardinstellingen, maar de gebruiker houdt de controle.
- Geen verplichte MFA en geen uitgebreid gebruikers- en rechtenbeheer: Spotvervanger is en blijft een eenvoudige downloadapplicatie.
- Python 3.14 blijft voorlopig de basis en krijgt beveiligingsupdates. Een overstap naar Python 3.15 wordt niet gecombineerd met de introductie van een nieuw platform.
- macOS vanaf 10.0 als pakket zonder Apple-ondertekening, voor recente macOS-versies op Apple Silicon en, zolang GitHub daarop kan testen, Intel. Een betaald Apple-ontwikkelaarsaccount en de Mac App Store zijn niet gepland. Verdere platformen hangen af van de belangstelling van gebruikers.
- Geen harde releasedatums.
- Gratis en open source, met één broncode voor alle platformen en zonder onnodige afhankelijkheden.

---

## English
Spotvervanger is an actively developed hobby project focused on usability, privacy, stability and security.

### Version 9.0 – Stability and maintenance
- [x] Built-in updater
- [x] Digitally signed updates
- [x] Automatic fallback to the previous version if an update fails to start
- [x] Stable and beta update channels

### Version 9.1 – Own spots, notices and Windows integration
- [x] Optional desktop shortcut with icon (Settings > Windows integration)
- [x] Notices for important security updates: the signed update manifest can mark an update as a security update for everything older than a given version. Users on an older version get a notice in the middle of the screen at startup with *Update now* and *Remind me later* (again after 24 hours), plus a link to the GitHub release with an explanation and any CVEs. Nothing is ever installed by force. The notice stays even if a regular release comes out afterwards. This notice is only for stable releases, never for betas (not even with the beta channel turned on); betas only show up in the regular update notice in the top right. Only for real risks.
- [x] Notice for major updates (such as 10.0): the manifest can mark an update as a major update. You then get a calm one-time *What's new* notice with *See what's new* and *Update now*; after that only the regular update notice in the top right.
- [x] Posting spots from the app: create and post your own spot through your own Usenet server, just like you can already post comments.
- [x] Withdrawing your own spots: remove a spot you posted yourself. The app then posts a signed withdrawal message with the same key as the spot. Spotvervanger has recognised such withdrawn spots since 9.0b3; under the Spotnet rules this is possible up to 5 days after posting.
- [x] Clearing the download history: a button that clears the list of spots you sent to SABnzbd, all at once or per category (for example only series), for your privacy. As a result the app no longer knows what you already downloaded, so you may download something twice. The history in SABnzbd itself is separate and is cleared in SABnzbd.
- [x] Security improvements from the CodeQL scan (among others: the SABnzbd API key never ends up in an error message).
- Both notices are only for stable releases and work from 9.1 onwards; version 9.0 does not know these new manifest fields yet.

### Version 9.2 – New Python, security and speed
- [x] New Python version with updated components: Python 3.14.11 with OpenSSL 3.5.10 and Expat 2.11.0, and the newest versions of the packages.
- [x] Security improvements following an external review ([#23](https://github.com/rvdbee/Spotvervanger/issues/23) to [#27](https://github.com/rvdbee/Spotvervanger/issues/27)):
  - [x] A spot is always really sent to SABnzbd; only demo mode skips that, not the message-id of a spot.
  - [x] Saved NZBs and images get a unique file name, so spots cannot get each other's files.
  - [x] Images are only fetched for spots that are in the database.
  - [x] A regular spot with a title like "Delete someone@... - explanation" is no longer taken for a withdrawal.
  - [x] Limits on the memory for opened spots and on the size of requests.
  - [x] SECURITY.md extended with weaknesses that come from the Spotnet protocol itself.
- [x] Reach SABnzbd faster: use 127.0.0.1 directly for `localhost` (Windows tries IPv6 first and loses 2 seconds per call there) and reuse the connection. Any other configured address or name is left unchanged.
- [x] Faster startup: the search bar can be used right away, language, status and list are fetched at the same time, and a long list is drawn in pieces (what is on screen first).

### Version 9.4 – Search in descriptions, security, moving to another device and Docker
9.4 is the first published version after 9.2: first as betas [9.4b1](https://github.com/rvdbee/Spotvervanger/releases/tag/v9.4b1) and 9.4b2, then as [stable 9.4](https://github.com/rvdbee/Spotvervanger/releases/tag/v9.4). Version 9.3 (9.3b1, 9.3b2 and so on) consists only of internal test builds and is not published; everything in it goes into 9.4.

The parts are developed and tested internally on their own, so a problem in one part is easy to recognise and isolate. Based on user feedback, Docker comes before the native Linux version: 9.4 comes out for Windows and as the first Docker release at the same time, under the same version number. Public betas of 9.4 come first; the stable 9.4 only comes out once all parts have been fully tested.

**Search in descriptions.** Optional and off by default. Regular search on title, poster and tag never gets slower because of it. Built as internal test build 9.3b1.
- [x] Search in spot descriptions, not just in title, poster and tag. Enable it in Settings; the search bar then shows the checkbox *Also search in descriptions*.
- [x] Its own, separate search database. You can clear it on its own without losing anything from the regular database; the regular database is not changed for it.
- [x] Choose how far back: 30 days, 90 days (default when enabled), 1, 3, 5 or 10 years, or everything. With a longer period only the missing descriptions are fetched; with a shorter period the older ones are removed from the search database.
- [x] Fetching happens in the background, newest spots first, over separate connections to your Usenet server (2 by default, adjustable). Regular spot fetching and your downloads always come first, and CPU and disk load are kept low.
- [x] Progress shown: number of spots processed, speed, time remaining and size of the search database. You can pause and resume, and after closing and restarting it continues by itself.
- [x] New spots are included automatically; withdrawn spots are also removed from the search database.
- [x] Text only: images and NZBs are not fetched. Descriptions no longer available at your Usenet provider are remembered and not requested again and again.
- [x] Technical: SQLite FTS5 with accent-insensitive search (for example *cafe* also finds *café*) and matching on the start of words.

**Web interface security.** Needed for safe use over the network and for Docker. Local use on Windows stays as simple as it is now. Over the network and in Docker the password is on by default, but it is never mandatory. Built as internal test build 9.3b2.
- [x] Optional password protection for local use (on this PC only), off by default.
- [x] For use over the network, password protection is on by default; it can be turned off, but only after a clear security warning. As long as there is no password, the network is closed.
- [x] Secure password storage with Argon2id.
- [x] Protection against brute-force attacks: per address an ever longer wait (up to an hour), and a limit for all addresses together.
- [x] Secure session handling with secure session cookies, and optional automatic logout. Also: log out everywhere.
- [x] CSRF protection.
- [x] All relevant API endpoints protected when authentication is on.
- [x] HTTPS: optionally built in (your own certificate or a self-made one), or through a reverse proxy.
- [x] Extensive security, performance and regression tests.
- [x] Forgotten password: set a new one on the PC itself, or `--reset-password`.
- [x] A clear message when SABnzbd is not running, instead of the Windows error message.

**Moving your database (all platforms)**
Fetching the full history (over 16 years, millions of spots) takes a long time, especially on a NAS or Raspberry Pi. So you can move your existing spot database, for example from Windows to Docker or from one Windows PC to another. No ready-made database is included in the download. Built as internal test build 9.3b3, together with moving your spotter identity.
- [x] Simple Export and Import buttons under Settings, on Windows and Docker.
- [x] By default the export contains no secrets: no Usenet password, no SABnzbd API key and not your own spot key.
- [x] Optionally take your own spot key along, only with a password on the export file.
- [x] Withdrawn spots stay hidden after the move and are not deleted; signatures and withdrawals stay valid.
- [x] On import the app first checks the file's version and integrity.
- [x] Optionally back up the current database first: not by default, but you can tick it when importing.
- [x] After importing, the app simply catches up with the newest spots.
- [ ] To investigate: fetch a shorter period by default on low-power devices (the app already fetches the newest spots first and then fills in older ones).

**Moving your spotter identity (all platforms)**
You can also move your spotter identity on its own, without the whole database. That way you comment and post spots on another device, such as a second PC, Docker or later native Linux, under the same spotter name and with the same spotter ID.
- [x] Two simple buttons under Settings: Export spotter identity and Import spotter identity.
- [x] The export only contains your spotter name, your spotter ID and your full key pair: no Usenet or SABnzbd login details and no database.
- [x] The export file is always encrypted with a password you choose.
- [x] On import the app checks that the public and private key belong together and that the spotter ID is correct. An invalid or damaged file is refused and your current identity stays unchanged.
- [x] If the device already has its own identity, you first get a warning and must confirm before it is replaced, with the option to export it first.
- [x] One file format for Windows, Docker and later native Linux, with a version number and the key type, so longer keys, multiple key types or a newer version of the Spotnet protocol can be added later.
- [x] The optional spot key in the database export uses the same encryption and the same checks.
- [x] Security and regression tests, including a wrong password, a modified file and keys that do not belong together.
- [x] Your own spots from the last 5 days come along too, so you can still withdraw them on the new device.

**Phone and tablet.** Built in internal test build 9.3b3. On a computer screen everything stays as it was.
- [x] On a narrow screen the category menu sits behind a button (☰) and slides over the list, instead of pushing the list away.
- [x] The search field spans the full width, and the list is readable: title on top, poster, size and date below.
- [x] Windows (spot, settings) fill the whole screen on a phone.

**Small improvements.** Built in internal test build 9.3b4, after testing 9.3b3.
- [x] Choose a theme in Settings: automatic (like Windows or your phone, the default), always light or always dark.
- [x] A different period for *History to fetch* applies right away, even while fetching is running: shorter stops and cleans up, longer carries on straight away. No restart needed any more.

**Spotter identity.** Built in internal test build 9.3b5.
- [x] With every spot the spotter ID, a fingerprint of the key (SHA-256) and whether the signature matches; shown in an opened spot.
- [x] Spots from before this version get this once in the background, from new to old, over one connection. On by default, can be switched off and paused, with progress; new spots come first.
- [x] Block a spotter by their key: also works when they use a different poster name. Comes along when transferring to another device.
- [x] Withdrawal by the spotter themselves is checked with the stored key, without asking for the spot again.
- [ ] Later: a shared list of blocked spotters (blacklist) from outside.

**My filters, sorting and loading more.** Built in internal test build 9.3b6.
- [x] Your own filters on the left, below the categories, with a name and an icon: on category, genre, format, source, language and subtitles (must match or must not), search words, posters, spotter IDs, size, period and quality.
- [x] Create, edit, delete and reorder; save the current search as a filter. The number of new spots per filter, as with the categories.
- [x] Export filters to and import them from a file; they also come along with the database when transferring and stay when updating.
- [x] Sort by clicking a column header (title, genre, poster, size, age).
- [x] Load more at the bottom of the list, 1,000 spots at a time.
- [x] Refresh also works while the spotter identity of older spots is being filled in.
- Filters in folders and taking over filters from Spotweb or Spotnet: see version 9.6.

**Windows: system tray icon.** Built in internal test build 9.3b7.
Windows only, not in Docker. Optional and off by default; without it everything stays as it is now.
- [x] Optionally an icon in the system tray (bottom right, next to the clock), turned on under Settings > Windows integration. The black window is then out of sight.
- [x] A menu on the icon with *Open* (opens Spotvervanger in your browser) and *Quit* (shuts the app down cleanly). Double-clicking also opens it.
- [x] Reliable: an error at startup stays visible, and after an update the icon comes back by itself.
- [x] Optional: start automatically when you sign in to Windows, off by default.
- [x] Reachable over the network as a setting under Security, instead of only `--host 0.0.0.0`: also works with the icon and when starting automatically (9.3b9). After handing over, the window closes without "Press any key" (9.3b9).

**Comment compatibility with Spotnet.** Built in internal test build 9.3b8.
- [x] Comments from Spotvervanger are visible in Spotnet 3.0 by default (it hides comments from programs it does not recognise). Can be switched off in Settings > Comments.

**Docker: images and platforms.** Since 9.4; see [docs/docker.en.md](docs/docker.en.md).
- [x] Docker images for AMD64 and ARM64.
- [ ] Intended support for Synology, QNAP, Unraid, Proxmox and Raspberry Pi (64-bit).
- [x] Example Docker Compose configuration.
- [x] Distribution through GitHub Container Registry (GHCR).
- [x] Automated multi-architecture builds with GitHub Actions.
- [x] Digitally signed container images.

**Docker: running safely**
- [x] Persistent storage for databases, settings, cache and cryptographic keys (such as your spot key).
- [x] The container runs as a regular user (non-root) by default, with minimal rights and without privileged mode.
- [x] Password protection on by default, but can be turned off (see Web interface security above).
- [x] No universal default password.
- [x] Optional support for Docker secrets.
- [x] Health checks and clean shutdown.

**Docker: integration and updates**
- [x] Works with an existing SABnzbd installation or SABnzbd container.
- [x] The built-in updater is off in Docker; you update by pulling a new container image.
- [x] Tested: database compatibility, migration and rolling back to a previous image. Migration (moving a database into a container) is tested with every build.

**Documentation**
- [x] Installing and using with Docker, in Dutch and English.

### Version 9.5 – NZBGet and saving NZBs to a folder
Released: first as beta [9.5b1](https://github.com/rvdbee/Spotvervanger/releases/tag/v9.5b1), then as [stable 9.5](https://github.com/rvdbee/Spotvervanger/releases/tag/v9.5). At users' request: other download programs besides SABnzbd.

- [x] A *Download program* choice in Settings: SABnzbd (default, as now), NZBGet or save the NZB to a folder. Existing SABnzbd settings keep working.
- [x] NZBGet through its own API: test the connection, fetch categories, send spots and show the queue at the top, just like with SABnzbd.
- [x] Save the NZB to a folder: the NZB goes into a folder you choose, optionally with separate subfolders for movies and series. This works with any program that watches a folder, such as NewsLeecher, Newsbin Pro, GrabIt or Download Station on a Synology NAS.
- [x] Buttons and messages follow your choice, for example "⬇ SAB", "⬇ NZBGet" or "⬇ Save", and "All to NZBGet".
- [x] The NZBGet password is stored the same way as the SABnzbd API key is now: not in the database export and never in an error message.
- [x] Also works in Docker (the folder must then be mounted as a volume).
- [x] README and Docker documentation updated, in Dutch and English.

**Also in 9.5**
- [x] The black window at startup clearly says what to do: open your browser at the address shown (for example http://127.0.0.1:8765) if it does not open by itself, and keep the window open while you use Spotvervanger. That way nobody thinks a black window on its own means it is not working.
- [x] Anyone who accidentally starts the source code (*Source code*) on a PC without Python gets a clear message pointing to the Windows zip (with Python included), instead of an unclear message from Windows or the Microsoft Store.
- [x] A setting to clear the new markers on *Refresh*: what was already new is no longer bold and the + counters for categories and filters start over; only what comes in with that Refresh is new. The default stays as it is now: bold until you restart Spotvervanger.
- [x] Frequently asked questions in the README, in Dutch and English, based on questions from users (for example: I only see a black window; do I need to install Python; can I use Spotnet's SABnzbd).

**Fixed**
- [x] The welcome message on opening only mentions what is actually missing. Right now it also asks for the Usenet details at every start when only the SABnzbd API key is empty, even though spots are coming in. If you choose NZBGet or a folder, you get no message about SABnzbd.
- [x] Docker: the check at startup also looks at the files already in `/data`, not just the folder itself. If the container ran as a different user before (for example first as 1000 and then with `user: "568:568"`), the app says right away that those files belong to another user and which `chown` command fixes it, instead of an unclear database error later.
- [x] Phone: scrolling in the spot window always works. Right now iOS sometimes scrolls the list behind the window, especially just after the comments arrive; they then stay out of view until you tap somewhere in the window. From now on the list behind stays still while the spot window is open.
- [x] The SABnzbd API key no longer ends up in the log. Right now the app writes every request to SABnzbd with its full address to the log (with the tray icon in `data\logs\spotvervanger.log`, in Docker in `docker logs`), including the API key; anyone who shares their log to ask for help shares that key too.
- [x] Spaces at the start or end of the Usenet username and password are removed when saving. They easily slip in when pasting from a password manager or e-mail, and then the server refuses the login while the password looks right. If logging in still fails, the app gives a short tip: check your username (for Eweka your username, not your e-mail address) and your password.

### Version 9.6 – Filters in folders, taking over filters from Spotweb and Spotnet, and Newznab
Released: first as beta [9.6b2](https://github.com/rvdbee/Spotvervanger/releases/tag/v9.6b2) and [9.6b4](https://github.com/rvdbee/Spotvervanger/releases/tag/v9.6b4), then as [stable 9.6](https://github.com/rvdbee/Spotvervanger/releases/tag/v9.6). 9.6b1 and 9.6b3 were internal test versions. Builds on My filters from 9.4. The Newznab API is in the same version, and the app is faster with long lists.

**Filters in folders**
- [x] Group your filters in folders under My filters, for example a folder "Series" with "Dutch series" and "4K series". Folders can be collapsed and expanded, given a name and an icon, and reordered.
- [x] Move a filter to another folder; deleting a folder first asks what should happen to the filters in it.
- [x] Folders come along when exporting and importing filters and when transferring the database. Filters from a 9.4 or 9.5 export simply arrive without a folder.

**Taking over filters from Spotweb and Spotnet**
- [x] Import from Spotweb: the XML file from *Download your filters*. Categories, subcategories, title, poster, tag, spotter ID, size and age come along. Spotweb calculates the spotter ID the same way Spotvervanger does, so filters on spotter ID work right away. Spotweb's folder layout is taken over as far as possible.
- [x] Import from Spotnet: the `filters.xml` file from Spotnet's settings folder. The regular filters (category, subcategory, title, poster, tag) are converted.
- [x] Anything that does not fit, such as sorting, notifications or a complicated combination, is skipped. You see beforehand, per filter, what comes along and what does not, and choose which ones to import.
- [x] The file is read safely: data only, never executable code or references to outside sources.

**Newznab API for Sonarr, Radarr, Prowlarr and similar programs**
At a user's request: Spotvervanger (for example in Docker) can act as a Newznab indexer, like Spotweb can. Programs such as Sonarr, Radarr, Lidarr, Prowlarr and NZBHydra2 can then search your spots automatically and fetch the NZB.
- [x] A Newznab-compatible API, enabled in Settings and off by default.
- [x] Always with its own API key, even when password protection of the web interface is off. Builds on the web interface security from 9.4.
- [x] Search by text, and for series by title with season and episode. The app already partly recognises series.
- [x] Spotnet categories mapped to the standard Newznab categories (movies, TV, music, books), and the NZB available through the API.
- [x] Withdrawn spots and posters you have blocked are left out of the results.
- [x] Optional search by ID (IMDb, TVDB), like Spotweb: the app then looks up the title for that ID at TVMaze or IMDb. This is a separate option that is off by default, because Spotvervanger otherwise only connects to your Usenet server, SABnzbd or NZBGet, GitHub and (if you choose so) external images. Only the ID is sent out. Without this option Sonarr and Radarr simply search by title.

**Also in 9.6: updating from your phone**
Up to and including 9.5, updating only worked on the PC where Spotvervanger runs (via 127.0.0.1). That rule dated from 9.0, when the web interface did not have a password yet.
- [x] Updating to a new version also works from your phone or another PC, but only when you are logged in with a password (Settings > Security). If the network is open without a password, updating stays possible on the PC itself only.
- [x] Only an official, signed version from GitHub is installed, as before, with a test start first and an automatic fallback to the previous version if the new one does not start properly.
- [x] On the phone you see that Spotvervanger is restarting, after which the page carries on by itself. You stay logged in.
- [x] Going back to the previous version, *Restart now* and the desktop shortcut stay on the PC itself only. Otherwise rolling back would let someone on the network restore an older version with a known vulnerability.
- [x] Docker does not change: there you update with a new image.

**Also in 9.6: faster with long lists and less traffic**
From a review of the code for speed. The app was not slow, but there was something to gain with long lists and on a phone.
- [x] Ticking a box, selecting everything, opening other versions and loading more at the bottom no longer redraw the whole list, only what changes. With 5,000 rows a single tick took 1.6 seconds on a PC; now 0.06 seconds. On a slow phone it saves seconds.
- [x] Devices that connect over the network, such as your phone, get the list, the script and the styles compressed (gzip). A list of 1,000 spots goes from 333 KB to 67 KB. Nothing changes on the PC itself, and no new package is needed.
- [x] A tab that is not visible (in the background, or a phone in your pocket) no longer asks for the status and the queue. That was 26 requests a minute. When you come back, everything is up to date at once.

**Fixed**
- [x] After an update the browser could keep using the script and styles of the previous version for a while, until Ctrl+F5. New parts were then missing or did nothing. The address of the script and the styles now follows the content of the file, and a tab that was still open reloads itself.
- [x] Shift-clicking to select a range also works properly after you have opened or closed other versions.
- [x] iPhone with Spotvervanger as an app on the home screen: the bottom edge of the screen could fall out of view (not in Safari itself). In a filter you could then not reach *Save*, and the bar for sending all ticked spots at once was not visible. On a phone that bar and the messages are now at the top, and every window keeps room at the bottom.
- [x] Safari on the iPhone (since beta 9.6b4): opening a spot took up to almost a second there, mostly with a long list, while other browsers showed it at once. Safari inspects every form that is added to the page, and the comment box under a spot was such a form. The comment box is built differently now and a spot appears at once again. Commenting works as before.
- [x] The image of a spot opens full size inside the app, on top of the spot (since beta 9.6b4). As an app on the iPhone home screen the image replaced the app and there was no way back to the spot. A tap, the cross or Esc closes the image; Ctrl+click still opens it in a new tab.
- [x] Taps respond more directly on the iPhone (since beta 9.6b4): after a tap Safari no longer waits for a second tap. Double-tap zoom is gone; pinch to zoom still works.

### Version 9.7 – Small improvements
No longer a version of its own. The logo is already in 9.6.4; the other small wishes from users move into 10.0 (see *Small improvements* there).

**Docker**
- [x] A logo for the container on your NAS dashboard (already released in 9.6.4). CasaOS takes it from the compose file (`x-casaos`), Unraid from a label in the image. Plain Docker skips those lines. The icon is also in the repository as a larger picture (256 pixels), and the Docker guide explains how to set it in CasaOS and Unraid.

### Version 10.0 – Native Linux support and a Mac package
Released: first as beta [10.0b5](https://github.com/rvdbee/Spotvervanger/releases/tag/v10.0b5), then as [stable 10.0](https://github.com/rvdbee/Spotvervanger/releases/tag/v10.0). 10.0b1 up to and including 10.0b4 were internal test versions. Builds on the platform-independent code from the Docker version (9.4). For macOS there is a package without Apple signing, for Macs with Apple Silicon and for now also for Intel Macs. Installing and starting is described in [Spotvervanger on Linux and macOS](docs/linux-macos.en.md).

**Platforms**
- [x] Native Linux AMD64 (x64) and Linux ARM64, including Raspberry Pi with a 64-bit operating system, alongside Windows x64, from one shared codebase.
- [x] macOS on Macs with Apple Silicon (ARM64) and Intel (x64), as a ready-made package in the same way as on Linux. The package is not signed by Apple, because that needs a paid Apple developer account. The first time, you allow Spotvervanger yourself in *System Settings > Privacy & Security*, or you install it with one command in Terminal. After that, updating from within the app works without further prompts from macOS. Aimed at recent macOS versions that still get security updates from Apple; the package needs macOS 12 or newer. The Intel version comes out as long as GitHub has Intel Macs to test on (macOS 26 is the last macOS for Intel Macs; GitHub has not announced an end date yet). After that there are no new Intel versions: the last Intel version keeps working, but gets no more updates.
- [x] A ready-made package per platform with Python included (on Linux and macOS for example via Python Build Standalone). No separate Python installation or root rights needed.
- [x] Start scripts `start.sh` and `start-demo.sh` (Linux and macOS).
- [x] Usable on a Linux desktop, on a Mac and on a server without a screen (headless).
- [x] Integration with SABnzbd and NZBGet, and saving NZBs to a folder.
- [x] Windows settings only shown on Windows.
- [x] Existing Windows installations update to 10.0 without reinstalling.

**Updater for all platforms**, keeping the current security (Docker keeps updating through a new image)
- [x] Detects the operating system and processor by itself and picks the right package.
- [x] Signed release manifests, with the same trusted public key.
- [x] Before any new code runs: checks of platform, processor, file size, SHA-256 and signature.
- [x] Stable and beta updates, a self-test before activating and automatic fallback when an update fails. Database, settings and data are kept.
- [x] Safe unpacking of ZIP and TAR.GZ: protection against path traversal, unsafe symlinks and excessive decompression.
- [x] Works with the 9.x updater, so everyone can move to 10.0 without problems.

**Building and releasing with GitHub Actions**
- [x] One build matrix for Windows x64, Linux x64, Linux ARM64, macOS ARM64 and macOS x64 (on GitHub's macOS runners; macOS x64 until GitHub stops offering Intel Macs).
- [x] Per platform, automatically: fetch and verify the Python runtime, install the pinned dependencies, assemble the package, run self-tests and security and regression tests, test installing, starting, updating and fallback, and check Python and the bundled components for vulnerabilities.
- [x] Generate SHA-256 hashes and release manifests, sign all manifests, and publish only when all checks pass.
- [x] Release files such as `Spotvervanger-10.0-windows.zip`, `Spotvervanger-10.0-linux-x64.tar.gz`, `Spotvervanger-10.0-linux-arm64.tar.gz`, `Spotvervanger-10.0-macos-arm64.tar.gz` and `Spotvervanger-10.0-macos-x64.tar.gz`.
- [x] The private signing key is only available to the authorised release workflow, not to regular tests, pull requests from outside or other workflows.
- Goal: every new version is built, tested, signed and published for all platforms automatically, without manual work.

**Documentation**
- [x] README in Dutch and English, with installing and starting on Linux and macOS (including the one-time approval on the Mac), supported distributions and minimum system requirements.
- [x] SECURITY.md and a description of the updater for all platforms.

**Small improvements** (wishes from users, for all platforms)
- [x] On a wide screen the list slides in next to an opened spot, so the columns on the right (such as size and date) stay visible. The opened spot is marked in the list.
- [x] New spots stand out better, also in the dark theme: a coloured stripe on the left and a slightly different background, next to the bold title.
- [x] Windows: `start.bat` says so clearly when unzipping was not finished (a part of the program is missing), instead of a bare error message from Python.
- [x] A cross in the search field: one click empties the field and shows everything again. The same in every browser, also on a phone.
- [x] Your own category or subfolder for every kind of spot, also for books, music, games, applications and adult, with SABnzbd, NZBGet and *Save NZB to a folder*. What you leave empty does what it always did.
- [x] *Group variants* stays the way you set it, also after reloading the page.
- [x] The cross that closes an opened spot stays in view while you scroll, and is larger on a phone.
- [x] A picture when you point at a title (a setting, off by default): rest the mouse on a title in the list for a moment and the picture of that spot appears, so you do not have to open every spot. Only pictures from Usenet, and not with the choice *No images*. Nothing changes on a phone or tablet without a mouse.

**Also in 10.0: faster, lighter and sturdier**
After the built-in SABnzbd was built, the whole code was reviewed for security, speed and memory use.
- [x] Sorting by title or size is about a fifth faster on a large database (measured on 2.5 and 5 million spots), and opening Series after new spots were fetched now only looks at the new spots.
- [x] Less memory: every part that reads the database keeps 16 MB for that instead of 64 MB, and releases it when it is done.
- [x] The script and the styling stay in the browser until there is a new version of the app, and the page asks for less in the background.
- [x] A search that takes too long stops with a message. Refresh, Save and the automatic fetching at the same moment start just one fetch round together. The search index for descriptions continues after an unexpected error.
- [x] Fetching copes better with a Usenet server that answers something unexpected or that almost stalls, and small security improvements.
- [x] More guards with every build: a style check, a speed test on a large database, the browser tests also in WebKit (the engine of Safari) and a fixed trial with damaged input. The tools of the build pipeline are pinned with versions and hashes.

**Fixed** (after reports from users of the beta and of 9.6.4)
- [x] Windows: a package that came in through a download program such as SABnzbd starts again. With its default settings SABnzbd puts an extension behind every file whose kind it does not know, and unpacks a zip inside the download. After that the app did not start (*No module named spotapp*). The package now puts those names back by itself when it starts, and Python's library is no longer in it as a zip.
- [x] The page no longer stays empty on a Windows PC where the system marks scripts and styles as plain text. The browser then refused them, and you only saw the frame without spots. The app now states for every part of the page what kind of file it is.
- [x] The page does not ask for the state again while the previous answer is still on its way. On a slow computer the requests piled up, and then *Save* under Settings, for example, took long, mostly in Safari.
- [x] When you choose another category or another filter, or search for something, the list starts at the top again instead of at the height where you were.
- [x] The *Copy API key* button of the Newznab API also works when you open the app over http on an IP address.
- [x] Safari: the *Also search in descriptions* checkbox in the search bar is a normal checkbox again.

**SABnzbd (possible extensions)**
- [x] Optional built-in SABnzbd on Windows: on request Spotvervanger downloads the official SABnzbd for Windows from the SABnzbd team, sets it up with your Usenet details, and starts and stops it together with Spotvervanger. A new version of SABnzbd comes with an update of Spotvervanger. On Linux and macOS there is no built-in SABnzbd: the SABnzbd team does not make a package for those that works without installing. An existing SABnzbd keeps working on all platforms as it does now.

### Version 10.1 – Following downloads, and requests for the list and the opened spot
Released as [stable 10.1](https://github.com/rvdbee/Spotvervanger/releases/tag/v10.1). 10.1b1, 10.1b2 and 10.1b3 were internal test versions.

**Setting up the columns in the list yourself**
In the list the columns Genre, Poster, Size and Age have a fixed width; the title gets what is left. On a tablet or a smaller screen you may want that differently.
- [x] In Settings, choose which columns you see in the list.
- [x] Drag the width of a column, also on a touch screen, with a button that puts the default widths back.
- [x] Both are off by default: if you set nothing, the list stays as it was. The choice applies per device, so you can set up a tablet differently from your PC.

**Opened spot**
- [x] Everything the poster ticked when posting: the format, the source, the language (subtitles and spoken language) and all genres, and for music, games and applications whatever belongs to those. Nothing extra is fetched.
- [x] Links in comments can be clicked, just like in the description. A bare address in the text becomes a link by itself.

**Following downloads in SABnzbd**
- [x] A *Downloads* screen: progress per download, pause, resume and cancel, and the latest downloads from the SABnzbd history with any errors. Also with the built-in SABnzbd.

**An icon per category in the list**
In *All*, movies, series, books, music, games and applications are mixed. What kind of spot it is you could only tell from the genre and the labels.
- [x] In *All*, and in a filter without a category of its own, a small coloured icon of the category with every spot.
- [x] Switched on in Settings, per device. It is off by default: if you set nothing, the list stays as it was.

**Docker**
- [x] At startup the log says which user the container runs as. If there is a `PUID` or `PGID`, or `user:` was put under `environment:` by mistake, it also says how to do it instead. More explanation in the documentation, with the steps for a Synology.

**External blacklists and whitelists**
Spotnet hides spots from spotters on a blacklist that is updated once a day.
- [x] Spotnet's blacklist and whitelist, and other lists you add yourself. Each list can be switched on and off, its address can be changed, and you see how many spots it hides.
- [x] Your own choice comes first: a spotter you trust stays visible.
- [x] Hiding, not deleting. Nothing about you goes to the website of a list.
- [x] Hiding movies and series with only one attribute, like Spotnet does: those are test messages.

**Small improvements**
- [x] Operating the built-in SABnzbd on the *Downloads* screen instead of under Settings, and clearing the latest downloads.
- [x] A message instead of an error page when an NZB cannot be downloaded, and seeing beforehand that a spot has no NZB.

### Ideas
Not scheduled yet and without a version number. An idea may end up in a new release later.

**Fetching comments in the background**
Right now the app only fetches comments when you press the button on a spot; for older spots that can take ten seconds or more. The idea: collect comments in advance, in the background. Whether this happens depends on demand from users.
- [ ] A setting, off by default, with a period you choose yourself (for example 90 days, 1 year or everything).
- [ ] Comments go into a separate database, as with search in descriptions. The main database does not change, so the list and search do not get slower. With its own clear button.
- [ ] Fetching over one connection of its own with low priority. It waits while spots are being fetched or SABnzbd is downloading.
- [ ] In the background only the headers (which comment belongs to which spot). The text only comes in when you open a spot, and then takes tenths of a second.
- [ ] A counter in the list with the number of comments per spot.
- [ ] First measure how many comments the newsgroup holds, to decide the default period.

**Setting the order of the columns in the list yourself**
Since 10.1 you choose in Settings which columns you see in the list and how wide they are. The order is still fixed. The idea: choosing that yourself as well.
- [ ] In Settings, choose the order of the columns in the list.
- [ ] It is off by default: if you set nothing, the list stays as it is now.

**Choosing the app's port in Settings**
The app listens on port 8765. Right now you can only choose another port when starting, with the `--port` option, or in Docker with `ports:` in the compose file. The idea: being able to choose the port in Settings as well.
- [ ] In Settings, choose the port of the app.
- [ ] If you set nothing, the port stays 8765.

### Ongoing
- [ ] Regular Python and dependency updates
- [ ] Bug fixes and performance improvements
- [ ] Improvements based on user feedback

### Possibly later
Not planned, only if there is demand.
- [ ] Optional encryption of stored credentials

### Release and versioning policy
Spotvervanger stays one product with several forms of distribution.

Release order:
1. Internal test builds, not published: 9.3b1 (search in descriptions), 9.3b2 (web interface security), 9.3b3 (database and spotter identity export and import, and a view for phone and tablet), 9.3b4 (choose a theme, history setting applies right away), 9.3b5 (spotter identity), 9.3b6 (My filters, sorting and loading more), 9.3b7 (system tray icon on Windows), 9.3b8 (comment compatibility with Spotnet), 9.3b9 (network as a setting, system tray window) 9.3b10 (Save also stores Security, Restart now button) and 9.4a1/9.4a2 (Docker).
2. Public betas of 9.4, the first published versions after 9.2: everything from the internal test builds, plus Docker for AMD64 and ARM64, alongside the regular Windows release. Extra betas for bug fixes and security testing where needed.
3. 9.4 stable: all parts fully tested.
4. 9.5: NZBGet and saving NZBs to a folder. Beta 9.5b1 first, then 9.5 stable.
5. 9.6: filters in folders, taking over filters from Spotweb and Spotnet, a Newznab API, updating from your phone and a faster list. Betas 9.6b2 and 9.6b4 first (9.6b1 and 9.6b3 were internal test versions), then 9.6 stable.
6. 9.7 will not be a version of its own: the logo for the container on your NAS dashboard is already in 9.6.4, the other small improvements move into 10.0.
7. 10.0: native Linux support and a Mac package (Apple Silicon, and Intel as long as GitHub can test on it), with the small improvements that were planned for 9.7 and a built-in SABnzbd on Windows. Beta 10.0b5 first (10.0b1 up to and including 10.0b4 were internal test versions), then 10.0 stable.
8. 10.1: following downloads in SABnzbd, external blacklists and whitelists, and requests from users for the list and the opened spot. 10.1b1 up to and including 10.1b3 were internal test versions, then 10.1 stable.

Further development stays dependent on user feedback and interest.

- One shared codebase, one roadmap and one version number for all supported platforms.
- One Git tag per release and one shared changelog, with platform-specific changes where needed.
- One GitHub Issues list.
- Security updates come out for all platforms at the same time.
- Databases and settings stay platform-independent where possible; platform-specific features live in separate modules.
- Updates: Windows keeps the built-in, digitally signed updater; Docker updates through a new container image; native Linux and macOS get the same signed updater in 10.0, with a package per platform.
- Not every release has to bring new features for every platform. 9.4, for example, comes out for both Windows and Docker.

### Ongoing principles
- No telemetry, tracking or advertising.
- No mandatory registration and no mandatory external cloud services.
- No administrator rights required.
- No separate Python installation required.
- Dutch and English interface.
- Secure software distribution.
- Existing user data is preserved, and existing Windows users see no regressions.
- Security and privacy by design, without unnecessary complexity: secure defaults, but the user stays in control.
- No mandatory MFA and no extensive user and permission management: Spotvervanger is and stays a simple download application.
- Python 3.14 stays the base for now and receives security updates. A move to Python 3.15 is not combined with introducing a new platform.
- macOS from 10.0 as a package without Apple signing, for recent macOS versions on Apple Silicon and, as long as GitHub can test on it, Intel. A paid Apple developer account and the Mac App Store are not planned. Further platforms depend on user interest.
- No fixed release dates.
- Free and open source, with one codebase for all platforms and no unnecessary dependencies.

---

Deze roadmap is indicatief en kan veranderen. / This roadmap is indicative and may change.
