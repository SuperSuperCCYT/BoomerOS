# BoomerOS 2.0

Run BoomerOS.py to use it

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

## Mouse controls

BoomerOS enables SGR mouse reporting while it runs and turns it off again when it exits. Clicking, dragging and scrolling work in Windows Terminal and most modern terminals.

- Click a desktop icon to select it; double-click to open the app.
- Click the taskbar **Start** button to open the Start menu, then click an item to launch it.
- Click a taskbar app button to focus that window (or minimize it if it is already active).
- Drag a window by its title bar to move it; double-click the title bar to maximize or restore it.
- Click the title bar buttons `─` (minimize), `□` (maximize/restore) and `✕` (close).
- Use the scroll wheel to scroll documents, file lists, Terminal output, conversation history and Bit AI chats.
- Click items directly: Calculator keys, Files rows (double-click to open), the Notepad editor to place the cursor, Minesweeper cells (left-click reveals, right-click flags), System buttons, and Bit AI fields, tabs, buttons and conversation rows.

## Preinstalled apps

- **Files** - browse the virtual BoomerOS Drive, open text files in Notepad and create new notes.
- **Notepad** - edit notes with arrow keys, `Home`/`End`, `Delete`, and save with `Ctrl+S`.
- **Calculator** - keyboard calculator; type digits and `+ - * / %`, evaluate with `Enter` or `=`, clear with `Esc`/`C`, or click the on-screen keys.
- **Terminal** - built-in shell with `help`, `ls`, `cd`, `pwd`, `cat`, `echo`, `open <app>`, `apps`, `neofetch`, `date`, `whoami`, `ver`, `clear`, `desktop`, `exit`, `reboot` and `shutdown`.
- **Minesweeper** - 9x9 board with 10 mines; arrows move, `Space`/`Enter` reveals, `F` flags, `R` starts a new game.
- **System** - version and system info; press `U` to check for updates, `R` to restart, `L` to lock the screen, or click the buttons.
- **Bit AI** - AI chat app that connects to `https://bit-ai.bitai.workers.dev`. Log in or create an account (`Tab`/arrow keys move between fields, `Enter` submits, `Ctrl+T` switches between login and sign-up), type a message and press `Enter`. Replies stream in with sources; press `Esc` to stop, `Ctrl+N` for a new chat, `Ctrl+O` for your conversation list, and `PgUp`/`PgDn` (or the wheel) to scroll. An internet connection is required. Only the session cookie is saved, in `~/.boomeros/bit_cookies.txt`; passwords are never stored.

Files created in Files/Notepad are stored in `~/.boomeros/vfs.json`.

## Performance

The desktop is event-driven: it waits for keyboard or mouse input instead of busy-polling, redraws only when something changes, sends only changed terminal cells (diff rendering), batches bursts of input into a single frame, and caches static artwork such as the wallpaper and boot screen. Idle CPU stays near zero and mouse/keyboard input responds immediately.

## Configuration

Copy `.env.example` to `.env` and adjust values as needed. `.env` is ignored by git and must never be committed.

- `GITHUB_TOKEN` - optional for public repositories; needed for private repositories or to avoid anonymous GitHub API rate limits.
- `BOOMEROS_VERSION` - displayed version string (defaults to `2.0.0`).
- `GITHUB_OWNER`, `GITHUB_REPO`, `GITHUB_BRANCH` - source used by the built-in updater.
- `BIT_AI_URL` - optional override for the Bit AI service URL used by the Bit AI app (defaults to `https://bit-ai.bitai.workers.dev`).

Open the **System** app and press **U** to download the latest zipball from GitHub. If files changed, BoomerOS restarts automatically; backups of replaced files are written next to them with a `.bak` extension.
