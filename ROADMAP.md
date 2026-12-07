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

## Versie 9.2 – Gepland
- [ ] Nieuwe Python-versie met bijgewerkte componenten
- [ ] Beveiligingsverbeteringen naar aanleiding van een externe review ([#23](https://github.com/rvdbee/Spotvervanger/issues/23) t/m [#27](https://github.com/rvdbee/Spotvervanger/issues/27)):
  - [ ] Een spot wordt altijd echt naar SABnzbd gestuurd; alleen de demo-modus slaat dat over, niet de message-id van een spot.
  - [ ] Bewaarde NZB's en afbeeldingen krijgen een unieke bestandsnaam, zodat spots elkaars bestanden niet kunnen krijgen.
  - [ ] Afbeeldingen alleen ophalen voor spots die in de database staan.
  - [ ] Een gewone spot met een titel als "Delete iemand@... - uitleg" wordt niet meer als intrekbericht gezien.
  - [ ] Grenzen aan het geheugen voor geopende spots en aan de grootte van verzoeken.
  - [ ] SECURITY.md aangevuld met zwaktes die uit het Spotnet-protocol zelf komen.
- [ ] Sneller openen: de zoekbalk is meteen te gebruiken (met de cursor erin), taal, status en lijst worden tegelijk opgehaald, en de lijst wordt in stukjes opgebouwd (eerst wat je ziet), zodat de browser niet meer stilstaat.
- [ ] SABnzbd sneller bereiken: bij `localhost` direct 127.0.0.1 gebruiken (Windows probeert eerst IPv6 en verliest daar 2 seconden per aanroep) en de verbinding hergebruiken.

## Versie 9.3 – Zoeken in omschrijvingen (gepland)
Optioneel en standaard uit. Het gewone zoeken op titel, afzender en tag wordt er nooit trager van.
- [ ] Zoeken in de omschrijvingen van spots, niet alleen in titel, afzender en tag. Aan te zetten in Instellingen; daarna staat in de zoekbalk het vinkje *Ook zoeken in omschrijvingen*.
- [ ] Eigen, aparte zoekdatabase. Die kun je los wissen zonder dat er iets uit de gewone database verdwijnt; de gewone database wordt er niet voor aangepast.
- [ ] Zelf kiezen hoe ver terug: 30 dagen, 90 dagen (standaard bij aanzetten), 1, 3, 5 of 10 jaar, of alles. Bij een langere periode worden alleen de ontbrekende omschrijvingen opgehaald; bij een kortere periode worden de oudere uit de zoekdatabase gehaald.
- [ ] Ophalen gebeurt op de achtergrond, nieuwste spots eerst, via eigen verbindingen met je Usenet-server (standaard 2, instelbaar). Het gewone ophalen van spots en je downloads gaan altijd voor, en de belasting van processor en schijf wordt beperkt.
- [ ] Voortgang zichtbaar: aantal verwerkte spots, snelheid, resterende tijd en grootte van de zoekdatabase. Pauzeren en hervatten kan, en na afsluiten en opnieuw starten gaat het vanzelf verder.
- [ ] Nieuwe spots worden automatisch meegenomen; ingetrokken spots verdwijnen ook uit de zoekdatabase.
- [ ] Alleen tekst: afbeeldingen en NZB's worden niet opgehaald. Omschrijvingen die niet meer bij je Usenet-provider staan, worden onthouden en niet steeds opnieuw opgevraagd.
- [ ] Technisch: SQLite FTS5 met accentongevoelig zoeken (bijvoorbeeld *cafe* vindt ook *café*) en zoeken op het begin van woorden.

## Versie 10.0 – Officiële Linux-ondersteuning
Gepland; de uitvoering volgt bij de ontwikkeling van versie 10.0. macOS valt voorlopig buiten de scope.

**Platforms**
- [ ] Windows x64, Linux x64 en Linux ARM64, met één gezamenlijke broncode.
- [ ] Een kant-en-klaar pakket per platform, met Python erin (onder Linux bijvoorbeeld via Python Build Standalone). Geen aparte Python-installatie of rootrechten nodig.
- [ ] Startscripts `start.sh` en `start-demo.sh`.
- [ ] Te gebruiken op een Linux-desktop en op een server zonder scherm (headless).
- [ ] Onderzoeken: Raspberry Pi met een 64-bits besturingssysteem.
- [ ] Windows-instellingen alleen zichtbaar onder Windows.
- [ ] Bestaande Windows-installaties werken zonder herinstallatie bij naar 10.0.

**Updater voor alle platformen**, met behoud van de huidige beveiliging
- [ ] Herkent zelf het besturingssysteem en de processor en kiest het juiste pakket.
- [ ] Ondertekende releasemanifesten, met dezelfde vertrouwde publieke sleutel.
- [ ] Voordat er nieuwe code draait: controle van platform, processor, bestandsgrootte, SHA-256 en handtekening.
- [ ] Stabiele en bèta-updates, een selftest vóór het activeren en automatisch terugvallen bij een mislukte update. Database, instellingen en gegevens blijven behouden.
- [ ] Veilig uitpakken van ZIP en TAR.GZ: bescherming tegen path traversal, onveilige symlinks en te veel uitgepakte data.
- [ ] Werkt samen met de updater van 9.x, zodat iedereen probleemloos naar 10.0 overstapt.

**Bouwen en uitbrengen met GitHub Actions**
- [ ] Eén buildmatrix voor Windows x64, Linux x64 en Linux ARM64.
- [ ] Per platform automatisch: de Python-runtime ophalen en controleren, de vastgelegde afhankelijkheden installeren, het pakket samenstellen, selftests en beveiligings- en regressietests draaien, installeren, starten, bijwerken en terugvallen testen, en controleren op kwetsbaarheden in Python en de meegeleverde onderdelen.
- [ ] SHA-256 en releasemanifesten maken, alle manifesten ondertekenen en pas publiceren als alle controles slagen.
- [ ] Releasebestanden zoals `Spotvervanger-10.0-windows.zip`, `Spotvervanger-10.0-linux-x64.tar.gz` en `Spotvervanger-10.0-linux-arm64.tar.gz`.
- [ ] De private ondertekeningssleutel is alleen beschikbaar voor de bevoegde releaseworkflow, niet voor gewone tests, pull requests van buitenaf of andere workflows.
- Doel: elke nieuwe versie wordt voor alle platformen automatisch gebouwd, getest, ondertekend en gepubliceerd, zonder handwerk.

**Documentatie**
- [ ] README in het Nederlands en Engels, met installeren en starten onder Linux, ondersteunde distributies en minimale systeemeisen.
- [ ] SECURITY.md en een beschrijving van de updater voor alle platformen.

**SABnzbd (idee)**
- [ ] Downloads volgen in Spotvervanger: voortgang per download, pauzeren, hervatten en annuleren, en de geschiedenis van SABnzbd met eventuele fouten.
- [ ] Optioneel een ingebouwde SABnzbd: op verzoek haalt Spotvervanger de officiële portable versie op, stelt hem in met je Usenet-gegevens en houdt hem bij met updates. Eerst onder Windows; onder Linux volgt dit in een latere bèta van versie 10. Een bestaande SABnzbd blijft op alle platformen gewoon werken.

## Doorlopend
- [ ] Periodieke Python- en dependency-updates
- [ ] Bugfixes en prestatieverbeteringen
- [ ] Verbeteringen op basis van gebruikersfeedback

## Mogelijk later: gebruik via het netwerk
Niet gepland, alleen als er vraag naar is. Lokaal gebruik blijft standaard eenvoudig, zonder verplichte login of HTTPS.
- [ ] HTTPS met een eigen certificaat
- [ ] Wachtwoordbeveiliging
- [ ] Optionele versleuteling van opgeslagen inloggegevens

## Blijvende uitgangspunten
- Geen telemetrie of tracking.
- Geen verplichte registratie.
- Geen administratorrechten nodig.
- Geen aparte Python-installatie nodig.
- Nederlandstalige en Engelstalige interface.
- Veilige softwaredistributie.
- Bestaande gebruikersgegevens blijven behouden.
- Veilig ontworpen, zonder onnodige complexiteit.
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

### Version 9.2 – Planned
- [ ] New Python version with updated components
- [ ] Security improvements following an external review ([#23](https://github.com/rvdbee/Spotvervanger/issues/23) to [#27](https://github.com/rvdbee/Spotvervanger/issues/27)):
  - [ ] A spot is always really sent to SABnzbd; only demo mode skips that, not the message-id of a spot.
  - [ ] Saved NZBs and images get a unique file name, so spots cannot get each other's files.
  - [ ] Images are only fetched for spots that are in the database.
  - [ ] A regular spot with a title like "Delete someone@... - explanation" is no longer taken for a withdrawal.
  - [ ] Limits on the memory for opened spots and on the size of requests.
  - [ ] SECURITY.md extended with weaknesses that come from the Spotnet protocol itself.
- [ ] Faster start: the search bar is usable right away (with the cursor in it), language, status and list are fetched at the same time, and the list is built in small parts (what you see first), so the browser no longer freezes.
- [ ] Reach SABnzbd faster: use 127.0.0.1 directly for `localhost` (Windows tries IPv6 first and loses 2 seconds per call there) and reuse the connection.

### Version 9.3 – Search in descriptions (planned)
Optional and off by default. Regular search on title, poster and tag never gets slower because of it.
- [ ] Search in spot descriptions, not just in title, poster and tag. Enable it in Settings; the search bar then shows the checkbox *Also search in descriptions*.
- [ ] Its own, separate search database. You can clear it on its own without losing anything from the regular database; the regular database is not changed for it.
- [ ] Choose how far back: 30 days, 90 days (default when enabled), 1, 3, 5 or 10 years, or everything. With a longer period only the missing descriptions are fetched; with a shorter period the older ones are removed from the search database.
- [ ] Fetching happens in the background, newest spots first, over separate connections to your Usenet server (2 by default, adjustable). Regular spot fetching and your downloads always come first, and CPU and disk load are kept low.
- [ ] Progress shown: number of spots processed, speed, time remaining and size of the search database. You can pause and resume, and after closing and restarting it continues by itself.
- [ ] New spots are included automatically; withdrawn spots are also removed from the search database.
- [ ] Text only: images and NZBs are not fetched. Descriptions no longer available at your Usenet provider are remembered and not requested again and again.
- [ ] Technical: SQLite FTS5 with accent-insensitive search (for example *cafe* also finds *café*) and matching on the start of words.

### Version 10.0 – Official Linux support
Planned; the work follows when version 10.0 is developed. macOS is out of scope for now.

**Platforms**
- [ ] Windows x64, Linux x64 and Linux ARM64, from one shared codebase.
- [ ] A ready-made package per platform with Python included (on Linux for example via Python Build Standalone). No separate Python installation or root rights needed.
- [ ] Start scripts `start.sh` and `start-demo.sh`.
- [ ] Usable on a Linux desktop and on a server without a screen (headless).
- [ ] To investigate: Raspberry Pi with a 64-bit operating system.
- [ ] Windows settings only shown on Windows.
- [ ] Existing Windows installations update to 10.0 without reinstalling.

**Updater for all platforms**, keeping the current security
- [ ] Detects the operating system and processor by itself and picks the right package.
- [ ] Signed release manifests, with the same trusted public key.
- [ ] Before any new code runs: checks of platform, processor, file size, SHA-256 and signature.
- [ ] Stable and beta updates, a self-test before activating and automatic fallback when an update fails. Database, settings and data are kept.
- [ ] Safe unpacking of ZIP and TAR.GZ: protection against path traversal, unsafe symlinks and excessive decompression.
- [ ] Works with the 9.x updater, so everyone can move to 10.0 without problems.

**Building and releasing with GitHub Actions**
- [ ] One build matrix for Windows x64, Linux x64 and Linux ARM64.
- [ ] Per platform, automatically: fetch and verify the Python runtime, install the pinned dependencies, assemble the package, run self-tests and security and regression tests, test installing, starting, updating and fallback, and check Python and the bundled components for vulnerabilities.
- [ ] Generate SHA-256 hashes and release manifests, sign all manifests, and publish only when all checks pass.
- [ ] Release files such as `Spotvervanger-10.0-windows.zip`, `Spotvervanger-10.0-linux-x64.tar.gz` and `Spotvervanger-10.0-linux-arm64.tar.gz`.
- [ ] The private signing key is only available to the authorised release workflow, not to regular tests, pull requests from outside or other workflows.
- Goal: every new version is built, tested, signed and published for all platforms automatically, without manual work.

**Documentation**
- [ ] README in Dutch and English, with installing and starting on Linux, supported distributions and minimum system requirements.
- [ ] SECURITY.md and a description of the updater for all platforms.

**SABnzbd (idea)**
- [ ] Follow downloads in Spotvervanger: progress per download, pause, resume and cancel, and the SABnzbd history with any errors.
- [ ] Optional built-in SABnzbd: on request Spotvervanger fetches the official portable version, sets it up with your Usenet details and keeps it up to date. Windows first; on Linux this follows in a later beta of version 10. An existing SABnzbd keeps working on all platforms as it does now.

### Ongoing
- [ ] Regular Python and dependency updates
- [ ] Bug fixes and performance improvements
- [ ] Improvements based on user feedback

### Possibly later: network access
Not planned, only if there is demand. Local use stays simple by default, without mandatory login or HTTPS.
- [ ] HTTPS with your own certificate
- [ ] Password protection
- [ ] Optional encryption of stored credentials

### Ongoing principles
- No telemetry or tracking.
- No mandatory registration.
- No administrator rights required.
- No separate Python installation required.
- Dutch and English interface.
- Secure software distribution.
- Existing user data is preserved.
- Secure by design, without unnecessary complexity.
- Free and open source, with one codebase for all platforms and no unnecessary dependencies.

---

Deze roadmap is indicatief en kan veranderen. / This roadmap is indicative and may change.
