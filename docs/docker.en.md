[Nederlands](docker.md) | **English** | [Back to the README](../README.en.md)

# Spotvervanger in Docker

From version 9.4 Spotvervanger also runs in Docker, on AMD64 (regular PCs and servers, most NAS devices with Intel
or AMD) and ARM64 (Raspberry Pi 4 and 5 with a 64-bit system, NAS devices with an ARM processor). It is the same app
as the Windows version, with the same Python and the same packages. You open it in your browser, on your PC, phone
or tablet.

What is different from Windows:

- There is no "this PC": the app asks for a password on the NAS itself too. You set the first password with a setup
  link from the log (see below).
- Updating is done with a new image (`docker compose pull`), not from within the app.
- No system tray icon, shortcut or network checkbox: the container always listens on port 8765, and the compose
  file decides whether and how it can be reached.
- *Restart now* is `docker compose restart` here.

## What you need

- Docker with Docker Compose (on a NAS: Synology *Container Manager*, QNAP *Container Station*, Unraid *Docker*,
  or `docker` on Linux / a Raspberry Pi).
- A 64-bit system: AMD64 or ARM64. 32-bit ARM (old Raspberry Pi OS) does not work.
- Disk space on a local disk of your NAS or server: about 1.5 GB with the full history (2.5 million spots), plus a
  good 1 GB if you turn on *Search in descriptions*. Not a network share (SMB or NFS): the database (SQLite) needs
  reliable file locking.
- Memory: about 100 to 300 MB.
- A Usenet subscription and [SABnzbd](https://sabnzbd.org/), as on Windows.

## Starting with Docker Compose

1. Create a folder for Spotvervanger and go into it, for example:

   ```sh
   mkdir spotvervanger && cd spotvervanger
   mkdir data
   curl -fsSLO https://raw.githubusercontent.com/rvdbee/Spotvervanger/main/docker/compose.yaml
   ```

   Do create the `data` folder yourself, before the first start. Otherwise Docker creates it as root and the app
   cannot write to it (the app runs as user 1000, see [Permissions](#permissions-on-the-data-folder)).
2. Check the [compose file](../docker/compose.yaml). Usually nothing needs to change; if you want to open the app with
   a name (such as `nas.local`) instead of an IP address, remove the `#` in front of `SPOTAPP_ALLOW_HOSTS` and fill in
   your name.
3. Start it:

   ```sh
   docker compose up -d
   docker compose logs
   ```

4. The log shows a **setup link**, such as `http://adres-van-je-NAS:8765/login#setup=...`. Replace
   `adres-van-je-NAS` with the IP address or name of your NAS, open the link and choose a password. You are then
   logged in right away.
5. Fill in your Usenet server and SABnzbd under **Settings** and click **Refresh**, as described in the
   [README](../README.en.md).

Without Compose:

```sh
docker run -d --name spotvervanger --restart unless-stopped -p 8765:8765 -v "$PWD/data:/data" \
  -e TZ=Europe/Amsterdam --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true \
  --stop-timeout 30 ghcr.io/rvdbee/spotvervanger:latest
```

On a Synology, create a project in *Container Manager* with this compose file. Pick a folder on a volume (such as
`/volume1/docker/spotvervanger`), put the `data` folder in it, and see [Permissions](#permissions-on-the-data-folder)
for the user number you need.

CasaOS and ZimaOS show a logo on your dashboard by themselves (from the `x-casaos` block at the bottom of the compose
file), and so does Unraid (from a label in the image, from 9.6.4). If your NAS or dashboard asks for an icon itself,
enter this address: `https://raw.githubusercontent.com/rvdbee/Spotvervanger/main/docs/assets/icon-256.png`.

## The first password

As long as there is no password, the app only shows the login page. There are three ways to set one:

- **The setup link from the log** (`docker compose logs`). It works once and for one hour. Expired? Restart the
  container (`docker compose restart`); the log then shows a new one. The code is behind the `#` in the link, so it
  does not end up in proxy logs.
- **In the terminal**: `docker exec -it spotvervanger spotvervanger --set-password`.
- **With a Docker secret**, handy if you keep your compose files in Git. The password is in a separate file; the
  app only stores the Argon2id hash. If you change the file, the new password applies at the next start and everyone
  has to log in again.

  ```yaml
  services:
    spotvervanger:
      environment:
        SPOTAPP_PASSWORD_FILE: /run/secrets/spotvervanger_password
      secrets: [spotvervanger_password]
  secrets:
    spotvervanger_password:
      file: ./password.txt
  ```

**Forgot your password?** `docker exec spotvervanger spotvervanger --reset-password` removes it, logs everyone out
and prints a new setup link.

## Settings in the compose file

| Variable | What for |
|---|---|
| `TZ` | Time zone for the log, for example `Europe/Amsterdam`. |
| `SPOTAPP_ALLOW_HOSTS` | Names you use to open the app, separated by commas (`nas.local,spot.home`). IP addresses always work. Without this setting the app refuses unknown names, so a website you visit cannot control it with a DNS trick. |
| `SPOTAPP_HTTPS_NAMES` | Names and IP addresses for the self-made HTTPS certificate (`nas.local,192.168.1.10`). These names are allowed as in `SPOTAPP_ALLOW_HOSTS` too. |
| `SPOTAPP_TRUSTED_PROXIES` | The address or network (`172.20.0.0/16`) of your reverse proxy. Only from there does the app believe `X-Forwarded-For`. Nobody by default. |
| `SPOTAPP_PASSWORD_FILE` | File with the password (Docker secret, see above). |
| `SPOTAPP_PORT` | A port inside the container other than 8765 (rarely needed: change the left side of `ports:` instead). |

All other settings (Usenet, SABnzbd, categories, HTTPS on or off) are made in the app and stored in `/data`.

## SABnzbd

In a container `localhost` is the container itself, not your NAS. Under Settings → SABnzbd, fill in the IP address of
the computer running SABnzbd, for example `http://192.168.1.10:8080`. If SABnzbd is in the same compose file, the
service name works too: `http://sabnzbd:8080`. The app sends the NZB through the SABnzbd API, so no shared folder is
needed.

## NZBGet

From 9.5. Under Settings → *Download program* → *Send spots to*, choose **NZBGet** and fill in the address of the
computer running NZBGet, for example `http://192.168.1.10:6789` (or the service name if NZBGet is in the same compose
file: `http://nzbget:6789`), with the NZBGet username and password (*ControlUsername* and *ControlPassword*). Here
too, `localhost` is the container itself. The NZB goes through the NZBGet API, so no shared folder is needed.

## Saving NZBs to a folder

From 9.5, for download programs that watch a folder (for example Download Station on a Synology). The container can
only reach folders you mount into it. So mount the folder your download program watches as an extra volume, for
example at `/nzb`:

```yaml
    volumes:
      - ./data:/data
      - /volume1/downloads/nzb:/nzb
```

Then run `docker compose up -d`, choose **Save NZB to a folder** under Settings → *Download program*, fill in `/nzb`
under *Folder for the NZB files* (the path inside the container, to the right of the colon) and click *Test folder*.
The container's user (`1000:1000` by default, or whatever you set with `user:`) must be able to write to that folder;
if it cannot, *Test folder* says so. The rest of the container stays read-only.

## Sonarr, Radarr and Prowlarr (Newznab)

From 9.6. Tick *Turn on the Newznab API* under Settings → *Newznab API* and add a *Newznab* indexer in Sonarr, Radarr
or Prowlarr with the URL, the API path (`/api`) and the API key shown there. If Sonarr is in the same compose file or
Docker network, use the service name as the address: `http://spotvervanger:8765/newznab`. Otherwise use the IP
address of the machine running Spotvervanger. That name does not need to be in `SPOTAPP_ALLOW_HOSTS`: the API key is
the access. If HTTPS is on with the app's own certificate, set *Certificate Validation* in Sonarr or Radarr
(Settings → General) to *Disabled for Local Addresses*.

## HTTPS

Without HTTPS your password travels unencrypted through your home network. Two ways:

- **The app's own certificate.** Tick *Use HTTPS* under Settings → *Security* and restart the container
  (`docker compose restart`). Put the names and IP addresses you use in `SPOTAPP_HTTPS_NAMES`; they go into the
  certificate, and the certificate stays the same when the container gets a new internal address. Your browser warns
  the first time because it does not know the maker: compare the fingerprint under *Security* and continue. Your own
  certificate goes in `data/https` as `cert.pem` and `key.pem`.
- **A reverse proxy** with a real certificate (Caddy, Traefik, Nginx Proxy Manager, or your Synology's reverse
  proxy). Let the app use HTTP, put the name in `SPOTAPP_ALLOW_HOSTS` and the proxy's address in
  `SPOTAPP_TRUSTED_PROXIES`, and only open port 8765 to the proxy (for example `127.0.0.1:8765:8765` if the proxy runs
  on the same machine, or leave out `ports:` if it is in the same Docker network).

Do not simply expose Spotvervanger to the internet. If you want to reach it from outside, use a VPN (WireGuard,
Tailscale) to your home network.

## As an app on your phone

Open Spotvervanger in your phone's browser and log in. Then:

- **iPhone and iPad (Safari):** tap the share button and choose *Add to Home Screen*. It then opens as an app of its
  own, without an address bar. Let *Passwords* (iCloud Keychain) save the password when you log in, and Face ID or
  Touch ID fills it in from then on.
- **Android (Chrome):** tap the menu (three dots) and choose *Add to Home screen* or *Install app*. Google Password
  Manager saves the password.

Saving passwords works best with HTTPS; some browsers do not offer it without HTTPS. You stay logged in for 30 days,
or shorter if you pick something else under *Log out automatically*. This works the same with the Windows version.

## Updating

```sh
docker compose pull
docker compose up -d
```

The app shows at the top right when a new version is available, but in Docker it does not install it itself: the
image is the installation. Your data in `data` stays. You choose which version you get with the tag in the compose
file:

- `latest`: the newest stable version (default);
- `beta`: beta versions too, and the stable version as soon as it is newer;
- a fixed version, such as `10.1`: stays until you change it yourself.

A new version may convert the database at its first start; with a large database that can take a few minutes (the
health check allows 5 minutes). The app makes a backup in `data/backup` first. Back to an older version: set that
version as the tag, and restore the backup if needed (see below).

Watchtower and similar tools that update images automatically work too. Prefer a fixed version or `latest` over
`beta` then.

## Backup and restore

Everything is in the `data` folder: the spots, your settings, the password (as a hash), your spotter identity (the
key that signs your comments and spots) and the HTTPS certificate.

- **Backup:** stop the container, copy the folder and start again:

  ```sh
  docker compose stop
  tar -czf spotvervanger-data-$(date +%F).tar.gz data
  docker compose start
  ```

  On a NAS you can also use the NAS backup task (Hyper Backup, HBS), preferably while the container is stopped. Keep
  the copy safe: your spotter identity is in it.
- **Restore:** stop the container, replace the `data` folder with the copy and start again. If the owner is wrong
  (for example after restoring as root), see [Permissions](#permissions-on-the-data-folder).
- Only the spots and your preferences, without passwords and the rest: Settings → *Transfer to another device* →
  *Export database* (see below).

## Moving from Windows to Docker

This takes your spots along, so you do not have to fetch the history again:

1. In Spotvervanger on Windows (9.4 or newer): Settings → *Transfer to another device* → **Export database**. Tick *Also
   include my spotter identity* if you want to comment and post under the same name in Docker, and choose a password
   for it. Download the file (about 290 MB with the full history).
2. Start Spotvervanger in Docker as described above and set the app password.
3. Settings → *Transfer to another device* → **Import database**: choose the file. The app checks it and shows what
   is in it. Tick *Also set the Usenet server from the file* if the address is right (a tick box since 9.6.4):
   fetching then continues from what you already had. The app puts the database in place and restarts itself (the
   container keeps running). Then it fetches the newest spots.
4. Fill in your Usenet password and the SABnzbd details again: they are never part of an export. Use the IP address
   for SABnzbd instead of `localhost` (see [SABnzbd](#sabnzbd)).

The other way round (from Docker to Windows, or to another NAS) works exactly the same. Moving only your spotter
identity is possible too, with *Export spotter identity* and *Import*.

You can also copy the whole `data` folder from Windows to the NAS (with Spotvervanger closed). Then your settings
and the app password come along too. Mind the owner of the folder (see below) and the SABnzbd address.

## Permissions on the data folder

The app does not run as root but as user and group `1000:1000`. That user must be able to write to the `data`
folder. If it cannot, the container stops right away with a message in the log such as *Spotvervanger kan niet
schrijven in /data*. Two solutions:

- Give the folder to user 1000: `sudo chown -R 1000:1000 data`.
- Or run the app as the owner of the folder: put `user: "1026:100"` in the compose file (with the numbers that
  `ls -ln` shows for the folder). On a Synology that is often `1026:100`, on Unraid `99:100`.

**PUID and PGID do not work.** Images from LinuxServer and others start as root and then switch to the user in `PUID`
and `PGID`. This image never starts as root, so it cannot switch by itself. The only way to set another user is `user:`
in the compose file (or `--user` with `docker run`). If the container still runs as 1000 after that, it is usually one
of these two:

- `user:` is in the wrong place. It belongs at the same level as `image:`. Under `environment:` it becomes an ordinary
  variable, without any error, and that does nothing:

  ```yaml
  services:
    spotvervanger:
      image: ghcr.io/rvdbee/spotvervanger:latest
      user: "1026:100"          # right: at the level of image:
      environment:
        TZ: Europe/Amsterdam    # so no user: here
  ```

- The container is still the old one. A change in the compose file only takes effect once the container has been
  recreated: `docker compose up -d`, or build the project again in *Container Manager*. Restarting is not enough.

To check: `docker inspect spotvervanger --format '{{.Config.User}}'` shows what has been set, and
`docker exec spotvervanger id` which user the app runs as. From 10.1 the log shows it at startup too, with a warning if
there is a `PUID`, `PGID` or misplaced `user`.

On a Synology, step by step:

1. Look up the number of your own user: `id yourname` over SSH, for example `uid=1026` and `gid=100`.
2. In the compose file of the project, put `user: "1026:100"` at the level of `image:`.
3. If the container has already run as 1000, make everything in the folder yours:
   `sudo chown -R 1026:100 /volume1/docker/spotvervanger/data`. Granting permissions in your NAS's own screens is
   not enough: the app makes its files accessible to the owner only, so the owner itself has to change.
4. Build the project again in *Container Manager*.

From 9.5 the app also looks at what is already in `data` when it starts. If the container first ran as a different
user (for example first as 1000 and then with `user: "568:568"`), the database still belongs to the previous user.
The container then stops with a message such as */data contains files Spotvervanger cannot access, for example
spots.db (owned by user 1000:1000)*, including the `chown` command. Use `chown -R`, so that everything in the folder
goes to the new user as well.

## Troubleshooting

- **What is it doing?** `docker compose logs -f` shows the log, `docker compose ps` whether it is *healthy*.
- ***Refused: Spotvervanger only works via an IP address or a name you allow*:** put that name in
  `SPOTAPP_ALLOW_HOSTS` and run `docker compose up -d`.
- ***SABnzbd: In Docker, http://localhost:8080 is the container itself*:** fill in the IP address of your NAS or PC.
  The same goes for NZBGet.
- ***The folder /nzb does not exist in the container*:** the folder is not mounted as a volume yet, see
  [Saving NZBs to a folder](#saving-nzbs-to-a-folder).
- **The page does not load:** is the port on the left of `ports:` right? With HTTPS on, use `https://`; `http://` is
  redirected.
- **HTTPS broken or certificate lost:** delete `data/https/cert.pem` and `key.pem` and restart; the app makes a new
  certificate. Or turn HTTPS off under *Security* and restart.
- **Very slow or database errors:** is `data` on a network share? Move it to a local disk.

## Is the image really from Spotvervanger?

Every image on `ghcr.io/rvdbee/spotvervanger` is built and tested by GitHub Actions in this repository, signed with
[cosign](https://docs.sigstore.dev/) (keyless, in the name of the workflow) and has a GitHub provenance attestation, plus an SBOM: a list of
everything in it (also attached as a file to every release).
To check:

```sh
gh attestation verify oci://ghcr.io/rvdbee/spotvervanger:10.1 -R rvdbee/Spotvervanger
cosign verify ghcr.io/rvdbee/spotvervanger:10.1 \
  --certificate-identity-regexp '^https://github.com/rvdbee/Spotvervanger/.github/workflows/docker-publish.yml@' \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

The image only contains Python (the official `python:3.14-slim` base on Debian, pinned to a digest), the packages
from [requirements.lock](../requirements.lock) (checked by hash) and the app. The app collects nothing about you. It
only connects to your Usenet server, SABnzbd, GitHub (to check for a new version), from 10.1 `spotlist.store` (once a
day for Spotnet's blacklist and whitelist, can be switched off) and, if you choose so under Settings → *Images in
spots*, the websites that host spot images. How it is built and tested:
[release.yml](../.github/workflows/release.yml) and [tests/docker_image.py](../tests/docker_image.py).

Prefer to build it yourself? Run `docker build -t spotvervanger .` in the source folder.
