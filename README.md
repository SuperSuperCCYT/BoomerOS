# BoomerOS 2.0

Run BoomerOS.py to use it

A tiny fake operating system that runs entirely inside your terminal. BoomerOS 2.0 turns the old text menu into a full-screen desktop with six wallpapers, switchable accent colors, desktop icons, overlapping windows you can drag, resize, snap and maximize, right-click context menus, a taskbar with a notification tray, a searchable Start menu and a Notifications & Calendar panel - all drawn with plain Python and ANSI colors (no GUI toolkit).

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
| `F7` | Open or close the Notifications & Calendar panel |
| Arrow keys + `Enter` | Select and open desktop icons when no window is active |
| `Ctrl+Q` | Shut down BoomerOS |
| `Enter` | Unlock the lock screen |

In the Start menu, just start typing to filter apps (it matches the app name or id), use `Up`/`Down` to select, `Enter` to launch, `Backspace` to edit the search, and `Esc` to clear the search or close the menu. Long lists scroll automatically, and you can scroll them with the mouse wheel while the menu is open.

In the Notifications & Calendar panel, `Left`/`Right` show the previous/next month, `T` jumps back to today, `C` clears all notifications and `Esc` closes the panel.

Right-click context menus can be used with the mouse or with `Up`/`Down`/`Home`/`End`/`Enter`/`Esc`.

## Mouse controls

BoomerOS enables SGR mouse reporting while it runs and turns it off again when it exits. Clicking, dragging, resizing and scrolling work in Windows Terminal and most modern terminals.

- Click a desktop icon to select it; double-click to open the app. Right-click an icon for Open / New Folder / New Note / Settings.
- Right-click empty desktop space for New Folder, New Note, Open Terminal, Next Wallpaper and Settings. New Folder creates a folder in the drive root; New Note creates a note in `/Documents` and opens it in Notepad.
- Click the taskbar **Start** button to open the Start menu, then click an item to launch it. When the menu is longer than the screen, scroll it with the mouse wheel. Right-click the empty part of the taskbar for Open Start / Settings.
- Click a taskbar app button to focus that window (or minimize it if it is already active). Right-click it for Restore / Minimize / Close.
- Click the clock/notification area at the right end of the taskbar to open or close the Notifications & Calendar panel (it shows a `•N` unread badge when there are new notifications). Right-click it for Notifications & Calendar, Clear notifications and Settings.
- Notifications appear as toasts above the taskbar for a few seconds and are kept in the panel (up to 50 entries).
- Drag a window to move it: click and hold on its title bar, its outer frame, or any blank/unused part of the app content, then move the mouse. While you drag to the left edge, right edge or top edge of the screen a snap preview appears; release there to snap the window to the left half, right half or maximize it. Double-click the title bar to maximize or restore. Buttons, links, text fields, the Paint canvas and other interactive controls keep working normally and win over dragging.
- Drag the bottom-right corner of a window (three cells) to resize it, down to the app's minimum size. Maximized windows cannot be resized.
- Click the title bar buttons `─` (minimize), `□` (maximize/restore) and `✕` (close). Right-click the title bar for Restore/Maximize, Minimize, Snap Left, Snap Right and Close.
- Use the scroll wheel to scroll the Start menu, documents, file lists, Terminal output, Paint canvas, web pages, conversation history and Bit AI chats.
- Click items directly: Calculator keys, Files rows (double-click to open), Notepad to place the cursor, Minesweeper cells (left-click reveals, right-click flags), System buttons, Bit AI fields, tabs, buttons and conversation rows, App Store rows, Download/Open/Uninstall/Edit and 1-5 star rating buttons, Settings fields and buttons, Paint palette/tools/canvas (drag to paint), Browser links/toolbar and page controls (text fields, buttons, checkboxes, selectors), Clock tabs/buttons, Task Manager rows/buttons, and the Notifications panel buttons.

## Preinstalled apps

- **Files** - browse the BoomerOS Drive with folders and manage your files. `Enter` or double-click opens a folder, opens text files in Notepad and `.paint` images in Paint; `Backspace` goes up a folder. `n` creates a note, `f` creates a folder, `e` renames, `Del`/`x` moves the selection to Trash, `t` switches between Files and Trash, `/` searches names, `p` shows file properties, `r` refreshes, and `Esc` leaves Trash or search results. Copy, cut and paste with `Ctrl+C`, `Ctrl+X` and `Ctrl+V` (name clashes get a `(2)` suffix). In Trash, `Enter` restores an item, `Del`/`x` deletes it permanently and `c` empties the whole Trash after confirmation. Right-click a row or empty space for the same actions. System folders such as `/System` are protected.
- **Notepad** - edit text files with arrows, `Home`/`End`, `PgUp`/`PgDn`, `Delete`, `Tab` (inserts two spaces) and mouse clicks to place the cursor. `Ctrl+S` saves, `Ctrl+O` opens, `Ctrl+N` starts a new note, `Ctrl+F` finds text, `Ctrl+Z`/`Ctrl+Y` undo/redo. The title shows the file name and a `*` when there are unsaved changes; closing a modified note asks you to press `s` to save, `d` to discard or `Esc` to cancel.
- **Calculator** - keyboard calculator; type digits and `+ - * / %`, evaluate with `Enter` or `=`, clear with `Esc`/`C`, or click the on-screen keys.
- **Terminal** - full command-line shell whose prompt uses the user and host names from Settings (`user@host:~$`). It understands quoted arguments, `$VAR` / `${VAR}`, `$?`, `$$` and `~`, pipes `|`, output redirection `>` / `>>`, and aliases such as `dir`, `cls`, `restart` and `theme`. Type `help` for the full list:
  - **Files:** `ls [-lah] [path]`, `cd [path]`, `pwd`, `cat <file>`, `head` / `tail [-n N] <file>`, `grep [-inv] <text> [file]`, `find [path] [-name pat]`, `tree [path]`, `mkdir [-p] <dir>`, `touch <file>`, `rm <path>` (moves to Trash), `mv <src> <dst>`, `cp <src> <dst>`, `edit <file>`, `trash [list|restore <id>|empty]`.
  - **Text, pipes and files:** `echo <text>`, `wc [-lwc] [file]`, `sort [-rnu] [file]`, `uniq [-c] [file]`, `tr [-d] <from> <to>`, `cmd1 | cmd2`, `cmd > file` / `cmd >> file`.
  - **System:** `open <app|file>`, `apps`, `ps`, `neofetch`, `hostname`, `uname [-a]`, `whoami`, `env`, `export NAME=value`, `unset NAME`, `date`, `uptime`, `df [-h]`, `du [-h] [path]`, `wallpaper [name|next|prev|list]`, `accent [name|next|prev|list]`, `notify <message>`, `calc <expression>`, `history`, `clear`, `desktop`, `exit`, `reboot`, `shutdown`.
- **Minesweeper** - 9x9 board with 10 mines; arrows move, `Space`/`Enter` reveals, `F` flags, `R` starts a new game.
- **System** - version and system info, your account and host names, storage/file counts, and a shortcut reference. Press `U` or click **Check updates**, `R` for **Restart**, `L` to **Lock screen**.
- **Bit AI** - AI chat app that connects to `https://bit-ai.bitai.workers.dev`. Log in or create an account (`Tab`/arrow keys move between fields, `Enter` submits, `Ctrl+T` switches between login and sign-up). When the username matches the FishFeel Studios owner name, an **Owner secret** field appears (the server can also request it) and is sent with the login or sign-up request; the secret is never saved. Type a message and press `Enter`. Replies stream in with sources; press `Esc` to stop, `Ctrl+N` for a new chat, `Ctrl+O` for your conversation list, and `PgUp`/`PgDn` (or the wheel) to scroll. An internet connection is required. Only the session cookie is saved, in `~/.boomeros/bit_cookies.txt`; passwords and the owner secret are never stored.
- **App Store** - browse community apps, see their download counts and 1-5 star ratings, and download them to your desktop. Select with arrows or click, press `Enter` or click **Download**, rate with `1`-`5` or the star buttons, and refresh with `Ctrl+R`. `Ctrl+M` or **Make an App** opens App Maker. Apps marked as yours get an **Edit** button that opens App Editor. Installed apps show an **Uninstall** button that removes the app from this system only (and closes its open windows); right-click its desktop icon for the same option. Uninstalling never deletes anything from the App Store: its listing, downloads, ratings, your drafts and published apps stay untouched, and you can download it again at any time.
- **App Maker** - code your own app and publish it for anyone to download. Choose a name, author, description and language (Python, BoomerScript, JavaScript, Lua or Ruby), write your code, then press `Ctrl+S`/`F5` or click **Publish**. BoomerScript is built in; JavaScript, Lua and Ruby need `node`, `lua` or `ruby` installed on your computer. Use **Template** (`Ctrl+T`) to reload the starter code. Publishing your first app unlocks **App Editor**.
- **App Editor** - appears after you publish your first app. It lists only apps you made yourself; type to change the code, which is saved as a local draft (marked `Draft (unpublished)`). Nothing changes on the App Store until you press `Ctrl+S` or click **Update** to publish the new version. Open copies of the app reload automatically. You cannot edit apps published by other people.
- **Settings** - personalize BoomerOS and see every change applied immediately: choose one of six wallpapers (Aurora, Midnight Grid, Sunset Peaks, Deep Ocean, Forest Night, Starfield) and six accent colors (Teal, Sky, Violet, Lime, Amber, Rose), set your user name and host name, toggle the 24-hour clock and the desktop hint, or reset everything to defaults. Use `Up`/`Down` to select a row, `Left`/`Right` or `Enter` to change it, `Space` to toggle, `R` to reset, or click the arrows/toggles - text fields are edited inline and committed with `Enter`. Settings are saved to `~/.boomeros/settings.json`.
- **Paint** - draw pixel art on a 48x16 canvas (two vertical pixels per text cell). Pick from 16 colors in the top palette (0 is the eraser) or click a color; use **Draw**, **Erase** and **Fill** tools. Drag with the mouse to paint, right-click the canvas to pick up the color under the cursor, and scroll with the wheel. `Tab` (or `d`/`e`/`f`) cycles tools, `[`/`]` or `Left`/`Right` cycles colors, `Delete` clears the canvas, `Ctrl+S` saves, `Ctrl+O` opens, `Ctrl+N` starts a new picture. Closing with unsaved changes asks `s` to save, `d` to discard or `Esc` to cancel. `.paint` files live in the virtual file system; BoomerOS ships with `/Pictures/Hello BoomerOS.paint`.
- **Browser** - a small real web browser. Built-in `boomer://home`, `boomer://about`, `boomer://help` and `boomer://bookmarks` pages always work offline. Press `Ctrl+L` to open the address bar, type an address such as `example.com` or a full URL and press `Enter`; `B` goes back, `F` goes forward, `R`/`Ctrl+R` reloads (or `F5`), `H` goes home, and `Esc` stops loading. `Tab` cycles through links, `Enter` opens the selected link, and the arrow keys, `PgUp`/`PgDn`, `Home`/`End` or the mouse wheel scroll the page. Links are also clickable. Pages are fetched in the background, rendered as readable text with headings and lists, capped at 500 KB, and cached in memory so recently visited pages can still be read if a site is unreachable. Pages that include JavaScript run in a built-in, self-contained DOM/JS engine (no Node.js or other runtime needed): click or `Tab` to text fields, buttons, checkboxes, radios, selects and textareas, type into focused fields (`Enter` submits a form), and scripts can update the page, react to clicks/keys/events, use timers, `fetch`/`XMLHttpRequest`, cookies and `localStorage`, and navigate with `history.pushState`/hash changes back and forward using `B`/`F`; plain pages without scripts keep the lighter static renderer.
- **Clock** - four tabs: Clock, Stopwatch, Timer and Alarms. Switch with `Tab` or `1`-`4`. The Clock shows the current time (24-hour or 12-hour depending on Settings) and date. **Stopwatch:** `Space`/`Enter` starts or stops, `L` records a lap, `R` resets. **Timer:** choose 1, 5, 10 or 25 minutes with the preset buttons, adjust by a minute with `Left`/`Right` or `-`/`+`, start or pause with `Space`/`Enter`, reset with `R`; when it finishes you get a desktop notification and toast. **Alarms:** `A` or **+ Add alarm** opens a prompt for `HH:MM` and an optional label, `Space`/`Enter` toggles the selected alarm on or off, `D`/`Delete` deletes it and `Up`/`Down` selects. Alarms fire once per day with a notification and toast and are saved in `~/.boomeros/alarms.json`.
- **Task Manager** - shows every open window with its state (Active, Running or Minimized) and size, plus uptime, file/folder/Trash counts, disk usage and service status. `Up`/`Down`/`Home`/`End` selects a window, `Enter` or **Switch** focuses it, `Delete`/`Backspace`/`K` or **End task** closes it (even unsaved prompts are bypassed), `R` or **Refresh** updates the view, and rows/buttons are clickable.

Files, folders, Trash and Paint pictures are stored in `~/.boomeros/vfs.json`. Wallpaper, accent color, user name, host name, clock format and hint setting are stored in `~/.boomeros/settings.json`; Clock alarms are in `~/.boomeros/alarms.json`; App Store identity, installed apps, drafts and your ratings are in `~/.boomeros/appstore.json` (never your password); and only the Bit AI session cookie is kept in `~/.boomeros/bit_cookies.txt`.

## Performance

The desktop is event-driven: it waits for keyboard or mouse input instead of busy-polling, redraws only when something changes, sends only changed terminal cells (diff rendering), batches bursts of input into a single frame, and caches static artwork such as the wallpaper and boot screen. Idle CPU stays near zero and mouse/keyboard input responds immediately. Apps that need to animate (a running stopwatch or timer, the Clock, Task Manager) tick only while they are visible.

## Configuration

Copy `.env.example` to `.env` and adjust values as needed. `.env` is ignored by git and must never be committed.

- `GITHUB_TOKEN` - optional for public repositories and for browsing/downloading from the App Store; needed for private repositories, to avoid anonymous GitHub API rate limits, or to publish and update apps in the default GitHub-backed App Store (requires repo write access).
- `BOOMEROS_VERSION` - displayed version string (defaults to `2.0.0`).
- `GITHUB_OWNER`, `GITHUB_REPO`, `GITHUB_BRANCH` - source used by the built-in updater.
- `BIT_AI_URL` - optional override for the Bit AI service URL used by the Bit AI app (defaults to `https://bit-ai.bitai.workers.dev`).
- `APP_STORE_OWNER`, `APP_STORE_REPO`, `APP_STORE_BRANCH` - GitHub repository and branch for the default App Store data (defaults to `GITHUB_OWNER`/`GITHUB_REPO` and branch `appstore-data`). The store is kept in `store.json` on that branch, separate from `main`.
- `APP_STORE_URL` - optional URL of a self-hosted BoomerOS store server (`python -m boomeros.store_server --host 0.0.0.0 --port 8765`). When set, the App Store uses that server instead of GitHub.

Open the **System** app and press **U** to download the latest zipball from GitHub. If files changed, BoomerOS restarts automatically; backups of replaced files are written next to them with a `.bak` extension.

## App Store

Anyone can browse and download apps. With the default GitHub backend, the shared store lives on the `appstore-data` branch so publishing never touches `main`. Browsing and downloading work without a token; publishing, updating and rating need `GITHUB_TOKEN` with repo write access in `.env`. To let anyone publish without sharing your token, run the bundled store server (`python -m boomeros.store_server --host 0.0.0.0 --port 8765`) and point clients at it with `APP_STORE_URL`. Ownership is checked by the backend using a hash of your local owner key, so only the person who published an app can update it. Download counts increase with every download, and each user identity can leave one 1-5 star rating per app (choosing a new rating replaces the old one). Uninstalling an app is local only: it removes that app's entry from the installed list and closes its windows, but leaves the remote listing, download counts, ratings, drafts and anything you published on the App Store.
