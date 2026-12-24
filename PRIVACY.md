# Privacy

Nexus sends nothing about you on its own. These things can leave your computer, and only
when you say so:

- **The install count**, if you answer "Count me" (in Setup, step 3 "Make it yours", on Home or in
  Settings → System → Privacy). It is off until you answer.
- **A bug report**, each time you press "Send anonymously" on Report a problem. You see
  the whole report before it goes.
- **Play time for GOG and Epic Games**, if you turn on "Play time for the stores" (below). It
  is off by default.
- **What you share with Game-db**, if you connect it: play sessions (off by default) and the
  list of games Heroic says you own. What goes and how to stop it is in
  [docs/LINUX.md](docs/LINUX.md).

To do its work Nexus also downloads things: update checks and Proton releases from GitHub,
and artwork, game facts and news from the sites you set up or turn on in Settings. Those
are ordinary downloads with no id; like any download, the site sees your IP address. The
exceptions are the store accounts you sign in to (below): those requests carry your
account's sign-in token, as they do in the store's own launcher. Deals › Free reads the
current giveaways from GamerPower (`www.gamerpower.com`), an ordinary download with no id.
Without Game-db, Deals reads your Steam wishlist: Steam is asked for the list of the Steam
account on this computer (public lists only) and for the prices and release dates of those
games. While the wishlist alerts are on (the sale alert, or the all-time-low alert with an
IsThereAnyDeal key), that also happens in the background, at most about once an hour. If you
add an IsThereAnyDeal key in Settings, the Steam ids of those games (no name, no
account) go to `api.isthereanydeal.com` to fetch their lowest prices; the key stays in
`config.toml`.

On Linux, Play history also reads Steam's local game log (`logs/gameprocess_log.txt`), so
games you played while Nexus was closed still count. Only the game, start and end times are
kept, in `steam-log.jsonl` next to your other play sessions; the command Steam ran is not.
It never leaves your computer, not even with Game-db play-session upload on. Turn it off in
Settings → System → Privacy → "Read Steam's game log".

Play history also keeps a daily note of each game's total play time (a game, the total,
and when you last played it) in `playtime-ledger.jsonl`. Where the total grew without a
session Nexus knows about (Heroic, Epic, another device), that day counts as play, marked
"Estimated"; estimates count toward minutes and streaks but never as sessions. It stays on
this computer and is never uploaded, not even with Game-db play-session upload on. Turn it
off in Settings → System → Privacy → "Estimate play from play-time totals".

## Store accounts (GOG and Epic Games)

Signing in to GOG or Epic Games in Settings → Accounts and keys (or `nexus-cli
--store-sign-in gog|epic`) is your choice, and nothing is sent to a store until you do.
After that Nexus talks to that store the way its own launcher does:

- **GOG:** `auth.gog.com` (sign-in and token renewal), `embed.gog.com` and `api.gog.com`
  (your owned games), `content-system.gog.com` and GOG's download servers (installs,
  updates and verify).
- **Epic Games:** `account-public-service-prod03.ol.epicgames.com` (sign-in and token
  renewal), Epic's library, catalogue and launcher services (owned games, install
  manifests, the short-lived code a game gets when it starts) and the download servers
  its manifests name.

Each request carries your account's sign-in token; that is how the store knows which games
are yours. Unless you turn on play time (next), Nexus sends nothing else about you, your
computer or your other games to them.

**Play time for the stores** (off by default; Settings → Accounts and keys → "Play time for the
stores", one switch per store). When you close a game Nexus installed from that store, and it
ran for a minute or more, the store is told how long you played, as part of your account:

- **GOG** (`gameplay.gog.com`): the game, your GOG user id, the start time and the minutes.
- **Epic Games** (`library-service.live.use1a.on.epicgames.com`): the game, your Epic account
  id, the start and end time, and a machine id. That id is random, made by Nexus for this
  purpose only, and says nothing about your hardware.

Offline, a session waits on your computer for up to 30 days, in `store-playtime/queue.json` in
Nexus's data folder, readable only by your user. Nothing goes to a store you switched off,
and your other games are never sent.

**What stays on your computer.** The sign-in token sits in `<store>/token.json` in Nexus's
config folder (`~/.config/nexus` on Linux, `%APPDATA%\nexus-launcher` on Windows), readable
only by your user. The list of games you own is cached in `<store>/owned.json` in the cache
folder. The token is never written to logs, launch scripts, the game registry or bug
reports, and never put on Nexus's own command line; when an Epic game starts, the
one-time code it needs goes on that game's own command line only.

**Signing out** (Settings → Accounts and keys, or `nexus-cli --store-sign-out gog|epic`)
deletes the token and the cached list. Games you installed stay.

## The install count

At most once a day, Nexus sends one small message to the Nexus relay
(`https://nexus-reports-relay.vercel.app/v1/count`, source at
[cyberpunk89/nexus-reports](https://github.com/cyberpunk89/nexus-reports)). It has no id of
any kind. It only says that one install was used today, this week or this month, and these
facts about it:

| Field | What it holds | Example |
|---|---|---|
| `schema` | The message format | `1` |
| `client` | The Nexus version (one newer than the latest release counts as `dev`) | `0.5.5` |
| `periods` | Whether this is the install's first message of the day (`d`), the week (`w`), the month (`m`) | `["d", "w"]` |
| `edition` | `linux` or `windows` | `linux` |
| `install` | How Nexus was installed: `git`, `source`, `win-installer`, `win-portable` | `git` |
| `os` | The distribution, from a fixed list (`windows` on Windows) | `fedora` |
| `os_ver` | Its major version; none for rolling releases | `43` |
| `desktop` | The desktop, from a fixed list (`windows` on Windows) | `kde` |
| `session` | `wayland`, `x11` or `tty`; none on Windows | `wayland` |
| `lang` | The first two letters of your language setting | `de` |
| `py` | The Python version | `3.14` |
| `age` | How long ago this install was first counted: `<2w`, `2-5w`, `5-25w`, `25w+` | `<2w` |

Anything not on a list is sent as `other`. The date of the first count, from which `age`
is worked out, stays on your computer.

**Never sent:** an install id or machine id, your user or computer name, your IP address
as data, your games, play time, folders, settings, keys, accounts, hardware, time zone or
errors.

**What the relay keeps.** For each day it adds one to a counter for each field and value,
for example "Monday, `desktop` = `kde`: 41". A message is never stored as a row, so the
fields can't be joined back into one install; the only pair counted together is edition
with version. After 13 months, day counts are summed into monthly totals. The totals are
not published.

**Your IP address.** The relay runs on Vercel, so Vercel's network sees the address the
message comes from, as with any website. The relay doesn't store it. To stop floods it
keeps a daily counter keyed by a hash of the address with a random salt that is deleted
every day, so the hash can't be traced back. Vercel keeps its own short-lived request logs.

**When it is sent.** When the Nexus window opens, then hourly while the window or the
background agent runs. A message goes out only if the day, week or month hasn't been
counted yet, so most checks send nothing. If sending fails, nothing is marked and it tries
again after three hours.

### See what is sent

- Settings → System → Privacy → **Show what is sent**: the exact message, even while the
  count is off. **Sent so far**: the last 100 messages and the relay's answer.
- From a terminal: `nexus-cli --stats-preview` and `nexus-cli --stats-sent`.
- On disk: `logs/stats-sent.jsonl` and `stats.json` in Nexus's data folder
  (`~/.local/share/nexus` on Linux, `%LOCALAPPDATA%\nexus-launcher` on Windows).

### Turn it off

Any of these stops it:

- Settings → System → Privacy → **Count this install** off, or `count = false` under
  `[stats]` in `config.toml`.
- The environment variable `DO_NOT_TRACK=1` or `NEXUS_NO_STATS=1`.
- `relay = false` under `[report]` in `config.toml` (this also turns off sending bug reports
  anonymously).

## Bug reports

Report a problem shows the full report before anything is sent. Your home folder, user
name, computer name, folders, game names, emails, addresses and keys are taken out, and you
can leave out whole parts or single lines. "Open on GitHub" opens a prefilled issue in your
browser; "Send anonymously" sends the report through the same relay, which files it in a
private inbox. The relay keeps the report for 90 days and stores no IP address. The details
are in [docs/LINUX.md](docs/LINUX.md#command-line-reference) and the relay's
[README](https://github.com/cyberpunk89/nexus-reports#readme).
