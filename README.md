# veskquest

A small, non-invasive tool for **Linux and Windows** that makes the **Discord desktop app** detect a game as running, for Discord Quests, without installing the game.

Download one file, run it, pick the game. No Python, no setup.

Inspired by **orbshacker**, **disactivity**, and **discord-fake-game-launcher**.

---

## ⚠ It doesn't work with Vesktop (or any browser-based client)

veskquest started as a Vesktop tool, and it no longer works there. **Discord only counts "play" quest progress from its own desktop app.** Discord's support page says progress for play quests needs you to be logged into the Discord desktop app. Every quest card in Vesktop says so too: *"Use the desktop app to make progress!"*

What happens in Vesktop: the game is detected and shows as "Playing", but Discord never credits quest progress. Vesktop (and Equibop, ArmCord, Legcord, the web app) runs Discord's web code, and the web code doesn't send the progress updates that play quests need.

Confirmed on 17 Dec 2026: eight quests ran for their full 16 minutes in Vesktop 1.7.0, with the game detected, and none of them progressed.

**So veskquest now targets the official Discord desktop app** (Stable, PTB or Canary). You can keep using Vesktop for chatting. Just keep the official app open and logged in while quests run. veskquest warns you if only Vesktop is running.

Ideas for making it work with Vesktop again, none of them done:

1. **Ask Vesktop to support it.** The fix belongs in Vesktop: report detected games to Discord the way the desktop app does, so play quests count. Worth an issue on the Vesktop tracker.
2. **Change Vesktop's user agent to look like the desktop app** (`Electron/` in the user agent). Some quest scripts say this unlocks quests that check for the desktop app. Unconfirmed for play quests, which also need the desktop app's game detection; it may still not count.
3. **A Vencord plugin that sends quest heartbeats.** Technically possible, but it means automating your account through Discord's API, which Discord bans accounts for. veskquest deliberately never touches your account, so this is out of scope.
4. **Run the official app minimized only while quests run** (what veskquest does now). It's the only option here that works reliably and never touches your account.

## ⚠ Account risk: read this before using it

Discord has been cracking down on quest automation since April 2026. veskquest never logs in, never reads your token and never calls Discord's API: it only starts a dummy process that Discord's own game detection sees. That is lower-risk than heartbeat scripts, but **faking a running game still goes against the spirit of Discord's terms, and no tool can promise your account is safe.** Use it on an account you're prepared to lose access to, and tell anyone you give the executable to the same thing.

## Linux notes

Discord's Quests FAQ says quest rewards can't be earned on Linux. In practice, with the **official Discord app on Arch (1.0.175, Dec 2026)**, play quests did progress with veskquest's plain hook (no Wine needed): EXODUS completed and Where Winds Meet progressed. Discord can change this at any time, so treat Linux as "works for now", and check the quest's progress bar a few minutes in.

---

## Quick start

### Windows

1. Download `veskquest-windows-x86_64.exe` from the [Releases](https://github.com/Homme-Noir/veskquest/releases) page.
2. Install Discord from <https://discord.com/download>, open it and log in.
3. Double-click `veskquest-windows-x86_64.exe`. Windows SmartScreen may warn about an unknown app: choose *More info → Run anyway*.

### Linux

1. Download `veskquest-linux-x86_64.bin` from [Releases](https://github.com/Homme-Noir/veskquest/releases), then `chmod +x veskquest-linux-x86_64.bin`.
2. Install the official Discord app natively (Arch: `sudo pacman -S discord`; other distros: the `.deb`/`.tar.gz` from discord.com). **Not the Flatpak**: its sandbox can't see games started outside it.
3. Run `./veskquest-linux-x86_64.bin`.

### From source (Linux)

```bash
git clone https://github.com/Homme-Noir/veskquest.git
cd veskquest
./run.sh
```

`run.sh` creates a `.venv` and installs the dependencies on first run. Or install it as a command with `pipx install .`.

On startup veskquest shows whether Discord is installed and running, and offers to start it.

---

## Usage

> **Run one quest game at a time.** Discord shows every spoofed game as "Playing", but in testing, quest progress only moved with a single game running. veskquest warns you if you try to start a second game and offers to queue it instead. For several quests, use the **quest queue**.

Accept the quest in Discord first, then start the matching game here.

### Interactive menu

Run veskquest with no arguments (or double-click it on Windows). Home shows whether Discord is ready, what's playing (with a progress bar and time left) and what's queued, then four choices:

1. **Start a quest.** One box for everything: type the game's name, a recent game's number, or an exact `.exe` name, or just press **Enter** to use the quest text you copied from Discord ("Play *Game* for 15 minutes" starts the right game with the right minutes). A card then shows what will run and for how long. **Enter** starts it, or adds it to the queue if something is already playing. `q` queues it anyway, `s` starts it anyway, `w` adds a small window to screen-share for stream quests (on Hyprland it opens on a hidden special workspace), `m` changes the minutes (remembered for that game), `e` picks another of the game's `.exe` files.
2. **Watch progress.** Live progress bars for what's playing and what's next. It tells you when everything has finished and it's time to claim the rewards. Ctrl+C goes back; the games keep running.
3. **Queue.** The waiting games, numbered. Type a number to remove that game. `a` adds one, `s` stops what's playing (the queue moves on), `c` clears the waiting games, `x` stops everything.
4. **Settings.** Minutes per quest (15 unless you change it), extra time and breaks on or off (saved), and the Discord app's status, with an offer to start it.

`d` starts Discord when it isn't running, `?` explains how it all works, and `q` quits. Games keep running after you quit unless you say otherwise; the queue always keeps going.

**How long a game runs**, in order of priority: minutes from pasted quest text, then `--duration`, then the time remembered for that game, then your default.

**A little slack, on by default.** Each run lasts a random 1 to 5 minutes longer than set (so a 16-minute run ends somewhere between 17 and 21 minutes), and the queue rests a random 3 to 10 minutes between games. This keeps runs from being identical back-to-back blocks and leaves a margin over the quest's 15 minutes. It doesn't make veskquest safe or invisible to Discord: see the account-risk section. Turn both off in Settings, or for one run with `--exact`.

### Commands

```bash
veskquest --paste                            # game (and minutes) from the clipboard
veskquest --game "Warframe"                  # best match; waits in this terminal
veskquest --game "Genshin" --duration 15     # custom duration in minutes
veskquest --game "Warframe" --background     # start it and get your terminal back
veskquest --queue -g "Warframe" -g "ROBLOX"  # run one after another in the background
veskquest --queue --paste                    # add the copied game to the queue
veskquest -g "Genshin" -d 15 --exact         # exactly 15 minutes, no random extra
veskquest --paste --stream                   # stream quest: game + a window to share
veskquest --list                             # show running games and the queue
veskquest --stop                             # stop the queue and every game
veskquest --check                            # exit code 0 when Discord is ready
```

(From source, use `./run.sh` instead of `veskquest`.)

On Linux you get a desktop notification when a game's time is up (`notify-send`; turn off with `--no-notify`). Ctrl+C or closing the window stops the games started by that run; background games and the queue keep going until their time is up or you run `--stop`.

---

## How it works

The Discord desktop app scans running processes and compares each one's path with its list of detectable games. Many entries include folders (for example `_retail_/wow.exe`) and match only when a process path *ends* with them.

veskquest copies a tiny "stub" program (`stub/vq_stub.c`, about 70 KB on Windows) to exactly that path inside a private folder, and runs it. Discord sees `…\games\_retail_\wow.exe` running and shows the game as playing. The stub only waits; it reads nothing, writes nothing and touches no network.

- **Sleep-proof:** the stub counts only time the computer is awake, so a laptop that sleeps mid-quest still gets the full play time once it wakes.
- **Windows games on Linux:** these run as "Wine-style" games (`wine64-preloader` with a Windows path), the way Proton games look.

veskquest never uses your Discord token or Discord's API. It can't see, accept or complete quests for you: that would mean automating your account, which Discord bans accounts for.

### Files

| | Linux | Windows |
|---|---|---|
| Running games and queue | `$XDG_RUNTIME_DIR/veskquest*` | `%LOCALAPPDATA%\veskquest\run*` |
| Discord's games list (refreshed daily) | `~/.cache/veskquest/` | `%LOCALAPPDATA%\veskquest\cache\` |
| Recent games and settings | `~/.config/veskquest/` | `%APPDATA%\veskquest\` |

The queue runner logs to `veskquest-queue.log` next to the queue file. If a queued game can't start, it's skipped (the rest keep going) and the problem shows in `--list`.

---

## Building the executable

```bash
pip install -r requirements.txt pyinstaller
python packaging/build.py        # -> dist/veskquest (Linux) or dist\veskquest.exe (Windows)
```

PyInstaller can't cross-compile, so build the Windows `.exe` on Windows. The easy way is GitHub Actions: `.github/workflows/build.yml` tests on Linux and Windows and builds both executables on every push. Push a tag like `v1.3.0` to publish both on a GitHub release.

The stubs in `veskquest/stub/` are prebuilt. Rebuild them with `stub/build.sh` (gcc, plus `x86_64-w64-mingw32-gcc` for the Windows one).

## Development

```bash
pip install -r requirements.txt pytest
python -m pytest
```

Optional checks: `pylint veskquest`, `mypy veskquest`, `black --check veskquest tests` (settings in `pyproject.toml`).

### Architecture

Layers depend only on the layers below them:

```
veskquest/
├── cli.py, __main__.py   entry point: parse arguments, run one command
├── app.py                composition root: builds and wires every service
├── ui/                   rich terminal UI (menu, rendering, prompts)
├── services/             use cases, UI-free: finding games, launching, queue,
│                         history, settings. They talk to the user only through
│                         the Reporter and Decisions interfaces (services/ports.py)
├── infra/                the outside world: processes (psutil), hooks, Discord's
│                         games list, clipboard, the Discord app, stream window
├── domain/               pure data and rules (matching, quest text, durations)
├── stub/                 prebuilt hook stubs (source in /stub)
├── oscompat.py           every Linux/Windows difference, in one place
├── paths.py              every file location
└── errors.py             expected, user-facing errors
```

State files are written atomically and read defensively (`infra/jsonstore.py`): a corrupt or hand-edited file loses at most the bad record, never crashes veskquest. Text from outside (game names, clipboard) is never parsed as rich markup.
