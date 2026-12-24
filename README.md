# Nexus

One launcher for all your PC games. Nexus puts your Steam, GOG and Epic games (and on Linux
your Heroic games) in one library, installs games from their Windows setup files or straight
from your GOG and Epic accounts, and keeps everything tidy: artwork, play time, saves, disk space. It has a TV-friendly Theatre mode
for playing from the couch with a controller.

It runs on **Linux** (the main platform) and **Windows** (a newer edition, called
*nexus-launcher* there). [Linux vs Windows](#linux-vs-windows) below says what each one has.

![Nexus Home page on Linux: the game you played last, recent games and Home widgets](docs/screenshots/home.jpg)

> Nexus is an unofficial hobby project, not affiliated with Valve, Epic, Heroic or any
> store. It downloads a game only when you ask it to install one you own from your GOG or
> Epic account, and then from that store's own servers. Only install software you are allowed
> to use. MIT licensed, see [LICENSE](LICENSE).

## Features

### One library

Your Steam, GOG, Epic and repack games side by side (Heroic games too on Linux), as shelves, a
grid or a list. Filter by source, favourites or your own **collections** (*Couch co-op*,
*Short sessions*), and let **smart shelves** (Unfinished, Almost done, Never played, Short games,
Co-op and more) fill themselves from what Nexus knows about each game, and you can make
your own. A game you own twice shows
once. Games you own but haven't installed are there too, with an Install button. Sign in to
GOG and Epic in **Settings → Accounts and keys** (no Heroic or Galaxy needed) and the games
you own on them show up. For Steam games you haven't installed, add your own Steam Web API
key there (the same one Steam friends use): Nexus reads your owned games once a day. Steam
only answers when your profile's *Game details* are public; the Steam card says so when
they aren't. A [Game-db](#game-db) server works too, and both together show each game once.

![The Library's Ready tab: installed games under This week, This month and Earlier this year](docs/screenshots/library.jpg)

![A game's details panel: hero art, play time, genres, description, achievements and launch options](docs/screenshots/game.jpg)

- **A page for every game:** hero art and logo, Play, one line of play time and size, your
  progress through the story and the achievements, then tabs: Overview (description, genres,
  reviews, how long to beat, how it runs, your notes), Media (screenshots, trailers),
  Achievements and Manage (launch settings, files, logs).
- **A Library that opens on what you can play:** *Ready* shows your installed games by when
  you last played them (This week, This month, Not played yet), with other orders and an
  index to jump by. *Everything* adds the games you own but haven't installed.
- **A page for every category:** See all, a row's title or a genre on a game's page opens
  that category's own page: its covers, games and hours at the top, chips for the smart
  shelves inside it (Unfinished RPGs, Co-op RPGs), a sort, rows, grid or list, Pick for me
  from just those games, and related categories under it. The *Categories* tab has rows grouped
  as For you, Yours, Genres, Studios and Stores: each row starts with a coloured card that
  names its category, genres show as posters and studios (by developer) as name cards;
  *All* on a group shows every category as a tile, and any row can be hidden. Pin up to six
  categories as tabs in the top bar.
- **A page for every studio:** the games a studio made or published, your hours and its
  years, other studios you play, and the spellings Nexus merged into one name.
- **One slim top bar:** the page you're on shows its name and the others an icon, the
  current page's tabs sit beside them, and one Filter button opens every value your
  games have (genre, mode, length, store and more), each with a live count.
- **Artwork that looks right:** covers, banners, heroes and logos from SteamGridDB, filled in
  quietly in the background. Pick another image for any game, Steam games included.
- **Steam friends (optional):** with your own Steam Web API key, a game's page shows which
  friends own it and who is playing it now, and a *Friends own* filter narrows the Library.
  Home's *Friends playing now* shows the games your friends are in right now (click one you
  own to open it, one you don't for its Steam page), and Theatre has the same row, a Friends
  section on each game page and *Friends own* under Sort & filter. *Play together…* (in the
  Library's Filter panel and Theatre's Sort & filter) picks friends and shows the games you
  all own, multiplayer ones by default; save the pick as a shelf. Nexus only reads what
  Steam already shows; nothing about you is sent anywhere.
- **Home** opens on the *Stage*: the game you're on (or one you pin) over its art, a
  gradient or a plain card, in a Cinematic, Wide or Banner style. *For you now* sits beside
  Play with what to do next, like a finished download or a friend in a game you own. Below
  it, widgets pack into columns with no gaps: Your week (compared with last week), Pick for
  me (a vibe and Spin, or one pick a day), Friends (who's playing now, what you can play
  together, their picks), Wishlist (sales and releases in one list, each saying why), Your
  year, Backlog health, News (your games first) and more; System stays one quiet line until
  something needs you. Customise opens as a panel beside Home: a gallery of live previews to
  add from (or drag onto Home), Undo, and presets or your own layouts that can switch by time
  of day. The big charts live in Play history.

### Install and manage games

- **Install from a setup file:** point Nexus at a repack's `setup.exe` and it installs the
  game, finds the launcher, adds it to your library and fetches its artwork. Drop a repack
  folder, a `.torrent` or a magnet link on the window (or paste one on the Install page); the
  page shows ready repacks as covers and, for the one you pick, its size, free space, safety
  check and where it will show up.
- **Install from GOG and Epic:** press Install on a GOG or Epic game you own and Nexus
  downloads it from the store's own servers, with no Heroic, Galaxy or Epic Games Launcher.
  On Linux it runs under Proton (a GOG game with a native Linux build runs without it); on
  Windows it runs natively. **Verify and repair files** re-fetches only what is damaged,
  **Update** only what changed, and Play signs in to Epic for you (a game that allows it
  starts offline when Epic can't be reached). Games Heroic (Linux) or the Epic Games
  Launcher (Windows) already installed are picked up and stay in their care: Nexus shows
  them as kept up to date there, hides Verify and Move, and removing one from Nexus only
  forgets it, leaving the files alone.
- **Installers:** NSIS and MSI installers install silently, like Inno ones. A GOG `setup.exe`
  that needs its `.bin` parts is refused until they sit beside it, and on Linux an optional
  switch unpacks GOG installers with `innoextract` instead of running them in Wine.
- **Make room:** when a download or install won't fit, *Make room…* lists the games to
  remove (least recently played first, saves backed up), then carries on.
- **Storage cleanup:** one bar per drive, a clean-up list (stray prefixes, caches, old
  installers, old logs) that goes to the Trash first, and nothing that may hold saves is
  ever pre-selected.
- **Move, back up and uninstall safely:** games can move between drives, saves are backed up
  before an uninstall, and a running game is never uninstalled.
- **Health checks:** a checklist of what's ready and what's missing, with a fix for each.
- **Downloads:** shows and controls your Transmission or qBittorrent downloads, and tells you
  when a repack you have gets an update. Before a download starts, Nexus says how much space
  it needs on the download and install drives. Each game gets one card from download to Play,
  with the stage it's at, a speed line, the time left to Play (learned from your past installs),
  queue moves and a Retry when something fails, an opt-in that slows the torrent client
  while a game runs (and puts your own setting back afterwards), and a forecast of
  each drive's free space sits on top.

### Theatre mode, for the couch

Full screen, big tiles, readable from the sofa and driven by a controller (Xbox, PlayStation
and Switch pads). Start it with F11, the controller's Menu button or `nexus --theatre`.

![Theatre mode: the Home page at TV size with the Play button focused](docs/screenshots/theatre.jpg)

- **Quick menu:** press Menu or Guide anywhere for a panel of big rows: a *Now playing* card
  with **Resume** and **Quit game**, your controllers and their battery, Sleep, Restart and
  Shut down, Exit Theatre, and on Linux **Turn off controller** for a Bluetooth pad. Holding
  Guide to switch a pad off leaves Nexus where it was. When a game closes, a short summary of
  the session shows.
- **Library rows:** Theatre's Library opens on the same rows as the desktop, with your pinned
  categories as tabs. X on a row opens its category page with big tiles, Y picks a game from
  it, and B goes back to where you were. *All games* keeps the full grid.
- **Tabs:** Home with a *Your week* card, Library with sort and filter, Downloads, and
  Discover with news and deals. Theatre's own settings are one button away, and Nexus can
  start in Theatre on a TV or when a controller is plugged in.
- **Ribbon layout:** switch Theatre from tabs to a Ribbon in its settings: a line of
  categories (Home, Library, Collections, Discover, Downloads, Friends, Settings) with their
  items in a column under it, folders that open in place, and a soft ribbon behind that
  moves when you move (it stays still with reduced motion). Downloads show the same stage
  track as the desktop.
- **Game page:** Play, favourite, Options, and cards for achievements, compatibility, news
  and trailers, all reachable with the D-pad.
- **On-screen keyboard** for search, a **screensaver** that shows your games' art or trailers
  when you're idle, and a Start/Guide map in the hint bar.
- **Colour and sound:** the background takes its colour from the game you're on, and soft
  menu sounds can be turned on in Theatre's settings (off by default).

![A game's page in Theatre mode](docs/screenshots/theatre-game.jpg)

### Stay informed

- **Deals, Upcoming and Backlog**: with just a Steam account on this PC, Deals and Upcoming
  show your Steam wishlist (what is on sale, and when the rest comes out); a free
  IsThereAnyDeal key adds each game's lowest price. A [Game-db](#game-db) server is the richer
  option and adds Backlog: wishlist sales sorted
  by how close they are to an all-time low, a countdown for unreleased games, and tonight's
  three picks for the time you have. **Get it** on a deal finds the game's repack download,
  sends it to your torrent client and installs it when it's done, asking first when the match
  is a guess.
- **Free games** (Deals → Free, no Game-db needed): the PC games you can claim for free right
  now on Epic, Steam, GOG, itch.io and DRM-free, with a countdown and a button that opens the
  store page, filtered by the stores you use; an optional alert for each new one. Giveaways
  via [GamerPower.com](https://www.gamerpower.com).
- **News:** gaming news and patch notes for your games, as a magazine.
- **Alerts:** a quiet background agent and tray icon tell you about sales, repack updates
  and new Proton builds; Discord status and phone notifications are optional.
- **Report a problem:** when something breaks, Nexus keeps a crash file on your computer and
  drafts a report with personal paths taken out. Open it as a GitHub issue, or send it
  without an account; the page then shows your reports' status and similar known issues.

### Make it yours

Dark and light themes, accent and gradient colours, background glow, corner style and a
90 to 150 % size for big screens. A **Motion** setting (Full, Reduced or Off) calms or stops
the fades, slides and glides. Limited-time looks such as Festive and Frost come with
**Settings → Special events**, where each has a *Customise* panel; Nexus offers them once
and your own look comes back afterwards. Changes save as you make them.

![Settings, Look and feel: looks, themes, accent colours and glow](docs/screenshots/settings.jpg)

## Linux vs Windows

Nexus is one codebase, and both builds share the library, game pages, Theatre mode, storage,
downloads, deals and alerts. They differ in how a game runs, because Windows games already
run natively on Windows and need a compatibility layer on Linux.

| | Linux | Windows |
|---|:---:|:---:|
| One library for Steam, GOG and Epic games, with artwork, play time and achievements | ✓ | ✓ |
| Install a game from its `setup.exe` | ✓ (runs under Proton) | ✓ (runs natively) |
| Smart shelves, collections, game pages, Home widgets | ✓ | ✓ |
| Ctrl+K search across games, settings, pages, deals and news | ✓ | ✓ |
| Ctrl+K actions: "uninstall X", "move X", "backup saves X", "proton ge X" | ✓ | ✓ (no Proton or base profile) |
| Back up saves now, per game | ✓ (from the Ludusavi manifest; native and Steam games too) | ✓ (from the Ludusavi manifest) |
| Back up saves after each session (when they changed; newest 3 and a few older ones kept) | ✓ | ✓ (from the Ludusavi manifest) |
| Steam friends: who owns a game, who plays now, Friends own filter, Play together | ✓ | ✓ |
| GOG and Epic: sign in and show the games you own, without Heroic | ✓ | ✓ (installed GOG games too) |
| Install, verify, repair and update GOG and Epic games from the store | ✓ (under Proton) | ✓ (runs natively) |
| GOG games with a native Linux build run without Proton | ✓ | — |
| Pick up Epic games another launcher installed | ✓ (Heroic's) | ✓ (Epic Games Launcher's) |
| Silent NSIS and MSI installers; GOG installers unpacked with `innoextract` | ✓ | NSIS and MSI only |
| Theatre mode and controller support | ✓ | ✓ |
| Now playing: Resume and Quit game | ✓ | ✓ |
| Storage cleanup, health checks, move and back up games | ✓ | ✓ |
| Save backup around uninstall | ✓ | ✓ (from the Ludusavi manifest) |
| Torrent client control (Transmission, qBittorrent) | ✓ | ✓ |
| Deals, Upcoming (Steam wishlist, or a [Game-db](#game-db) server); Backlog (Game-db) | ✓ | ✓ |
| Background alerts, tray icon, Discord status | ✓ | ✓ |
| Runs in the background | systemd user service | tray, started with Windows |
| App-menu entries | `.desktop` launchers | Start Menu shortcuts |
| Proton manager, ProtonDB, per-game Proton choice, umu | ✓ | not needed |
| Launch profiles: a base profile games follow, per-game tiles, suggestions for this PC | ✓ | — |
| Performance presets: gamescope, MangoHud, lsfg-vk | ✓ | — |
| protongen integration | ✓ | — |
| Heroic games and shortcuts | ✓ | — (skipped) |
| Settings → Accounts and keys, Motion, Special events | ✓ | ✓ |
| Sunshine game streaming | ✓ | — (planned) |
| Pause a running game, KDE Connect, system tuning tips | ✓ | — |
| Installer | AppImage (one file), or a Git checkout and a few commands | Installer or portable zip, no admin prompt |

A dash isn't a bug: those features only make sense on Linux, or aren't ported yet. The
Windows details are in [docs/WINDOWS.md](docs/WINDOWS.md#not-available-on-windows).

## Install

### Windows

Download the latest installer from the
[Releases page](https://github.com/cyberpunk89/nexus-launcher/releases)
(`nexus-launcher-Setup-<version>.exe`, Windows 10 or 11, 64-bit). It installs just for you,
with no admin prompt. A portable zip is there too.

The build isn't code-signed, so SmartScreen may warn you the first time: click
**More info → Run anyway**. [docs/WINDOWS.md](docs/WINDOWS.md) covers the rest: checking
the download, antivirus, torrent client setup and what isn't available on Windows.

### Linux

Releases that carry an **AppImage** need no setup: download it, make it executable and start
it ([docs/LINUX.md](docs/LINUX.md#the-appimage)). To run Nexus from its source instead:

You need Python 3.11+ and PyQt6. `umu-launcher` is recommended for running Windows
installers.

```bash
git clone https://github.com/cyberpunk89/nexus-launcher.git ~/nexus-launcher
cd ~/nexus-launcher

# Arch / CachyOS / Manjaro (Fedora: dnf install python3-pyqt6 python3-vdf umu-launcher)
sudo pacman -S --needed python-pyqt6 python-vdf umu-launcher

# Put nexus and nexus-cli on your PATH (symlinks, so an update of the clone updates them)
mkdir -p ~/.local/bin
ln -sfn "$PWD/bin/nexus" "$PWD/bin/nexus-cli" ~/.local/bin/

nexus-cli --proton-install latest   # the newest GE-Proton, checksum-verified
nexus-cli --doctor                  # what's ready, what's missing, how to fix it
nexus --install-desktop             # app-menu entry and icon
nexus
```

Updating: when a new release is out, Nexus offers **Update to X.Y.Z**; on a clean clone one
click switches it, restarts Nexus and rolls back by itself if the new version fails to start
([docs/LINUX.md](docs/LINUX.md#updating)).

Debian/Ubuntu, the Steam Deck and other setups are covered in
[docs/LINUX.md](docs/LINUX.md#quick-start).

## First run

A short setup asks how you play (the games you have, or also installing repacks), shows
what it found on your machine (Steam, Heroic, your torrent client), where games should go
with each drive's free space and anything that would block an install, and then the look.
It also asks whether to count this install anonymously; nothing is sent unless you say yes,
and [PRIVACY.md](PRIVACY.md) lists every field. A last, optional step connects SteamGridDB
(cover art), the Steam Web API (friends, and Steam games you own but haven't installed) and
Game-db (deals), each with how to get the key.
Everything can be changed later in Settings.

Settings live in `~/.config/nexus/config.toml` on Linux and `%APPDATA%\nexus-launcher` on
Windows. [config.example.toml](config.example.toml) lists every option.

## Game-db

The Deals page reads your Steam wishlist deals, upcoming releases and backlog from a
**Game-db** server. It's optional and self-hosted: Nexus has no built-in server. To use it,
enter your server's address and a desktop app token in Settings → Game-db.

## Documentation

- [docs/LINUX.md](docs/LINUX.md): the full Linux guide, with every page, the command line
  (`nexus-cli`), the integrations and the code layout.
- [docs/WINDOWS.md](docs/WINDOWS.md): the Windows guide.
- [PRIVACY.md](PRIVACY.md): what Nexus can send, when, what is kept, and how to turn it off.

## Development

Nexus is two programs on one codebase: `bin/nexus` is the PyQt6 app (`nexus/gui/`) and
`bin/nexus-cli` does the work (`nexus/cli/`, Python stdlib only). The app never blocks:
it asks the CLI for JSON in the background and runs every change as a queued job. Code that
differs by OS lives in `nexus/platform/`, and `nexus/features.py` says what each OS has.

```bash
python3 -m unittest discover -s tests
```

The tests need no network and never touch your real home folder. CI runs them on Ubuntu
and Windows for every push. Bug reports and pull requests are welcome.

<sub>Screenshots are of the Linux build with the default theme; the Windows build looks the
same apart from the Linux-only pages and options.</sub>
