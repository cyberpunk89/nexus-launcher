# Nexus on Linux: the full guide

Everything about the Linux app in detail: setup, every page, the CLI, integrations,
config and the code layout. For a short overview, see the [README](../README.md); for
Windows, see [WINDOWS.md](WINDOWS.md).

## Quick start

Developed on Arch / CachyOS with niri; other distros and desktops should work (everything
distro- or compositor-specific is optional) but are less tested — bug reports welcome.

**1. Get the code**

```bash
git clone https://github.com/cyberpunk89/nexus-launcher.git ~/nexus-launcher
cd ~/nexus-launcher
```

**2. Install the dependencies** (Python 3.11+, PyQt6; `vdf` for Steam shortcuts; `umu-launcher`
is the recommended way to run Windows installers)

```bash
# Arch / CachyOS / Manjaro
sudo pacman -S --needed python-pyqt6 python-vdf umu-launcher
```

```bash
# Fedora
sudo dnf install python3-pyqt6 python3-vdf umu-launcher
```

```bash
# Debian / Ubuntu (24.04+); umu-launcher: the .deb from github.com/Open-Wine-Components/umu-launcher/releases
sudo apt install python3-pyqt6 python3-vdf
```

```bash
# Steam Deck / anything without distro packages: a private venv
python3 -m venv ~/.local/share/nexus-venv
~/.local/share/nexus-venv/bin/pip install -r requirements.txt
```

**3. Put `nexus` and `nexus-cli` on your PATH** (symlinks, so a `git pull` updates them)

```bash
mkdir -p ~/.local/bin
ln -sfn "$PWD/bin/nexus" "$PWD/bin/nexus-cli" ~/.local/bin/
```

With the venv from the Steam Deck step, run `~/.local/share/nexus-venv/bin/python bin/nexus`
instead (or point the scripts' first line at that Python).

**4. Install a Proton build, check the setup, start the app**

```bash
nexus-cli --proton-install latest   # newest GE-Proton, checksum-verified
nexus-cli --doctor                  # what's ready, what's missing, how to fix it
nexus --install-desktop             # app-menu entry + icon
nexus
```

Optional: copy [`config.example.toml`](../config.example.toml) to `~/.config/nexus/config.toml`
for a SteamGridDB key (cover art), install folders, torrent client and so on — or set them
in the app's Settings page.

### The AppImage

Releases that carry `nexus-launcher-<version>-x86_64.AppImage` need none of the steps above:
Python, Qt and SDL are inside. Keep the file in a folder you can write to (updates replace it):

```bash
chmod +x nexus-launcher-*-x86_64.AppImage && ./nexus-launcher-*-x86_64.AppImage
```

- It needs an x86-64 distro with glibc 2.34 or newer (Ubuntu 22.04, Fedora 35, SteamOS 3) and
  FUSE's `fusermount3`; without FUSE, start it with `--appimage-extract-and-run`.
- It uses the system's own graphics, sound and Kerberos libraries, which a desktop install
  has. If it stops with `libgssapi_krb5.so.2`, install `libgssapi-krb5-2` (Ubuntu, Debian) or
  `krb5-libs` (Fedora).
- `umu-launcher` isn't inside: install it from your distro, or let Nexus use a Proton directly.
- `nexus-cli` is there too: `<file>.AppImage --nexus-cli --doctor`, or
  `~/.local/share/nexus/bin/nexus-cli`. Nexus writes that script (and `nexus` beside it) for
  menu entries, the background agent and Sunshine. If you move the file, start it once from
  its new place and they follow.
- **Update** downloads the new AppImage, checks it against the release's `SHA256SUMS`, and
  once Nexus has closed makes sure it runs here before putting it in place. The previous one
  stays beside it as `<file>.old`.

### Updating

When a new release is out, the start-up toast, Health and Settings → About say **Update to
X.Y.Z**. One click updates a clean clone, either at a release tag (`git checkout vX.Y.Z`) or
on `main`:

1. Nexus runs `git fetch --tags` and checks that the new release's Python and PyQt6 floors
   (its `pyproject.toml`) are met here. If they aren't, it stops and nothing is changed.
2. Nexus closes. A separate `nexus-cli` process switches the clone (it checks out the new
   tag, or fast-forwards `main`), checks that the new copy imports, restarts the background
   agent if its unit is enabled and running, and starts Nexus again. What's new shows once.
3. If the new version doesn't import, or its window closes within a few seconds, the clone
   goes back to the previous commit, Nexus starts on it and says why.

If a download, install or game is running, Nexus asks before it closes. After an update,
Settings → About has **Go back to <previous version>**, which runs the same switch in
reverse. The output goes to `~/.cache/nexus/update-git.log`.

Some copies can't update in place, and they show the reason with a link to the release page:
a copy with changes to tracked files, no `git`, a copy that isn't a git clone (a tarball), an AppImage in a
folder Nexus can't write to, an origin other than this repo, another branch, a detached HEAD that isn't at a release tag,
`main` with local commits or no `origin/main`, and the `nexus-dev` profile. Untracked files
(a venv in the clone, say) don't block an update; if the new version would overwrite one, git
refuses and nothing changes. To update one of these by hand:

```bash
git fetch --tags && git checkout vX.Y.Z      # or, on main: git pull --ff-only
systemctl --user restart nexus-agent.service  # if the background agent is on
```

### Removing Nexus

Steam games that follow the base profile carry a Nexus hook in their Steam launch options,
and a game whose hook is gone won't start from Steam. Before removing Nexus, close Steam and
take the hooks out (each game gets its own launch options back):

```bash
nexus-cli --steam-base all off
```

### Requirements

| | What | Needed for |
|---|---|---|
| **Required** | Linux (any distro; [Windows edition](WINDOWS.md) is separate) | everything |
| | Python 3.11+ | everything |
| | PyQt6 | the app (`nexus`); `nexus-cli` is stdlib-only |
| | a runner: `umu-run` + a Proton build (recommended), or Proton alone, or system `wine` | installing and playing repacks |
| Optional | `vdf` (python-vdf) | Steam shortcuts, Steam library details |
| | SDL2 | game controllers |
| | PyQt6 QtMultimedia | trailers in Theatre mode, a theme event's intro film (a still picture shows without it) |
| | `qt6-imageformats` | WebP pictures: a theme event's record player on Home and its stage in Settings (plainer drawn ones show without it) |
| | Steam, Heroic | showing and launching their games |
| | `winetricks`, `gamescope`, `mangohud`, `gamemoderun`, `lsfg-vk` | per-game tuning |
| | `clamav` | *Scan with ClamAV* on the Install page |
| | Transmission or qBittorrent (remote access on) | torrent hand-off |
| | niri, Sunshine, KDE Connect, protongen, scx / LACT, Game-db | the integrations described below |

## How it fits together

Two programs, one codebase. **`bin/nexus`** is the window you use; **`bin/nexus-cli`** does
the work. The app never blocks: every read is a background `nexus-cli … --json` query and
every change is a queued job, so an install, a Proton download or a slow Steam scan never
freezes the window. Both import the shared modules in `nexus/`.

```mermaid
flowchart TB
  you(["You: mouse, keyboard,<br>controller or TV"])
  subgraph app["bin/nexus · the app · nexus/gui"]
    ui["Pages, game page,<br>Theatre mode"]
    jobs["Job queue and<br>JSON queries"]
  end
  subgraph cli["bin/nexus-cli · the backend · nexus/cli"]
    cmds["Commands<br>--library, --doctor, ..."]
    inst["Install flow<br>verify, prefix, setup.exe, launch.sh"]
  end
  shared["Shared modules in nexus/<br>paths, net, steamlib, protons, gamedb, torrent, ..."]
  runners["umu-run, Proton, Wine"]
  launchers["Steam, Heroic,<br>app menu, Sunshine"]
  data[("Your data<br>~/.config/nexus<br>~/.local/share/nexus<br>~/.cache/nexus")]
  web["Online<br>SteamGridDB, ProtonDB, GE-Proton,<br>Game-db, FitGirl feed, news"]
  torrent["Your torrent client<br>this machine only"]

  you --> ui
  ui --> jobs
  jobs -->|runs nexus-cli, reads JSON| cmds
  jobs -->|install jobs| inst
  ui -.->|quick reads| shared
  cmds --> shared
  inst --> runners
  inst --> launchers
  cmds --> launchers
  shared --> data
  shared --> web
  shared --> torrent
```

### Components

- **`bin/nexus-cli`** — the backend. Installs a repack's `setup.exe` under **umu-run +
  Proton** into `~/Games/FitGirl/`, keeps the game registry, `launch.sh`, Steam shortcut,
  Heroic entry and desktop entry in sync, and serves every GUI view as JSON (`--library`,
  `--protons`, `--cleanup-scan`, `--doctor`, `--news`, `--gamedb`, …). Python 3.11+ stdlib
  (`python-vdf` for the Steam bits). The code is the `nexus/cli/` package.
- **`bin/nexus`** — the PyQt6 app, the `nexus/gui/` package.
- **`nexus/`** — shared modules: `paths` (all locations + the one-time migration), `net`
  (the one HTTP client, plus `write_atomic` / `save_json` / `cached_json`), `steamlib`
  (installed Steam/Heroic games, read-only), `protons` (GE-Proton releases, verified
  install), `cleanup` (candidate rules, Trash), `tips` (GPU detection, protongen recipes,
  performance checks), `protondb`, `compat`, `storeinfo`, `hltb`, `news`, `gamedb` (Game-db
  client + private cache), `torrent`, `repackfeed` / `repackindex` (the FitGirl feed and
  site index), `achievements` / `emuach`, `history`, `session`, `presence`, `notify`,
  `safety` and `inno` (the pre-install repack check), `winfocus`, `gamepad`, `icons`.

### Code layout

Both packages are split one module per area. A module imports the shared base layers at
the top and its siblings at the bottom (every use is inside a function), so the parts can
call each other without import cycles. `nexus.cli.<name>` and `nexus.gui.<name>` still
reach every name: each package's `__init__` re-exports them.

```mermaid
flowchart TB
  subgraph g["nexus/gui · the app"]
    direction TB
    g1["Base: common, theme, fmt"] --> g2["Building blocks: widgets, jobs, art, tiles, prefs, gameinfo, overlay, actions, modal"]
    g2 --> g3["Pages: library, dashboard, details, storage, protonpage, newspage, deals, downloads, artpicker, system, settings, install, theatre, input"]
    g3 --> g4["window: MainWindow + mixins win_library, win_nav, win_controller, win_play, win_downloads, win_actions; topbar, tray"]
    g4 --> g5["app: icon, desktop entry, single instance, main()"]
  end
  subgraph c["nexus/cli · the backend"]
    direction TB
    c1["Base: common (paths, logger, atomic writes, run)"] --> c2["Core: repack, runner, config, registry, sgdb, launchprofile"]
    c2 --> c3["Launchers: steam, heroic, desktop, sunshine"]
    c3 --> c4["Commands: manage, running, apply, protoncmds, downloads, info, gamecmds, doctor, install, importgame, move, snapshots, agent, report"]
    c4 --> c5["entry: build_parser(), the COMMANDS table, main()"]
  end
```

Where to look:

| To… | Go to |
|---|---|
| add a CLI command | `nexus/cli/entry.py`: an option in `build_parser()`, a row in `COMMANDS` (the first flag given wins) |
| change the install steps | `cmd_install` in `nexus/cli/install.py` |
| save a file | `net.write_atomic` (or `net.save_json` for a cache): never a half-written file |
| cache a web lookup | `net.cached_json` (per-game JSON) or `net.cached` (a URL); both remember failures |
| ask the CLI from the app | `cli_json` / `in_thread` in `nexus/gui/jobs.py`: never on the GUI thread |
| change what the window does | the `nexus/gui/win_*.py` mixin for that area |
| log from the CLI | `log.print(...)`; swap the target with `use_logger()`, never rebind `log` |
| do something while no window is open | a `task_*` method of `Agent` in `nexus/cli/agent.py`; hand results to a window with `nexus.instance.forward` |
| alert once | `nexus/alerts.py`: an item with a stable `key`, then `fresh()` and `deliver()` |
| create or delete a game's folder | `make_game_dir` / `remove_game_dir` in `nexus/cli/snapshots.py` (a subvolume on btrfs) |

The look follows protongen's design system (Rosé Pine dark): token-driven colour/space/type,
portrait tiles with a caption gradient and pill badges, one accent colour.

## The app

One window with a top bar — **Home · Library · Deals · News** on one rounded switch (the
page you're on shows its name, the others their icon), then the page's own tabs (the
Library's **Ready · Categories · your pinned categories**), a **Search** button (or `/`),
one group of round icons for **Downloads · System · Proton · Settings** (with badges —
Downloads draws a progress ring, System shows running jobs, else health problems, and draws
a disk-usage ring) and **＋** to install. No pop-up dialogs beyond file pickers: a question
("quit while jobs run?", "delete this?") or a name is a card inside the window. In a narrow
window (or at a big Size) the page tabs fold into **More** first, then the labels go.

- **Home** — a cinematic hero (up to five featured games: playing now, recently played, a
  favourite, an update, something new) with the game's logo, a few facts and Play; it
  cross-fades every few seconds unless you're pointing at it, and the window's glow takes on
  the art's colour. Under it, a **dashboard** of widgets: Jump back in (wide banners),
  **Pick for me** (vibe chips — Any, Quick session, Co-op, Unfinished, Almost done, Never
  played, only the ones with games — and **Spin**, which puts a pick on the Stage with Play
  focused; never-played ones and ones you haven't touched in a month come up more, favourites
  a little more; Ctrl+D still opens a random game's page), **Friends** at Small (who's online
  and the first two in a game), **Your save** (hidden by default: the Stage's game — play
  time, sessions, achievements, HowLongToBeat, friends who own it, the last unlock),
  **System** (four tiles — jobs, disk free, health, Proton — each opening its page; wide adds
  the one thing that needs you, such as a GE-Proton update with Install), News (with
  thumbnails), Recently installed (never-played games get a **New** pill), **Wishlist** (your
  Game-db or Steam wishlist in one ranked list: games on sale and unreleased ones together, each row
  saying why — "-40% today", "Out in 12 days · pre-order" — plus who among your friends owns
  it while Friends is on; Small and Tall are rows, Wide and Full are store-art tiles with the
  reason as a pill; it was Wishlist deals and Upcoming, and a saved layout with either keeps
  its place; without Game-db, or with nothing on sale and nothing coming, it is not on Home,
  and Customise lists it as *Needs Game-db · Open Settings*), Favourites, Collections (a row per collection),
  Updates ready, and hidden by default
  Play time and Achievements (recent unlocks, games closest to 100%). Owned games you haven't
  installed are a Smart shelf rule, *Owned, not installed*.
  **Customise** lets you move (←↑↓→), resize
  (small/wide/full) and hide widgets, change the Stage's style (Row on art or Clean) and
  background (Game art, Pinned art, Accent gradient or Plain; ⋮ → Pin to Stage keeps one
  game on it), and set Home's density (Comfortable or Compact) — all buttons, so it works
  with a controller. It opens as a panel docked beside Home (Widgets and Layouts tabs, folds
  to a narrow rail). Widgets is a gallery of live previews grouped Stage, Play, Social,
  Library, Stats and Store, with search, a Recommended row that says why, size chips, and drag
  a tile onto Home to place it; changes show at once, **Undo** steps back, **Reset** returns to the
  preset you started from, **Done** closes it. Home packs its cards into columns with no
  gaps. The
  layout is saved in `~/.config/nexus/library.json` (older layouts are migrated: the old
  Activity/Storage/Health/Proton cards become System in the same place).
- **Library** — your Steam, Heroic and repack games together. It opens on
  **Ready**: your installed games as a **Grid** under headings that follow the order (This
  week, This month, Not played yet; decades, scores or letters in the others), with a jump
  strip on the right and a tile-size slider, or as a dense **List**. PgUp and PgDn go from
  heading to heading. A few categories sit under the games; the **Categories** tab has them
  as rows, then every one as a tile. One header row: the count and what
  the filter shows as soft tags, then **Installed / Everything**, sort, **Filter** (View on a
  controller), the view switch and ⋮ (Pick for me, New shelf, hidden rows, Refresh). Filter
  opens a panel of everything your games have, each value with a live count: played,
  progress, store, mode, genre, length, release decade, score, ProtonDB rating, your
  collections, and hidden games or copies in other stores. Pick several in a group for any
  of them; every group has to match. *Save as shelf…* in the panel keeps the filter as a shelf
  that fills itself, which you can pin as a tab. Typing in the top-bar search jumps here. Rows page sideways with
  ‹ › buttons instead of scrollbars.
  - **Collections** — your own groups of games (*Couch co-op*, *Short sessions*…). Add a
    game from its ⋮ menu (*Collections ▸*, or the controller sheet) — *New collection…*
    names one (with a controller, on the on-screen keyboard). Each collection gets a chip
    in Filter; right-click it (or X on a pad) to rename, pin as a Library tab or delete it. Theatre shows a row per
    collection. Kept in `~/.config/nexus/library.json`.
  - **Installed · Everything** — the rest of your library too: Steam games
    you own (from [Game-db](#game-db-integration)'s cached library — Steam keeps no readable
    ownership list), your Epic / GOG / Amazon games (from Heroic's store caches) and the GOG and
    Epic games you own when you [sign in to GOG](#gog-optional-no-heroic-needed) or
    [Epic](#epic-games-optional-no-heroic-needed). They show
    greyed art with a download mark; **Install** opens Steam's install dialog (or Heroic's
    "install it?" prompt), or for a GOG or Epic game you own installs it from the store itself
    ([see below](#installing-from-gog-and-epic)), and Nexus follows the download (*Installing 42%* on the tile and the
    game page) and says when it's ready. Home, featured games and Storage stay about installed
    games; a Smart shelf with the *Owned, not installed* rule lists them on Home. Off in Settings if you don't
    want them.
  - A tile is just the game's art — no badges. The title fades in on hover with a **⋮** button
    (⋮ and right-click open the same menu); a green dot marks the game being played.
    A click (or Enter / A) opens the game's page, where Play is.
  - **Details panel** (click a tile, from Home or Library; 30 % of the window, 440-560 px,
    drag it 420-640): hero art with the status that matters now (source, not installed,
    playing, update, release status), Play, ★ and ⋮, one line of play time / last played /
    size, and your progress (main story, achievements). Then four tabs, each only when it
    has something: **Overview** (credits, description, genres, stat tiles: players
    and critic scores, how long to beat, ProtonDB / Steam Deck / anti-cheat, PC features, details, links; more like this; notes),
    **Media** (screenshots and trailers), **Achievements** (recently unlocked, still to get)
    and **Manage**: **Launch** (repacks: Runtime, Display, Frame rate, Fixes and overlay,
    suggested fixes for your GPU, Advanced, with one Apply bar; Steam/Heroic games get only
    the suggestions and protongen's saved options to copy), **Game and files** (name, exe,
    folder, Steam/Heroic, snapshots), **Troubleshoot** (logs, benchmarks, *Explain with
    local AI* when protongen's AI coach is on). Wine tools, the game folder, artwork and the
    rest live in ⋮. Steam games get Steam shortcuts (page, properties) and *Tune in
    protongen* in Manage.
- **System** (Ctrl+5) — Activity, Play history, Storage and Health as sections of one page:
  - **Activity** — every job as a card (step, progress, elapsed, Cancel, its own log), a strip
    under the library and a ring on the tile; toasts when done (and `notify-send` if the window
    isn't focused). The raw console is the **Debug log** (Ctrl+`).
  - **Play history** — this year in review (hours, sessions, games, best streak, longest
    session, busiest day), hours per week for the last 12 weeks, and your most played. Sessions
    are recorded from now on (`~/.local/share/nexus/sessions.jsonl`): repacks by their launch
    tracker, Steam and Heroic games while Nexus is open. `nexus-cli --history` (`--json`
    adds `by_game`: sessions per game, which Home's Your save shows).
  - **Storage** — one bar per drive (every game as a segment), a table, and **Clean up**:
    stray Steam prefixes (all libraries), shader caches of removed games, Mesa cache,
    repacks you've already installed, old `--force` installs, old logs and save backups,
    leftovers of removed games. Items go to the **Trash** (recoverable) or, if you choose,
    are deleted forever; stray prefixes go to **quarantine** first and can be restored.
    Anything that may hold saves is never pre-selected.
  - **Health** — the doctor as a checklist with fix buttons, including a **Performance** group
    (sched-ext scheduler, power profile, `vm.max_map_count`, open-file limit, ntsync, gaming
    tools, hybrid GPUs) that suggests commands to copy — Nexus never changes system settings.
    It also checks for `innoextract` (optional: it unpacks GOG installers without running them
    in Wine; 1.10 or newer also reads other installers) and names the package to install.
- **The game page** also shows the Steam store's blurb, genres, review summary, Metacritic,
  **how long to beat** (HowLongToBeat, for every game — Game-db's figure when it has one),
  screenshots, trailers that play inside the window (Esc closes; needs
  `qt6-multimedia-ffmpeg`) and **more like this** (games you own link to their page) — and
  **Notes**, saved as you type.
- **Theatre screensaver**: after a few idle minutes in Theatre (Settings → Controls and
  Theatre, or Theatre's own settings), your games take turns full screen — hero art drifting
  slowly, or the store trailer, muted. Any button ends it; A opens the game on screen.
  `nexus-cli --store-info <game>`. HowLongToBeat has no public API: Nexus asks its search
  the way its own page does, once per title, cached for a month.
- **One tile per game**: a game you have as a repack *and* on Steam or Heroic shows once
  (installed first, then repack › Steam › Heroic); its page says "Also in Steam". Settings →
  Controls → *A game in several stores* turns this off. Steam and Heroic games can be given
  your own name (⋮ → *Rename in library…*; only Nexus shows it).
- **Proton** — installed builds and which games (Nexus, Steam, Heroic) use each; install any
  GE-Proton release (sha512-verified, right CPU architecture) into Steam's
  `compatibilitytools.d`; move games from one build to another; remove unused builds;
  proton-cachyos shows its pacman version.
- **News** (experimental) — GamingOnLinux, Boiling Steam, Proton releases and patch notes for
  your installed Steam games, as a magazine: a featured story, then a grid of picture cards
  (the feed's own image, else the game's banner; a coloured placeholder otherwise), with
  chips per source. A card opens a **reader** beside the grid (picture, summary, Read the
  article, Copy link, Show game; ⌃/⌄ walk the stories, Esc closes). Pictures are fetched
  only when their card nears the screen, and cards are built 36 at a time. Add your own
  https RSS/Atom feeds under **Manage feeds**. Can be hidden in Settings.
- **Deals without Game-db** — with a Steam account on this PC, Deals and Upcoming read your
  Steam wishlist (`nexus/localdeals.py`): Steam's public wishlist, prices and release dates,
  cached an hour under `~/.cache/nexus/steam-deals.json` (0600). A private wishlist says so.
  The country for prices is the system's region, or `[deals] country = "DE"`. An optional
  IsThereAnyDeal key (Settings → Accounts, `[itad] key`, or `ITAD_API_KEY`) adds each game's
  lowest price ever, kept a day. Backlog stays Game-db only; with Game-db set up, nothing
  here changes.
- **Deals** (with [Game-db](#game-db-integration)) — three tabs. **Deals**: your Steam
  wishlist, on-sale games first (closest to their all-time low), with price, discount,
  all-time-low / near-low pills, best shop, bundle and ProtonDB tier; filter On sale ·
  All-time low · All wishlist. **Upcoming**: unreleased wishlist games with a countdown (or
  Steam's "Q2 2027"). **Backlog**: beaten / in progress / not started / hours left, and
  tonight's three picks per time budget (Play if installed, else Install in Steam). Cards
  are focusable: Enter/A opens the best deal, Menu/X lists every link (deal, GG.deals,
  Steam, Game-db, copy). The Deals tab's badge counts games on sale, and the details panel's
  progress strip shows a Game-db line for any game it knows (wishlist price, how far through you are). Up to 200 cards show at once; the line above them says how many
  matched, and search or the filters reach the rest. A refresh that fails keeps what is on
  screen and says why in the banner. **Get it** on a deal card finds the game's FitGirl
  download, sends it to your torrent client and installs it when it's done; when the match is
  only a guess, there's no torrent client or the drive is short, it asks first. If the drive
  is short, **Make room…** (also on Downloads, a failed card and the Install page) lists the
  games to remove, least recently played first, backs up their saves, and offers to carry on
  once the space is free. Free cards and deals with no FitGirl download have no Get it.
- **Artwork** — *Change artwork…* (game menu, details panel) opens a page of SteamGridDB
  images for that game — cover, banner, hero, logo, icon — for **any** game, Steam and
  Heroic included. Pick one and it's used everywhere (and on a repack's Steam shortcut);
  *Reset to default* undoes it. If SteamGridDB matched the wrong game, *Wrong game?* searches
  it by name and pins the right one (CLI: `--sgdb-search`, `--set-sgdb`); art from the old
  match is cleared. Steam's own files are never touched. Missing heroes, logos
  and banners are filled in quietly once a day (or *Fetch extra artwork* in Settings).
  Needs a SteamGridDB API key.
- **Appearance** (Settings) — five dark themes (Rosé Pine, Moon, Mocha, Slate, Midnight) and
  two light ones (Dawn, Paper — the accent deepens to stay readable, text over art stays on a
  dark scrim), a **Size** (90–150 %: type and spacing everywhere, Theatre on top of its own),
  an accent colour (presets or any hex), the gradient partner for buttons and highlights (or
  solid), background glow (off / subtle / vivid, optionally tinted by the featured game's
  art) and corner roundness, and a **Motion** setting (Full / Reduced / Off: Reduced keeps the
  fades and drops slides and glides, Off snaps everything; `NEXUS_NO_MOTION=1` still wins).
  Applied live and saved with the rest of `library.json`.
- **Special events** (Settings, right after Look and feel) — limited-time looks: Festive and
  Frost every December into early January. The page lists what is on now, coming and past. An
  event that is on is offered once as a toast; **Try it** wears the look until it ends, then
  your own look comes back (*Use this look* keeps a past one). An event can open with a short
  silent intro after **Try it**: any key, click or controller button skips it, *Replay the
  intro* on the event's page shows it again, Reduced motion shows a still picture and Motion
  Off none. Theatre can have a short film of its own the first time it opens after Nexus
  starts. Each event has a **Customise**
  panel with only what that event offers (background, cover screen, Home widget, Theatre
  background, a Library row by decade, tonight's town on tour and so on), also under *Customise ›* by its swatch in Looks and in Theatre's
  settings.
- When Steam must be closed (it rewrites its files on exit), a banner waits and carries on by
  itself once Steam quits. Installs never wait for it: the game installs straight away and
  only its Steam shortcut waits (then **Start Steam**).
- **Installing a repack** — FitGirl's installer runs **silently** by default (no setup
  window; its default languages and optional parts) into the game's own `C:\Games\<slug>`,
  with how much it has written and how fast. Untick *Install without the setup window* (or
  Settings) to click through it yourself. Afterwards a toast says which `.exe` it picked,
  with **Change game file** (the runners-up, one click) and **Trash repack**. A cancelled or
  failed install stays in the library as **Resume install** / *Discard unfinished install*;
  a failed one offers **Retry**, **Verify & retry**, or — when the silent installer didn't
  suit the repack — **Retry with setup window**.
- **Downloads** — Nexus watches your repack folders (Settings: *Look for repacks in*, *Also
  look in*) and, once a download has finished and stopped growing, says "*X* is ready to
  install" (**Install** with your defaults, or **Options…**). The Install page (*What are we
  playing next?*) shows downloads in progress, every finished repack not yet installed as a
  cover card (the newest is picked when it opens) with **Install all**, and a panel for the
  picked one: size and free space, the safety check, where it shows up, and **Install <game>**.
  A new release of a game you installed (its MD5 list differs from the one recorded at
  install — FitGirl repacks carry no version) shows under **Updates ready** with **Install
  update**, which installs over the old one; saves and settings stay. **Update all (N)** on the
  shelf queues every downloaded update one after another (it asks first for two or more and
  skips a game that's running or busy).

**Keyboard and controller.** Arrow keys move focus spatially everywhere (to the nearest
control in that direction), shown by one soft ring around the focused control (it hides as
soon as you use the mouse), Enter on a game opens its page with **Play** focused, Esc steps
back (details → game → close → library), the Menu key opens a game's menu.

**Mouse, keyboard and controller each get their own interactions.** Nexus tracks which one
you're using. The mouse gets hover buttons and the right-click menu; keys get the focus ring
and the same menu; a controller gets the ring, the button hint bar and the **options sheet** —
a panel of big rows (D-pad, A, B closes) — and never a desktop right-click menu. Theatre mode
always uses the sheet.

A game controller does the same, through SDL (Xbox, PlayStation, Switch Pro, Steam
Deck/Controller via Steam, most generic pads; no extra Python packages):

| Button | Does |
|---|---|
| D-pad / left stick | move focus (with repeat) |
| A / ✕ | select — on a game: open its page, again: play |
| B / ○ | back |
| X / □ | the game's options (a controller sheet, not the desktop menu) |
| Y / △ | search — in Theatre, Nexus's own on-screen keyboard; on the desktop, Steam's when Steam is running |
| LB / RB | previous / next tab (Home · Library · Deals · News) |
| LT / RT, right stick | scroll |
| View / Share | switch Shelves · Grid · List; in Theatre's Library: **Sort & filter** |
| Menu / Options, or Guide (Xbox / PS button) | on the desktop: **Theatre mode**; in Theatre: the **quick menu**. Guide acts when you let go of a short press, so holding it to turn the pad off does nothing in Nexus |
| F11 | **Theatre mode** on / off |

**Theatre mode** is Nexus for the TV: full screen, a big hero, rows of large tiles (plus
*Ready to install* for games you own), a full Library grid, a clock, bigger type and focus
glow, and the pointer hidden until the mouse moves. LB/RB switch between the tabs (Home, Library, and Discover and Downloads while their
features are on); Library has a chip, or View, for **Sort & filter** (A to Z, recently played,
most played, recently added, or grouped by collection; installed, not installed or everything),
and Nexus remembers your choice. A opens a
game, B goes back (never out of Theatre), F11 leaves. Start it directly with `nexus --theatre`
or the desktop entry's *Theatre mode (TV)* action.

Nexus can also go into Theatre by itself (Settings → Controls and Theatre). **Start Nexus in
Theatre** can be *Never* (the default), *Always*, or *On a TV*: when the screen Nexus opens on
reports 32" or more (a screen that reports no size, or a size under 10" or over 120", counts as
not a TV). It doesn't apply to `--hidden` starts or first-run setup. **Switch to Theatre when a
controller connects** (off by default) reacts only to a pad you plug in or turn on while Nexus
is in front and nothing else is going on: no game running, no menu or setup open. Theatre leaves
the way it came: if a controller brought you in and you haven't touched the mouse or keyboard
since, Nexus returns to the desktop 10 s after the last controller disconnects (reconnect it to
stay). Any other Theatre stays on and tells you F11 leaves. Leave Theatre by hand with a
controller still on, and that controller won't bring it back until it disconnects.

The **quick menu** (Start or Guide on a pad, F10 or a remote's Home key) opens on the left from
any Theatre screen: the time and date, your controllers and their battery, **Exit Theatre**
and **Quit Nexus** (which asks first only while a job is running). Below them, when your
system allows it (logind), **Sleep**, **Restart PC** and **Shut down**: Sleep acts at once, the
other two ask first. With one Bluetooth controller connected (and `bluetoothctl` installed),
**Turn off controller** heads that section: it disconnects the pad, which stays paired, so its
PS / Guide button turns it on again. A pad turned off this way, or by holding Guide, goes
without a "disconnected" message, Theatre stays, and switching it back on doesn't bring Theatre
back by itself. B closes it.

**Theatre settings** (the quick menu's *Settings*, or the gear by the clock) is a sheet of big
rows you change without leaving the couch: what A does on a game, starting Nexus in Theatre,
switching to Theatre when a controller connects, the screensaver, *Your week* on Home, menu
sounds and their volume, the theme and the art-coloured background. Up/Down move, Left/Right
change a value, A steps it, B closes; every change is saved at once and shows in Settings →
Controls and Theatre too. *All settings* leaves Theatre for the full Settings page.

**Your week**, under *Jump back in* on Theatre's Home, shows this week's play time by day, the
days you played and your streak, and the game you played most (A opens it). It hides when you
haven't played this week, or when it is switched off.

When a game you played for a minute or more closes while Theatre is on, its page opens with
**Session ended**: this session's length, your total, and the achievements you unlocked, with
**Play again** and **Back to Home** (B also goes Home).

The **Downloads** tab lists the repacks Nexus is downloading, installs running or waiting, and
Steam and Heroic downloads, grouped *Ready to play*, *In progress* and *Up next* (A does a row's
main action, X opens its options: pause, stop, move up or down in the install queue). When a
download or install finishes, a banner under the clock says so for ten seconds instead of a
toast; View jumps to the game or the row.

The **Discover** tab has shelves of news for your games, sales from your Game-db or Steam wishlist,
coming-soon games and the latest news. A opens a story in a reader (LB/RB step through the
shelf, X opens the article in the browser or copies its link) or a deal's options (open in
Steam, **Get it**, show the game). Without Game-db a card says so and X hides it.

**Theatre search** (Y, or the search button by the clock) is full screen: the query, an
on-screen keyboard driven with the D-pad (A types, X deletes, Y adds a space, B closes) and
the matching games as big tiles — installed first, then games you own. A real keyboard
types straight in. B from a game you opened goes back to the search.

The **Theatre game page** has Play / Favourite / **Options** (X), and under them cards you can
move to with the D-pad: **Stats** (play time, last played, size, install date, HowLongToBeat
progress), **Compatibility** (ProtonDB tier and trend, the Proton it plays with, launch
options, tuning suggestions for your GPU), **Achievements** (Steam games: how many, and
the full list), **Game-db** (how far through, or wishlist price)
and **News** for that game. A on a card opens its longer version; B closes it. Options that
open a desktop page (game settings, log, artwork, uninstall) say *leaves Theatre*; folder,
Wine tools and protongen aren't offered on the TV.

**One window.** Launching `nexus` again — the app menu, a session manager restoring windows,
Sunshine — brings the running window forward instead of opening a second one (`--theatre`
switches it to Theatre). `nexus --leave-theatre` returns a running Nexus to the desktop and
never starts one; it's meant for a streaming app's "undo" command.

A hint bar shows what the buttons do right now. Nexus only reads controllers while its
window is focused — a game you launch gets the controller to itself — and reads them through
SDL with its HIDAPI drivers off, so it never talks to the device (no lightbar/LED/rumble
changes). If Steam's
*Desktop* controller layout is also turning the pad into key presses, duplicates are
filtered out. `NEXUS_NO_GAMEPAD=1` turns controller input off.

**Playing now.** Play switches to **Starting…** at once and to **Playing** when the game is
really running (Nexus checks every 2 s while a game starts); running games get a green dot
and take over the Home banner, and Play won't launch a second copy. Under **niri**, Nexus
hands focus to the game's window as soon as it opens (Steam games are matched by their
`steam_app_<id>` window) and takes it back when the game closes; elsewhere, Theatre mode
steps aside (minimises) once the game is running.

**Game page.** Click a game (or A on a controller) for its page: the hero, Play, ★ and ⋮,
one quiet line (play time, last played, size), your progress (main story when the time to
beat is known, achievements), then the tabs **Overview**, **Media**, **Achievements** (newest
unlock first; hidden ones stay hidden until unlocked) and **Manage** (Launch, Game and files,
Troubleshoot). A tab with nothing to show is hidden. In Launch, nothing changes until you
press **Apply**: the bar says how many changes wait, and *Discard* puts them back. Switches
whose tool isn't installed say so. Wine tools and the rest live in ⋮. F2 opens Manage →
Game and files on the name.

Shortcuts: **Ctrl+K search everything** (games, owned games too, single settings, pages, commands, categories and collections, wishlist deals and News, in sections; fuzzy —
"hk", "move noc"; Tab on a game lists its actions) · `/` search · Esc back · Ctrl+N install · Ctrl+R refresh (also retries art that
failed to download) · Ctrl+D surprise me · F11 Theatre mode ·
Ctrl+1–4 tabs · Ctrl+5 System (Activity) · Ctrl+, Settings · Ctrl+` debug log.
`NEXUS_NO_MOTION=1` turns animations off.

**niri / tiling compositors** (optional). The Wayland app-id is `nexus`, and the top bar folds its tabs
to icons in a narrow (half-width) column. niri floats any window with a parent or a fixed size —
which is why the FitGirl *installer* window (fixed-size, run through Wine) opens floating.
To make it easier to reach, add a rule like this (check the real app-id with
`niri msg windows` while the installer is open; under Wine it is usually the exe name):

```kdl
window-rule {
    match app-id=r#"(?i)^(setup|setup\.tmp|setup\.exe)$"#
    open-floating true
    open-focused true
    default-floating-position x=0 y=0 relative-to="top"
}
```

## protongen integration (optional)

protongen is the author's separate Proton tuning app; without it these features simply
don't show. Nexus reads protongen's files and never writes them (protongen rewrites `state.toml` as a
whole):

- protongen's remembered tuning is shown for every game — repacks can **pull** it into their
  launch options (applied to Steam, Heroic and `launch.sh`), Steam/Heroic games get it to
  **copy** into their launcher.
- protongen's **default profile** (Settings → *Save as default profile*) can set a repack up
  in one step: *Use my protongen defaults* on the Install page (on whenever a default
  exists), or *Use protongen defaults* in a game's ⋮ menu / Launch → Advanced. It sets the
  launch options and the Proton, applied to Steam, Heroic and `launch.sh`.
- protongen's recipe catalog (`~/.config/protongen/recipes.toml`, else a bundled copy in
  `nexus/data/`) becomes GPU- and ProtonDB-aware suggestions.
- *Tune in protongen* runs `protongen --game <id>` (Steam appid, or protongen's hash of the
  Heroic app name); a protongen without that flag just opens normally.
- GE-Proton builds Nexus installs land where protongen looks, and protongen's dismissed
  updates are shown on the Proton page.
- *Explain with local AI* uses protongen's configured local model — loopback endpoints only.

## Game-db integration (optional)

Game-db ("The Backlog") is a separate, private web app — you need an account on a Game-db
instance to use this; without one, Deals, Home's Wishlist card and the price alerts read your
Steam wishlist instead. It syncs your Steam wishlist and library and prices them via IsThereAnyDeal and GG.deals.
Nexus reads one read-only endpoint, `GET /api/nexus/v1/summary`, with a personal token:

1. On Game-db, open **Account → Desktop app tokens**, create a token (`gdb_…`) and copy it —
   it's shown once and only its hash is stored. Revoke it there any time.
2. In Nexus, **Settings → Game-db**: tick *Show the Deals page*, enter your Game-db
   server's address (there is no default) and paste the token. Or set `NEXUS_GAMEDB_URL`
   and `NEXUS_GAMEDB_TOKEN` in the environment.

Details:

- The response is cached for 45 minutes in `~/.cache/nexus/gamedb/` (mode 0600 — it's
  personal data); Refresh / `--refresh` bypasses it. Offline or with a revoked token the
  last copy is shown with a banner; a 429 is respected until its `Retry-After`.
- Only `https://` is accepted (plain `http://` only for `localhost` while developing
  Game-db), redirects are refused so the token can't be forwarded elsewhere, and the token
  is never put on a command line or in an error message.
- The details panel's Game-db line and `--gamedb-lookup` read the cache only — no network
  on Library load. Opening Deals (or the first Library load, once) refreshes it.
- Its `library[]` is also where Nexus learns which Steam games you own but haven't
  installed: `--library --owned --json` adds them (and Heroic's not-installed Epic / GOG /
  Amazon games) with `installed: false` and an `install_url`; games Steam or Heroic are
  downloading get `installing: {done, total, paused, phase, rate, eta}` (`phase`: downloading, installing = staging files, preallocating, verifying, paused; `done`/`total` follow the phase; `rate` bytes/s and `eta` seconds only while one app downloads). Cache only, never the network.
- **Game details** (a Game-db with API v2): ProtonDB tier, play length (HowLongToBeat's,
  or IGDB's when HLTB has none, labelled as such), Steam reviews and release status (Early
  Access and the like) for your own library and wishlist are kept in
  `~/.cache/nexus/gamedb/games.json` (0600). The agent (on Windows, the window when no
  agent runs) syncs it at most every 6 h, only what changed since the last sync. A game
  page for one of those games then sends nothing to ProtonDB or HowLongToBeat while
  Game-db's copy is fresh; for any other game, or with Game-db off, unreachable or too
  old to offer it (Nexus asks `v2/meta` once a day), Nexus fetches them itself as before.
  Settings → Game-db → Game details from Game-db switches it off. Every Game-db request
  says which Nexus asks (`X-Nexus-Client: nexus/<version> <os>`) and from which PC
  (`X-Nexus-Device`: Settings → This PC's name, default the hostname, never a path);
  Game-db shows both next to the token on its account page.
- **Play sessions** (off by default; a Game-db that offers `sessions` and a token made with
  "Upload play sessions"): Settings → Game-db → Upload play sessions sends what Nexus
  records in `sessions.jsonl` (store, store id, title, start, end, minutes) on the agent's
  deals tick (on Windows, the window's). Steam games go as their appid, Heroic's Epic, GOG
  and Amazon games as their app name. Repacks and other games stay on the PC unless
  "Include games not from a store" is on too; then they go as a cleaned title only, never a
  folder, store id or repack name. Each session has an id, so a retried upload adds nothing
  twice; `~/.cache/nexus/gamedb/sessions-upload.json` (0600) remembers how far the file was
  sent. A read-only token gets a hint in Settings instead of uploads.
  `--gamedb-delete-sessions [--json]` deletes every session Nexus sent to this account.
- **Your Heroic library** (a Game-db that offers `library` and a token made with "Send my
  other-store library"): once a day the agent sends the Epic, GOG and Amazon games Heroic
  says you own (store, app name, title). Game-db finds them on IGDB, and their game page
  in Nexus then shows studio, genres, description and play length too. Settings → Game-db →
  Send my Heroic library switches it off.
- CLI: `--gamedb` (everything), `--deals`, `--upcoming`, `--backlog [--time
  lt1h|1to3|3plus|long]`, each with `--json`; `--gamedb-lookup APPID…`; `--gamedb-sync
  [--refresh] [--json]` (game details now, then the uploads that are switched on; normally
  the agent's job); `--gamedb-delete-sessions`. `--doctor` reports
  the sync state of both, a config.toml that holds the token but isn't 0600, and a Steam
  account mismatch between Game-db and Nexus.
- **Free games** (no Game-db needed): `--freebies [--refresh] [--json]` lists the PC games
  you can claim for free right now on Epic, Steam, GOG, itch.io and DRM-free, from the
  public GamerPower giveaways list (cached 2 h in `~/.cache/nexus/freebies.json`; offline or
  when GamerPower fails it shows the last list, flagged stale). Deals → Free in the window
  shows them with a countdown and a Claim button that opens the store page (Nexus never
  claims anything), filtered by the stores you tick. Settings → Alerts → "A new free game on
  your services" (off by default) sends one alert per new giveaway.

## Steam friends (optional)

What your Steam friends play right now and which games they own, read with your own Steam
Web API key. Nexus only reads what Steam already shows; nothing about you is sent anywhere
but to Steam (your key and your SteamID64).

1. Get a key at <https://steamcommunity.com/dev/apikey> (any domain name works, such as
   `localhost`).
2. **Settings → Accounts and keys → Steam friends**: paste it, switch on *Show friends*.
   Or put it in config.toml as `[steam] web_api_key = "…"`, or set `STEAM_WEB_API_KEY`
   (the environment wins), and `[friends] enabled = true`.

Details:

- Whose friends: the same Steam account shortcuts go to (`[integrations] steam_account`,
  else the one last signed in). `[friends] steamid = "7656119…"` (Settings → Advanced) sets
  another SteamID64.
- `--friends [--refresh] [--json]` answers from `~/.cache/nexus/friends.json` (0600) and
  asks Steam only for what is stale: the friends list every 6 h, names and "playing now"
  every 2 min (100 friends a call), each public friend's owned games once a day, one
  friend every 2 s, for at most 15 s a call (60 s with `--refresh`; the rest follow next
  time). With *Show friends* off only `--refresh` asks Steam.
- `--friends --presence --json` asks only for names and "playing now", and only when the
  last answer is a minute old; the friends list and owned games stay as cached. The app
  uses it every 2 minutes while Home (desktop or Theatre) is on screen and Nexus is the
  active window.
- Friends whose profile or game details aren't public are kept and flagged
  (`visible: false`, `private_reason` `profile` or `game-details`). "Playing now" older
  than 10 minutes is not shown.
- A refused key (401/403), too many requests (429: Nexus waits, `Retry-After` or
  10 minutes) or no network keep the last good copy and say so in `error` (`no-key`,
  `no-account`, `bad-key`, `rate-limited`, `offline`, `private-list`). An error is never
  saved as "no friends". The key is never printed; it is masked in any message.
- `--json`: `{enabled, me, account, friends: [{steamid, name, avatar, visible,
  private_reason, playing: {appid, gameid, name, since} | null, owned: {appid: minutes},
  owned_at, fetched_at, evidence}], by_app: {appid: [steamid…]}, counts: {total, public,
  private, playing}, updated, evidence, error}`. `evidence` keeps what Steam actually
  answered (`communityvisibilitystate`, whether `gameid`/`gameextrainfo` came,
  `owned_answer` `games`/`empty`/`error-N`, the friends-list status).
- `NEXUS_STEAM_API_BASE` points the client at another server (https, or http on this
  machine only; for tests).

## GOG (optional, no Heroic needed)

Nexus can sign in to GOG itself and show the games your GOG account owns, on Linux and
Windows, with or without Heroic.

1. **Settings → Accounts and keys → GOG → Open GOG sign-in**: sign in on GOG's page. It ends
   on a blank page whose address starts with `https://embed.gog.com/on_login_success`.
2. Copy that whole address (or just the code after `code=`) into **Code from GOG** and press
   **Connect**. Nexus then reads your games (**Sync now** does it again).

- From a terminal: `nexus-cli --store-sign-in-url gog` prints the sign-in page;
  `nexus-cli --store-sign-in gog` then reads the address (or code) from stdin, with a prompt that
  doesn't echo. The code is never a command-line argument, so it can't show up in a
  process list or a log. `--store-sync gog` reads the owned games, `--store-status gog` says
  whether you're signed in, how many games and when they were read (files only, no request), and
  `--store-sign-out gog` forgets the sign-in and the list. All take `--json`.
- The same commands for any store Nexus signs in to take the store's name: `--store-sign-in-url gog`,
  `--store-sign-in gog` (code on stdin), `--store-sync gog`, `--store-status gog` and
  `--store-sign-out gog`. `epic` takes the
  same five (`--store-sign-in epic` and so on).
- The tokens live in `~/.config/nexus/gog/token.json` (0600, folder 0700), not in
  `config.toml`, so `--export-settings` leaves them out. They're renewed shortly before they
  expire; when GOG refuses them, the GOG row and Health say *Sign in to GOG again*. The owned
  list is `~/.cache/nexus/gog/owned.json` (0600).
- Nexus signs in as GOG Galaxy does (Galaxy's public client id, the same one gogdl and
  minigalaxy use); GOG has no keys for other apps.
- The owned games show with **Show games you own but haven't installed**. **Install** on one
  installs it from GOG itself ([below](#installing-from-gog-and-epic)); with Galaxy installed
  (Windows) opening it there is the second action. A game installed through Nexus shows once,
  as that copy; otherwise a game Heroic also lists shows as Heroic's.
- On Windows, games GOG Galaxy or a GOG offline installer put on the PC are read from the
  registry and start through their own exe (`nexus-cli --launch gog-<id>`). On Linux, games
  Heroic installed stay Heroic's.

## Epic Games (optional, no Heroic needed)

Nexus can also sign in to Epic itself and show the games your Epic account owns, on Linux and
Windows, with or without Heroic. It uses the same sign-in method as Heroic and legendary;
Epic doesn't support it officially.

1. **Settings → Accounts and keys → Epic Games → Open Epic Games sign-in**: sign in on Epic's
   page. It ends on a page of text that holds an `authorizationCode`.
2. Copy that whole page (or just the code) into **Code from Epic** and press **Connect**.
   Nexus then reads your games (**Sync now** does it again).

- From a terminal: `nexus-cli --store-sign-in-url epic` prints the sign-in page;
  `nexus-cli --store-sign-in epic` reads the page (or code) from stdin, never from an
  argument; `--store-sync epic`, `--store-status epic` (files only, no request) and
  `--store-sign-out epic` do the rest. All take `--json`.
- The tokens live in `~/.config/nexus/epic/token.json` (0600) and the owned list in
  `~/.cache/nexus/epic/owned.json` (0600). The game details Epic's catalog gives (title,
  art) are cached per game in `~/.cache/nexus/epic/catalog/`, so a later sync only asks about
  new games.
- Nexus signs in as Epic's own launcher does (its public client id, the one every third-party
  Epic client uses). If Epic ever rotates it, `[epic] client_id`, `client_secret`,
  `user_agent` and `label` in `config.toml` override the built-in values. Nexus asks no
  server but Epic's own.
- DLC and mod kits are left out. A game Heroic or the Epic Games Launcher also has shows once,
  as the installed copy; otherwise Epic's own row wins over Heroic's.
- **Play time back to the store** (off by default): with **Settings → Accounts and keys →
  Play time for the stores** on (`[epic] send_playtime = true`, `[gog] send_playtime = true`),
  a session of a game installed from that store is sent to it when you close the game, the
  way Heroic does: Epic's library service gets the start and end, GOG's gameplay service the
  start and the minutes. Runs under a minute are not sent. Offline or refused for now, the
  session waits in `~/.local/share/nexus/store-playtime/queue.json` (0600) and goes with the
  next one; nothing older than 30 days is sent.
- **Accounts hub:** **Settings → Accounts and keys** opens on cards, one per account (GOG, Epic
  Games, Steam, Game-db, SteamGridDB) with its logo, a state (Linked, Needs you, Not linked)
  and one action; a card opens that account's own page with the rows above.

## Installing from GOG and Epic

With a store signed in, **Install** on a game you own downloads it from that store's own
servers: no Heroic, Galaxy or Epic Games Launcher, and Nexus never fetches games you don't own.
It checks the disk first, installs under Proton (own prefix, launcher script,
Steam shortcut, app-menu entry, artwork) and shows one Downloads card from download to Play.
A cut download resumes where it stopped. A third-party game Epic only hands to another launcher
(EA app, Ubisoft Connect) isn't offered.

- **Native GOG builds:** a GOG game with a Linux installer installs from that and runs with no
  Wine or Proton. Settings → Installing → *Prefer Linux versions of GOG games* (on by default)
  decides; when the Windows build is strictly newer, Nexus asks.
- **Verify and repair files** (game page → Manage) checks every file and fetches again only the
  damaged or missing ones. **Update to X** appears when the store has a newer build; only the
  changed parts are fetched, a btrfs snapshot is taken first, and a killed update resumes.
- **Play** on Epic signs in for you each time. A game that allows it starts offline when Epic
  can't be reached; otherwise Nexus says to sign in again. Its Steam shortcut and app-menu entry
  start the game through `nexus-cli --launch`, so the sign-in still happens.
- **Heroic-installed Epic games** are picked up when you sync Epic (Nexus links Heroic's prefix
  when it has the same Proton build). They show as *Kept up to date by Heroic*, Verify and Move
  are hidden, and removing one from Nexus only forgets it: Heroic's files are never deleted.
  On Windows the Epic Games Launcher's installed games are picked up the same way.
- **Privacy:** a game's own logs (a Proton log, a crash dump) may contain a one-time Epic
  sign-in code. Don't share them, in a bug report for instance, without checking. Nexus's own
  logs and launch script never hold the code, and with `PROTON_LOG` on it asks for none.
- From a terminal: `nexus-cli --store-install gog:<id>` or `epic:<app>` (`--dry-run` shows the
  size and free space and creates nothing; `--yes` skips the question), `--store-update` and
  `--store-verify` with the same `store:id`. All take `--json`.
- **DLC** you own installs with the game: the install asks which (all ticked; a list over 8
  folds, over 3 has an *All DLC* row), `--dlc all|none|ID,ID` answers it from a terminal, and
  `--dry-run --json` lists them with sizes. Afterwards **Manage → DLC** (or *DLC…* in the
  menu and in Theatre) ticks more in or out; `--store-dlc STORE:ID --list`, `--add ID,ID` and
  `--remove ID,ID` do the same. GOG's Windows build has each DLC's files in the build's depot
  list, its Linux build one installer per DLC; Epic has each DLC as an app with a build of its
  own. Update, verify and uninstall cover them. A DLC with nothing to download (an unlock)
  shows as such and isn't counted as left out.

## Finding a repack to install

```bash
nexus-cli --scan               # look in the repack folders (default ~/Downloads)
nexus-cli --scan --scan-dir ~/torrents --json
```

A repack folder is detected by the same signal the installer itself needs — a
`setup.exe` directly inside it — so a candidate is always actually installable.
Each result says whether it's already installed, whether it's still downloading
(`complete`: partial files, or a non-optional `.bin` from the MD5 list missing),
and `update_for` when it's a different release of an installed game. The name is
the installer's own title (its ProductName) when it has one, else the folder name
without `[FitGirl … Repack]`, `+ N DLCs` and the like; a slug already in the
library always wins, so updates land on the same install.

```bash
nexus-cli "<repack>"                 # silent install into C:\Games\<slug>
nexus-cli "<repack>" --interactive   # click through FitGirl's setup window
nexus-cli "<repack>" --trash-repack  # repack to the Trash once installed
nexus-cli --discard-incomplete <slug>   # bin an unfinished install (never a library game)
```

Installs print `@nexus <event> <json>` lines for the GUI (`progress`,
`exe-candidates`, `retry-interactive`, `installed`); `--defer-steam`
leaves the Steam shortcut for a later `--steam <slug>` when Steam is running. An
unfinished install keeps a `.nexus-incomplete` marker (with the arguments to resume
it) in its folder.

## Runner backends

The installer picks a runner automatically, preferring the most reliable one available:

| backend  | what it uses                              | notes |
|----------|-------------------------------------------|-------|
| `umu`    | `umu-run` + GE-Proton (default when both present) | bootstraps the Steam Linux Runtime modern GE-Proton requires — most reliable for FitGirl setups |
| `proton` | raw `proton run` + GE-Proton              | works, but needs the matching Steam Runtime already present |
| `wine`   | system `wine` with `WINEPREFIX`           | last-resort fallback |

Override with `[runner] backend` in the config (see below). Games install into
`<install base>/<slug>/pfx/…`; the generated `launch.sh` uses the same runner so the
runtime bootstraps at play time too.

## Install-time behaviour worth knowing

- **`chattr +C` on the game directory.** Set while the directory is still empty, so files
  created inside inherit it. On a CoW filesystem (btrfs) this turns off copy-on-write and
  compression for that tree: game data is already compressed, so the default burns CPU on
  incompressible bytes and fragments the prefix's registry and save writes. Best-effort —
  silently skipped on filesystems that don't support it. Note it also disables btrfs
  checksums for those files; the repack's own MD5s still cover the source.
- **Parallel MD5 verification.** `--verify` hashes files concurrently (up to 6 at once).
  `hashlib` releases the GIL, so this scales with cores on what is usually the longest
  step you actually wait on.
- **`WINEDEBUG=-all` by default.** FitGirl installers spam Wine's `err+fixme` channels and
  that output is captured. `--debug` restores `warn,err,fixme` plus `PROTON_LOG=1`.
- **Disk-space check.** An early heads-up prints if free space at the install base is under
  1.5x the repack's own size, and a hard stop (re-checked on each installer retry, like the
  memory check) refuses to run `setup.exe` at all below 1x — extraction needs at least that
  much room. Bypass with `--skip-disk-check` (GUI: "Skip disk space safety check").
- **Already-installed warning.** Re-running against a slug that already has a prefix now
  asks before reusing it — handy for installing an update/DLC repack on top (`--yes`
  auto-confirms). `--force` starts from a fresh prefix instead: the old install is moved to
  `<slug>.old-<time>` next to it (saves included), never deleted.
  The GUI checks this before a job even starts, so a duplicate install is caught before
  spending any time on verify/prefix-init.
- **Cancelling a job.** The GUI's Cancel button sends the CLI process SIGTERM, which it
  traps to also stop whatever subprocess is currently running (umu-run/wine/winetricks) —
  not just the Python wrapper — falling back to SIGKILL if it doesn't exit promptly.
  Quitting Nexus while a job runs asks first, then waits (up to 6 s) for the jobs to stop
  the same way instead of killing them mid-write.
- **umu game id.** With the umu runner, `launch.sh` exports `GAMEID` from umu-database (or
  `umu-<steam appid>` when the Steam store has the exact title), so umu-protonfixes applies
  that game's fixes; `--show-launch` shows it. Unknown or offline: `umu-0` as before.
- **Games deleted by hand.** `nexus-cli --prune` lists registry entries whose files are
  gone; `--prune --yes` removes them with their Steam shortcut, Heroic entry, app-menu entry
  and launcher. A game on a drive that looks unmounted is never pruned. Health offers it.
- **Uninstall safety.** Every slug argument is checked (`--uninstall ..` is refused), and
  uninstall only deletes a game folder that is a direct, non-symlinked child of its install
  base. Save backups skip caches, logs and Start Menu shortcuts, and a backup or restore
  that can't copy a file says so (uninstall then stops before deleting anything).

## Launcher integration (Steam / Heroic)

Before Nexus rewrites a file another program owns (Steam's `shortcuts.vdf` and
`config.vdf`, Heroic's sideload library and per-game config, Sunshine's `apps.json`) it
keeps a copy beside it as `<name>.bak-<timestamp>`: one per operation, taken before its
first write, the newest five kept.

On install, the game is added to whatever launchers are enabled in `[integrations]`:

- **Steam** — a non-Steam shortcut pointing straight at the game `.exe`, with a Proton
  *forced* on it and `steamapps/compatdata/<appid>` symlinked to the installed prefix so
  Steam's Proton uses it (the same model as Heroic). Steam must be **closed** when writing
  shortcuts / config.vdf.

  That symlink is what keeps saves and registry with the game. Without it Steam builds its
  own prefix keyed to the shortcut's appid, and since the appid is `crc32(exe + name)`, a
  rename or a moved install silently points the game at an empty prefix. For the same reason
  the appid is now taken from `games.json` when one is already recorded, and only computed
  fresh for a new game.

  **Multiple Steam accounts:** shortcuts live per-account, under
  `userdata/<accountid>/`. The tool picks the account Steam last signed in as
  (from Steam's connection log), then `MostRecent`/`AutoLogin` in
  `loginusers.vdf`. If that guesses wrong, pin it — `steam_account` takes an
  accountid, a steamid64, a login name or a persona name:

  ```bash
  nexus-cli --list-steam-accounts   # who's on this machine, and who wins
  nexus-cli --steam-account mysteamlogin --steam <slug>   # one-off override
  ```

  ```toml
  [integrations]
  steam_account = "mysteamlogin"   # permanent pin
  ```
- **Heroic** — a sideloaded app pointing at the game `.exe`, with a per-game
  `GamesConfig` (Proton + prefix). Re-adding a game is idempotent (matched by
  executable) and never overwrites an existing per-game config or its artwork —
  only the Proton and, if the game has a launch profile, its env / wrappers / args.

Re-adding a Steam shortcut updates it in place: your collections, hidden flag, play time,
icon and launch options are kept. `shortcuts.vdf`, `config.vdf` and Heroic's library are
written atomically, a damaged one is left untouched rather than replaced, and only the last
5 timestamped `.bak` copies are kept.

Manage these after the fact (restart the launcher to see changes):

```bash
nexus-cli --steam <slug>          # add / repair Steam shortcut
nexus-cli --remove-steam <slug>
nexus-cli --heroic <slug>         # add to Heroic
nexus-cli --remove-heroic <slug>
nexus-cli --repair-launchers      # regenerate launch.sh for all games
nexus-cli --apply-launch <slug>   # re-apply a game's settings everywhere ('all' = every game)
nexus-cli --list                  # show steam / desktop / heroic status
nexus-cli --list-steam-accounts   # which Steam account shortcuts go to
```

`launch.sh` still exists, but only for launching *outside* Steam — the app-menu entry and
`nexus-cli --launch <slug>`.

**Sunshine** (streaming to Moonlight): `nexus-cli --sunshine <game>` adds or updates an
entry in `~/.config/sunshine/apps.json` (backed up first; never rewritten if it can't be
parsed) and `--remove-sunshine <game>` takes it out — also "In Sunshine" in a game's ⋮ menu.
A repack runs as `nexus-cli --launch <slug> --wait`, so the stream ends with the game; Steam
and Heroic games are handed to their launcher. Restart Sunshine afterwards for Moonlight to
see the change.

**Launch through Steam** (Launch → Runtime → *Start from: Steam*, then Apply, or `nexus-cli
--launch-via <slug> steam|nexus`): Play starts the repack's Steam shortcut, so it gets Steam
Input, the overlay, game recording and your Steam status. Nexus's own extras for a launch
(Discord, stay-awake, `[session]` tuning, achievement pop-ups) then don't run; play time is
still recorded while Nexus is open.

**Achievements for repacks**: the Steam emulator a repack ships (gbe_fork / Goldberg, CODEX,
RUNE, EMPRESS, OnlineFix, SKIDROW) writes its unlocks inside the prefix; Nexus reads them
(never writes) and matches them to the game's list — from Steam's cache if you own it, else
the public Steam Community page (cached a month). They show like Steam achievements (game
page, Theatre card, counts on the tile), and while a repack runs from Nexus each new unlock
pops up as a desktop notification with its icon. `nexus-cli --achievements <slug>`.

**Is this repack safe?** Picking a repack on the Install page looks it over first
(`nexus-cli --check-repack <dir>`): anything beyond setup.exe, the fg-NN.bin parts, the
Verify .bat and the MD5/QuickSFV folder; disguised names (`readme.pdf.exe`, right-to-left
tricks); a Verify script that does more than run QuickSFV; a setup.exe that isn't an Inno
installer or that mentions PowerShell / mshta / certutil-style download-and-run tools. A
**tampered** verdict blocks the install (the CLI refuses it too) until you tick *install
anyway* (`--ignore-safety`). With ClamAV installed, *Scan with ClamAV* (`--clamav`) scans the
small files as well. It catches the common tricks; it isn't proof.

**Torrent hand-off** (`[torrent]` in config.toml — Transmission's RPC or qBittorrent's Web UI,
on this machine only): drop a magnet link or a `.torrent` on the window, press Ctrl+V on the
Install page, or paste it or pick a `.torrent` on the Downloads page (or
`nexus-cli --torrent-add <magnet|file> --auto-install`). A drop or a paste installs when done
and its toast has *Undo* (removes the torrent, keeps what downloaded). Dropping a repack folder,
a game's `.exe` or an installer opens it on the Install page. The client downloads it into your
repack folder, the page shows its progress, and a finished download installs itself (silent
install, safety look included). `--torrents` lists them, `--torrent-forget` stops following
one. Transmission-Qt: Preferences → Remote → *Allow remote access* (Nexus never edits the
client's settings).

**Newer repacks**: `nexus-cli --repack-feed` reads FitGirl's RSS feed (new repacks and the
Updates Digest) and lists installed games with a newer post than the repack they came from.
The GUI checks every 6 hours, marks those games "Update posted" and links the repack page.
Nothing is downloaded.

**While a repack plays** (launched from Nexus): sleep and screen blanking are held off, and
with `[discord] client_id` set, Discord shows "Playing <game>".

## Per-game settings (Proton + launch options)

Each game is played with **one** Proton everywhere — `launch.sh`, the Steam shortcut's
forced compat tool and the Heroic entry — so a prefix is never bounced between builds
depending on which launcher started it. It is chosen as: the game's own pin → config
`[runner] proton` (or the older `[heroic] proton`) → the build recorded when the game was
installed → the newest installed build. (The *installer* still runs with the newest build,
since FitGirl's setup.exe is most reliable on GE-Proton.)

A game can also carry a **launch profile** — env vars, wrappers and game arguments — written
into all three launchers at once (Steam `LaunchOptions`, Heroic `enviromentOptions` /
`wrapperOptions` / `showMangohud` / `useGameMode` / `launcherArgs`, and `launch.sh`):

```bash
nexus-cli --set-launch <slug> "PROTON_ENABLE_WAYLAND=1 game-performance mangohud %command% -dx11"
nexus-cli --set-launch <slug> "protongen:v1:…"   # a protongen preset code works too
nexus-cli --set-launch <slug> ""                 # clear (Proton pin is kept)
nexus-cli --follow-base <slug> on                # follow your base profile (off: keep the options)
nexus-cli --reset-to-base <slug> [KEY…]          # drop its changes over the base (all, or these)
nexus-cli --proton <slug> GE-Proton11-5-x86_64   # pin a build ('default' to unpin)
nexus-cli --show-launch <slug>                   # what's set, and protongen's view
nexus-cli --achievements 1145360 --json        # a Steam game's achievements ('recent': newest unlocks)
nexus-cli --set-exe <slug> "/path/to/Game.exe"   # when the largest-exe guess was wrong
nexus-cli --rename <slug> "Nicer Name"
nexus-cli --prefix-tool <slug> winecfg           # also: regedit, winetricks, kill
```

Until a game has a profile, the launch options you set in Steam/Heroic yourself are left
alone. In the GUI all of this is on the game's page (click its tile) under *Launch*.

**Steam games follow the base profile too** (opt in, per game): a Steam game's page has *Use
my base profile* under *Launch*, and **Settings → Playing → Base profile → Choose Steam
games…** ticks every game that has no Steam launch options of its own. Nexus adds one short
hook before `%command%` in that game's Steam launch options (written only while Steam is
closed; otherwise it waits and is written when Steam closes), and the hook starts the game with
your base profile's env vars, wrappers and arguments. Your own Steam options always win where
they overlap, and turning it off puts the line back exactly as it was. Steam keeps choosing
the Proton build; OptiScaler isn't applied to Steam games. Native Linux games and Steam's own
tools are left out, anti-cheat games get a suggestion to use GE-Proton instead, and with
Flatpak Steam the base's wrappers are left out (the sandbox can't run them). **Doctor** finds a
game whose hook is gone and puts it back or removes it. From a terminal: `--steam-base APPID
on|off`, `--steam-base-status [APPID] --json`.

**The base launch profile** is one profile your games can follow: a game that follows it
runs the base plus its own changes (a variable, a wrapper, MangoHud items), and a change
to the base reaches every following game — `launch.sh` at its next launch, Steam and Heroic
at the next apply. The first use imports protongen's default profile once (read-only), and
games already set up with exactly that default follow it; every other game keeps exactly
what it has. A game whose wrappers are in an order of their own stops following when you
edit it, and keeps its options.

```bash
nexus-cli --base-profile [--json]                # the base, who follows it, who has changes
nexus-cli --set-base "PROTON_FSR4_UPGRADE=1 game-performance %command%"
nexus-cli --base-perf fps=60 mangohud=on         # the --perf switches, on the base ('show' alone)
nexus-cli --base-edit --try-env PROTON_LOG=1 --try-unset mangohud
nexus-cli --base-new-games off                   # new installs start plain (default on)
nexus-cli --apply-base-all                       # untuned games follow it; rewrite every follower
nexus-cli --this-pc [--json]                     # GPU, ray tracing, HDR, Wayland, tools found
nexus-cli --this-pc-set hdr=on gpu_gen=rdna4     # correct it (auto: back to detection)
```

The game page groups these settings in eight categories and shows only what this PC can
run: a setting the game has and this PC runs is suggested, one set but useless here (DLSS on
AMD) is marked, a wrapper that isn't installed is flagged as breaking the launch. What a game
has comes from its cached PCGamingWiki page (ray tracing, HDR, upscalers, frame generation)
and the upscaler DLLs in its folder. Nexus can't detect an HDR display on niri; set it with
`--this-pc-set hdr=on`. The variable catalog is protongen's (`~/.config/protongen/params.toml`,
else a bundled copy).

In the GUI the base lives in **Settings › Playing › Base launch profile** (it saves as you
change it, and shows what this PC can run, the counts of following games and *Apply base to
all games…*, which asks first and leaves games with options of their own alone, including
options set in Steam or Heroic). On a game's page, *Manage › Launch* shows the same tiles
with a *Base* / *This game* badge; **›** opens a tile's settings (MangoHud, Gamescope, Frame
cap, Frame generation, Upscaling), and *+ Add variable or wrapper* adds anything else or
takes a whole launch line. Changes there wait for *Apply*. The Install page's *Use my base
profile* switch decides whether a new game follows it.

### protongen

protongen builds tuned Proton launch commands. The two tools stay loosely
coupled — Nexus never writes protongen's files (it rewrites its `state.toml`
wholesale), and protongen never needs to know about FitGirl:

- FitGirl games already show up in protongen through their Heroic entry / Steam shortcut.
- `nexus-cli --from-protongen <slug>` reads the tuning protongen remembered for that
  game (read-only, from `~/.config/protongen/state.toml`, matched by Steam appid, Heroic id
  or exe) and applies it to all three launchers. GUI: *+ Add variable or wrapper › Launch line › Pull from protongen*.
- A preset code copied from protongen can be pasted into `--set-launch` / *Paste a launch line*.
- `--doctor` lists which games protongen has tuning for.

**Performance switches** (Game settings → Launch settings → Performance, or `--perf`):
named toggles over the same launch options, so they stay in sync with anything typed or
pulled from protongen:

```bash
nexus-cli --perf <slug>                       # show the current switches
nexus-cli --perf <slug> fps=60 mode=game-performance upscaler=fsr4 mangohud=on \
    wayland=on hidraw=off gamescope=2560x1440@144,fsr,render=1920x1080 lsfg=2
```

`fps` caps through DXVK/VKD3D, `mode` is `game-performance`/`gamemoderun`/`off`,
`upscaler` is `off`/`fsr4`/`optiscaler`, `hidraw=off` sets `PROTON_DISABLE_HIDRAW=1` (for
controller quirks), `gamescope=off` removes it (HDR isn't offered on niri, which can't show
it). `lsfg=2|3|4|off` writes a `Nexus: <game>` profile for the game's exe into
`~/.config/lsfg-vk/conf.toml` (backed up, validated with `lsfg-vk-cli`, the rest of the file
untouched).

**While a repack plays**, optionally (`[session]` in config.toml): `scx = "lavd"` starts that
sched_ext scheduler in gaming mode (or switches a running one to gaming) and puts it back
afterwards; `lact_profile = "Gaming"` switches LACT's GPU profile and back. Both are noted in
the launch log.

**Pause** a running repack (SIGSTOP on everything in its prefix): `nexus-cli --pause-toggle`
— with no slug it picks the one running, so it works as a niri key binding:
`Mod+Pause { spawn "nexus-cli" "--pause-toggle"; }`. Also "Pause or resume" in the ⋮ menu.

**Benchmarks**: `nexus-cli --benchmark <slug>` launches with MangoHud logging 60 s, 30 s in
(`--bench-seconds`, `--bench-delay`; Shift+F2 toggles it by hand); `--bench-results <slug>`
shows avg / 1% / 0.1% low fps, also under the game's Log section. Launchers written before
this need their launch settings applied once.

**Dependencies:** no winetricks verbs are installed by default. Every supported Proton
already ships the VC++ runtimes, `d3dcompiler_47` and DXVK (proton-cachyos ships a
low-latency DXVK build), so the old winetricks pass cost minutes per install and, in DXVK's
case, pinned DLL overrides that stopped Proton managing it. Use `--deps vcrun2019,<verb>` for
the rare game that needs one. `--doctor` flags any prefix still carrying a winetricks DXVK.

## Managing installed games

- **Move to another drive** (game menu → *Move to another drive…*, or several at once from the
  selection panel; `nexus-cli --move <slug> <folder>`). The game goes to `<folder>/<slug>`:
  renamed in place when it can be, otherwise copied (a reflink copy — instant — on the same btrfs
  volume) and checked file by file. Then everything that named the old place follows: the
  registry, `launch.sh`, the app-menu entry, the Steam shortcut and its `compatdata` link, Heroic's
  entry and prefix. The old copy stays as `<slug>.old-<time>` until you remove it in Storage →
  Clean up. Snapshots move along on the same drive; on another drive they stay behind until you
  remove them there too. It refuses while the game runs (and while Steam runs, for a game in Steam).
- **Any Windows game** (Install page → *Not a repack?* → *From an installer* / *From a game folder*;
  `nexus-cli --import <path> [--name …]`). A GOG-style offline installer runs in the game's own
  prefix — silently when it's an Inno Setup, NSIS or MSI one — or a folder that already holds
  the game is copied in. A GOG installer that keeps its data in `-1.bin` files is refused until
  they sit beside it, and the small GOG Galaxy downloader is refused with a pointer to the offline
  installer. With **Settings → Installing → Unpack GOG installers without running them** on
  (needs `innoextract`; Health checks it) a GOG installer is unpacked instead of run in Wine,
  and falls back to running it if that fails. It gets the same launch.sh / Steam / Heroic / app-menu treatment as a
  repack and can be uninstalled; the FitGirl-only steps (MD5 check, repack safety look, update
  feed) leave it alone.
- **Snapshots — undo an update** (btrfs only; game page → Manage → *Game and files*). New installs on a btrfs
  drive get their own subvolume; one is snapshotted in an instant before every repack update,
  Proton change and winetricks run, and by hand with *Snapshot now*. **Roll back** puts the
  game and its prefix (settings and saves too) back the way they were — and snapshots what's
  there first, so a roll back can itself be undone; where that isn't possible (the game was
  reinstalled as a plain folder) nothing is rolled back until you enable snapshots. The newest
  one per game is kept (`[snapshots] keep`); older ones are in Storage → Clean up. Games installed before this are made
  snapshot-ready with *Enable snapshots* (`--snapshots-enable <slug>`: a reflink copy into a new
  subvolume, instant, no extra space). No root needed: everything runs as you.
  `--snapshots <slug>`, `--snapshot`, `--rollback <slug> <name>`, `--delete-snapshot`.
- **Crash helper.** A repack that closes within 20 seconds of starting gets a toast with its exit
  code, **Show log** and **Try another Proton…**: pick an installed build and the game runs with
  it once (`nexus-cli --launch <slug> --try-proton <build>`; umu launchers), nothing saved. If it
  then plays for a minute, Nexus offers to keep that Proton.
- **One-run launch tweaks (debugging).** `nexus-cli --launch <slug>` also takes
  `--try-env KEY=VALUE`, `--try-unset KEY` (an env var, or a wrapper program by name such as `mangohud`) and `--try-wrapper "<program and its options>"`
  (each repeatable). A new wrapper takes Nexus's outer-to-inner order unless
  `--try-place NAME=WHERE` says where it goes: `first` (outermost), `last` (innermost) or
  `after:NAME`; the wrappers already there keep their order. The game runs once with its
  launch profile plus those changes, from a temporary launcher under Nexus's cache; the
  profile, `games.json` and the game's own `launch.sh` stay as they are, and a game set to
  launch through Steam runs from Nexus for that run. With `--wait --json` the command waits
  for the game and prints one JSON line: exit code, duration, log path, what was varied and
  the profile that ran. This is what protongen's debug runs call.
  `nexus-cli --keep-try <slug>` with the same `--try-…` flags keeps those changes for good:
  it merges them into the launch profile exactly as a try run does (Proton pin kept), saves
  it and applies it to launch.sh, Steam and Heroic. This is protongen's Keep.
- **Several games at once.** Ctrl+click adds games to the selection, Shift+click a range (in
  the Library). The panel offers what applies to all of them — re-apply settings, set Proton,
  add to a collection, Steam / Heroic, protongen defaults, artwork, snapshot, move, uninstall (saves
  backed up first). Games that are running or busy are skipped, and the toast says how many.

- **First-run setup.** The very first time Nexus starts (no settings yet), a Setup page (not
  a dialog) asks only what changes how Nexus behaves, with the facts for each answer beside it.
  Three steps and an optional fourth: **How you play** (what Nexus found here: Steam, Heroic,
  a torrent client; *Play the games I have* or *Also install repacks*, and whether new games
  are added to Steam, the app menu and Heroic), **Where games go** (repack mode only: drives
  with free space, the folder and where downloads come from), **Make it yours** (theme, size,
  the background agent, and the optional anonymous install count, which stays off until you
  pick) and, optionally, **Connect services** (SteamGridDB, the Steam Web API key and Game-db,
  with why each is asked and where to get the key). *Skip, use the defaults* writes nothing.
  Whether closing the window should keep Nexus running in the tray is asked the first time you
  close it, not in Setup. A Proton build is picked up from what is installed; to add one, use
  the Proton page. Settings → System → *Run setup again* opens it later.
- **Back up & move** (Settings): *Export…* saves your settings, favourites, collections,
  notes, dashboard, the look, the game list, play history and art picks to one `.tar.gz`
  (images with *Include artwork images*; keys and passwords only with *Include keys and
  passwords*). *Import…* on the new PC first says what it will change, keeps that PC's own keys,
  adds only the games whose folders are there (and names the rest), keeps a `.bak` of
  everything it replaces, then restarts Nexus. Saves are never in it. CLI:
  `--export-settings FILE [--with-art] [--with-secrets]`, `--import-settings FILE [--dry-run]`.

## Working in the background

Nexus normally watches your downloads only while its window is open. Two options in
**Settings → Background** let it keep going:

- **The background agent** (`nexus-cli --agent`, installed as the systemd user service
  `nexus-agent` once you say yes). It installs a finished torrent that asked for it, says when
  a repack in your folders is ready, keeps the FitGirl feed and catalogue fresh, fills missing
  artwork once a day (not while you're playing) and sends alerts. With a Nexus window open it
  hands what it finds to the window instead (a toast, an install job in Activity); without one it
  uses desktop notifications and installs by itself. The window and the agent decide through the
  same locked files, so nothing is announced or installed twice.
  `nexus-cli --agent-enable` / `--agent-disable` / `--agent-status`;
  logs in `journalctl --user -u nexus-agent`. Health shows whether it's running.
- **The tray** (needs a tray host — on niri, e.g. waybar's `tray` module). Closing the window
  hides it to the tray; the tray menu has *Continue playing*, downloads, finished repacks to
  install and **Quit Nexus**. `nexus --hidden` starts straight in the tray.

**Alerts** (Settings → Alerts, config `[alerts]`) each come once: a wishlist game at its
all-time low (on sale — a low at full price isn't news), any sale above a cut you choose (off by
default). The wishlist is Game-db's, or without Game-db your Steam wishlist: Steam doesn't say
what a game's lowest price was, so the all-time-low alert then needs an IsThereAnyDeal key.
The others: a wishlist game appearing on FitGirl (Game-db only), a FitGirl update of a game you installed, a new
GE-Proton. They go to the phone targets in `[notify]` (ntfy / KDE Connect) and, with no window
open, to the desktop. The first check only records what's already true, so switching alerts on
doesn't send forty old lows. `nexus-cli --check-alerts [--dry-run]` checks now.

## Command-line reference

Everything the app does goes through `nexus-cli`, so all of it works from a terminal too. The
flags the sections above already explain aren't repeated here; `nexus-cli --help` has the full
list. Flags whose help says *Internal* are the app's own plumbing and may change.

**Install switches** (with `nexus-cli "<repack>"`):

| Flag | Does |
|---|---|
| `--unattended` | Install silently even when `[install] unattended = false` |
| `--unpack {run,extract}` | With `--import` of a GOG installer: unpack it with innoextract, or run it (default: config `[install] unpack`) |
| `--no-deps` | Skip winetricks dependencies even if `--deps` was given (they're off by default) |
| `--skip-mem-check` | Skip the low-memory stop before installing (not recommended) |
| `--no-steam`, `--no-heroic`, `--no-desktop` | Don't add the game to Steam / Heroic / the app menu |
| `--no-artwork` | Don't fetch cover, hero, logo and icon art from SteamGridDB |
| `--import-save` | Put back an earlier save backup of this game, if there is one |
| `--use-base-profile` | Have the game follow your base launch profile unless it has options of its own (`--use-protongen-default` is the old name) |
| `--log` | Keep the full install log in `~/.local/share/nexus/logs/<game>-<time>.log` |
| `--trash-repack-dir PATH` | Move a repack folder to the Trash, without installing |
| `--setup-facts` | What first-run Setup shows, read-only (nothing is created, not even the install folder): drives with free space and filesystem, the torrent client and its download folder, what blocks an install with the fix. Add `--json` for the app's copy |

**Uninstall, saves and integrity:**

| Flag | Does |
|---|---|
| `--uninstall SLUG --save-backup` | Back up the game's saves before removing it (without it, you're asked; with `--yes` and no `--save-backup`, saves are not backed up) |
| `--uninstall SLUG --remove-snapshots` | Also delete the game's btrfs snapshots, which hold copies of its saves (without it, you're asked; with `--yes`, they are kept). The integrity baseline is always removed with the game |
| `--make-room PATH=BYTES… [--keep SLUG,…]` | Which games to uninstall so BYTES more fit on each PATH's drive (the app's "Make room…" before an install): least recently played first (never played first), the fewest that cover it; a played game whose saves weren't found is listed but never picked, and `--keep` games (running, busy) stay. Read-only: nothing is removed. `--json` for the app |
| `--save-backups SLUG [--json]` | List the game's save backups, newest first: after playing (`-auto`), made by you, or taken before a restore (`-before-restore`) |
| `--restore-saves SLUG [--from NAME]` | Put the newest save backup back where the game keeps its saves, or the one `--save-backups` calls NAME (the current ones are kept first). SLUG is a managed game, or a Steam game as `steam-<appid>` |
| `--backup-saves SLUG` | Back up the game's saves now (a new save backup, what `--restore-saves` puts back). Where the Ludusavi index says the game keeps them: in its Wine prefix (ProgramData, the install folder, AppData…), under `~/.local/share`, `~/.config` or the install folder for a native Linux game, in a Steam game's `compatdata` prefix; a game the index doesn't know is scanned in its prefix's user folders, a native one is "unknown". SLUG may be `steam-<appid>` |
| `--backup-saves SLUG --auto` | The backup taken after a play session: only when the saves changed since the last backup, named `<time>-auto`; the newest 3 automatic ones are kept, plus the last one of the day played before and of each of the two weeks played before (6 at most). Off with `[saves] auto_backup = false` (Settings › Playing › Saves) |
| `--check-integrity SLUG` | Hash the installed files against a saved baseline (made on the first run) to catch corruption |
| `--check-integrity SLUG --rebaseline` | Accept the current files as the new baseline |

**Adding games and Steam / Heroic shortcuts:**

| Flag | Does |
|---|---|
| `--add-steam PATH [--name NAME]` | Add a game that's already installed (folder or .exe) to Steam and the app menu |
| `--add-exe EXE [--name NAME]` | Add a game another launcher installed, by its .exe, where it is; nothing is copied and uninstall never touches its files |
| `--add-exe EXE --in-prefix` | Run it in the Wine prefix it already sits in instead of a new one |

**Artwork** (needs a SteamGridDB key):

| Flag | Does |
|---|---|
| `--set-art GAME --kind cover\|hero\|logo\|icon\|wide --url URL` | Use this SteamGridDB image for the game (`--reset` goes back to the default) |
| `--set-sgdb GAME --id ID [--sgdb-name NAME]` | Pin the SteamGridDB game the art comes from (`--reset` goes back to automatic matching) |
| `--fill-art` | Fetch missing hero, logo and banner art for every game |
| `--refetch-art SLUG` | Download one game's art again |

**Proton builds:**

| Flag | Does |
|---|---|
| `--list-protons` | Installed Proton builds (`--json` too) |
| `--proton-releases` | Recent GE-Proton releases |
| `--proton-remove NAME` | Move a Proton build you installed to the Trash (refused while a game uses it) |
| `--proton-migrate OLD NEW` | Move every Nexus, Steam and Heroic game from one Proton build to another |

**Storage clean-up** (`--cleanup-scan` lists the candidates and their ids):

| Flag | Does |
|---|---|
| `--cleanup ID…` | Move those candidates to the Trash (stray prefixes go to quarantine instead) |
| `--cleanup ID… --forever` | Delete them for good instead |
| `--quarantine-restore NAME` | Put a quarantined prefix back where it was |
| `--orphans` | Stray Steam `compatdata` prefixes (`--json` too) |
| `--clean-orphan-compatdata APPID` | Move one of them out of Steam's way (never deleted outright) |

**Library and running games:**

| Flag | Does |
|---|---|
| `--list --sizes` | Work out (and cache) each game's size on disk; slow on a big library |
| `--pause SLUG`, `--resume SLUG` | Freeze and thaw a running repack (everything in its prefix) |
| `--stop SLUG` | Quit a running game: a repack (everything in its prefix), a Steam game (the processes under Steam's reaper for exactly that AppId) or a Heroic game (by its install folder). Asks it to close, ends what's left after 10 s; exits 1 if it isn't running. Theatre's *Quit game* runs this |

**GOG and Epic** (the sign-in flags are explained [above](#gog-optional-no-heroic-needed)):

| Flag | Does |
|---|---|
| `--store-sign-in-url STORE`, `--store-sign-in STORE`, `--store-sync STORE`, `--store-status STORE`, `--store-sign-out STORE` | Sign in to `gog` or `epic` (code on stdin), read the games you own, say where the sign-in stands, forget it |
| `--store-install STORE:ID [--platform auto\|linux\|windows] [--dry-run]` | Install a game you own from its store (`gog:<id>`, `epic:<app>`). `--platform` picks the GOG build (default `auto` follows *Prefer Linux versions*) |
| `--store-update STORE:ID` | Bring an installed store game to the newest build, fetching only what changed |
| `--store-verify STORE:ID` | Check the game's files and fetch again the damaged or missing ones |
| `--library --owned --every-copy` | Internal: keep a game you own in several stores as one row per copy (the window's duplicate setting) |

**Tips and protongen:**

| Flag | Does |
|---|---|
| `--game-tips GAME` | protongen tuning, ProtonDB tier, Steam Deck / anti-cheat / PCGamingWiki facts and fitting recipes (a slug, `steam-<appid>` or a Heroic slug) |
| `--protondb APPID…` | ProtonDB tiers for Steam app ids (cached a day) |
| `--game-facts [--refresh]` | Studio, year, genres, modes, release status and play length for every library game with a Steam store id (repacks by their umu id), from cached data; `--refresh` first fetches what's missing, at most 40 per hour. The agent fills it in the background |
| `--apply-recipe SLUG RECIPE` | Merge one of protongen's recipes into a game's launch options |
| `--explain-log SLUG` | Explain the game's latest log with protongen's local AI, if enabled |

**Repacks and torrents:**

| Flag | Does |
|---|---|
| `--repack-index` | Sync the whole repack catalogue and show which wishlist games have one (at most every 6 h; `--refresh` forces it) |
| `--repack-catalogue [--json]` | List the repacks in the local catalogue (from the last `--repack-index`), one row per game with its newest post, marked when you wishlist, own or run it |
| `--repack-grab SLUG [--auto-install]` | Send a repack's magnet link to your torrent client, and install it when done |
| `--torrents --all` | Every torrent in the client, not only the ones Nexus added |
| `--dlc all\|none\|ID,ID` | With `--store-install`: which owned DLC to install (default `all`) |
| `--store-dlc STORE:ID [--list] [--add ID,ID] [--remove ID,ID]` | A store game's DLC: list them with what is installed, or add and remove some (`--json` for the list) |
| `--no-client` | Internal: with `--torrents --all`, only the store installs, without asking the torrent client |
| `--torrent-pause HASH…`, `--torrent-resume HASH…` | Pause / resume torrents |
| `--torrent-auto-install HASH on\|off` | Turn "install when it finishes" on or off for a download Nexus added (the Install page's "Installs when done" toggle) |
| `--torrent-remove HASH… [--delete-data]` | Remove torrents, and with `--delete-data` their files |
| `--torrent-test` | Check that Nexus can reach your torrent client |

**News and notifications:**

| Flag | Does |
|---|---|
| `--news-add-feed URL [NAME]`, `--news-remove-feed URL` | Add or remove your own RSS/Atom feed |
| `--news-source NAME on\|off` | Switch a news source on or off: a source id from the News page, `steam` (news for your games) or `proton` (releases) |
| `--notify-test` | Send a test push to the phone targets in `[notify]` |

**Bug reports** (nothing is sent until you ask: `--report-url` opens GitHub's issue form,
prefilled, and `--report-send` posts the report through the Nexus reports relay, no GitHub
account needed; it waits in a private inbox until it is checked). A crash leaves a file in `~/.local/share/nexus/logs/reports/` (0600). A report replaces the home
folder, user name, hostname, install and Steam paths, game names, quoted strings, emails,
addresses and tokens before you see it:

| Flag | Does |
|---|---|
| `--report-pending` | Crash reports waiting to be reported (`--json` too) |
| `--report-collect [--crash ID] [--game SLUG] [--log-file FILE]` | Gather a report draft about this machine, a crash, a game's last run and a log's last 50 lines; prints the draft id |
| `--report-preview DRAFT` | The exact issue text, every line numbered in `--json` |
| `--report-url DRAFT` | The prefilled `issues/new` link; a report too long for a link is printed to paste |
| `--report-send DRAFT [--contact NAME] [--mention-me]` | Send it anonymously through the relay ([nexus-reports](https://github.com/cyberpunk89/nexus-reports)). `--contact` is your GitHub username, kept in the private inbox; `--mention-me` puts `@NAME` on the public issue. A crash already reported counts one more instead of filing again |
| `--report-status` | Whether the relay takes reports right now, and why not |
| `--report-sent` | The reports sent from this computer, kept 90 days: "Received, waiting for review", "#123 open", "#123 fixed in 0.5.4" |
| `--report-sent-remove ID` | Drop one report from that list |
| `--report-refresh` | Ask the relay what became of them. The window does this with the daily update check; it is skipped when `[updates] check` or `[report] relay` is off |
| `--report-similar DRAFT` | A public issue with the same crash signature, so you can follow it there instead |
| `--exclude GROUP[,GROUP]`, `--remove-line N`, `--with-game`, `--describe TEXT` | With preview / url / send: leave groups out (`--exclude ""` adds the Proton log tail), blank a line, include the game's name, add what happened |
| `--report-dismiss ID` | Forget one crash report |

**Install count** (opt-in: nothing is sent until you say yes in Setup (step 3, Make it yours), on Home or in
Settings → System → Privacy, which writes `[stats] count`). At most once a day the app sends
one small ping with no id: the version, edition, install kind, distro and its version, desktop,
session, language, Python version and a rough age. Every field is in
[PRIVACY.md](../PRIVACY.md). `DO_NOT_TRACK=1`, `NEXUS_NO_STATS=1` or `[report] relay = false`
turn it off whatever the setting says:

| Flag | Does |
|---|---|
| `--stats-preview` | Exactly what a ping would send now (works while it's off), and whether it's on |
| `--stats-sent` | The last 100 pings sent from this computer, with the relay's answer, newest first |

## Config & data

`~/.config/nexus/config.toml` — optional. Start from
[`config.example.toml`](../config.example.toml), which lists every key with a comment, or let the
Settings page write it. Never commit your own copy (it can hold API keys and tokens).

Once it holds a token, keep the file private: Settings writes it with mode 0600; if you
edit it by hand, `chmod 600 ~/.config/nexus/config.toml` (the doctor warns otherwise).

The GUI's Settings dialog edits these keys in place, keeping comments and anything else in
the file.

Precedence for the install base: `--install-dir` flag → `[install] base` → autodetected
(`~/Games/FitGirl`). Same pattern for the scan folder: `--scan-dir` flag → `[install]
scan_dir` → `~/Downloads`.

Also in `~/.config/nexus/`: `library.json` (favourites, hidden games, view, tile size — GUI
only), `news.toml` (feeds you added; `disabled = ["gol", "boilingsteam"]` there hides a
built-in feed, and stays put when you add or remove feeds). `[news] enabled = false` in `config.toml` hides the
News page. `library.json.bak` is `library.json` as the last start found it. If the file is
ever damaged, Nexus goes back to that copy, keeps the damaged one as
`library.json.corrupt-<time>` and tells you.

`~/.cache/nexus/` — safe to delete: remote cover art, GitHub/news/ProtonDB responses,
the Game-db summary (`gamedb/`, 0600), Proton downloads in progress.

`~/.local/share/nexus/` — runtime data: `games.json` registry (a damaged one is
set aside as `games.json.corrupt-<time>`; `--reindex` rebuilds it), `artwork/`, `logs/`
(install logs + `<slug>-last-launch.log`), `saves/`, `integrity/`, `repack-feed.json`
(FitGirl posts seen by `--repack-feed`), `sunshine/` (PNG covers for Sunshine entries),
`watch-state.json` (finished downloads already announced), `alerts.json` (alerts already
sent), `agent-state.json` (what the background agent last did), `stats.json` (which day,
week and month the opt-in install count last counted; it never leaves the machine) and
`logs/stats-sent.jsonl` (the last 100 pings it sent).

## Tests

```bash
python3 -m unittest discover -s tests
```

The sandbox tests run the real CLI against a throwaway `HOME` with a fake Steam / Heroic /
Proton layout; the Steam ones skip themselves while Steam is running. `test_gamedb.py`
pins the Game-db response shape and checks the token never leaks (redirects, errors, cache).
The `test_gui_*.py` files build the real windows offscreen (always `QT_QPA_PLATFORM=offscreen`,
the CLI stubbed, prefs never written): layout limits, the design tokens, the dashboard
layout model, navigation, Theatre mode. SteamGridDB tests mock the network.

Every test file imports `tests/sandbox.py` first: it points `HOME` at a throwaway folder and
clears the `XDG_*` overrides, so no test reads or writes your real Nexus data. To replace a
CLI or GUI name in a test, use `tests/patching.py` (`patch_cli`, `patch_gui`, `set_gui`):
the code is split across modules that each hold their own reference, so
`mock.patch.object(nexus.cli, …)` alone would miss them.
