[Nederlands](README.md) | **English** | [Website](https://rvdbee.github.io/Spotvervanger/en/) | [FAQ](FAQ.en.md)

# Spotvervanger

A fast replacement for the Spotnet client: browse spots in your browser and send them to SABnzbd with one click
(or in bulk); from 9.5 also to NZBGet, or as an NZB file in a folder. Series are recognised, so you can send a whole season, or all seasons, in one go.
The app runs on your own PC and fetches the spots with your own Usenet account; no server or website is needed.

Spotnet is a Dutch system for announcing downloads on Usenet. These announcements are called spots, and most of
them have Dutch titles and descriptions. The app itself is available in Dutch and English.

![Spotvervanger with sample spots](docs/screenshot-en.png)

## What you need

- A Windows PC, a Linux PC or server (from 10.0, x64 and ARM64) or a Mac (from 10.0, Apple Silicon and Intel), see
  [Linux and macOS](#linux-and-macos). Or Docker (from 9.4, AMD64 and ARM64: a NAS, Raspberry Pi or server), see
  [Spotvervanger in Docker](docs/docker.en.md).
- A Usenet subscription, for example with Eweka, and a download program: [SABnzbd](https://sabnzbd.org/), or from
  9.5 [NZBGet](https://nzbget.com/) or a program that watches a folder for NZB files (such as NewsLeecher, Newsbin
  Pro, GrabIt or Download Station), see [Choosing a download program](#choosing-a-download-program).
- You don't need to install Python: it is included in the zip and in the packages for Linux and macOS.

## Installing and starting (Windows)

1. Under **Releases** (on the right of this page), download the latest `Spotvervanger-...-windows.zip` and unzip
   it, for example into `Documents`. You then get a folder `Spotvervanger-...` with `start.bat` in it.
2. Double-click **`start.bat`**. Nothing needs to be installed: Python and the required packages are in the
   `app` folder. If you see *Windows protected your PC*, click *More info* and then *Run anyway*.
3. Your browser opens `http://127.0.0.1:8765` (bookmark it; on Windows that is faster than `localhost`).
4. Click **Settings** and fill in:
   - **Usenet server**: choose your provider from the list, for example Eweka, and fill in your username and
     password. If your provider is not in the list, choose *Other…* and fill in the server yourself (usually port
     `563` with SSL on).
     Click *Test connection*.
   - **SABnzbd** (from 9.5 under *Download program*): address `http://localhost:8080` (or whichever port you use)
     and the API key (SABnzbd → Config → General → API Key). Click *Test SABnzbd*; it also shows your SAB
     categories. Under *Category for movies/series*, enter the names exactly as they are in SABnzbd; from 10.0 you
     can do the same for books, music, games, applications and adult (see
     [Your own category or subfolder per kind of spot](#your-own-category-or-subfolder-per-kind-of-spot)).
     No download program yet? From 10.0 you can choose *Built-in SABnzbd* on Windows: Spotvervanger then
     downloads SABnzbd for you and sets it up. Using NZBGet or another program? See
     [Choosing a download program](#choosing-a-download-program).
5. Click **Refresh**. It first fetches the newest spots and then fills in the whole history in the background
   (well over 2 million spots, expect 5 to 15 minutes). You can use the app in the meantime; the bar at the top
   shows how far it has got. If it stops halfway, it carries on where it left off next time.
   After that it fetches the new spots straight away every time it starts, and every half hour while it runs.
   Want less history? Set the number of days in Settings.

Rather not use the included Python? Then download just the source code with the green **Code** button →
**Download ZIP** and install Python 3.10 or newer from [python.org](https://www.python.org/downloads/).
The first time, `start.bat` then creates an environment with the required packages itself (about a minute).

Want to look around first without setting anything up? Double-click **`start-demo.bat`**
(made-up sample spots on port 8766; nothing is actually sent to SABnzbd).

Something not working, or do you only see a black window? See the
[frequently asked questions](#frequently-asked-questions).

## Frequently asked questions

All questions and answers are in [FAQ.en.md](FAQ.en.md). The most common ones:

- [Which zip should I download?](FAQ.en.md#which-zip-should-i-download)
- [I only see a black window](FAQ.en.md#i-only-see-a-black-window)
- [Do I need to install Python?](FAQ.en.md#do-i-need-to-install-python)
- [Where do I find the SABnzbd API key?](FAQ.en.md#where-do-i-find-the-sabnzbd-api-key)
- [Can I use the SABnzbd built into Spotnet 3?](FAQ.en.md#can-i-use-the-sabnzbd-built-into-spotnet-3)
- [Does it work with NZBGet or another download program?](FAQ.en.md#does-it-work-with-nzbget-or-another-download-program)
- [Docker gives a permissions error on the data folder](FAQ.en.md#docker-gives-a-permissions-error-on-the-data-folder)
- [How do I update to a new version?](FAQ.en.md#how-do-i-update-to-a-new-version)

## Features

- **One click**: the **⬇ SAB** button on every row sends the NZB straight to SABnzbd. No need to open the spot first.
  With NZBGet the button is called **⬇ NZBGet**, with a folder **⬇ Save** (from 9.5, see
  [Choosing a download program](#choosing-a-download-program)).
- **Bulk**: tick rows (Shift-click selects a range) and click *Send to SABnzbd*.
- **Variants grouped**: all versions of the same movie or episode are on one row; the version that best matches
  your preferences (2160p and Dutch subtitles by default) is at the top. Click *other versions* to see them all.
- **Series by season**: for each series you see which episodes there are (and which are missing).
  *Season to SAB* sends the best version of every episode, or a season pack if that is at least as good.
  *All to SABnzbd* does that for S01 up to the latest season.
- **Smart suggestion**: send one episode and it asks whether you want the rest of the season or all seasons.
- **No double downloads**: whatever you have sent gets a tick, and is skipped when you send a season.
- **Filters**: period, minimum quality, Dutch subtitles only, hide what you already have.
  Searching with `-word` excludes something (e.g. `-cam`). Press `/` to search.
- **My filters** (from 9.4): your own filters with a name and icon, on category, genre, format, language, search words, poster, spotter ID and size, with the number of new spots. Sort on a column and load more at the bottom of the list. From 9.6 you put filters
  in folders (📁 next to *My filters*), and you bring your filters over from Spotweb (*Download your filters*) or
  Spotnet (`filters.xml` in `C:\ProgramData\Spotnet`) with *Import* under Settings → *My filters*. You first see
  what comes over and choose which filters to add.
- **Search in descriptions** (from 9.4, off by default): turn it on under Settings → *Search in descriptions*
  and choose how far back (30 days up to everything, 90 days by default). The app then fetches the descriptions in
  the background, newest first, over separate connections to your Usenet server (2 by default), and stores them in
  a separate search database. Regular spot fetching and downloads in SABnzbd always come first. The search bar then
  shows the checkbox *Also search in descriptions*; without that tick it searches title, poster and tag as always,
  and just as fast. Accents don't matter (*cafe* finds *café*), and an asterisk matches the start of a word
  (`season*` also finds *seasons*). Settings shows the progress, lets you pause (it stays paused after a restart)
  and clear the search database. Images and NZBs are not fetched.
- **Queue**: the top right shows how much is in SABnzbd (or NZBGet) and how fast it is going.
- **New is bold**: spots that arrived since you last had the program open are shown in bold (just like in
  Spotnet). If you leave the program open, new bold spots are added every half hour, and everything stays bold
  until you close the program and start it again. On the left you see how many are new per category (`+12`),
  and *New spots only* shows just those. In *Series by season*, series and episodes with something new are bold too.
  Rather start over with every click on *Refresh*? Tick *Clear the new marks on Refresh* under Settings →
  *Fetching and display* (from 9.5, off by default): what was already new is then no longer bold, and only what
  comes in with that Refresh is new.
- **Image**: click a title to see the image and the description. In Settings → *Images in spots* you choose all
  images, only those from Usenet (the default) or none. Your browser fetches an image on another website from that
  site itself, and the site then sees your IP address and which spot you open. When the app does not load such an
  image, you see the name of the website with a link to view it anyway.
- **Comments on request**: in an opened spot, click *Fetch comments*; it then looks up the comments on that one
  spot only (with ratings). After that they are saved and the row shows 💬 with the number.
  Later you can click *Fetch again* for new comments. The app searches the first month after the spot and, for
  an older spot, also the last 30 days, so a new comment (such as your own) shows up too.
  In Settings, *Delete saved comments* removes them all. Spotnet smileys, such as `[img=klappen]`, are shown as
  emoji, and quotes (also a quote within a quote) as quotes.
- **Post comments**: below the comments of an opened spot, type your comment and your name and click *Post*
  (or Ctrl+Enter). Your comment then appears in the newsgroup just like a comment from Spotnet, and can be read in
  Spotnet, Spotweb and Spotvervanger. With *Reply* and *Quote* next to a comment you put `@name: ` or the quote
  in your comment, the same way as Spotnet Modern (`[quote="name"]…[/quote]`, with `[br]` for a new line).
  A comment is at most 900 characters. Note: a comment is public and cannot be deleted afterwards. Your comments
  are signed with a key of your own, which the app creates the first time and keeps in `data/spots.db`; if you take
  the `data` folder with you to a new version, you stay the same author. With Eweka, posting goes through
  `post.eweka.nl`; the app takes care of that. If another provider has a separate server for posting, fill it in
  under Settings → *Comments*.
  Spotnet 3.0 hides comments from programs it does not recognise by default. That is why your comments (from 9.4)
  carry the program header Spotnet recognises (`X-Newsreader: Spotnet 3.0`), with `User-Agent` saying they come from
  Spotvervanger. You can switch this off under Settings → *Comments* (*Make my comments visible in Spotnet 3.0*).
- **Adult**: by default not shown under *All*, only under the Adult category. In Settings you can also hide adult
  content completely (the category on the left disappears too, and searching no longer finds it).
- **Block a poster**: click 🚫 next to the poster's name (or *Block* in an opened spot). All their spots then
  disappear everywhere: list, search, counters and series, including spots they post later. Clicked by mistake?
  Choose *Undo* in the message. Settings → *Posters* has the list, with *Remove* to bring someone back.
  Blocking works by name (upper and lower case don't matter).
- **Spotter ID and blocking a spotter** (from 9.4): an opened spot shows the spotter ID, with ✓ when the
  signature matches (the spot really comes from the owner of that key) or a warning when it does not. *Block* next to
  the spotter ID hides all their spots, also when they use a different poster name. For spots that were already
  there, the app fills in the spotter ID once in the background (Settings → *Spotter identity of older spots*, can be
  switched off and paused).
- **Blacklists and whitelists** (from 10.1): Spotvervanger uses the blacklist and the whitelist that Spotnet uses too.
  You don't see spots from spotters on the blacklist; for spotters on the whitelist, an opened spot says *trusted
  spotter*. Under Settings → *Blacklists and whitelists* you switch each list on or off, see how many spots it hides and
  add other lists. Nothing is deleted: switch a list off and the spots are back at once. What you choose yourself always
  comes first: with *Trust* next to the spotter ID their spots stay visible, even if they are on a blacklist. Spotnet's
  two lists are on by default. The app fetches them once a day from `spotlist.store` and sends nothing about you; if that
  fails, the previous version stays in use.
- **Hide new posters**: a tick box in Settings → *Posters*, off by default. Spam usually comes from throwaway
  names; with the box ticked, spots from posters with fewer than 10 spots, or active for less than a month,
  disappear. As soon as a poster no longer meets that, their spots come back by themselves.
- **Withdrawn spots**: when a spotter replaces their spot, or a Spotnet moderator removes spam, they post a
  withdrawal (a message starting with *DISPOSE*). The app then hides the old spot and doesn't show the withdrawal
  itself, just like Spotweb and Spotnet. Only when the signature checks out: the moderator's, or
  the spotter's own (the same key as the spot, within 5 days), so not just anyone can make spots disappear. The
  number is shown in Settings → *Posters*. Coming from a version before 9.0? Then the app cleans up the
  withdrawals already in your database once, in the background.
- **Clear history**: under *Sent* you clear the list of what you sent to SABnzbd: everything, or one category
  (for example only series). The saved NZB files go too. After that the app no longer knows what you sent: no more
  tick mark, and something can be sent again. The history in SABnzbd itself is cleared in SABnzbd.
- **Post your own spot**: under *My spots*, click *Post a spot…*. You choose the type (movie, series, book, adult,
  music, game or application), fill in the title, description and optionally a tag and website, choose format,
  source, language and genre, and add an image (JPG, PNG or GIF, at most 1 MB) and an NZB file. The app first posts
  the image and the NZB to `alt.binaries.ftd` and then the spot to `free.pt`, through your own Usenet server and
  signed with the same key as your comments. The spot can then be seen in Spotnet, Spotweb and Spotvervanger. A
  spot is public: only post what you are allowed to share.
- **Withdraw your own spot**: under *My spots* there is *Withdraw* next to every spot you posted with the app, up to
  5 days after posting. The app then posts a signed withdrawal (*DISPOSE*); Spotvervanger, Spotweb and Spotnet then
  hide the spot. The old Spotnet 1.8 only does so after you restart it.
- **Desktop shortcut** (Windows): in Settings → *Windows integration* you create a shortcut with the Spotvervanger
  icon in one click. It starts `start.bat` with the window minimised, and keeps working after updates. This only
  works on the PC itself.
- **System tray icon** (Windows, from 9.4, off by default): in Settings → *Windows integration*. Spotvervanger then
  runs without a black window, with an icon at the bottom right next to the clock (double-click opens the app,
  right-click gives *Open* and *Quit*). While starting, the window is there for a moment; if something goes wrong,
  it stays open with the error message. Messages go to `data\logs\spotvervanger.log`. There you can also switch on
  *Start automatically when signing in to Windows* (without a browser window).
- **Dutch or English**: the app follows your browser's language (a browser in another language gets English).
  In Settings → *Language / Taal* you can choose a fixed language. You can add a language yourself:
  see [Adding a language](#adding-a-language).
- **Light or dark** (from 9.4): by default the app follows Windows or your phone. In Settings → *Fetching and
  display* → *Theme* you can also choose *Always light* or *Always dark*.

## Choosing a download program

From 9.5 you choose where your spots go under Settings → *Download program* → *Send spots to*. The buttons and
messages follow your choice: **⬇ SAB**, **⬇ NZBGet** or **⬇ Save**.

- **SABnzbd** (default): as always, with the address and API key of SABnzbd. If you already use SABnzbd, nothing
  changes.
- **Built-in SABnzbd** (from 10.0, Windows only): for those who have no download program yet. Click *Download and
  set up SABnzbd*: Spotvervanger downloads the official SABnzbd for Windows (just over 40 MB, from the SABnzbd team
  on GitHub), sets it up with your Usenet details, and starts and stops it together with Spotvervanger. You don't
  have to install anything or fill in an address or API key. Your downloads end up in
  `Downloads\Spotvervanger\complete`. From 10.1 you open, start, stop and update it at the top of the *Downloads*
  screen. See
  [How does the built-in SABnzbd work?](FAQ.en.md#how-does-the-built-in-sabnzbd-work)
- **NZBGet**: fill in the address (usually `http://localhost:6789`) and the username and password you open NZBGet
  with (NZBGet → Settings → SECURITY: *ControlUsername* and *ControlPassword*). Click *Test NZBGet*; it also shows
  your categories. Under *Category for movies/series*, enter the names exactly as they are in NZBGet. The NZBGet
  queue is shown at the top right, just like with SABnzbd.
- **Save NZB to a folder**: for any other download program that watches a folder, such as NewsLeecher, Newsbin Pro,
  GrabIt or Download Station on a Synology NAS. Fill in the full folder (for example `C:\Downloads\NZB`) and set
  the same folder in your download program as the folder it watches (*watch folder*). Spotvervanger puts every NZB
  there as `<title>.nzb`, in a separate subfolder for movies and for series if you like. A file that is already
  there is never overwritten. The folder must already exist; *Test folder* shows whether Spotvervanger can write to
  it. There is no queue with this choice: you see that in your download program.

### Your own category or subfolder per kind of spot

For every download program you fill in under which category movies, series and everything else arrive (with *Save
NZB to a folder*: in which subfolder). From 10.0 you can do that for every kind of spot: open *More categories* (or
*More subfolders*) for books, music, games, applications and adult. What you leave empty does what it always did:
those spots go to *Category for other*, and with the folder without a subfolder.

- **SABnzbd**: enter the names exactly as the categories are called in SABnzbd (capitals do not matter). SABnzbd
  skips a name it does not know: the download then arrives without a category. *Test SABnzbd* tells you which of the
  names you entered SABnzbd does not know. You create a category in SABnzbd under Config → Categories; that is also
  where you choose its folder.
- **Built-in SABnzbd**: Spotvervanger creates a category it does not know yet for you, with its own folder under
  `Downloads\Spotvervanger\complete` (enter *Music* and music ends up in
  `Downloads\Spotvervanger\complete\Music`). A category that already exists stays as it is, also when you change
  its folder in SABnzbd yourself afterwards.
- **NZBGet**: accepts any name. If the category is not set up in NZBGet itself, the download ends up in a folder
  with that name under your download folder (that is how NZBGet is set by default).
- **Save NZB to a folder**: the subfolder is created if it is not there yet.

The NZBGet password is stored just like the SABnzbd API key: it is only in your own database, is not included in an
export and never appears in an error message. If you change the address, you fill it in again.
In Docker: see [NZBGet](docs/docker.en.md#nzbget) and
[Saving NZBs to a folder](docs/docker.en.md#saving-nzbs-to-a-folder).

## Sonarr, Radarr and Prowlarr (Newznab)

From 9.6 Spotvervanger can act as a Newznab indexer. Programs such as Sonarr, Radarr, Lidarr, Prowlarr and
NZBHydra2 then search your spots and fetch the NZB through Spotvervanger. Tick *Turn on the Newznab API* under
Settings → *Newznab API*; you then see the URL, the API path (`/api`) and an API key. In Sonarr or Radarr, add a
*Newznab* (Custom) indexer and fill in those three. If Sonarr runs on another computer, use the IP address of this PC and turn
on *Also reachable from phones and laptops on your network* (see below).

- The API key is the only access: without a (valid) key the API returns nothing. With *Create new API key* the old
  one stops working at once. The key is not included in a database export.
- Withdrawn spots, blocked posters and spotters, and erotica if you hide it completely, never show up in the results.
- *Also search by ID* (off by default): Sonarr and Radarr often search by an ID (TVDB, TVMaze, IMDb). Spotnet has
  no IDs, so Spotvervanger then looks up the title at TVMaze (series) or IMDb (movies) and searches for that. Only
  the ID goes out, and the answer is remembered for a day. With this off, Sonarr and Radarr simply search by title.

## From your phone or laptop

By default the app can only be reached from your own PC. In Settings → *Security*, switch on *Also reachable from
phones and laptops on your network* and restart Spotvervanger (from 9.4; it then applies at every start, also with
the system tray icon). Starting with `start.bat --host 0.0.0.0` also works and takes precedence over that setting.
Then open `http://<your-pc's-ip>:8765` to use it on your phone or laptop as well. On a phone (from 9.4) the category menu sits
behind the ☰ button at the top left and the search field spans the full width.

**Password** (from 9.4). On the PC itself (`127.0.0.1`) everything stays as it was: no password. Over the network,
the app asks for a password by default. Set it on the PC itself, under Settings → *Security*; as long as there is no
password, phones and laptops are only told that one still needs to be set. After that you log in once on your phone
and stay logged in for 30 days (or shorter: choose after how long without use under *Log out automatically*).
Under *Security* you can also:
- ask for the password on the PC itself too (turn this on if you use a reverse proxy on the same PC);
- **Log out everywhere**, for example after logging in on someone else's device;
- turn off the password for the network. That is only possible after a warning, because then anyone on your network
  can do everything you can, including posting comments and spots under your name. Never do this if the app can be
  reached from the internet.

The password is stored as an Argon2id hash in `data/auth.db`, never the password itself. Too many wrong passwords:
after 5 attempts that device has to wait (1 minute, then 2, 4, ... up to an hour). Forgot your password? On the PC
itself you can set a new one under *Security* without the old one (if no password is asked there). Otherwise, run
`start.bat --reset-password` once on the PC (or set a new one straight away with `start.bat --set-password`).

**HTTPS** (from 9.4, off by default). Without HTTPS the password travels unencrypted through your home network. Tick
*Use HTTPS* under *Security* and restart the app. The app then creates its own certificate (in `data\https`). Your
browser does not know who made it and warns you the first time; compare the fingerprint (SHA-256) shown under
*Security* and continue. On the PC itself you then also open the app via `https://127.0.0.1:8765`; if you type
`http://` anyway (or use an old bookmark), the app sends you on to `https://` by itself. If you have your own
certificate, put it as `cert.pem` with the key `key.pem` in `data\https`; the app leaves it alone. A reverse
proxy with its own certificate (Caddy, nginx, Nginx Proxy Manager) works too: let the app use plain HTTP, and have
the proxy send `X-Forwarded-For` (Caddy and Nginx Proxy Manager do so by themselves, for nginx add
`proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`). To be safe, also turn on *Also ask for the password
on this PC*. If something goes wrong with HTTPS, start once with `start.bat --no-https`.

The app only accepts requests via an IP address, `localhost` or the name of your PC, and refuses commands
that come from another website (also with a CSRF token). That way, a website you visit cannot secretly control the
app or read your settings. If you open it under a different name (for example behind a reverse proxy), start it with
`--allow-host that-name`. Creating the desktop shortcut only works on the PC itself. From 9.6 you can also update
from your phone or another PC, but only when you are logged in there with a password; going back to the previous
version only works on the PC itself.

## Speed

The app has been tested with 2.2 million spots and 3 million comments: the list and the series overview open in
about 0.01 seconds, and searching for a word usually takes 0.01 to 0.15 seconds. Fetching runs in a separate
process, so the interface stays just as fast while spots are coming in. The database grows to over 1 GB.
Fetching the comments on a spot takes a few samples and one search on the server, usually 1 to 3 seconds.

*Search in descriptions* (from 9.4) has been tested with 2.5 million spots and test texts of 100 words on average.
The search database came to about 50 MB per 100,000 spots: 200 MB for the 412,000 spots of the last 90 days in the
test, 1.2 GB for everything. Settings shows how big yours is. Searching for whole words takes 0.01 to 0.03 seconds,
even with everything; with an asterisk (`season*`) 0.1 to 0.5 seconds, and up to 1.5 seconds for a very short
start (`ka*`). Filling it ran at about 1,350 spots per second against a test server on the same PC (everything in
half an hour) and took about a fifth of one CPU core; over the internet it depends on your provider and connection.
Regular search stayed just as fast, also while filling.
Real figures from a user with Eweka (*All*, 8 connections): about 200 spots per second (25 per connection;
more connections is faster), 2.3 million spots in about 3 hours. Real descriptions are longer than the test texts:
about 95 MB per 100,000 spots, so around 2 GB for everything.

## Updating to a new version

From version 9.0 on, Spotvervanger updates itself. When a new version is available, the top right of the app says
so, where it normally shows the version number. Click it and then **Update now**: the app downloads the new
version from GitHub, checks the signature and the file (SHA-256), tries it out and restarts itself. The page then
reloads by itself. Your settings and spots stay as they are. Updating works on the PC
itself, and from 9.6 also from your phone or another PC when you are logged in there with a password (see
[From your phone or laptop](#from-your-phone-or-laptop)). After updating, the page there reloads by itself too; you
stay logged in.

- From 9.0b4 on, every version is signed. The app installs nothing when the signature is missing or invalid;
  that way, someone who manages to replace a file on GitHub cannot make you install a different app. See
  [SECURITY.md](SECURITY.md).
- Does the new version not work well? Click the version number and then **Back to ...**: the previous version is
  kept. If a new version does not start at all, the app goes back to the previous one by itself.
- Checking happens at startup and then every day. The app then asks GitHub for the list of versions; your
  settings and data are not sent along. You can switch it off in **Settings → Updates**. That is also where you
  switch on **beta versions**: you get those earlier, but they are less tested. If you already use a beta version,
  you also get the next beta.
- Every version is in its own folder under `app`, with its own Python; `app\current.txt` says which version
  `start.bat` starts. A change in your own `start.bat` is kept when updating.
- From 10.0 on this works the same on Linux and macOS, with the package from Releases (`start.sh` instead of
  `start.bat`). The app picks the package for your kind of computer by itself; each package has its own signed
  manifest.
- If a new version converts the database, the app first makes a backup in `data\backup`.
- From 9.1: if a new version fixes an important security problem, you get a notice in the middle of the screen, with
  *Update now* and *Remind me later* (then again after 24 hours). For a major new version (such as 10.0) you get a
  one-time notice about what's new. Nothing is ever installed by force, and these notices only come with regular
  versions, never with a beta.

### From a version older than 9.0

An older version cannot update itself yet, so you do this once by hand. Your settings (including your Usenet and
SABnzbd details), history and spots are in the `data` folder, next to `start.bat`. You take that folder with you to
the new version, so there is nothing to set up again.

1. Close the black window of the running app.
2. Under **Releases**, download the new zip and unzip it. You get a new folder, for example `Spotvervanger-9.0`.
3. Copy the `data` folder from your old folder into the new folder, next to `start.bat`. With the whole history
   it is over 1 GB, so copying takes a moment.
4. Double-click `start.bat` in the new folder. An older database is converted automatically at startup (the first
   time that can take ten to twenty seconds, and the black window then says *Updating the database*).

Once everything works, you can delete the old folder. If you use the source code with your own Python, `start.bat`
in the new folder creates a new `.venv` by itself the first time (about a minute).

## Transferring to another device

From 9.4 you can take your spot database to another PC or to Docker ([how](docs/docker.en.md#moving-from-windows-to-docker)), so you don't have to fetch the whole
history there again. Or only your spotter identity: then you comment and post spots on the other device under the
same name and with the same spotter ID. You find it under Settings → *Transfer to another device*. This works on
the PC itself, or over the network after logging in.

- **Export database** creates a zip with your spots, withdrawn spots (they stay hidden and are not deleted), blocked
  posters, fetched comments, your preferences and your download history (can be unticked). Your Usenet and SABnzbd
  details and the app's password never go along. If you tick *Also include my spotter identity*, your key goes
  along encrypted, with a password you choose. Then click *Download* and put the file on the other device.
- **Import database**: choose the file and let it be checked. The app checks that it is a Spotvervanger export,
  which version it comes from, that nothing has been changed (SHA-256) and that the database is sound, and shows what
  is in it. It then replaces the spot database and restarts itself. What belongs to the device stays: your Usenet
  and SABnzbd details, the app's password, the search database for descriptions and your spotter identity (unless
  you choose the one from the file). To keep the current database, tick *First make a backup*; it goes to
  `data\backup`. If nothing has been set up on this device yet, you can tick that the app also sets the Usenet server
  from the file (without user name and password); fetching then continues from the imported spots. After that it
  simply fetches the newest spots. Only import an export file you made yourself: the app takes the spots and
  preferences as they are in the file.
- **Export spotter identity** creates a small file with your spotter name, your spotter ID and your key pair, plus
  your own spots from the last 5 days (so you can withdraw them on the other device too). Always encrypted with a
  password you choose. With that file and the password someone can comment and post spots under your name, so keep
  it safe.
- **Import spotter identity** checks that the keys belong together and that the spotter ID is correct. If there is
  already another identity on this device, the app first asks whether you want to replace it (export it first if you
  want to keep it). A spot you posted with the old identity can then only be withdrawn on a device with that old
  identity.

With the whole history (2.5 million spots) the zip is about 290 MB, and exporting and importing each take a few
minutes.

## Files

- `data/spots.db`: database with spots, settings (including your passwords, stored locally only), history and the
  key your comments and spots are signed with (without that key you can no longer withdraw a spot of your own).
  If you delete this file, it starts from scratch (you then have to fill in the settings again too).
- `data/nzb-cache/`: downloaded NZBs.
- `data/image-cache/`: images of spots you have opened.
- `data/descriptions.db`: the search database for *Search in descriptions* (only if you turn it on). Can be cleared
  separately under Settings; the spots themselves are in `spots.db` and stay where they are.
- `data/auth.db` (from 9.4): the app's password (only as an Argon2id hash), the sessions of whoever is logged in
  (only as a hash) and the settings under *Security*. Deleting it (with the app closed) removes the password and logs
  everyone out.
- `data/https/` (from 9.4, only with HTTPS on): `cert.pem` and `key.pem`, self-made or your own.
- `data/transfer/` (from 9.4): your latest database export (cleaned up after a day) and temporary files while
  importing.
- `data/windows.json` (from 9.4, Windows only): the choice for the system tray icon, for this PC only.
  `data/logs/spotvervanger.log`: the app's messages when it runs without a window.
- `data/backup/`: backups of the database, from before a new version converts it, or from before importing (if
  you tick that).

## Adding a language

The texts are in `spotapp/static/lang/`. Adding a language takes one file: copy `en.json` to the code of the
language, for example `de.json`, put the name of the language in `_name` (*Deutsch*) and translate the right-hand
side of every line. The left-hand side is the Dutch text from the app; leave it as it is. Keep `{placeholders}`
and HTML tags such as `<b>` as they are. `_locale` sets how the browser writes dates and numbers (for example
`de-DE`); `_thousands` and `_date` do the same for messages from the server. A line you leave out stays Dutch.
Restart the app: the language then appears in Settings, and a browser in that language gets it automatically.
The tests check that every line is still in use and that the placeholders match.

## How it works

Spots are on Usenet in the group `free.pt`; title, category and size are in the headers.
Only when you send something does the app fetch the full spot, then the NZB from `alt.binaries.ftd`,
unpack it and pass it on through the SABnzbd API (`mode=addfile`); with NZBGet through its JSON-RPC API
(`append`), with a folder as a file. A spot's image is also in
`alt.binaries.ftd` and is fetched when you open the spot.

Comments are in `free.usenet` and refer (References) to their spot. When you click *Fetch comments*, the app
uses a few samples to find the part of that group from one day before to 30 days after the spot, has the server
search it for messages that refer to the spot (XPAT, or otherwise XHDR/XOVER) and fetches only those.
A comment of your own goes to `free.usenet`, formatted the way Spotnet does it: signed over the message-id with an
RSA key of your own (384 bits, like Spotnet), with a 'hashcash' in the message-id against spam (its SHA-1 starts
with 0000), and the text in ISO-8859-1.
Spotnet 3.0 only recognises a program by `X-Newsreader`: exactly `Spotnet <version>` (1.8.4 or newer) or
`Spotlite <version>`; it blacklists comments from other programs by default. With the setting *Make my comments
visible in Spotnet 3.0* (on by default) that header says `Spotnet 3.0` and `User-Agent` says
`Spotvervanger <version>`; when it is off, it says `X-Newsreader: Spotvervanger <version>`. Spots always keep `Spotvervanger`.
Your own spot is posted the way Spotweb and the newer Spotnet clients do it: first the image and the NZB
(compressed with deflate) as separate messages in `alt.binaries.ftd`, then the spot in `free.pt`. The spot has key
number 7 (self-signed): the From header contains your public key, a signature over the message-id and one over the
title, category and poster; the full spot is in the X-XML headers as XML, with another signature. Withdrawing is a
message `DISPOSE <message-id> - <title>` with key number 2 and the same key.
The category comes from the spot's codes: type z3 or an adult genre (d23-d26, d72-d89) is adult,
otherwise z0 is a movie, z1 a series and z2 a book.
"New" follows the order in which spots arrived on the server (article number), so a spot that arrives a little
late is still shown in bold.

## Docker (NAS, Raspberry Pi, server)

From 9.4 there is a Docker image for AMD64 and ARM64: `ghcr.io/rvdbee/spotvervanger`. With
[docker/compose.yaml](docker/compose.yaml) it is `docker compose up -d`; you set the first password with a setup link
from the log. Everything about installing, HTTPS, SABnzbd, updating, backups and moving from Windows is in
[Spotvervanger in Docker](docs/docker.en.md). In Docker all files below are in `/data`.

## Linux and macOS

From 10.0 on, **Releases** also has a package for Linux (x64 and ARM64) and for the Mac (Apple Silicon and Intel),
with Python included. Unpack and start, there is nothing to install:

```sh
tar xzf Spotvervanger-10.0-linux-x64.tar.gz      # or linux-arm64, macos-arm64, macos-x64
cd Spotvervanger-10.0
./start.sh                                       # try it with sample spots: ./start-demo.sh
```

On a Mac you can also double-click `start.command`; macOS asks you to allow it the first time. The app updates itself
as on Windows. Which file you need, the steps for the Mac, a server without a screen and starting automatically with
systemd are in [Spotvervanger on Linux and macOS](docs/linux-macos.en.md).

It also works from the source code, with your own Python 3.10 or newer: the first time, `./start.sh` creates an
environment (`.venv`) with the required packages itself. By hand:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m spotapp          # or: .venv/bin/python -m spotapp --demo --port 8766
```

## Tests

`.venv\Scripts\python -m pip install pytest` and then `.venv\Scripts\python -m pytest`
(on Linux and macOS `.venv/bin/python`).

## Releasing a new version

Increase the number in `VERSION` and put the change on `main`. GitHub Actions
([release.yml](.github/workflows/release.yml)) then runs the tests, builds the zip with the embeddable
Python from python.org set in `EMBED_PYTHON` in that workflow (for a new Python, fill in the version number and the
SHA-256 from the release page on python.org there) and exactly the packages from `requirements.lock` included, checks those packages for known vulnerabilities
(pip-audit), tries the zip out on Windows (including updating from a previous version and going back), signs it
and puts it under Releases. From 10.0 on it builds the packages for Linux (x64, ARM64) and macOS (Apple Silicon,
Intel) in the same way, each on a runner of that kind: with the Python from
[Python Build Standalone](https://github.com/astral-sh/python-build-standalone) set in `PBS_RELEASE` (for a new
Python, fill in the release and the four SHA-256 values there, together with `EMBED_PYTHON`), the same packages
from `requirements.lock`, a trial start, all tests with the Python from the package, updating and going back, and
for Linux a start on several distributions in a container. Every package gets its own signed manifest. At the same
time it builds the Docker image for AMD64 and ARM64 (each on a runner
of that kind), tests it as a container, runs all tests inside it and looks for known vulnerabilities (Grype); both
images are attached to the release as files, with an SBOM. Only when the release is published does
[docker-publish.yml](.github/workflows/docker-publish.yml) put exactly those images on `ghcr.io/rvdbee/spotvervanger`,
signed with cosign and with a provenance attestation. A number with a letter, such as `9.0b1`, becomes a beta version (*Pre-release*): only
people who switch on beta versions get it, and on GitHub the previous regular version stays *Latest*. If there is
a file `release-notes/<version>.md` (for example `release-notes/9.2b1.md`), its text goes at the top of the release.

If a version fixes an important security problem, put that version number in `update-notice.json` under
`security_below` (for example `"9.1.1"`): everyone on an older version then gets the notice in the middle of the
screen, also after later versions, until you clear it again. Under `major` you put a major version (such as
`"10.0"`) for the one-time notice about what's new. Only regular version numbers, not newer than `VERSION`; the
workflow puts them in the signed manifest and refuses anything else.

Signing uses the secret key in the secret `UPDATE_SIGNING_KEY`; without that secret there is no release. The
secret lives in the `release` environment (Settings → Environments → release → Environment secrets), not at
repository level, and that environment only applies to the `main` branch (Deployment branches). So only signing
on `main` gets the key; a pull request tests the same path with a throwaway key and cannot read the real one.
The matching public key is in `UPDATE_KEYS` in `spotapp/update.py`.
Switching to a new key: put the new public key next to the old one in `UPDATE_KEYS` and release a version; only
then replace the secret.

## Plans

What is planned and which ideas there are: see [ROADMAP.md](ROADMAP.md#english).

## Security

Found a security issue? Report it as described in [SECURITY.md](SECURITY.md), not in a public issue. That file
also explains how the app protects you and which choices are deliberate (such as: no password on the PC itself by
default).

## Responsibility

Spotvervanger does not host or distribute anything itself. It reads spots that are already on Usenet and passes
NZBs on to your own SABnzbd. If you post a spot or comment yourself, it goes through your own Usenet provider, under
your name. You are responsible for what you download and share: only download what you are legally allowed to
download, and only share what you are allowed to share. Spotvervanger is an independent hobby project and is not affiliated with Spotnet
or Spotweb.

## License

MIT, see [LICENSE](LICENSE).
