# BoomerOS 2.0

Run app.py to use it

A tiny fake operating system that runs entirely inside your terminal. BoomerOS 2.0 turns the old text menu into a full-screen desktop with a wallpaper, icons, overlapping windows, a taskbar and a Start menu - all drawn with plain Python and ANSI colors (no GUI toolkit).

## Run

```powershell
python BoomerOS.py
```

BoomerOS needs an interactive terminal (TTY). A window of at least **72 x 22** characters is recommended; smaller terminals show a friendly resize message. On Windows, Windows Terminal is recommended for the best Unicode and color rendering.

## Keyboard shortcuts

| Key | Action |
| --- | --- |
| `F1` | Open or close the Start menu |
| `F2` | Maximize / restore the active window |
| `F3` | Minimize the active window |
| `F4` or `Ctrl+W` | Close the active window |
| `F6` | Cycle through windows (restores minimized ones) |
| Arrow keys + `Enter` | Select and open desktop icons when no window is active |
| `Ctrl+Q` | Shut down BoomerOS |
| `Enter` | Unlock the lock screen |

Inside the Start menu use `Up`/`Down` and `Enter` to launch an app, lock the screen, restart or shut down.

## Preinstalled apps

- **Files** - browse the virtual BoomerOS Drive, open text files in Notepad and create new notes.
- **Notepad** - edit notes with arrow keys, `Home`/`End`, `Delete`, and save with `Ctrl+S`.
- **Calculator** - keyboard calculator; type digits and `+ - * / %`, evaluate with `Enter` or `=`, clear with `Esc`/`C`.
- **Terminal** - built-in shell with `help`, `ls`, `cd`, `pwd`, `cat`, `echo`, `open <app>`, `apps`, `neofetch`, `date`, `whoami`, `ver`, `clear`, `desktop`, `exit`, `reboot` and `shutdown`.
- **Minesweeper** - 9x9 board with 10 mines; arrows move, `Space`/`Enter` reveals, `F` flags, `R` starts a new game.
- **System** - version and system info; press `U` to check for updates, `R` to restart, `L` to lock the screen.

Notes created in Files/Notepad are stored in `~/.boomeros/vfs.json`.

## Configuration

Copy `.env.example` to `.env` and adjust values as needed. `.env` is ignored by git and must never be committed.

- `GITHUB_TOKEN` - optional for public repositories; needed for private repositories or to avoid anonymous GitHub API rate limits.
- `BOOMEROS_VERSION` - displayed version string (defaults to `2.0.0`).
- `GITHUB_OWNER`, `GITHUB_REPO`, `GITHUB_BRANCH` - source used by the built-in updater.

Open the **System** app and press **U** to download the latest zipball from GitHub. If files changed, BoomerOS restarts automatically; backups of replaced files are written next to them with a `.bak` extension.
