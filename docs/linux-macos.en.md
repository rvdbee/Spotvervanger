[Nederlands](linux-macos.md) | **English** | [Back to the README](../README.en.md)

# Spotvervanger on Linux and macOS

From version 10.0 on there is a ready-made package for Linux and macOS, just like the zip for Windows. Python and all
required packages are included. There is nothing to install and you do not need administrator (root) rights: unpack
and start. It is the same app as on Windows, and it updates itself in the same way.

What is different from Windows:

- You start with `start.sh` instead of `start.bat`. On a Mac you can also double-click `start.command`.
- There is no tray icon and no desktop shortcut. The app runs as long as the terminal window stays open, or as a
  background service (see [Starting automatically](#starting-automatically-with-systemd-linux)).
- On a Linux computer without a screen no browser opens. You then open the app from another computer or your phone,
  see [Server without a screen](#server-without-a-screen).

Prefer Docker (for example on a NAS)? That stays available, see [Spotvervanger in Docker](docker.en.md).

## What you need

- **Linux**: a 64-bit system with glibc 2.28 or newer. That covers Debian 10 and newer, Ubuntu 20.04 and newer,
  Linux Mint 20 and newer, Fedora, openSUSE Leap 15, RHEL, AlmaLinux and Rocky Linux 8 and newer, and Raspberry Pi OS
  (64-bit) from Bullseye on. Not: Alpine Linux (it uses musl instead of glibc) and 32-bit systems, such as the old
  32-bit Raspberry Pi OS. Use Docker or [the source code](#from-the-source-code) there.
- **macOS**: macOS 12 (Monterey) or newer, on a Mac with Apple Silicon (M1 and newer) or an Intel Mac. The tests run
  on macOS 15.
- About 150 MB of disk space for the program (after updating, the previous version is kept). The database comes on
  top of that: over 1 GB with the full history, see the [README](../README.en.md#speed).
- A Usenet subscription and a download program, as on Windows.

## Which file

Under **Releases** every version has one package per kind of computer. `10.0` is an example here: use the number of
the version you download.

10.0 is a beta at the moment. That is why the packages are with the newest version labelled *Pre-release* on the
[Releases](https://github.com/rvdbee/Spotvervanger/releases) page, not yet with *Latest*.

| Computer | File |
| --- | --- |
| Linux PC or server (Intel or AMD) | `Spotvervanger-10.0-linux-x64.tar.gz` |
| Linux on ARM, such as a Raspberry Pi 4 or 5 with a 64-bit system | `Spotvervanger-10.0-linux-arm64.tar.gz` |
| Mac with Apple Silicon (M1 and newer) | `Spotvervanger-10.0-macos-arm64.tar.gz` |
| Mac with an Intel processor | `Spotvervanger-10.0-macos-x64.tar.gz` |

Not sure? On Linux `uname -m` tells you: `x86_64` is x64, `aarch64` is arm64. On a Mac look under the Apple menu →
*About This Mac*: *Chip: Apple M...* means Apple Silicon; *Processor: ... Intel* means Intel. Do not pick *Source
code*: that is only the source code, without Python.

## Installing and starting on Linux

1. Download the package for your computer and put it where you want the app to live, for example your home folder.
2. Unpack it and start the app:

   ```sh
   tar xzf Spotvervanger-10.0-linux-x64.tar.gz
   cd Spotvervanger-10.0
   ./start.sh
   ```

3. Your browser opens `http://127.0.0.1:8765`. If it does not, type the address yourself.
4. Under **Settings** fill in your Usenet server and your download program and click **Refresh**, as described in
   the [README](../README.en.md#installing-and-starting-windows).

Stop with Ctrl+C in the terminal window, or by closing the window. The app then shuts down cleanly.

Want to look around first without setting anything up? Run `./start-demo.sh` (made-up sample spots on port 8766,
nothing is really sent).

## Installing and starting on a Mac

The package is not signed with Apple: that takes a paid developer account in a personal name. So macOS does not know
the maker and asks you once to allow it yourself. After that it no longer asks, not after updating from within the
app either. Whether the file really comes from this project can be checked with the SHA-256 in the manifest next to
the release; the app itself only installs a new version when the signature is valid (see
[SECURITY.md](../SECURITY.md)).

### With Terminal (no message from macOS)

1. Download the package for your Mac. It ends up in the *Downloads* folder.
2. Open **Terminal** (through Spotlight: Cmd+space and type *Terminal*) and unpack it into your home folder:

   ```sh
   cd ~
   tar xzf ~/Downloads/Spotvervanger-10.0-macos-arm64.tar.gz
   sh Spotvervanger-10.0/start.sh
   ```

   If macOS asks whether Terminal may access the *Downloads* folder, choose *Allow*. Has Safari already unpacked the
   file (you then see a folder `Spotvervanger-10.0` in *Downloads*)? Drag that folder to your home folder and type
   only the last line.
3. Your browser opens `http://127.0.0.1:8765`. Continue with step 4 of [Linux](#installing-and-starting-on-linux).

The first start takes a few seconds longer: `start.sh` then removes the *downloaded from the internet* mark from the
`app` folder and from the start scripts. After that you can also double-click `start.command`.

### By double-clicking in Finder

1. Double-click the downloaded file to unpack it and drag the folder `Spotvervanger-10.0` to where you want it, for
   example your home folder.
2. Double-click `start.command`. macOS reports that the file cannot be opened because Apple cannot check it. Click
   *Done*.
3. Open **System Settings → Privacy & Security**, scroll down to the line about `start.command` and click **Open
   Anyway**. Confirm with your password or Touch ID.
4. A Terminal window opens and the app starts. From now on double-clicking `start.command` works without a message.

Stop with Ctrl+C in the Terminal window, or by closing the window.

## Server without a screen

On a Linux computer without a graphical environment (a server, a Raspberry Pi without a screen, or when you are
logged in over SSH) no browser opens. The app says so when it starts and explains what to do:

```sh
./start.sh --set-password        # choose a password for the app
./start.sh --host 0.0.0.0        # also reachable from other devices in your network
```

Then open `http://<ip-of-the-server>:8765` on your PC or phone and log in with that password. On the computer itself
(`127.0.0.1`) the app does not ask for a password by default; over the network it always does, unless you turn that
off yourself. Everything about the password, HTTPS and a reverse proxy is in the
[README](../README.en.md#from-your-phone-or-laptop); read `start.sh` wherever it says `start.bat`.

If you would rather not expose the app to the network, an SSH tunnel works too:
`ssh -L 8765:127.0.0.1:8765 name@server` and then open `http://127.0.0.1:8765` on your own PC.

## Starting automatically with systemd (Linux)

This runs the app in the background and starts it together with the computer. Create the file
`/etc/systemd/system/spotvervanger.service` (replace the user name and the path with yours):

```ini
[Unit]
Description=Spotvervanger
After=network-online.target
Wants=network-online.target

[Service]
User=yourname
WorkingDirectory=/home/yourname/Spotvervanger-10.0
ExecStart=/home/yourname/Spotvervanger-10.0/start.sh --no-browser --host 0.0.0.0
Restart=on-failure
KillMode=mixed
TimeoutStopSec=30

[Install]
WantedBy=multi-user.target
```

Set a password first (`./start.sh --set-password`) and then enable the service:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now spotvervanger
journalctl -u spotvervanger -f     # view the log
```

Leave out `--host 0.0.0.0` if you only use the app on the computer itself. Run the service as a regular user, not as
root. Updating from within the app and *Restart now* work this way too: `start.sh` starts the new version itself.
You may rename the folder (for example to `spotvervanger`), as long as the app is not running while you do.

## Updating

Updating is done from within the app, as on Windows: the top right shows when a new version is available. Click it
and then **Update now**. The app downloads the package for your kind of computer, checks the signature and that the
file is intact, tries the new version and restarts itself. If the new version does not work, the app goes back to
the previous one; that one is kept. More in the [README](../README.en.md#updating-to-a-new-version).

- Every version lives in its own folder under `app`, with its own Python; `app/current.txt` says which one
  `start.sh` starts. The name of the main folder (`Spotvervanger-10.0`) does not change when updating.
- `start.sh`, `start-demo.sh` and `start.command` are left alone when updating, including your own changes to them.
- Updating from within the app only works with the package, not with the source code.

## Your data

Everything is in the `data` folder, next to `start.sh`: your settings, the spots and your history. Make a backup by
copying that folder while the app is not running. Coming from Windows or Docker, or moving to another computer? Use
*Export database* and *import*, see
[Transferring to another device](../README.en.md#transferring-to-another-device). Which files are in `data` is listed in the
[README](../README.en.md#files).

Removing: stop the app and delete the `Spotvervanger-...` folder. Nothing else was installed (except the systemd
service, if you created one yourself).

## If it does not work

- **The bundled Python does not start on this computer.** You have the package for another kind of computer, or a
  Linux without glibc (Alpine). See [Which file](#which-file).
- **Folder app/... is incomplete.** Unpacking was interrupted. Unpack the package again into an empty folder.
- **Port 8765 is already in use.** Usually Spotvervanger is already running; the app opens that one in your browser.
  If another program uses the port, start with a different one: `./start.sh --port 8770`.
- **macOS keeps blocking the program.** Start it once from Terminal with `sh` and then the path of `start.sh` (type
  `sh` and a space, drag `start.sh` from Finder into the Terminal window and press Enter).
- **The browser does not open.** Type `http://127.0.0.1:8765` in the address bar yourself. On Linux the browser only
  opens when there is a graphical environment.

Still stuck? Report it through an [issue](https://github.com/rvdbee/Spotvervanger/issues), including the text from
the terminal window (remove your passwords and API keys).

## From the source code

It also works without the package, with the Python of your computer (3.10 or newer): download or clone the source
code and run `./start.sh`. The first time it creates an environment (`.venv`) with the required packages itself;
that takes about a minute. Debian and Ubuntu need the `python3-venv` package for that. You then update yourself (by
getting newer source code); the app does tell you when a new version is available.
