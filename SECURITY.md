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
- **Alleen je eigen pc**: standaard luistert de app alleen op `127.0.0.1`. Verzoeken via een onbekende hostnaam
  en opdrachten van andere websites worden geweigerd, en elke pagina gaat met beveiligingsheaders
  (Content-Security-Policy, X-Frame-Options en dergelijke) de deur uit.
- **Wat van Usenet komt is van onbekenden**: er zitten grenzen aan de grootte van berichten, NZB's en
  afbeeldingen (ook uitgepakt), XML met een DTD of entities wordt geweigerd en een message-id uit een spot kan
  geen eigen commando aan de server worden.
- **Geen IP-adres naar spotters**: standaard laadt de app alleen afbeeldingen van Usenet, via je eigen provider
  (vanaf 9.0b5). Een plaatje op een andere website laadt hij niet vanzelf, want die website zou dan je IP-adres zien
  en welke spot je opent. Instelbaar bij Instellingen → *Afbeeldingen bij spots*.
- **Je wachtwoorden blijven bij hun server**: verander je de Usenet-server (of zet je SSL uit) of het adres van
  SABnzbd, dan wist de app het opgeslagen wachtwoord of de API-key, zodat die niet naar de nieuwe server gaat.
  De SABnzbd API-key komt ook nooit in een foutmelding (vanaf 9.1), want die zie je in beeld en deel je misschien.
- **Meldingen bij beveiligingsupdates** (vanaf 9.1): de melding midden in beeld komt uit het ondertekende manifest
  van de nieuwste gewone versie, nooit van een bèta. Er wordt niets gedwongen geïnstalleerd.
- **Geschiedenis wissen** (vanaf 9.1): wat je wist, wordt ook in het databasebestand overschreven (SQLite
  `secure_delete`), samen met de bewaarde NZB-bestanden.

## Bewuste keuzes

- De app heeft geen wachtwoord en geen HTTPS. Start hem met `--host 0.0.0.0` dus alleen op je eigen thuisnetwerk,
  nooit bereikbaar vanaf internet. Elk apparaat in dat netwerk kan dan alles wat jij kunt, ook reacties en spots
  plaatsen onder jouw naam en met jouw sleutel. Alleen updates installeren en de bureaubladsnelkoppeling maken
  kan uitsluitend vanaf de pc zelf (`127.0.0.1`). Een wachtwoord staat op de roadmap als mogelijk later.
- Je Usenet-wachtwoord en SABnzbd API-key staan onversleuteld in `data/spots.db`, zoals bij de meeste
  downloadprogramma's. Wie bij je bestanden kan, kan ze lezen.
- Je reacties en eigen spots worden ondertekend met een RSA-sleutel van 384 bits, zoals bij Spotnet. Zo'n sleutel
  is met genoeg rekenkracht te kraken; hij laat alleen zien dat berichten van dezelfde afzender komen. Wie hem kraakt,
  kan een eigen spot van jou in de eerste 5 dagen laten intrekken.
- Of een intrekking van de spotter zelf komt, controleert de app met de spotter-id: net als in Spotweb een
  CRC32 (32 bits) van de sleutel. Wie genoeg sleutels maakt (rond de 2³²), vindt er een met dezelfde spotter-id en
  kan dan een spot van iemand anders in de eerste 5 dagen laten verdwijnen. Meer is er niet mee te doen: de spot wordt
  alleen verborgen, en het geeft geen toegang tot je sleutel of je pc. Dit zit in het Spotnet-protocol zelf.
- Bij Spotnet wordt een naam niet gecontroleerd: iedereen kan een reactie plaatsen onder elke naam, en de waardering
  bij een reactie staat in de message-id, die de plaatser zelf kiest. De app controleert de handtekening van
  reacties daarom niet bij het tonen; een reactie zegt niets over wie hem echt schreef. Reacties worden als gewone
  tekst getoond, zonder HTML of scripts.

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
- **Your own PC only**: by default the app only listens on `127.0.0.1`. Requests through an unknown host name and
  commands from other websites are refused, and every page is sent with security headers
  (Content-Security-Policy, X-Frame-Options and the like).
- **What comes from Usenet comes from strangers**: there are limits on the size of messages, NZBs and images
  (also once unpacked), XML with a DTD or entities is refused, and a message-id from a spot cannot become a
  command of its own to the server.
- **No IP address for spotters**: by default the app only loads images from Usenet, through your own provider
  (from 9.0b5 on). It does not load an image on another website by itself, because that website would then see
  your IP address and which spot you open. You can change this in Settings → *Images in spots*.
- **Your passwords stay with their server**: if you change the Usenet server (or switch off SSL) or the SABnzbd
  address, the app clears the stored password or API key, so it is not sent to the new server. The SABnzbd API key
  also never ends up in an error message (from 9.1), because you see those on screen and may share them.
- **Security update notices** (from 9.1): the notice in the middle of the screen comes from the signed manifest of
  the newest regular version, never from a beta. Nothing is ever installed by force.
- **Clear history** (from 9.1): what you clear is also overwritten in the database file (SQLite `secure_delete`),
  together with the saved NZB files.

## Deliberate choices

- The app has no password and no HTTPS. Only start it with `--host 0.0.0.0` on your own home network, never
  reachable from the internet. Every device on that network can then do everything you can, including posting
  comments and spots under your name and with your key. Only installing updates and creating the desktop shortcut
  remain limited to the PC itself (`127.0.0.1`). A password is on the roadmap as a possible later item.
- Your Usenet password and SABnzbd API key are stored unencrypted in `data/spots.db`, as with most download
  programs. Anyone who can read your files can read them.
- Your comments and own spots are signed with a 384-bit RSA key, like Spotnet does. With enough computing power
  such a key can be cracked; it only shows that messages come from the same poster. Whoever cracks it can withdraw
  a spot of yours during its first 5 days.
- Whether a withdrawal comes from the spotter themselves is checked with the spotter id: as in Spotweb, a CRC32
  (32 bits) of the key. Someone who generates enough keys (around 2³²) finds one with the same spotter id and can
  then make someone else's spot disappear during its first 5 days. That is all it gives them: the spot is only
  hidden, and it gives no access to your key or your PC. This is part of the Spotnet protocol itself.
- In Spotnet names are not checked: anyone can post a comment under any name, and the rating of a
  comment is in its message-id, which the poster chooses. That is why the app does not check comment signatures
  when showing them; a comment says nothing about who really wrote it. Comments are shown as plain text, without
  HTML or scripts.
