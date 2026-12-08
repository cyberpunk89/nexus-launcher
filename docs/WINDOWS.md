# Nexus on Windows

Nexus has a Windows edition, called **nexus-launcher** for now (the name may change). Games
on Windows already run natively, so it runs a game's own `setup.exe`, adds the game to your
library and keeps it tidy. It doesn't use Proton or Wine.

> Nexus is an unofficial hobby project, not affiliated with Valve, Epic or any store. It
> downloads a game only when you ask it to install one you own from your GOG or Epic account,
> and then from that store's own servers. Only install software you are allowed to use.

> **Draft.** No Windows release has been published yet; details may change once the
> first one is tested.

## Install

Download from the release page (Windows 10 or 11, 64-bit). Pick one:

- **Installer:** `nexus-launcher-Setup-<version>.exe`. It installs just for you (no admin
  prompt) into `%LOCALAPPDATA%\Programs\nexus-launcher` and adds a Start Menu entry. It can
  also start Nexus in the tray when you sign in to Windows (a tick box, off by default). To
  update, click **Update** when Nexus says a new version is out (see below), or run the
  newer installer over the old one yourself; close Nexus first, or let the installer close it.
- **Portable zip:** `nexus-launcher-<version>-portable.zip`. Unzip it anywhere (say
  `C:\Tools`) and run `nexus-launcher.exe` in the `nexus-launcher` folder. Nothing is
  installed. `nexus-cli.exe` beside it is the command line.

Either way, Nexus keeps its settings under `%APPDATA%\nexus-launcher` and its data and cache
under `%LOCALAPPDATA%\nexus-launcher`. That holds for the portable zip too, so the zip and
an installed copy share the same settings and library.

Once a day Nexus asks GitHub whether a newer release is out and, if so, says so in a notice
and keeps an **Update** row on System → Health and in Settings → About until you have it.
In a copy the installer put there, **Update** downloads the new installer in the background
(you can watch it on Activity), checks it against the release's `SHA256SUMS` and refuses it
if it doesn't match. **Restart to update** then closes Nexus, installs the new version with
no wizard and opens Nexus again. The portable zip can't update itself: there the button
links to the download. To turn the check off, put `check = false` under `[updates]` in
`%APPDATA%\nexus-launcher\config.toml`.

Uninstalling (Settings → Apps) asks whether to delete that data too. The answer defaults to
**No**, so a reinstall picks up where you left off. Installed games are never touched.

## First run and SmartScreen

The build isn't code-signed, so Windows SmartScreen may show *"Windows protected your PC"*.
Click **More info**, then **Run anyway**. You'll only see this the first time. There are no
plans for a signed build.

To check a download, compare its SHA-256 with the one in the release notes or the release's
`SHA256SUMS` file:

```
certutil -hashfile nexus-launcher-Setup-<version>.exe SHA256
```

A Setup page then opens, with three steps and an optional fourth: **How you play** (what
Nexus found here, such as Steam and a torrent client, and whether you only play the games you
have or also install repacks), **Where games go** (repack mode only: drives with free space and
the folder), **Make it yours** (theme, size, starting with Windows and the optional anonymous
install count) and, optionally, **Connect services** (SteamGridDB, Steam Web API, Game-db).
Whether closing the window keeps Nexus in the tray is asked the first time you close it.
Settings → System → *Run setup again* opens it later. By
default games are installed under `<drive>:\Games`, on the local drive with the most free
space other than the Windows one (else `C:\Games`). Never Program Files: some older games
write their saves next to the exe, which fails there. You can change the folder in Settings.

## Torrent client

Nexus can show and control your downloads through a torrent client you already run. It
supports two:

- **Transmission:** turn on remote access (*Edit → Preferences → Remote → Allow remote
  control*; port 9091 by default).
- **qBittorrent:** turn on the Web UI (*Tools → Options → Web UI → Web User Interface*; port
  8080 by default).

Nexus finds the client from its settings file, or by trying those two default local ports.
If it finds none, Setup says so; you can set one up later in **Settings → Torrent
client**. Transmission only writes its settings file when it quits, so restart it after
changing them.

## Antivirus

Windows Defender (and other antivirus) sometimes flags files inside game installers, such
as the unpacking helpers `unarc.dll` and `ISDone.dll` or a game's modified DLLs, as
threats. Many of these are false alarms, but whether to trust a download is **your call**.

What Nexus does:

- It never changes Defender's settings or exclusions, and never asks you to turn it off.
- If an install fails, it reads the setup log and Defender's recent detections (read-only)
  and tells you when Defender removed a file, which one, and why that probably broke the
  install.

What you can do: restore the file from **Windows Security → Protection history**, or allow
it or exclude your games folder there, then install again. If you'd rather not, don't.

## The admin prompt

Most game installers (`setup.exe`) ask for administrator rights, so Windows shows a UAC
prompt each time Nexus starts an install. Nexus itself doesn't run as administrator. If you click **No**, the
install is cancelled and the empty folder is cleaned up.

For a silent install the prompt names Nexus's command-line tool (`nexus-cli`, or Python when
run from source): it runs the installer as administrator and keeps it quiet. The installer's
music is muted, console windows it opens for its own steps are hidden, and web links open
nothing until it finishes, so it can't open a website at the end. Your default browser and
terminal settings are put back as soon as the installer exits.

## Which stores are read

Steam, Epic and GOG. Steam games come from your Steam library folders. GOG games installed
by GOG Galaxy or a GOG offline installer come from the registry and start through their own
exe. Games installed by Nexus appear with their own Start Menu shortcut. Other stores aren't
read yet.

Sign in to GOG and Epic under **Settings → Accounts and keys**, which opens a hub: a card per
account with its logo and state, and a page for each. For GOG, open the sign-in page, then
paste the address it ends on; for Epic, paste the page it ends on (or just the code). The
games you own but haven't installed then show too. The sign-in is kept in
`%APPDATA%\nexus-launcher\gog\token.json` (and `epic\token.json`), readable only by you;
`nexus-cli --store-sign-out gog` or `epic` forgets it. The same commands work from a terminal:
`--store-sign-in`, `--store-sync`, `--store-status` with `gog` or `epic`.

## Installing from GOG and Epic

**Install** on a GOG or Epic game you own downloads it from the store's own servers into
`<drive>:\Games\<game>`; no GOG Galaxy, Epic Games Launcher or Heroic is needed. Some games
ask for a prerequisite (a runtime, say), which shows one UAC prompt; decline it and the game
may still run, and the next update offers it again. Third-party games Epic only passes to
another launcher (EA app, Ubisoft Connect) can't be installed here.

- **Verify and repair files** checks every file and fetches again only the damaged or missing
  ones. **Update to X** appears when the store has a newer build and fetches only what changed.
- **Play** signs in to Epic for you each time. A game that allows it starts offline when Epic
  can't be reached; otherwise Nexus says to sign in again.
- **Epic Games Launcher games** it finds installed are picked up when you sync Epic. They show
  as kept up to date by the Epic Games Launcher, with Verify and Move hidden, and removing one
  from Nexus only forgets it: the files stay where they are.
- **Privacy:** a game's own logs may contain a one-time sign-in code. Don't share them (for
  example in a bug report) without checking. Nexus itself keeps no code or token in its logs.
- From a terminal: `nexus-cli --store-install gog:<id>` or `epic:<app>` (add `--dry-run` to see
  the size and free space first), `--store-update` and `--store-verify` with the same
  `store:id`.

## Installers

Nexus installs Inno Setup, NSIS and MSI setup files silently. Anything else shows its own
window; install into the folder Nexus suggests so it can find the game. A GOG `setup.exe`
that keeps its data in `setup-1.bin` files is refused until those sit next to it, and the small
GOG Galaxy downloader isn't an installer (use the offline installer or the store install
above). Unpacking GOG installers with `innoextract` is Linux-only.

## Make room, Deals and looks

- **Make room…** appears when a download or install won't fit: it lists the games to remove,
  least recently played first and only ones whose saves Nexus found or never played, backs
  their saves up, then offers to carry on.
- **Get it** on a Deals card finds the game's repack download, sends it to your torrent client
  and installs it when it's done (it asks first when the match is only a guess).
- **Settings → Appearance → Motion:** Full, Reduced or Off. **Settings → Special events** lists
  limited-time looks (Festive, Frost) and offers one when it's on, with a *Customise* panel;
  your own look comes back afterwards.

## Saves backup

Games on Windows keep saves in your real `AppData` and Documents folders. To know which ones
belong to a game, Nexus uses the community
[Ludusavi manifest](https://github.com/mtkennerly/ludusavi-manifest) (built from
PCGamingWiki), downloaded once and cached. Backing up and restoring saves around an uninstall
uses it.

Backups go to `%LOCALAPPDATA%\nexus-launcher\saves`. A game the manifest doesn't list
gets no backup: Nexus says it doesn't know where that game keeps its saves rather than
guessing.

## Not available on Windows

These are Linux-only, or not ported yet, and are hidden or skipped:

- **Proton, umu and Wine:** not needed. This includes the Proton page, ProtonDB, per-game
  runtime choice, launch profiles and the Wine prefix tools.
- **Performance presets:** lsfg-vk, gamescope and MangoHud.
- **protongen.**
- **Heroic:** its games and shortcuts are skipped.
- **Sunshine:** not ported yet (planned).
- **Linux system extras:** system tuning tips, pausing a running game, KDE Connect, the
  systemd background service and `.desktop` launchers (Windows uses Start Menu shortcuts).

There is no background service on Windows. Instead, **Settings → Start with Windows** (or
the installer's tick box) puts a `Nexus` shortcut in your Startup folder that starts Nexus
in the tray when you sign in, and the tray does that work while the window is closed.
Turn it off in Settings or in Task Manager → Startup apps.
