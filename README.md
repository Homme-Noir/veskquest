# veskquest

A lightweight, non-invasive Linux CLI tool that makes **Vesktop** (or **Equibop**) detect a game as running, for Discord Quests, without installing the game.

Inspired by **orbshacker**, **disactivity**, and **discord-fake-game-launcher**.

---

## How it works

Vesktop and Equibop ship with **arRPC**, which checks running processes every 5 seconds and compares each one's path with Discord's detectable games database. Many entries include folders (for example `_retail_/wow.exe`). veskquest starts a tiny sleeping process from a copy of Python placed at that exact path, inside a private sandbox (`$XDG_RUNTIME_DIR/veskquest/games`). The copy matters: Vesktop's arRPC reads the command line, while Equibop's newer `arrpc-bun` reads the real binary path, and a copy satisfies both. The sandbox also links Python's standard library, so the copy starts even when your Python is a relocatable build (uv, conda, pyenv). Nothing is downloaded or injected, and Discord's files are never touched.

**Vesktop 1.7 and newer** replaced arRPC with a native game detector that only matches Windows (`.exe`) entries for processes that look like Wine. veskquest notices this (by reading Vesktop's `app.asar`) and starts Windows games as Wine-style hooks: the copy is named `wine64-preloader` and its command line shows the Windows path (`C:\_retail_\wow.exe`). Linux games, Equibop and older Vesktop keep the plain style. If Node.js is installed (`pacman -S nodejs`), veskquest also asks Vesktop's own detector what it matched, so the ✓/✗ detection check works without restarting Vesktop.

---

## Requirements

* Linux (x86_64, aarch64)
* Python 3.8+
* One of these Discord clients, installed natively (not as a Flatpak, whose sandbox hides outside processes):
  * **Vesktop** (Arch `vesktop` / `vesktop-bin`, `.deb`, `.rpm`, or AppImage). Turn on *Settings → Vesktop Settings → Rich Presence (arRPC)*.
  * **Equibop** (e.g. Arch `equibop-bin`). Keep its built-in arRPC server on.
* Optional: `wl-clipboard` or `xclip` for pasting, `python-gobject` (or `yad`) for the stream window, `nodejs` for detection checks with Vesktop 1.7+.

Run `./run.sh --check` to confirm the setup.

---

## Quick start

```bash
git clone https://github.com/Homme-Noir/veskquest.git
cd veskquest
./run.sh
```

On first run, `run.sh` creates a `.venv` and installs the dependencies. On startup, veskquest shows which clients it found and offers to launch one if none is running.

### Install as a command (optional)

```bash
pipx install .
```

After that, run `veskquest` from anywhere.

---

## Usage

> **Run one quest game at a time.** Discord shows every spoofed game as "Playing", but in testing, quest progress only moved with a single game running. With five at once, progress stayed at zero. veskquest warns you if you try to start a second game and offers to queue it instead. To do several quests, use the **quest queue**.

### Interactive menu

```bash
./run.sh
```

1. **Search:** look up a game (e.g. `Warframe`). Games your Vesktop can't detect are marked, and the executable it *can* detect is picked for you.
2. **Paste:** copy the game's name, or the quest's "Play *Game* for 15 minutes" line, in Vesktop, then press 2. An exact match starts right away, using the quest's minutes.
3. **Recent & favorites:** pick a number to relaunch. `q2` queues entry 2, `f2` stars it (starred games stay at the top), `d2` sets how many minutes it runs.
4. **Manual:** type any executable name yourself (e.g. `CustomApp.exe`).
5. **Now playing & queue:** one screen showing the game playing now (time left, whether it was detected) and the games waiting their turn. From there: `s` stops the current game (the next queued game then starts), `a`/`p` queue a game by search or from the clipboard, `c` clears the waiting games, `x` stops everything. The queue runs games one after another in the background, sends a notification as each finishes, and waits for any game you started yourself to finish first.
6. **Default duration:** how long new hooks run (30 min unless you change it; most quests need 15). Remembered between runs.
7. **Client status:** see the clients found and whether detection checks are on; launch a client, or restart Vesktop through veskquest to turn detection checks on.
s. **Stream quest helper:** starts the game and opens a window titled after it, out of your way: on Hyprland it opens on a hidden special workspace without taking focus (veskquest prints the command to show it); elsewhere it's a small 480×270 window. Join a voice channel, start a screen share, and pick that window. It closes by itself when the timer ends.
0. **Exit:** asks whether to keep this session's hooks running. The queue always keeps going.

**Detection checks.** After starting a hook, veskquest waits up to ~12 seconds for arRPC to pick it up and shows ✓ or ✗; the Now playing & queue screen has a *Detected* column. If a game's first executable isn't picked up, veskquest tries its others automatically.

* **Equibop:** always on. It reads the `arrpc-state` file Equibop's arRPC writes.
* **Vesktop:** on only when veskquest started Vesktop, because it reads arRPC's log from Vesktop's output. Use option 7 to launch or restart Vesktop through veskquest.

**How long a hook runs**, in order of priority: minutes from pasted quest text, then `--duration`, then the time remembered for that game, then your default.

### One-shot, background and queue commands

```bash
./run.sh --paste                            # game (and minutes) from the clipboard
./run.sh --game "Warframe"                  # best match; waits in this terminal
./run.sh --game "Genshin" --duration 15     # custom duration in minutes
./run.sh --game "Warframe" --background     # start it and get your terminal back
./run.sh --queue -g "Warframe" -g "ROBLOX"  # run one after another in the background
./run.sh --queue --paste                    # add the copied game to the queue
./run.sh --paste --stream                   # stream quest: game + a window to share
./run.sh --list                             # show running hooks and the queue
./run.sh --stop                             # stop the queue and every hook
./run.sh --check                            # exit code 0 when a client is ready
```

When a hook's timer ends, you get a desktop notification (`notify-send`; turn it off with `--no-notify`). Ctrl+C, closing the terminal, or `kill` stops the hooks started by that run. Background hooks and the queue keep going until their timers end or you run `--stop`.

Pasting needs `wl-clipboard` (Wayland) or `xclip`/`xsel` (X11).

---

## Notes

* Clients only detect games in the copy of Discord's list built into them. veskquest reads that copy (Vesktop's `app.asar`, Equibop's `arrpc` binary), caches it in `~/.cache/veskquest/`, and warns about any game the client can't detect. Updating the client fixes most of those.
* Stream quests still need a real screen share in a call; the window only gives you something titled after the game to share. Whether Discord counts it is up to Discord.
* Discord's live games list (about 13 MB) is cached in `~/.cache/veskquest/` and refreshed daily. Recent games and settings are stored in `~/.config/veskquest/`.
* The queue runner logs what it does to `$XDG_RUNTIME_DIR/veskquest-queue.log`. If a queued game can't start, it is skipped (the rest keep going) and the problem shows up in `--list` and the Now playing & queue screen.
* veskquest never uses your Discord token or Discord's API. It can't see, accept, or complete quests for you (including video quests): that would mean automating your account, which Discord bans accounts for. Accept the quest in Vesktop, then start the matching game here.
* Whether a quest counts progress from a detected game is decided by Discord. Progress is known to work in Vesktop with one game at a time: accept the quest first, keep your status Online (not Invisible), and don't restart the game partway through.

## Development

```bash
.venv/bin/pip install pytest
.venv/bin/python -m pytest
```

Optional checks: `pylint veskquest`, `mypy veskquest`, `black --check veskquest tests` (settings live in `pyproject.toml`).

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
├── infra/                the outside world: /proc, hooks, Discord's API,
│                         clipboard, clients, detection checks, stream window
├── domain/               pure data and rules (matching, quest text, durations)
├── paths.py              every file location, from the XDG variables
└── errors.py             expected, user-facing errors
```

State files are written atomically and read defensively (`infra/jsonstore.py`): a corrupt or hand-edited file loses at most the bad record, never crashes veskquest. Text from outside (game names, clipboard) is never parsed as rich markup.
