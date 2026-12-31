[Nederlands](FAQ.md) | **English** | [Manual](README.en.md) | [Website](https://rvdbee.github.io/Spotvervanger/en/)

# Frequently asked questions

Answers to questions users often ask. If your question is not here, have a look at the [manual](README.en.md) or
[get in touch](#how-do-i-get-in-touch-or-report-a-bug).

**Installing and starting**
- [Which zip should I download?](#which-zip-should-i-download)
- [I only see a black window](#i-only-see-a-black-window)
- [Windows says it protected my PC](#windows-says-it-protected-my-pc)
- [My Mac will not open start.command](#my-mac-will-not-open-startcommand)
- [Do I need to install Python?](#do-i-need-to-install-python)
- [How long does it take before all spots are there?](#how-long-does-it-take-before-all-spots-are-there)

**SABnzbd and downloading**
- [How does the built-in SABnzbd work?](#how-does-the-built-in-sabnzbd-work)
- [Where do I find the SABnzbd API key?](#where-do-i-find-the-sabnzbd-api-key)
- [Can I use the SABnzbd built into Spotnet 3?](#can-i-use-the-sabnzbd-built-into-spotnet-3)
- [I get the message SABnzbd is not running](#i-get-the-message-sabnzbd-is-not-running)
- [Does it work with NZBGet or another download program?](#does-it-work-with-nzbget-or-another-download-program)

**Other**
- [Does it work on Linux, a Mac or a NAS?](#does-it-work-on-linux-a-mac-or-a-nas)
- [Docker gives a permissions error on the data folder](#docker-gives-a-permissions-error-on-the-data-folder)
- [Can I use it on my phone?](#can-i-use-it-on-my-phone)
- [How do I update to a new version?](#how-do-i-update-to-a-new-version)
- [How do I remove Spotvervanger?](#how-do-i-remove-spotvervanger)
- [Does Spotvervanger collect data about me?](#does-spotvervanger-collect-data-about-me)
- [How do I get in touch or report a bug?](#how-do-i-get-in-touch-or-report-a-bug)

## Installing and starting

### Which zip should I download?

On the [Releases](https://github.com/rvdbee/Spotvervanger/releases/latest) page, under **Assets**, there is a file
`Spotvervanger-<version>-windows.zip`, for example `Spotvervanger-9.4-windows.zip`. That is the one you need: Python
is already included. Unzip it (right-click → *Extract All*) and double-click `start.bat` in the new folder.

From 10.0 on there is a separate package for Linux and the Mac, also with Python included: `...-linux-x64.tar.gz`
(regular PC or server), `...-linux-arm64.tar.gz` (ARM, such as a Raspberry Pi), `...-macos-arm64.tar.gz` (Mac with
Apple Silicon) and `...-macos-x64.tar.gz` (Intel Mac). See
[Spotvervanger on Linux and macOS](docs/linux-macos.en.md).

Below it, GitHub automatically adds *Source code (zip)* and *Source code (tar.gz)* to every release. That is just the
source code, without Python. If you start it on a PC without Python, you see a message such as *Python was not found*
or a pointer to the Microsoft Store, and Spotvervanger does not start.

### I only see a black window

That black window is Spotvervanger itself: the program runs in it, and you use it in your browser. After a few
seconds your browser opens `http://127.0.0.1:8765` by itself. If that doesn't happen, type that address into your
browser yourself (and bookmark it). Leave the window open: if you close it, Spotvervanger stops.

- If all is well, the window says *Spotvervanger 9.4 is running at http://127.0.0.1:8765* (with your version).
  From 9.5 it also says what to do: *Open in your browser: http://127.0.0.1:8765* and *Keep this window open as
  long as you use Spotvervanger*.
- Nothing there yet, or only *Starting Spotvervanger* (from 10.1)? The first start on a PC can take a few minutes: a
  virus scanner often checks all files first. Next time it is faster. It is also better not to keep the folder in
  OneDrive, because then everything gets uploaded as well.
- If it says something else, such as *Python was not found*, you have probably downloaded the source code instead of
  the Windows zip: see [Which zip should I download?](#which-zip-should-i-download) From 9.5 `start.bat` says so
  itself, and points to the Windows zip.
- If it shows another error, please send that text (see [get in touch](#how-do-i-get-in-touch-or-report-a-bug)).
- Rather not have a black window? Turn on the system tray icon under Settings → *Windows integration* (from 9.4).
  Spotvervanger then runs without a window, with an icon at the bottom right next to the clock.

### Windows says it protected my PC

If you see *Windows protected your PC* when starting `start.bat`, click *More info* and then *Run anyway*. Windows
shows that message for files from the internet that it hasn't seen often yet. Spotvervanger is open source: the zip
is built on GitHub itself from the source code you see here.

### My Mac will not open start.command

The package for the Mac (from 10.0) is not signed with Apple, so macOS asks you once to allow it yourself. Click
*Done* in the message, open **System Settings → Privacy & Security**, scroll down and click **Open Anyway** next to
`start.command`. After that macOS no longer asks, not after updating from within the app either. It also works
without the message, through Terminal: see
[Installing and starting on a Mac](docs/linux-macos.en.md#installing-and-starting-on-a-mac).

### Do I need to install Python?

No. The Windows zip has its own Python (the embeddable version from python.org) in the `app` folder. It is not
installed, it is not added to the Start menu or to `PATH`, and it does nothing to any Python you already have.
Spotvervanger only uses that Python of its own, and your own Python won't notice a thing. The packages for Linux and
macOS (from 10.0) work the same way; their Python comes from
[Python Build Standalone](https://github.com/astral-sh/python-build-standalone).

If you would rather use your own Python, download the source code; see
[Installing and starting](README.en.md#installing-and-starting-windows).

### How long does it take before all spots are there?

The first time, after *Refresh*, Spotvervanger first fetches the newest spots and then fills in the whole history in
the background: well over 2 million spots, expect 5 to 15 minutes. You can use the app in the meantime; the bar at
the top shows how far it has got. After that it only fetches the new spots: every time it starts, and every half
hour while it runs. Want less history? Set the number of days in Settings.

## SABnzbd and downloading

### How does the built-in SABnzbd work?

From 10.0, Spotvervanger can take care of a download program itself on Windows. Useful if you don't have SABnzbd yet.
First fill in your Usenet server under Settings. Then, under *Download program* → *Send spots to*, choose *Built-in
SABnzbd (Spotvervanger takes care of it)* and click *Download and set up SABnzbd*. Spotvervanger then downloads the
official SABnzbd for Windows (just over 40 MB, from the SABnzbd team on GitHub), checks that the file is correct, and
sets it up with your Usenet details. You don't need to fill in an address or API key.

- **Starting and stopping**: SABnzbd starts together with Spotvervanger and stops when you close Spotvervanger.
  Whatever wasn't finished continues as soon as you start Spotvervanger again. If you want a download to keep going
  while Spotvervanger is closed, tick *Keep SABnzbd running when Spotvervanger stops*.
- **Where are my downloads?** In your Downloads folder, in `Spotvervanger\complete`. What it is still working on is
  in `Spotvervanger\incomplete`. You choose another folder in SABnzbd itself: click *Open SABnzbd* and go to
  Config → Folders.
- **Connections**: SABnzbd uses 12 connections to your Usenet server. If your subscription allows more or fewer,
  change that in SABnzbd under Config → Servers. Whatever you set in SABnzbd yourself stays as it is; Spotvervanger
  only changes the server, the username and the password when you change those under Settings.
- **A new version of SABnzbd**: it comes with a new version of Spotvervanger. The menu then
  says *update* next to *Downloads*, and that screen has the button *Update SABnzbd* (up to and including 10.0 it is
  under Settings). SABnzbd does not check for new versions by itself.
- **I already have my own SABnzbd**: then nothing changes. Your own address and API key are kept, even if you try
  the built-in one. To go back, choose *SABnzbd* again under *Send spots to*.
- **Removing it**: with the *Remove* button, Spotvervanger removes SABnzbd and its settings again. Your downloads
  stay where they are.

On Linux, on a Mac and in Docker there is no built-in SABnzbd: the SABnzbd team does not make a package for those
that works without installing. Install SABnzbd yourself there and fill in the address and the API key.

### Where do I find the SABnzbd API key?

Open SABnzbd in your browser (usually `http://127.0.0.1:8080`), click the gear at the top right (*Config*) and choose
*General*. The *API Key* is under *Security*; copy it. In Spotvervanger, fill in the address and the API key under
Settings → *SABnzbd* (from 9.5: *Download program*) and click *Test SABnzbd*.

No SABnzbd yet? On Windows, Spotvervanger can download and set it up for you from 10.0, see
[above](#how-does-the-built-in-sabnzbd-work). Or download it for free from [sabnzbd.org](https://sabnzbd.org/). Tick
*Run at startup* during installation, and it will start with Windows from then on.

### Can I use the SABnzbd built into Spotnet 3?

Yes, but a separate SABnzbd works better. Spotnet 3 has its own SABnzbd built in, at `http://127.0.0.1:8090`. It
only starts when you start a download in Spotnet, and it stops again when you close Spotnet. So Spotvervanger can
only send something to it while Spotnet is running and that SABnzbd has already started; otherwise you get the
message *SABnzbd is not running*.

If you want to use it anyway: start a download in Spotnet, open `http://127.0.0.1:8090` in your browser and copy the
API key as described [above](#where-do-i-find-the-sabnzbd-api-key). If it stops working after Spotnet restarts,
check whether the API key is still the same.

### I get the message SABnzbd is not running

This means Spotvervanger cannot connect to the SABnzbd address in Settings. Usually SABnzbd simply hasn't been
started: start SABnzbd and try again. Otherwise check that the address and port are right (usually
`http://127.0.0.1:8080`; the SABnzbd built into Spotnet 3 uses `8090`, see above) and click *Test SABnzbd* in
Settings. In Docker, `127.0.0.1` is the container itself: see [SABnzbd in Docker](docs/docker.en.md#sabnzbd).

### Does it work with NZBGet or another download program?

Yes, from version 9.5. Under Settings → *Download program* → *Send spots to*, choose:

- **NZBGet**: fill in the address (usually `http://127.0.0.1:6789`) and the username and password you open NZBGet
  with (NZBGet → Settings → SECURITY: *ControlUsername* and *ControlPassword*), and click *Test NZBGet*.
- **Save NZB to a folder**: for NewsLeecher, Newsbin Pro, GrabIt, Download Station and any other program that watches
  a folder. Fill in the folder and set the same folder in your download program as its *watch folder*.

There is more in the README under [Choosing a download program](README.en.md#choosing-a-download-program).

In 9.4 and older Spotvervanger only sends to SABnzbd. There you can do this: open the spot, click *Download NZB* and
save the file in the folder your download program watches. For NZBGet that is the `nzb` folder (the *NzbDir* setting); NZBGet picks up the file from there by
itself. You can also add the NZB through the NZBGet web interface. With other programs (such as NewsLeecher or
GrabIt), open the NZB file with that program.

## Other

### Does it work on Linux, a Mac or a NAS?

- **NAS, Raspberry Pi, server or Linux PC**: yes, with Docker (from 9.4, AMD64 and ARM64). See
  [Spotvervanger in Docker](docs/docker.en.md).
- **Linux and macOS without Docker**: yes, from 10.0 on with a ready-made package for Linux (x64 and ARM64) and the
  Mac (Apple Silicon and Intel), with Python included. See
  [Spotvervanger on Linux and macOS](docs/linux-macos.en.md). With an older version, or on a system the package
  does not work on (such as Alpine Linux): from the source code with your own Python 3.10 or newer, see
  [Linux and macOS](README.en.md#linux-and-macos).

### Docker gives a permissions error on the data folder

In Docker the app runs as user `1000:1000`, or as the user you set with `user:` in the compose file (for example
`568:568`, the *apps* user on TrueNAS). That user must own the folder you mount as `/data`, and everything in it. If
it only works when *Others* (everyone) have write permission, the files almost certainly belong to a different user.
Usually the container first ran as 1000; whatever it created then, such as the database, still belongs to 1000.

Choose one of these two:

- **The simplest: everything on 1000.** Don't put `user:` in the compose file (or remove it), and give the folder and
  everything in it to 1000: `sudo chown -R 1000:1000 /path/to/data`. On a Linux PC or Raspberry Pi, 1000 is usually
  your own account. On TrueNAS, create a separate user and group with ID 1000, without login or admin rights, make
  them the owner of the dataset (*Edit Permissions*, with *Apply permissions recursively*) and recreate the container.
- **Keep a number of your own**, for example `568:568` (*apps* on TrueNAS): put `user: "568:568"` in the compose file
  and give the folder and everything in it to that number: `sudo chown -R 568:568 /path/to/data`. On TrueNAS you can
  do this on the dataset → *Edit Permissions*: set user and group to *apps* and tick *Apply permissions recursively*.

Either way, permissions for *Others* are no longer needed afterwards; turn them off again. That matters for security
too: the `data` folder holds your Usenet password and the SABnzbd API key, and with *Others* on, anyone with access to
the NAS can read and change them. Also never run the container as root (`user: "0:0"`) to fix a permissions problem.
If the dataset has an ACL (NFSv4), give the user full permissions there too. Then restart the container.

To check: `docker exec spotvervanger id` shows which user the app runs as, and
`docker exec spotvervanger ls -ln /data` who owns the files. Those numbers must match.

From 9.5 the app checks this itself when it starts: if the database or other files in `/data` belong to a different
user, the container stops right away with a message in the log that names the file and gives the `chown` command
that fixes it. Granting permissions in your NAS's own screens is not enough here: the app makes its files
accessible to the owner only, so the owner itself has to change.

Does the container keep running as `1000:1000`, whatever you set? `PUID` and `PGID` do not work in this image, because it
never starts as root. Use `user:`, at the same level as `image:` in the compose file and not under `environment:`, and
then recreate the container (`docker compose up -d`, or build the project again on a Synology).

More details, including the steps for a Synology, are under
[Permissions on the data folder](docs/docker.en.md#permissions-on-the-data-folder).

### Can I use it on my phone?

Yes, while Spotvervanger runs on your PC or in Docker. On the PC, turn on *Also reachable from phones and laptops on
your network* under Settings → *Security*, set a password and restart Spotvervanger. Then open
`http://<ip-of-your-pc>:8765` on your phone. See [From your phone or laptop](README.en.md#from-your-phone-or-laptop).

### How do I update to a new version?

From 9.0 on, Spotvervanger updates itself. When there is a new version, it says so at the top right of the app.
Click it and then *Update now*; your settings and spots stay where they are. If you have a version older than 9.0,
you update by hand once: see [Updating to a new version](README.en.md#updating-to-a-new-version). In Docker you pull
the new image: see [Updating in Docker](docs/docker.en.md#updating). On Linux and macOS the package (from 10.0)
updates itself as on Windows.

### How do I remove Spotvervanger?

Nothing is installed, so removing it means deleting the folder. If you created a desktop shortcut or turned on
*Start automatically when signing in to Windows* under Settings → *Windows integration*, remove those first. Then
close Spotvervanger and delete the `Spotvervanger-...` folder. Your spots and settings are in the `data` folder inside
it; if you want to keep them for later, move that folder somewhere else first. The built-in SABnzbd (from 10.0) is
also in that `data` folder, so it goes with it; what you downloaded with it stays in your Downloads folder.

### Does Spotvervanger collect data about me?

No. There is no account, and the app sends no statistics or any other data about you or your use to the maker or to
anyone else. Spotvervanger only connects to:

- your own Usenet server, to fetch spots, comments and NZBs (and to post when you write a comment or post a spot
  yourself);
- your own SABnzbd;
- GitHub, at startup and then once a day, to check whether there is a new version. Nothing of yours is sent along;
  you can turn it off under Settings → *Updates*. If you choose the built-in SABnzbd (from 10.0, Windows), the app
  also downloads it from GitHub, only at the moment you click the button;
- `spotlist.store` (from 10.1), once a day, for the blacklist and the whitelist that Spotnet uses too. Nothing of yours
  is sent along; you can turn it off under Settings → *Blacklists and whitelists*. If you add a list there yourself and
  switch it on, the app fetches it from the address you entered.

The built-in SABnzbd is the regular SABnzbd from the SABnzbd team. Spotvervanger turns off its check for new
versions; apart from that it only connects to your Usenet server. If you open SABnzbd yourself, it works like any
SABnzbd: its status window, for example, looks up your internet address at sabnzbd.org.

By default the app does not load images from other websites, so those websites can't see which spots you look at
(Settings → *Images in spots*). Your settings, passwords and spots stay on your own PC.

### How do I get in touch or report a bug?

- **A bug or an idea**: open an [issue on GitHub](https://github.com/rvdbee/Spotvervanger/issues) (you need a free
  GitHub account for that). Mention which version you have (top right in the app), whether it's Windows or Docker,
  and the exact error message from the black window or from `data\logs\spotvervanger.log`. An issue is public: don't
  put passwords, API keys or your email address in it.
- **A security problem**: not in a public issue, but through **Security → Report a vulnerability**
  ([form](https://github.com/rvdbee/Spotvervanger/security/advisories/new)). Only you and the maker can see it. See
  [SECURITY.md](SECURITY.md).
- **Rather not on GitHub**: send a private message to **rvdbee** on [spotnet.forum](https://spotnet.forum/), a Dutch forum.

Spotvervanger is an independent hobby project and not affiliated with Spotnet or Spotweb, so Spotnet can't help with
questions about Spotvervanger.
