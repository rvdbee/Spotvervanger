# Beveiliging / Security

*English below.*

## Een beveiligingsprobleem melden

Vind je een beveiligingsprobleem in Spotvervanger, meld het dan niet in een openbaar issue maar via
**Security → Report a vulnerability** ([formulier](https://github.com/rvdbee/Spotvervanger/security/advisories/new)).
Alleen de maker ziet die melding. Beschrijf wat er mis kan gaan en hoe je het kunt nadoen. Lukt melden daar niet,
open dan een issue zonder details en vraag om contact.

## Welke versies

Fixes komen in de nieuwste versie (en de nieuwste bètaversie). Vanaf 9.0 biedt de app een nieuwe versie zelf aan.

## Hoe de app je beschermt

- **Alleen ondertekende updates** (vanaf 9.0b4). Bij elke versie hoort `Spotvervanger-<versie>-update.json` met
  de grootte en SHA-256 van de zip, ondertekend met een geheime RSA-sleutel (3072 bits). De app kent de publieke
  sleutel (`UPDATE_KEYS` in `spotapp/update.py`) en installeert niets als de handtekening ontbreekt of niet klopt.
  Vanaf 10.0 heeft elk pakket (de Windows-zip, Linux x64 en ARM64, macOS Apple Silicon en Intel) een eigen
  ondertekend manifest waar het platform in staat; de app neemt alleen het manifest en het pakket van zijn eigen
  platform aan. Een pakket wordt eerst helemaal nagekeken en pas daarna uitgepakt: alleen gewone bestanden en mappen
  binnen de map van die versie (geen koppelingen, apparaatbestanden of paden daarbuiten), met een grens aan aantal en
  grootte, en uit het pakket komt alleen mee of een bestand uitvoerbaar is, niet de eigenaar of andere rechten.
- **Alleen je eigen pc**: standaard luistert de app alleen op `127.0.0.1`. Verzoeken via een onbekende hostnaam
  en opdrachten van andere websites worden geweigerd, en elke pagina gaat met beveiligingsheaders
  (Content-Security-Policy, X-Frame-Options en dergelijke) de deur uit.
- **Wachtwoord via het netwerk** (vanaf 9.4): wie de app via het netwerk gebruikt (`--host 0.0.0.0`, een reverse
  proxy, Docker), moet standaard inloggen; zolang er geen wachtwoord is, is het netwerk dicht. Het wachtwoord
  staat alleen als Argon2id-hash (64 MiB, 3 rondes) in `data/auth.db`. Een sessie is een willekeurig cookie van
  256 bits (HttpOnly, SameSite=Lax, via HTTPS ook Secure) dat alleen als SHA-256 wordt bewaard; hij vervalt na
  30 dagen of eerder (*Automatisch uitloggen*), en een nieuw wachtwoord logt alle andere apparaten uit. Raden wordt
  afgeremd: na 5 mislukte pogingen moet een adres (bij IPv6 een /64) steeds twee keer zo lang wachten, tot een uur,
  en over alle adressen samen kan het hooguit 100 keer per uur. Het wachtwoord via het netwerk uitzetten, een
  nieuw instellen of het verwijderen vraagt het huidige wachtwoord (behalve op de pc zelf zonder wachtwoordvraag).
  Een verzoek met `X-Forwarded-For` of een andere proxy-header geldt nooit als "de pc zelf".
- **Docker** (vanaf 9.4): daar is geen "pc zelf"; ook `127.0.0.1` moet inloggen (met `network_mode: host` zou elk
  proces op de NAS anders zonder wachtwoord binnenkomen). Het eerste wachtwoord gaat via een eenmalige instellink uit
  het log (een uur geldig, alleen als SHA-256 bewaard, afgeremd als raden), `--set-password` of een Docker secret.
  `X-Forwarded-For` geldt alleen van `SPOTAPP_TRUSTED_PROXIES` (standaard niemand). De container draait als
  gebruiker 1000, alleen-lezen, zonder capabilities en met `no-new-privileges`; het image bevat alleen de vastgezette
  Python-basis en de pakketten uit `requirements.lock` (op hash), wordt bij elke build op bekende kwetsbaarheden
  nagekeken (Grype) en wordt bij publiceren ondertekend (cosign) met een herkomstverklaring.
- **CSRF-token** (vanaf 9.4): elke wijziging moet het token van de pagina meesturen; een andere website kan het
  niet lezen. Dat komt bovenop de controle van Origin en Sec-Fetch-Site.
- **HTTPS** (vanaf 9.4, optioneel): met je eigen certificaat of een zelfgemaakt (RSA 2048, 397 dagen, de app
  vervangt het zelf op tijd). De vingerafdruk staat bij Instellingen, zodat je in de browser kunt nagaan dat het
  certificaat van jouw app is.
- **Wat van Usenet komt is van onbekenden**: er zitten grenzen aan de grootte van berichten, NZB's en
  afbeeldingen (ook uitgepakt), XML met een DTD of entities wordt geweigerd en een message-id uit een spot kan
  geen eigen commando aan de server worden.
- **Geen IP-adres naar spotters**: standaard laadt de app alleen afbeeldingen van Usenet, via je eigen provider
  (vanaf 9.0b5). Een plaatje op een andere website laadt hij niet vanzelf, want die website zou dan je IP-adres zien
  en welke spot je opent. Instelbaar bij Instellingen → *Afbeeldingen bij spots*. De afbeelding bij het aanwijzen
  van een titel (vanaf 10.0, standaard uit) komt altijd van Usenet, wat je daar ook kiest.
- **Je wachtwoorden blijven bij hun server**: verander je de Usenet-server (of zet je SSL uit) of het adres van
  SABnzbd, dan wist de app het opgeslagen wachtwoord of de API-key, zodat die niet naar de nieuwe server gaat.
  De SABnzbd API-key komt ook nooit in een foutmelding (vanaf 9.1), want die zie je in beeld en deel je misschien.
  Vanaf 9.5 geldt hetzelfde voor het wachtwoord van NZBGet (gewist bij een ander adres, nooit in een melding, en
  alleen in de Authorization-kop van het verzoek, niet in het adres), en staat de SABnzbd API-key ook niet meer
  in het logboek: daar kwam hij eerder in terecht omdat elk verzoek met het volledige adres werd gelogd.
- **NZB opslaan in een map** (vanaf 9.5): de bestandsnaam komt uit de titel van de spot, en die schrijft iemand
  anders. Tekens waarmee je een andere map kunt aanwijzen gaan eruit, het bestand komt altijd in de gekozen map (of
  één submap daarvan) met `.nzb` erachter, en een bestand dat er al staat wordt nooit overschreven.
- **Ingebouwde SABnzbd** (vanaf 10.0, alleen Windows): de app haalt SABnzbd alleen op als je daar zelf om vraagt,
  alleen van de releases van het SABnzbd-team op GitHub, en alleen het ene bestand waarvan de grootte en de SHA-256
  in deze versie van Spotvervanger vastliggen (`PINNED` in `spotapp/sabembed.py`; die versie is zelf ondertekend, zie
  hierboven). Klopt er iets niet, dan wordt er niets uitgepakt of gestart. Bij het uitpakken komen alleen bestanden
  binnen de eigen map terecht, met een grens aan aantal en grootte. SABnzbd luistert alleen op `127.0.0.1`, krijgt
  een eigen willekeurige API-key en zoekt zelf niet naar nieuwe versies. De app geeft die API-key en je
  Usenet-gegevens alleen aan zijn eigen SABnzbd: hij vraagt eerst aan Windows welk programma er op de poort
  luistert. Is dat iets anders dan de `SABnzbd.exe` uit de eigen map, dan krijgt het niets en start SABnzbd op een
  andere poort. Ophalen, bijwerken en verwijderen kan alleen op de pc zelf of na inloggen.
- **Black- en whitelists** (vanaf 10.1): een lijst komt alleen via https binnen (ook na een doorverwijzing), met een
  grens aan grootte en tijd, en zonder cookies of iets waaraan de website je kan herkennen. Uit de lijst leest de app
  alleen sleutels van spotters; een bestand met een DTD of entiteiten weigert hij. Er wordt niets gewist, alleen
  verborgen. Een lijst is niet ondertekend: wie hem beheert, bepaalt dus welke spotters je niet ziet. Je kunt elke lijst
  uitzetten, en wat je zelf kiest gaat voor. Is een lijst leeg, kapot of niet te bereiken, dan blijft de vorige gelden.
- **Meldingen bij beveiligingsupdates** (vanaf 9.1): de melding midden in beeld komt uit het ondertekende manifest
  van de nieuwste gewone versie, nooit van een bèta. Er wordt niets gedwongen geïnstalleerd.
- **Geschiedenis wissen** (vanaf 9.1): wat je wist, wordt ook in het databasebestand overschreven (SQLite
  `secure_delete`), samen met de bewaarde NZB-bestanden.
- **Overzetten naar een ander apparaat** (vanaf 9.4): een database-export bevat nooit je Usenet- en
  SABnzbd-gegevens of het wachtwoord van de app. Je spotteridentiteit (sleutelpaar) gaat alleen mee als je dat
  kiest, en altijd versleuteld met een wachtwoord van minstens 8 tekens: Argon2id (128 MiB, 3 rondes, 4 sporen, een
  nieuwe salt van 16 bytes per bestand) maakt daaruit twee sleutels van 256 bits, één om te versleutelen (XOR met
  HMAC-SHA256 in tellermodus) en één voor de controle (HMAC-SHA256 over de kop en de versleutelde tekst,
  encrypt-then-MAC, in constante tijd vergeleken). Er wordt niets ontsleuteld voordat de controle klopt. Een
  database uit een bestand wordt eerst nagekeken (formaat, versie, SHA-256, `PRAGMA quick_check`, alleen bekende
  tabellen met precies de verwachte opbouw, geen views, triggers of indexen) en daarna opnieuw opgebouwd met het
  schema van de app zelf, met een vast type per kolom; uit het bestand wordt niets uitgevoerd. Een sleutelpaar wordt
  nagerekend (priemgetallen, n = p·q, e·d, een proefhandtekening) en het spotter-ID moet erbij horen. Overzetten kan
  alleen op de pc zelf of na inloggen, ook als het wachtwoord via het netwerk uit staat.

## Bewuste keuzes

- Op de pc zelf (`127.0.0.1`) vraagt de app standaard geen wachtwoord: wie op je pc zit, kan ook bij je bestanden.
  Aanzetten kan bij Instellingen → *Beveiliging*; doe dat als een reverse proxy op dezelfde pc de app doorgeeft.
- Het wachtwoord via het netwerk is uit te zetten, na een waarschuwing. Elk apparaat in je netwerk kan dan alles
  wat jij kunt, ook reacties en spots plaatsen onder jouw naam en met jouw sleutel. Doe dat nooit als de app vanaf
  internet bereikbaar is. Updates installeren en de bureaubladsnelkoppeling maken kan altijd alleen vanaf de pc
  zelf (`127.0.0.1`).
- HTTPS staat standaard uit (een zelfgemaakt certificaat geeft in elke browser eerst een waarschuwing). Zonder
  HTTPS gaat het wachtwoord onversleuteld door je eigen netwerk; via internet hoort er altijd HTTPS op (ingebouwd,
  of een reverse proxy met een eigen certificaat).
- Je Usenet-wachtwoord, SABnzbd API-key en (vanaf 9.5) het wachtwoord van NZBGet staan onversleuteld in `data/spots.db`, zoals bij de meeste
  downloadprogramma's. Wie bij je bestanden kan, kan ze lezen. Gebruik je de ingebouwde SABnzbd (vanaf 10.0), dan
  staat je Usenet-wachtwoord ook in `data\sabnzbd\sabnzbd.ini`, zoals SABnzbd dat zelf bewaart.
- Exportbestanden worden niet met AES versleuteld: Python heeft dat niet zelf en het zou een extra pakket kosten.
  HMAC-SHA256 als pseudowillekeurige functie in tellermodus, met een aparte sleutel voor de controle, is een
  bekende en eenvoudige opbouw. Omdat de salt per bestand nieuw is, wordt dezelfde sleutelstroom nooit twee keer
  gebruikt.
- Een database-export zonder spotteridentiteit is niet versleuteld. Er staan geen geheimen in, maar wel welke
  afzenders je hebt geblokkeerd en (uit te vinken) je downloadgeschiedenis.
- Je reacties en eigen spots worden ondertekend met een RSA-sleutel van 384 bits, zoals bij Spotnet. Zo'n sleutel
  is met genoeg rekenkracht te kraken; hij laat alleen zien dat berichten van dezelfde afzender komen. Wie hem kraakt,
  kan een eigen spot van jou in de eerste 5 dagen laten intrekken.
- Of een intrekking van de spotter zelf komt, controleert de app met de spotter-id: net als in Spotweb een
  CRC32 (32 bits) van de sleutel. Wie genoeg sleutels maakt (rond de 2³²), vindt er een met dezelfde spotter-id en
  kan dan een spot van iemand anders in de eerste 5 dagen laten verdwijnen. Meer is er niet mee te doen: de spot wordt
  alleen verborgen, en het geeft geen toegang tot je sleutel of je pc. Dit zit in het Spotnet-protocol zelf.
- Bij Spotnet wordt een naam niet gecontroleerd: iedereen kan een reactie plaatsen onder elke naam, en de waardering
  bij een reactie staat in de message-id, die de plaatser zelf kiest. De app controleert de handtekening van
  reacties daarom niet bij het tonen; een reactie zegt niets over wie hem echt schreef. Reacties en omschrijvingen
  worden als tekst getoond: HTML en scripts uit een bericht komen nooit op de pagina. De app maakt zelf alleen de
  opmaak die Spotnet ook kent (vet, cursief, onderstreept, citaten en smileys, en in omschrijvingen een link naar
  een adres dat met `http://` of `https://` begint).
- Het pakket voor de Mac (vanaf 10.0) is niet ondertekend of gecontroleerd door Apple (geen Developer ID, geen
  notarisatie): daar is een betaald ontwikkelaarsaccount op naam voor nodig. macOS vraagt daarom één keer of je het
  programma wilt toestaan. Start je `start.sh`, dan haalt die het kenmerk *van internet gedownload* van de map `app`
  en van de startscripts af, zodat macOS niet elk onderdeel apart tegenhoudt; aan je gegevens verandert dat niets. Of
  een download echt van dit project komt, controleer je met de SHA-256 uit het ondertekende manifest bij de release.
  Updates controleert de app altijd zelf, met de handtekening hierboven. De pakketten voor Linux en macOS gebruiken
  de Python van Python Build Standalone, met een vaste release en SHA-256 in de workflow.
- De ingebouwde SABnzbd (vanaf 10.0, alleen Windows) is de officiële SABnzbd van het SABnzbd-team. Hij zit niet in
  ons pakket en is niet door ons gemaakt of nagekeken: de app haalt hem bij het SABnzbd-team op. Een nieuwe versie
  van SABnzbd komt mee met een nieuwe versie van Spotvervanger, omdat de app alleen een bestand aanneemt waarvan de
  SHA-256 vastligt. Een reparatie in SABnzbd bereikt je daardoor iets later dan bij een losse SABnzbd die zelf naar
  nieuwe versies zoekt. De webpagina van SABnzbd heeft, zoals bij een gewone SABnzbd, geen wachtwoord; hij is alleen
  bereikbaar vanaf de pc zelf.

---

## Reporting a security issue

If you find a security issue in Spotvervanger, please do not report it in a public issue but through
**Security → Report a vulnerability** ([form](https://github.com/rvdbee/Spotvervanger/security/advisories/new)).
Only the maintainer sees it. Describe what can go wrong and how to reproduce it. If reporting there does not work,
open an issue without details and ask to be contacted.

## Supported versions

Fixes go into the newest version (and the newest beta). From 9.0 on, the app offers a new version by itself.

## How the app protects you

- **Signed updates only** (from 9.0b4). Every version comes with `Spotvervanger-<version>-update.json` holding the
  size and SHA-256 of the zip, signed with a secret RSA key (3072 bits). The app knows the public key
  (`UPDATE_KEYS` in `spotapp/update.py`) and installs nothing when the signature is missing or invalid.
  From 10.0 on every package (the Windows zip, Linux x64 and ARM64, macOS Apple Silicon and Intel) has its own signed
  manifest that names the platform; the app only accepts the manifest and the package of its own platform. A package
  is checked completely first and only then unpacked: only regular files and folders inside the folder of that
  version (no links, device files or paths outside it), with a limit on number and size, and the only thing taken
  from the package is whether a file is executable, not the owner or other permissions.
- **Your own PC only**: by default the app only listens on `127.0.0.1`. Requests through an unknown host name and
  commands from other websites are refused, and every page is sent with security headers
  (Content-Security-Policy, X-Frame-Options and the like).
- **Password over the network** (from 9.4): anyone using the app over the network (`--host 0.0.0.0`, a reverse
  proxy, Docker) has to log in by default; as long as there is no password, the network is closed. The
  password is only stored as an Argon2id hash (64 MiB, 3 passes) in `data/auth.db`. A session is a random 256-bit
  cookie (HttpOnly, SameSite=Lax, and Secure over HTTPS) that is only stored as a SHA-256 hash; it expires after
  30 days or sooner (*Log out automatically*), and a new password logs out every other device. Guessing is slowed
  down: after 5 failed attempts an address (a /64 for IPv6) has to wait twice as long each time, up to an hour, and
  across all addresses together at most 100 attempts per hour are possible. Turning off the password for the
  network, setting a new one or removing it requires the current password (except on the PC itself when no password
  is asked there). A request with `X-Forwarded-For` or another proxy header never counts as "the PC itself".
- **Docker** (from 9.4): there is no "PC itself"; `127.0.0.1` has to log in too (with `network_mode: host` every
  process on the NAS would otherwise get in without a password). The first password is set with a one-time setup
  link from the log (valid for an hour, stored only as SHA-256, guessing slowed down), `--set-password` or a Docker
  secret. `X-Forwarded-For` only counts from `SPOTAPP_TRUSTED_PROXIES` (nobody by default). The container runs as
  user 1000, read-only, without capabilities and with `no-new-privileges`; the image only contains the pinned Python
  base and the packages from `requirements.lock` (by hash), is checked for known vulnerabilities on every build
  (Grype) and is signed when published (cosign) with a provenance attestation.
- **CSRF token** (from 9.4): every change has to include the page's token; another website cannot read it. This
  comes on top of checking Origin and Sec-Fetch-Site.
- **HTTPS** (from 9.4, optional): with your own certificate or a self-made one (RSA 2048, 397 days, replaced by
  the app in time). Settings shows its fingerprint, so you can check in your browser that the certificate is your
  app's.
- **What comes from Usenet comes from strangers**: there are limits on the size of messages, NZBs and images
  (also once unpacked), XML with a DTD or entities is refused, and a message-id from a spot cannot become a
  command of its own to the server.
- **No IP address for spotters**: by default the app only loads images from Usenet, through your own provider
  (from 9.0b5 on). It does not load an image on another website by itself, because that website would then see
  your IP address and which spot you open. You can change this in Settings → *Images in spots*. The image shown
  when you point at a title (from 10.0 on, off by default) always comes from Usenet, whatever you choose there.
- **Your passwords stay with their server**: if you change the Usenet server (or switch off SSL) or the SABnzbd
  address, the app clears the stored password or API key, so it is not sent to the new server. The SABnzbd API key
  also never ends up in an error message (from 9.1), because you see those on screen and may share them.
  From 9.5 the same goes for the NZBGet password (cleared when the address changes, never in a message, and only in
  the Authorization header of the request, not in the address), and the SABnzbd API key no longer ends up in the
  log either: it used to, because every request was logged with its full address.
- **Saving NZBs to a folder** (from 9.5): the file name comes from the spot's title, which someone else writes.
  Characters that could point to another folder are removed, the file always lands in the chosen folder (or one
  subfolder of it) with `.nzb` at the end, and a file that is already there is never overwritten.
- **Built-in SABnzbd** (from 10.0, Windows only): the app only downloads SABnzbd when you ask for it yourself, only
  from the releases of the SABnzbd team on GitHub, and only the one file whose size and SHA-256 are fixed in this
  version of Spotvervanger (`PINNED` in `spotapp/sabembed.py`; that version is itself signed, see above). If anything
  does not match, nothing is unpacked or started. Unpacking only puts files inside its own folder, with a limit on
  number and size. SABnzbd only listens on `127.0.0.1`, gets its own random API key and does not check for new
  versions by itself. The app only gives that API key and your Usenet details to its own SABnzbd: it first asks
  Windows which program is listening on the port. If that is anything other than the `SABnzbd.exe` from its own
  folder, it gets nothing and SABnzbd starts on another port. Downloading, updating and removing it is only possible
  on the PC itself or after logging in.
- **Blacklists and whitelists** (from 10.1): a list only comes in over https (also after a redirect), with a limit on
  size and time, and without cookies or anything else the website could recognise you by. The app only reads spotters'
  keys from the list; it refuses a file with a DTD or entities. Nothing is deleted, only hidden. A list is not signed: whoever
  manages it decides which spotters you don't see. You can switch off every list, and what you choose yourself comes
  first. If a list is empty, broken or cannot be reached, the previous one stays in use.
- **Security update notices** (from 9.1): the notice in the middle of the screen comes from the signed manifest of
  the newest regular version, never from a beta. Nothing is ever installed by force.
- **Clear history** (from 9.1): what you clear is also overwritten in the database file (SQLite `secure_delete`),
  together with the saved NZB files.
- **Transferring to another device** (from 9.4): a database export never contains your Usenet and SABnzbd
  details or the app's password. Your spotter identity (key pair) only goes along if you choose so, and always
  encrypted with a password of at least 8 characters: Argon2id (128 MiB, 3 passes, 4 lanes, a new 16-byte salt per
  file) turns it into two 256-bit keys, one to encrypt (XOR with HMAC-SHA256 in counter mode) and one to check
  (HMAC-SHA256 over the header and the ciphertext, encrypt-then-MAC, compared in constant time). Nothing is decrypted
  before the check passes. A database from a file is first checked (format, version, SHA-256, `PRAGMA quick_check`,
  only known tables with exactly the expected layout, no views, triggers or indexes) and then rebuilt with the app's
  own schema, with a fixed type per column; nothing from the file is executed. A key pair is verified (primes,
  n = p·q, e·d, a test signature) and the spotter ID has to match it. Transferring only works on the PC itself or
  after logging in, even when the password for the network is turned off.

## Deliberate choices

- On the PC itself (`127.0.0.1`) the app does not ask for a password by default: whoever sits at your PC can also
  reach your files. You can turn it on under Settings → *Security*; do so if a reverse proxy on the same PC passes
  the app on.
- The password for the network can be turned off, after a warning. Every device on your network can then do
  everything you can, including posting comments and spots under your name and with your key. Never do this if the
  app can be reached from the internet. Installing updates and creating the desktop shortcut are always limited to
  the PC itself (`127.0.0.1`).
- HTTPS is off by default (a self-made certificate gives a warning in every browser first). Without HTTPS the
  password travels unencrypted through your own network; over the internet there should always be HTTPS (built in,
  or a reverse proxy with its own certificate).
- Your Usenet password, SABnzbd API key and (from 9.5) NZBGet password are stored unencrypted in `data/spots.db`, as with most download
  programs. Anyone who can read your files can read them. If you use the built-in SABnzbd (from 10.0), your Usenet
  password is also in `data\sabnzbd\sabnzbd.ini`, the way SABnzbd stores it itself.
- Export files are not encrypted with AES: Python does not have it built in and it would take an extra package.
  HMAC-SHA256 as a pseudorandom function in counter mode, with a separate key for the check, is a well-known and
  simple construction. Because the salt is new for every file, the same keystream is never used twice.
- A database export without a spotter identity is not encrypted. It contains no secrets, but it does contain which
  posters you have blocked and (can be unticked) your download history.
- Your comments and own spots are signed with a 384-bit RSA key, like Spotnet does. With enough computing power
  such a key can be cracked; it only shows that messages come from the same poster. Whoever cracks it can withdraw
  a spot of yours during its first 5 days.
- Whether a withdrawal comes from the spotter themselves is checked with the spotter id: as in Spotweb, a CRC32
  (32 bits) of the key. Someone who generates enough keys (around 2³²) finds one with the same spotter id and can
  then make someone else's spot disappear during its first 5 days. That is all it gives them: the spot is only
  hidden, and it gives no access to your key or your PC. This is part of the Spotnet protocol itself.
- In Spotnet names are not checked: anyone can post a comment under any name, and the rating of a
  comment is in its message-id, which the poster chooses. That is why the app does not check comment signatures
  when showing them; a comment says nothing about who really wrote it. Comments and descriptions are shown as
  text: HTML and scripts from a message never reach the page. The app itself only makes the formatting Spotnet
  knows too (bold, italic, underline, quotes and smileys, and in descriptions a link to an address that starts with
  `http://` or `https://`).
- The package for the Mac (from 10.0) is not signed or checked by Apple (no Developer ID, no notarisation): that
  takes a paid developer account in a personal name. That is why macOS asks once whether you want to allow the
  program. When you run `start.sh`, it removes the *downloaded from the internet* mark from the `app` folder and from
  the start scripts, so that macOS does not block every part separately; this changes nothing about your data.
  Whether a download really comes from this project can be checked with the SHA-256 from the signed manifest next
  to the release. The app always checks updates itself, with the signature described above. The packages for Linux
  and macOS use the Python from Python Build Standalone, with a fixed release and SHA-256 in the workflow.
- The built-in SABnzbd (from 10.0, Windows only) is the official SABnzbd from the SABnzbd team. It is not in our
  package and was not made or checked by us: the app downloads it from the SABnzbd team. A new version of SABnzbd
  comes with a new version of Spotvervanger, because the app only accepts a file whose SHA-256 is fixed. A fix in
  SABnzbd therefore reaches you a little later than with a separate SABnzbd that checks for new versions itself. The
  web page of SABnzbd has no password, as with a regular SABnzbd; it can only be reached from the PC itself.
