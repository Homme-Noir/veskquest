# veskquest

A lightweight, non-invasive Linux CLI tool designed to trigger Discord's native game detection for Discord Quests when running **Vesktop** or standard Linux Discord clients.

Inspired by **orbshacker**, **disactivity**, and **discord-fake-game-launcher**.

---

## Installation

### 1. Requirements
* Linux system (x86_64, aarch64)
* Python 3.8+
* `requests` and `rich`

### 2. Setup (Fish shell example)
```fish
git clone [https://github.com/](https://github.com/)<your-username>/veskquest.git
cd veskquest
python3 -m venv .venv
source .venv/bin/activate.fish
pip install -r requirements.txt
```

---

## Usage

Start the CLI:
```fish
python3 veskquest.py
```

1. **Option 1 (Search):** Search for a game (e.g. `Warframe`). The app pulls the executable name directly from Discord's detectable games database and spawns the background hook.
2. **Option 2 (Manual):** Type any executable name directly (e.g. `CustomApp.exe`).
3. **Option 3 (Manage):** View all active hooks and their PIDs or selectively stop one.
4. **Option 4 / 5:** Kill running dummy processes and clean up `/tmp`.

---