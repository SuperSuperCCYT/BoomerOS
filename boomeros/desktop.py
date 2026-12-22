import calendar
import time

from .apps import ALIASES, APPS, apps_for_desktop, fit, wrap_text
from .appstore import StoreClient
from .desktop_art import draw_boot_screen, draw_lock_screen, draw_wallpaper
from .preferences import ACCENTS, WALLPAPERS, Preferences, accent_label, wallpaper_label
from .terminal import (
	ACCENT, BLACK, DARK, DIM, GREEN, MUTED, PANEL, PANEL_HI, PURPLE, RED, TEXT, WHITE,
	YELLOW, Canvas, Mouse, Terminal, mix, rgb,
)
from .updater import Updater
from .vfs import VFS, default_storage, format_size

TOP_BG = rgb(11, 18, 34)
TASKBAR_BG = rgb(9, 15, 28)
TASKBAR_BTN = rgb(22, 34, 56)
MENU_BG = rgb(13, 21, 38)
SHADOW_BG = rgb(4, 7, 15)
FRAME_BG = rgb(8, 13, 23)
INACTIVE_BORDER = rgb(74, 92, 116)
CLOSE_BG = rgb(178, 52, 64)
CLOSE_BG_IDLE = rgb(92, 44, 54)
TOAST_TIME = 4.0

ICON_COLS = 3
ICON_CELL_W = 13
ICON_CELL_H = 5
ICON_START_X = 2
ICON_START_Y = 2
MENU_W = 30
MENU_MAX_H = 16
MENU_WHEEL_STEP = 3
START_LABEL = " ◆ Start "
DOUBLE_CLICK_TIME = 0.45


def fit_pad(text, width, align="center"):
	text = str(text)
	if width <= 0:
		return ""
	if len(text) > width:
		text = text if width == 1 else text[: width - 1] + "~"
	if align == "left":
		return text.ljust(width)
	if align == "right":
		return text.rjust(width)
	left = (width - len(text)) // 2
	return " " * left + text + " " * (width - left - len(text))


def in_rect(x, y, rect):
	rx, ry, rw, rh = rect
	return rx <= x < rx + rw and ry <= y < ry + rh


class Window:
	def __init__(self, app, title, x, y, w, h):
		self.app = app
		self.title = title
		self.x = x
		self.y = y
		self.w = w
		self.h = h
		self.maximized = False
		self.prev_rect = None
		self.minimized = False

	@property
	def display_title(self):
		getter = getattr(self.app, "window_title", None)
		if callable(getter):
			try:
				return str(getter())
			except Exception:
				pass
		return self.title


class Desktop:
	def __init__(self, settings, terminal=None, vfs=None, registry=None, size=None, store=None,
			store_state_path=None, prefs=None, prefs_path=None):
		self.settings = settings
		self.terminal = terminal or Terminal()
		self.prefs = prefs if prefs is not None else Preferences(prefs_path)
		self.accent = self.prefs.accent
		self.store = store if store is not None else StoreClient(settings, state_path=store_state_path)
		self._base_registry = list(registry or APPS)
		self.registry = []
		self.apps_by_id = {}
		self.vfs = vfs if vfs is not None else VFS(default_storage())
		self.updater = Updater(settings)
		self._size_override = size
		self.width, self.height = size or (100, 30)
		self.windows = []
		self.active = None
		self.selected_icon = 0
		self.icon_scroll = 0
		self.menu_open = False
		self.menu_index = 0
		self.menu_scroll = 0
		self.menu_query = ""
		self.locked = False
		self.running = True
		self.exit_action = "shutdown"
		self.start_time = time.monotonic()
		self._cascade = 0
		self._drag = None
		self._drag_origin = None
		self._resize = None
		self._snap_preview = None
		self._mouse_grab = None
		self._last_icon_click = None
		self._last_title_click = None
		self._wallpaper_key = None
		self._wallpaper_rows = None
		self.menu_items = []
		self.menu_app_count = 0
		self._notifying_registry = False
		self._context = None
		self.notifications = []
		self._next_notification_id = 1
		self.toast = None
		self.panel_open = False
		self.calendar_offset = 0
		self._panel_hits = []
		self.refresh_registry()

	# ---------- preferences ----------

	def apply_preferences(self):
		"""Re-read derived appearance values after preferences change."""
		self.accent = self.prefs.accent
		return self.accent

	def set_preference(self, key, value):
		self.prefs.set(key, value, save=True)
		self.apply_preferences()

	def cycle_wallpaper(self, step=1):
		self.prefs.cycle_wallpaper(step)
		self.apply_preferences()
		return self.prefs.wallpaper

	def cycle_accent(self, step=1):
		self.prefs.cycle_accent(step)
		self.apply_preferences()
		self.refresh_registry()
		return self.prefs.accent_name

	# ---------- registry ----------

	def refresh_registry(self):
		"""Rebuild the app list from the base apps, installed apps and unlocks."""
		self.registry = apps_for_desktop(self._base_registry, self.store)
		self.apps_by_id = {}
		for cls in self.registry:
			key = cls.app_id.lower()
			self.apps_by_id[key] = cls
			self.apps_by_id[key.replace("-", "_")] = cls
		for alias, target in ALIASES.items():
			cls = self.apps_by_id.get(target.lower())
			if cls is not None:
				self.apps_by_id[alias] = cls
		self.menu_items = [
			("app", cls.app_id, cls.title, cls.color or self.accent) for cls in self.registry
		] + [
			("lock", "lock", "Lock screen", PURPLE),
			("restart", "restart", "Restart BoomerOS", YELLOW),
			("shutdown", "shutdown", "Shut Down", RED),
		]
		self.menu_app_count = len(self.registry)
		if self.registry:
			self.selected_icon = max(0, min(self.selected_icon, len(self.registry) - 1))
		else:
			self.selected_icon = 0
		self.icon_scroll = max(0, min(self.icon_scroll, self._icon_max_scroll()))
		self._ensure_icon_visible()
		filtered = self._filtered_menu_indices()
		if filtered and self.menu_index not in filtered:
			self.menu_index = filtered[0]
		self.menu_index = max(0, min(self.menu_index, len(self.menu_items) - 1))
		self.menu_scroll = max(0, min(self.menu_scroll, self._menu_max_scroll()))
		self._ensure_menu_visible()
		self._notify_registry_refresh()

	def _notify_registry_refresh(self):
		"""Tell open apps (like the App Store) that the app list changed."""
		if getattr(self, "_notifying_registry", False):
			return
		self._notifying_registry = True
		try:
			for win in list(getattr(self, "windows", [])):
				callback = getattr(win.app, "on_registry_refresh", None)
				if callable(callback):
					try:
						callback()
					except Exception:
						pass
		finally:
			self._notifying_registry = False

	# ---------- scrolling helpers ----------

	def _icon_visible_rows(self):
		# Icon label sits at cell_y + 3; keep it above the desktop hint row (height - 2).
		return max(1, (self.height - 8) // 5 + 1)

	def _icon_max_scroll(self):
		rows = (len(self.registry) + ICON_COLS - 1) // ICON_COLS
		return max(0, rows - self._icon_visible_rows())

	def _ensure_icon_visible(self):
		self.icon_scroll = max(0, min(self.icon_scroll, self._icon_max_scroll()))
		if not self.registry:
			self.icon_scroll = 0
			return
		row = self.selected_icon // ICON_COLS
		visible = self._icon_visible_rows()
		if row < self.icon_scroll:
			self.icon_scroll = row
		elif row >= self.icon_scroll + visible:
			self.icon_scroll = row - visible + 1
		self.icon_scroll = max(0, min(self.icon_scroll, self._icon_max_scroll()))

	def _filtered_menu_indices(self):
		q = getattr(self, "menu_query", "").strip().casefold()
		if not q:
			return list(range(len(self.menu_items)))
		result = []
		for index, (kind, value, label, _color) in enumerate(self.menu_items):
			if q in label.casefold() or (kind == "app" and q in str(value).casefold()):
				result.append(index)
		return result

	def _menu_display_rows(self):
		if not getattr(self, "menu_query", "").strip():
			rows = []
			for i in range(len(self.menu_items)):
				if i == self.menu_app_count:
					rows.append(None)
				rows.append(i)
			return rows
		rows = []
		system_started = False
		for index in self._filtered_menu_indices():
			if index >= self.menu_app_count and not system_started:
				if rows:
					rows.append(None)
				system_started = True
			rows.append(index)
		return rows

	def _menu_visible_rows(self):
		_, _, _, menu_h = self._start_menu_rect()
		return max(1, menu_h - 5)

	def _menu_max_scroll(self):
		return max(0, len(self._menu_display_rows()) - self._menu_visible_rows())

	def _ensure_menu_visible(self):
		rows = self._menu_display_rows()
		max_scroll = max(0, len(rows) - self._menu_visible_rows())
		self.menu_scroll = max(0, min(self.menu_scroll, max_scroll))
		if not rows:
			return
		try:
			pos = rows.index(self.menu_index)
		except ValueError:
			return
		capacity = self._menu_visible_rows()
		if pos < self.menu_scroll:
			self.menu_scroll = pos
		elif pos >= self.menu_scroll + capacity:
			self.menu_scroll = pos - capacity + 1
		self.menu_scroll = max(0, min(self.menu_scroll, max_scroll))

	def _scroll_menu(self, delta):
		"""Scroll the Start menu list by delta rows; return True if it moved."""
		if not delta or self._menu_max_scroll() <= 0:
			return False
		new_scroll = max(0, min(self._menu_max_scroll(), self.menu_scroll + delta))
		if new_scroll == self.menu_scroll:
			return False
		self.menu_scroll = new_scroll
		return True

	def _set_menu_query(self, query):
		self.menu_query = str(query)
		filtered = self._filtered_menu_indices()
		if filtered:
			if self.menu_index not in filtered:
				self.menu_index = filtered[0]
		else:
			self.menu_index = 0
		self.menu_scroll = 0
		self._ensure_menu_visible()

	# ---------- window management ----------

	def _current_size(self):
		if self._size_override is not None:
			return self._size_override
		return self.terminal.size()

	def _new_window_rect(self, cls):
		desk_h = self.height - 2
		min_w, min_h = getattr(cls, "min_size", (24, 8))
		dw, dh = cls.default_size
		dw = max(min_w, min(dw, max(min_w, self.width - 2)))
		dh = max(min_h, min(dh, max(min_h, desk_h)))
		dw = min(dw, max(20, self.width - 2))
		dh = min(dh, max(6, self.height - 3))
		off = (self._cascade % 4) * 2
		base_x = max(0, (self.width - dw) // 2 - 4)
		base_y = 1 + max(0, (desk_h - dh) // 2 - 2)
		x = max(0, min(self.width - dw, base_x + off))
		y = max(1, min(self.height - 1 - dh, base_y + off))
		self._cascade += 1
		return x, y, dw, dh

	def _layout_windows(self):
		max_w = max(20, self.width)
		max_h = max(6, self.height - 2)
		for win in self.windows:
			if win.maximized:
				win.x, win.y, win.w, win.h = 0, 1, self.width, max_h
				continue
			win.w = min(win.w, max_w)
			win.h = min(win.h, max_h)
			win.x = max(0, min(win.x, max(0, self.width - win.w)))
			win.y = max(1, min(win.y, max(1, self.height - 1 - win.h)))

	def open_app(self, app_id):
		key = str(app_id).lower().strip()
		cls = self.apps_by_id.get(key) or self.apps_by_id.get(key.replace("-", "_"))
		if cls is None:
			return False
		for win in self.windows:
			if win.app.app_id == cls.app_id:
				self.focus_window(win)
				return True
		app = cls(self)
		x, y, w, h = self._new_window_rect(cls)
		win = Window(app, cls.title, x, y, w, h)
		self.windows.append(win)
		self.focus_window(win)
		return True

	def uninstall_store_app(self, app_id):
		"""Remove an installed App Store app from this system only."""
		store = getattr(self, "store", None)
		if store is None or not str(app_id or "").strip():
			return False
		try:
			if not store.is_installed(app_id):
				self.notify("Not installed", "That app is not installed on this system.")
				return False
			entry = store.installed_entry(app_id) if hasattr(store, "installed_entry") else None
			name = str((entry or {}).get("name") or app_id)
			if not store.uninstall(app_id):
				self.notify("Uninstall failed", "That app could not be removed from this system.")
				return False
		except Exception as error:
			self.notify("Uninstall failed", str(error) or "That app could not be removed.")
			return False
		for win in list(self.windows):
			if getattr(getattr(win, "app", None), "app_id", None) == app_id:
				self.close_window(win, force=True)
		self.refresh_registry()
		self.notify("App uninstalled", f'Uninstalled "{name}" from this system. It is still in the App Store.')
		return True

	def open_document(self, path):
		notepad_win = None
		for win in self.windows:
			if win.app.app_id == "notepad":
				notepad_win = win
				break
		if notepad_win is None:
			self.open_app("notepad")
			for win in self.windows:
				if win.app.app_id == "notepad":
					notepad_win = win
					break
		if notepad_win is not None:
			app = notepad_win.app
			if getattr(app, "path", None) != path:
				app.load_document(path)
			self.focus_window(notepad_win)

	def focus_window(self, win):
		if win not in self.windows:
			return
		if win.minimized:
			win.minimized = False
		self.windows.remove(win)
		self.windows.append(win)
		self.active = win
		self.menu_open = False
		self.menu_query = ""
		self.panel_open = False
		self._context = None

	def close_window(self, win, force=False):
		if win not in self.windows:
			return False
		if not force:
			can_close = getattr(win.app, "can_close", None)
			if callable(can_close):
				try:
					allowed = can_close()
				except Exception:
					allowed = True
				if allowed is False:
					self.focus_window(win)
					return False
		on_close = getattr(win.app, "on_close", None)
		if callable(on_close):
			try:
				on_close()
			except Exception:
				pass
		was_active = self.active is win
		self.windows.remove(win)
		if self._drag is not None and self._drag[0] is win:
			self._drag = None
			self._drag_origin = None
			self._snap_preview = None
		if self._resize is not None and self._resize[0] is win:
			self._resize = None
		if self._mouse_grab is win:
			self._mouse_grab = None
		if self._last_title_click is not None and self._last_title_click[0] is win:
			self._last_title_click = None
		if was_active:
			visible = [w for w in self.windows if not w.minimized]
			self.active = visible[-1] if visible else None
		if not self.windows:
			self._cascade = 0
		self._layout_windows()
		return True

	def close_active(self):
		if self.active is not None:
			return self.close_window(self.active)
		return False

	def minimize_window(self, win):
		if win not in self.windows:
			return
		win.minimized = True
		if self.active is win:
			visible = [w for w in self.windows if not w.minimized]
			self.active = visible[-1] if visible else None

	def minimize_active(self):
		if self.active is None:
			return
		self.minimize_window(self.active)

	def cycle_windows(self):
		if not self.windows:
			return
		if self.active is None:
			target = self.windows[-1]
		elif self.active in self.windows:
			index = self.windows.index(self.active)
			if len(self.windows) == 1:
				target = self.windows[0]
			else:
				target = self.windows[(index + 1) % len(self.windows)]
		else:
			target = self.windows[-1]
		self.focus_window(target)

	def toggle_maximize(self, win=None):
		win = win or self.active
		if win is None:
			return
		if win.maximized:
			win.maximized = False
			if win.prev_rect:
				win.x, win.y, win.w, win.h = win.prev_rect
			win.prev_rect = None
		else:
			win.prev_rect = (win.x, win.y, win.w, win.h)
			win.maximized = True
		self._layout_windows()

	def snap_window(self, win, side):
		"""Snap a window to the left/right half or maximize it."""
		if win is None or win not in self.windows:
			return False
		if side in ("max", "top"):
			if win.maximized:
				return True
			win.maximized = False
			win.prev_rect = None
			self.toggle_maximize(win)
			return True
		if side not in ("left", "right"):
			return False
		if win.maximized:
			win.maximized = False
			win.prev_rect = None
		max_h = max(6, self.height - 2)
		half = max(20, self.width // 2)
		if side == "left":
			win.x, win.y, win.w, win.h = 0, 1, half, max_h
		else:
			win.x, win.y, win.w, win.h = self.width - half, 1, half, max_h
		win.maximized = False
		win.prev_rect = None
		self._layout_windows()
		return True

	def request_shutdown(self):
		self.exit_action = "shutdown"
		self.running = False

	def request_restart(self):
		self.exit_action = "restart"
		self.running = False

	def request_logout(self):
		self.menu_open = False
		self.menu_query = ""
		self.panel_open = False
		self._context = None
		self.locked = True

	def run_updater(self):
		# Leave the alternate screen so the updater prints to the normal terminal.
		self.terminal.leave()
		error_message = None
		resume = False
		try:
			self.updater.run()
			resume = True
		except Exception as error:
			resume = True
			error_message = str(error) or error.__class__.__name__
		finally:
			# If the updater restarts BoomerOS it exits via SystemExit/exec,
			# so only re-enter the desktop when we are actually resuming.
			if resume:
				self.terminal.enter()
		return error_message

	# ---------- notifications and calendar ----------

	def notify(self, title, body="", fg=None):
		entry = {
			"id": self._next_notification_id,
			"title": str(title),
			"body": str(body or ""),
			"fg": fg,
			"time": time.time(),
			"read": False,
		}
		self._next_notification_id += 1
		self.notifications.append(entry)
		if len(self.notifications) > 50:
			self.notifications = self.notifications[-50:]
		self.toast = {
			"id": entry["id"],
			"title": entry["title"],
			"body": entry["body"],
			"fg": fg or self.accent,
			"until": time.monotonic() + TOAST_TIME,
		}
		return entry

	def unread_count(self):
		return sum(1 for item in self.notifications if not item.get("read"))

	def toast_active(self):
		return bool(self.toast and time.monotonic() < self.toast.get("until", 0))

	def _mark_notifications_read(self):
		for item in self.notifications:
			item["read"] = True

	def clear_notifications(self):
		self.notifications = []
		self.toast = None

	def toggle_panel(self):
		self.panel_open = not self.panel_open
		self.menu_open = False
		self.menu_query = ""
		self._context = None
		if self.panel_open:
			self.calendar_offset = 0
			self._mark_notifications_read()

	def _panel_rect(self):
		w = min(42, max(30, self.width - 6))
		h = min(24, max(14, self.height - 4))
		x = max(0, self.width - w - 1)
		y = 1
		return x, y, w, h

	def _toast_rect(self):
		if not self.toast_active():
			return None
		body = self.toast.get("body", "")
		w = min(40, max(26, self.width - 4))
		inner_w = max(8, w - 4)
		lines = wrap_text(body, inner_w)[:2] if body else []
		if len(lines) > 1:
			lines = [lines[0][: max(1, inner_w - 1)] + "~", lines[1]]
		h = 3 + len(lines)
		x = max(0, self.width - w - 1)
		y = max(1, self.height - 2 - h)
		return x, y, w, h, lines

	# ---------- context menus ----------

	def show_context_menu(self, x, y, items):
		entries = []
		for item in items:
			if item is None or item == "-":
				entries.append(("-", None))
				continue
			label = item[0]
			callback = item[1] if len(item) > 1 else None
			if label is None or label == "-":
				entries.append(("-", None))
			else:
				entries.append((str(label), callback))
		if not entries:
			return False
		longest = max((len(label) for label, _cb in entries if label != "-"), default=8)
		width = min(max(12, longest + 4), max(10, self.width - 2))
		height = len(entries) + 2
		px = max(0, min(int(x), max(0, self.width - width)))
		py = max(1, min(int(y), max(1, self.height - 1 - height)))
		selectable = [i for i, (label, _cb) in enumerate(entries) if label != "-"]
		self._context = {
			"x": px,
			"y": py,
			"w": width,
			"h": height,
			"items": entries,
			"selectable": selectable,
			"index": selectable[0] if selectable else None,
		}
		self.menu_open = False
		self.menu_query = ""
		self.panel_open = False
		return True

	def close_context_menu(self):
		self._context = None

	def _context_item_at(self, mx, my):
		ctx = self._context
		if not ctx:
			return None
		x, y, w, h = ctx["x"], ctx["y"], ctx["w"], ctx["h"]
		if not (x <= mx < x + w and y <= my < y + h):
			return None
		row = my - (y + 1)
		if 0 <= row < len(ctx["items"]):
			if ctx["items"][row][0] == "-":
				return None
			return row
		return None

	def _activate_context_index(self, index):
		ctx = self._context
		if not ctx:
			return
		items = ctx["items"]
		if not (0 <= index < len(items)):
			return
		_label, callback = items[index]
		self.close_context_menu()
		if callable(callback):
			callback()

	def _handle_context_key(self, key):
		ctx = self._context
		if not ctx:
			return
		selectable = ctx["selectable"]
		if key.name in ("esc", "f1"):
			self.close_context_menu()
		elif key.name in ("up", "down") and selectable:
			current = ctx.get("index")
			if current in selectable:
				pos = selectable.index(current)
				pos = (pos - 1 if key.name == "up" else pos + 1) % len(selectable)
			else:
				pos = 0
			ctx["index"] = selectable[pos]
		elif key.name == "home" and selectable:
			ctx["index"] = selectable[0]
		elif key.name == "end" and selectable:
			ctx["index"] = selectable[-1]
		elif key.name == "enter":
			index = ctx.get("index")
			if index is not None:
				self._activate_context_index(index)
		elif key.name in ("left", "right"):
			return
		else:
			self.close_context_menu()

	def _refresh_files_views(self):
		for win in list(self.windows):
			if getattr(win.app, "app_id", "") == "files":
				try:
					win.app.refresh()
				except Exception:
					pass

	def desktop_new_folder(self):
		path = self.vfs.unique_name("/", "New Folder")
		try:
			self.vfs.mkdir(path)
		except Exception as error:
			self.notify("New Folder", str(error) or "Could not create folder", fg=RED)
			return
		self._refresh_files_views()
		name = path.rsplit("/", 1)[-1]
		self.notify("New folder created", name)

	def desktop_new_note(self):
		path = self.vfs.unique_name("/Documents", "New Note", ".txt")
		try:
			self.vfs.write(path, "")
		except Exception as error:
			self.notify("New Note", str(error) or "Could not create note", fg=RED)
			return
		self._refresh_files_views()
		self.open_document(path)

	def _context_toggle_maximize(self, win):
		if win in self.windows:
			self.focus_window(win)
			self.toggle_maximize(win)

	def _context_minimize(self, win):
		if win in self.windows:
			self.minimize_window(win)

	def _context_snap(self, win, side):
		if win in self.windows:
			self.focus_window(win)
			self.snap_window(win, side)

	def _context_close(self, win):
		if win in self.windows:
			self.close_window(win)

	def _window_context_items(self, win):
		return [
			("Restore" if win.maximized else "Maximize", lambda w=win: self._context_toggle_maximize(w)),
			("Minimize", lambda w=win: self._context_minimize(w)),
			"-",
			("Snap Left", lambda w=win: self._context_snap(w, "left")),
			("Snap Right", lambda w=win: self._context_snap(w, "right")),
			"-",
			("Close", lambda w=win: self._context_close(w)),
		]

	def _open_context_for(self, mx, my, win):
		if my == self.height - 1:
			buttons, tray_x = self._taskbar_layout()
			for bwin, bx, bw in buttons:
				if bx <= mx < bx + bw:
					items = [
						("Restore", lambda w=bwin: self.focus_window(w)),
						("Minimize", lambda w=bwin: self._context_minimize(w)),
						"-",
						("Close", lambda w=bwin: self._context_close(w)),
					]
					return self.show_context_menu(mx, my - len(items) - 2, items)
			if mx >= tray_x:
				items = [
					("Notifications & Calendar", self.toggle_panel),
					("Clear notifications", self.clear_notifications),
					"-",
					("Settings", lambda: self.open_app("settings")),
				]
				return self.show_context_menu(mx, my - len(items) - 2, items)
			return self.show_context_menu(mx, my - 6, [
				("Open Start", self._open_menu_for_context),
				("Settings", lambda: self.open_app("settings")),
			])
		if win is not None:
			if my == win.y:
				self.focus_window(win)
			return self.show_context_menu(mx, my, self._window_context_items(win))
		index = self._icon_at(mx, my)
		if index is not None:
			self.active = None
			self.selected_icon = index
			app_id = self.registry[index].app_id
			items = [
				("Open", lambda a=app_id: self.open_app(a)),
				"-",
			]
			store = getattr(self, "store", None)
			is_store_app = False
			if store is not None and callable(getattr(store, "is_installed", None)):
				try:
					is_store_app = bool(store.is_installed(app_id))
				except Exception:
					is_store_app = False
			if is_store_app:
				items.append(("Uninstall", lambda a=app_id: self.uninstall_store_app(a)))
				items.append("-")
			items += [
				("New Folder", self.desktop_new_folder),
				("New Note", self.desktop_new_note),
				"-",
				("Settings", lambda: self.open_app("settings")),
			]
			return self.show_context_menu(mx, my, items)
		return self.show_context_menu(mx, my, [
			("New Folder", self.desktop_new_folder),
			("New Note", self.desktop_new_note),
			("Open Terminal", lambda: self.open_app("terminal")),
			"-",
			("Next Wallpaper", self._next_wallpaper),
			("Settings", lambda: self.open_app("settings")),
		])

	def _open_menu_for_context(self):
		self.menu_open = True
		self.menu_index = 0
		self.menu_scroll = 0
		self.menu_query = ""

	def _next_wallpaper(self):
		name = self.cycle_wallpaper(1)
		self.notify("Wallpaper changed", wallpaper_label(name))

	# ---------- keyboard input ----------

	def handle_input(self, event):
		"""Handle either a Key or a Mouse event; returns True if a redraw is useful."""
		if isinstance(event, Mouse):
			return self.handle_mouse(event)
		self.handle_key(event)
		return True

	def handle_key(self, key):
		self._last_icon_click = None
		self._last_title_click = None
		if self.locked:
			self.locked = False
			return

		if self._context is not None:
			self._handle_context_key(key)
			return

		if self.menu_open:
			self._handle_menu_key(key)
			return

		if key.name == "f7":
			self.toggle_panel()
			return
		if self.panel_open:
			if key.name == "esc":
				self.panel_open = False
			elif key.name == "left":
				self.calendar_offset -= 1
			elif key.name == "right":
				self.calendar_offset += 1
			elif key.name == "char" and key.char.lower() == "c":
				self.clear_notifications()
			elif key.name == "char" and key.char.lower() == "t":
				self.calendar_offset = 0
			return

		if key.name == "f1":
			self.menu_open = True
			self.menu_index = 0
			self.menu_scroll = 0
			self.menu_query = ""
			return
		if key.name == "ctrl+q":
			self.request_shutdown()
			return
		if key.name == "f6":
			self.cycle_windows()
			return

		if self.active is not None:
			if key.name in ("f4", "ctrl+w"):
				self.close_active()
			elif key.name == "f3":
				self.minimize_active()
			elif key.name == "f2":
				self.toggle_maximize()
			else:
				action = self.active.app.handle_key(key)
				if action == "close":
					self.close_active()
				elif action == "minimize":
					self.minimize_active()
				elif action == "maximize":
					self.toggle_maximize()
			return

		# Desktop icon navigation when no window is active.
		count = len(self.registry)
		if count == 0:
			return
		rows = max(1, (count + ICON_COLS - 1) // ICON_COLS)
		if key.name in ("up", "down", "left", "right"):
			col = self.selected_icon % ICON_COLS
			row = self.selected_icon // ICON_COLS
			if key.name == "left":
				col = (col - 1) % ICON_COLS
			elif key.name == "right":
				col = (col + 1) % ICON_COLS
			elif key.name == "up":
				row = max(0, row - 1)
			elif key.name == "down":
				row = min(rows - 1, row + 1)
			index = row * ICON_COLS + col
			if index >= count:
				index = count - 1
			self.selected_icon = index
			self._ensure_icon_visible()
		elif key.name == "enter":
			if self.selected_icon < count:
				self.open_app(self.registry[self.selected_icon].app_id)

	def _activate_menu_item(self, index):
		if not (0 <= index < len(self.menu_items)):
			self.menu_open = False
			self.menu_query = ""
			return
		kind, value, label, color = self.menu_items[index]
		self.menu_open = False
		self.menu_query = ""
		if kind == "app":
			self.open_app(value)
		elif value == "lock":
			self.request_logout()
		elif value == "restart":
			self.request_restart()
		elif value == "shutdown":
			self.request_shutdown()

	def _handle_menu_key(self, key):
		if key.name in ("esc", "f1"):
			if key.name == "esc" and self.menu_query:
				self._set_menu_query("")
			else:
				self.menu_open = False
				self.menu_query = ""
			return
		if key.name == "char":
			self._set_menu_query(self.menu_query + key.char)
			return
		if key.name == "backspace":
			if self.menu_query:
				self._set_menu_query(self.menu_query[:-1])
			return
		filtered = self._filtered_menu_indices()
		if not filtered:
			return
		if self.menu_index not in filtered:
			self.menu_index = filtered[0]
		position = filtered.index(self.menu_index)
		if key.name == "up":
			position = (position - 1) % len(filtered)
		elif key.name == "down":
			position = (position + 1) % len(filtered)
		elif key.name == "home":
			position = 0
		elif key.name == "end":
			position = len(filtered) - 1
		elif key.name == "enter":
			self._activate_menu_item(self.menu_index)
			return
		else:
			return
		self.menu_index = filtered[position]
		self._ensure_menu_visible()

	# ---------- mouse input ----------

	def _taskbar_start_rect(self):
		return (1, self.height - 1, len(START_LABEL), 1)

	def _format_clock(self, now=None):
		now = now or time.localtime()
		return time.strftime("%H:%M" if self.prefs.clock24 else "%I:%M %p", now)

	def _format_clock_title(self, now=None):
		now = now or time.localtime()
		return time.strftime("%a %b %d  %H:%M" if self.prefs.clock24 else "%a %b %d  %I:%M %p", now)

	def _tray_text(self):
		return " online  " + self._format_clock()

	def _taskbar_layout(self):
		w = self.width
		text = self._tray_text()
		unread = self.unread_count()
		badge = f"•{unread}" if unread > 0 else ""
		badge_w = (len(badge) + 1) if badge else 0
		tray_x = max(0, w - (badge_w + 2 + len(text) + 1))
		bx = 1 + len(START_LABEL) + 1
		limit = tray_x - 1
		buttons = []
		for win in self.windows:
			avail = limit - bx
			if avail < 7:
				break
			title = win.display_title
			bw = min(max(8, len(title) + 4), 15, avail)
			buttons.append((win, bx, bw))
			bx += bw + 1
		return buttons, tray_x

	def _start_menu_rect(self):
		menu_h = min(len(self.menu_items) + 6, MENU_MAX_H, max(8, self.height - 2))
		x = 1
		y = max(1, self.height - 1 - menu_h)
		return x, y, MENU_W, menu_h

	def _menu_item_at(self, mx, my):
		x, y, menu_w, menu_h = self._start_menu_rect()
		if not (x <= mx < x + menu_w and y <= my < y + menu_h):
			return None
		rows = self._menu_display_rows()
		visible = self._menu_visible_rows()
		self.menu_scroll = max(0, min(self.menu_scroll, self._menu_max_scroll()))
		for offset, item in enumerate(rows[self.menu_scroll:self.menu_scroll + visible]):
			if my == y + 3 + offset:
				return item
		return None

	def _icon_cell(self, index):
		col = index % ICON_COLS
		row = index // ICON_COLS
		return ICON_START_X + col * ICON_CELL_W, ICON_START_Y + row * ICON_CELL_H

	def _icon_draw_cell(self, index):
		col = index % ICON_COLS
		row = index // ICON_COLS - self.icon_scroll
		return ICON_START_X + col * ICON_CELL_W, ICON_START_Y + row * ICON_CELL_H

	def _icon_at(self, mx, my):
		first = self.icon_scroll * ICON_COLS
		last = min(len(self.registry), first + self._icon_visible_rows() * ICON_COLS)
		for index in range(first, last):
			cx, cy = self._icon_draw_cell(index)
			if cx <= mx < cx + ICON_CELL_W and cy <= my <= cy + 3:
				return index
		return None

	def _window_at(self, mx, my):
		for win in reversed(self.windows):
			if win.minimized:
				continue
			if win.x <= mx < win.x + win.w and win.y <= my < win.y + win.h:
				return win
		return None

	def _in_interior(self, win, mx, my):
		return (win.x + 1 <= mx <= win.x + win.w - 2
			and win.y + 1 <= my <= win.y + win.h - 2)

	def _resize_hit(self, win, mx, my):
		if win.maximized or win.w < 8 or win.h < 4:
			return False
		right = win.x + win.w - 1
		bottom = win.y + win.h - 1
		return (mx, my) in ((right, bottom), (right - 1, bottom), (right, bottom - 1))

	def _dispatch_mouse(self, win, mouse, focus=False):
		if focus:
			self.focus_window(win)
		handler = getattr(win.app, "handle_mouse", None)
		if not callable(handler):
			return None
		cw, ch = win.w - 2, win.h - 2
		if cw <= 0 or ch <= 0:
			return None
		lx = mouse.x - (win.x + 1)
		ly = mouse.y - (win.y + 1)
		try:
			result = handler(mouse, lx, ly, cw, ch)
		except Exception:
			return None
		if result == "close":
			self.close_window(win)
		elif result == "minimize":
			if win is self.active:
				self.minimize_active()
			else:
				win.minimized = True
		elif result == "maximize":
			self.toggle_maximize(win)
		return result

	def _title_press(self, win, mouse):
		mx, my = mouse.x, mouse.y
		x, w = win.x, win.w
		self._drag = None
		self._drag_origin = None
		self._snap_preview = None
		self._resize = None
		self._mouse_grab = None
		if w >= 18:
			if x + w - 4 <= mx <= x + w - 2:
				self.close_window(win)
				return
			if x + w - 6 <= mx <= x + w - 5:
				self.focus_window(win)
				self._last_title_click = None
				self.toggle_maximize(win)
				return
			if x + w - 8 <= mx <= x + w - 7:
				if self.active is not win:
					self.focus_window(win)
				self._last_title_click = None
				self.minimize_active()
				return
		now = time.monotonic()
		last = self._last_title_click
		self.focus_window(win)
		if last is not None and last[0] is win and now - last[1] <= 0.4:
			self._last_title_click = None
			self.toggle_maximize(win)
			return
		self._last_title_click = (win, now)
		self._begin_window_drag(win, mx, my)

	def _begin_window_drag(self, win, mx, my):
		"""Arm a click-hold-move drag for win from pointer cell (mx, my)."""
		self._drag = None
		self._drag_origin = None
		self._snap_preview = None
		if win.maximized or win not in self.windows or not self._in_window_chrome(win, mx, my):
			return False
		self._drag = (win, mx - win.x, my - win.y)
		self._drag_origin = (win.x, win.y)
		return True

	def _in_window_chrome(self, win, mx, my):
		return (win.x <= mx < win.x + win.w and win.y <= my < win.y + win.h)

	def _drag_window(self, mouse):
		if self._drag is None or mouse.button != "left":
			return False
		win, off_x, off_y = self._drag
		if win not in self.windows or win.maximized:
			return False
		# Actually dragging the window cancels any pending double-click.
		self._last_title_click = None
		nx = mouse.x - off_x
		ny = mouse.y - off_y
		nx = max(0, min(max(0, self.width - win.w), nx))
		ny = max(1, min(max(1, self.height - 1 - win.h), ny))
		inside = -1 <= mouse.x <= self.width and -1 <= mouse.y <= self.height
		side = None
		if inside:
			if mouse.x <= 0:
				side = "left"
			elif mouse.x >= self.width - 1:
				side = "right"
			elif mouse.y <= 0:
				side = "max"
		old_side = self._snap_preview
		self._snap_preview = side
		if (nx, ny) != (win.x, win.y):
			win.x, win.y = nx, ny
			return True
		return side != old_side

	def _resize_window(self, mouse):
		if self._resize is None or mouse.button != "left":
			return False
		win, start_w, start_h, origin_x, origin_y = self._resize
		if win not in self.windows:
			self._resize = None
			return False
		min_w, min_h = getattr(win.app, "min_size", (24, 8))
		max_w = max(min_w, self.width - win.x)
		max_h = max(min_h, self.height - 1 - win.y)
		# Keep the bottom and right borders on screen: the window must not
		# overlap the taskbar row (height - 1).
		new_w = start_w + (mouse.x - origin_x)
		new_h = start_h + (mouse.y - origin_y)
		new_w = max(min_w, min(max_w, new_w))
		new_h = max(min_h, min(max_h, new_h))
		if (new_w, new_h) != (win.w, win.h):
			win.w, win.h = new_w, new_h
			return True
		return False

	def _mouse_move(self, mouse):
		if self._context is not None:
			item = self._context_item_at(mouse.x, mouse.y)
			if item is not None and item != self._context.get("index"):
				self._context["index"] = item
				return True
			return False
		if self.menu_open:
			item = self._menu_item_at(mouse.x, mouse.y)
			if item is not None and item != self.menu_index:
				self.menu_index = item
				return True
			return False
		win = self._window_at(mouse.x, mouse.y)
		if win is not None and win is self.active and self._in_interior(win, mouse.x, mouse.y):
			return bool(self._dispatch_mouse(win, mouse))
		return False

	def _mouse_wheel(self, mouse):
		if self.menu_open:
			if not in_rect(mouse.x, mouse.y, self._start_menu_rect()):
				return False
			if mouse.button == "up":
				delta = -MENU_WHEEL_STEP
			elif mouse.button == "down":
				delta = MENU_WHEEL_STEP
			else:
				return False
			if not self._scroll_menu(delta):
				return False
			return True
		win = self._window_at(mouse.x, mouse.y)
		if win is None or not self._in_interior(win, mouse.x, mouse.y):
			return False
		result = self._dispatch_mouse(win, mouse)
		return bool(result)

	def handle_mouse(self, mouse):
		kind = mouse.kind
		if self.locked:
			if kind == "press" and mouse.button == "left":
				self.locked = False
				return True
			return False
		if kind == "drag":
			if self._drag is not None and mouse.button == "left":
				return self._drag_window(mouse)
			if self._resize is not None and mouse.button == "left":
				return self._resize_window(mouse)
			if self._context is not None or self.menu_open or self.panel_open:
				return False
			win = self._mouse_grab or self._window_at(mouse.x, mouse.y)
			if win is not None and win is self.active and win in self.windows:
				return bool(self._dispatch_mouse(win, mouse))
			return False
		if kind == "release":
			changed = False
			if self._drag is not None:
				side = self._snap_preview
				win = self._drag[0]
				self._drag = None
				self._drag_origin = None
				self._snap_preview = None
				if side and win in self.windows:
					self.snap_window(win, side)
					changed = True
			if self._resize is not None:
				self._resize = None
			if self._mouse_grab is not None:
				win = self._mouse_grab
				self._mouse_grab = None
				if win in self.windows and self._dispatch_mouse(win, mouse):
					changed = True
			return changed
		if kind == "move":
			return self._mouse_move(mouse)
		if kind == "wheel":
			return self._mouse_wheel(mouse)
		if kind != "press":
			return False

		mx, my = mouse.x, mouse.y
		self._mouse_grab = None
		if self.menu_open and mouse.button != "left":
			self.menu_open = False
			self.menu_query = ""
			return True

		if mouse.button == "right":
			if self._context is not None:
				self.close_context_menu()
				return True
			if self.panel_open:
				self.panel_open = False
				return True
			win = self._window_at(mx, my)
			if win is not None and my != self.height - 1 and self._in_interior(win, mx, my):
				self.focus_window(win)
				self._dispatch_mouse(win, mouse)
				return True
			self._open_context_for(mx, my, win)
			return True

		if mouse.button != "left":
			if self._context is not None:
				self.close_context_menu()
				return True
			if self.panel_open:
				self.panel_open = False
				return True
			if self.menu_open:
				self.menu_open = False
				self.menu_query = ""
				return True
			win = self._window_at(mx, my)
			if win is not None and self._in_interior(win, mx, my):
				self.focus_window(win)
				self._dispatch_mouse(win, mouse)
				return True
			return False

		if self._context is not None:
			index = self._context_item_at(mx, my)
			if index is not None:
				self._activate_context_index(index)
			else:
				self.close_context_menu()
			return True

		if self.menu_open:
			if in_rect(mx, my, self._taskbar_start_rect()):
				self.menu_open = False
				self.menu_query = ""
				return True
			item = self._menu_item_at(mx, my)
			if item is not None:
				self.menu_index = item
				self._activate_menu_item(item)
				return True
			self.menu_open = False
			self.menu_query = ""
			return True

		if self.panel_open:
			_, tray_x = self._taskbar_layout()
			if my == self.height - 1 and mx >= tray_x:
				self.panel_open = False
				return True
			if in_rect(mx, my, self._panel_rect()):
				self._panel_click(mx, my)
				return True
			self.panel_open = False
			return True

		if my == self.height - 1:
			if in_rect(mx, my, self._taskbar_start_rect()):
				self.menu_open = True
				self.menu_index = 0
				self.menu_scroll = 0
				self.menu_query = ""
				self.panel_open = False
				return True
			buttons, tray_x = self._taskbar_layout()
			if mx >= tray_x:
				self.toggle_panel()
				return True
			for win, bx, bw in buttons:
				if bx <= mx < bx + bw:
					if win is self.active and not win.minimized:
						self.minimize_active()
					else:
						self.focus_window(win)
					return True
			return False

		win = self._window_at(mx, my)
		if win is not None:
			if my == win.y:
				self._title_press(win, mouse)
				return True
			if self._in_interior(win, mx, my):
				self.focus_window(win)
				self._mouse_grab = win
				result = self._dispatch_mouse(win, mouse)
				# Click-and-hold anywhere the app did not claim (blank page
				# text, margins, empty rows) also grabs and moves the window.
				if not result:
					self._begin_window_drag(win, mx, my)
				return True
			self.focus_window(win)
			self._last_title_click = None
			if self._resize_hit(win, mx, my):
				self._resize = (win, win.w, win.h, mx, my)
				self._drag = None
				self._drag_origin = None
				self._snap_preview = None
			else:
				# The outer frame works as a grab handle too.
				self._begin_window_drag(win, mx, my)
			return True

		index = self._icon_at(mx, my)
		if index is not None:
			self.active = None
			now = time.monotonic()
			last = self._last_icon_click
			self.selected_icon = index
			if last is not None and last[0] == index and now - last[1] <= DOUBLE_CLICK_TIME:
				self._last_icon_click = None
				self.open_app(self.registry[index].app_id)
			else:
				self._last_icon_click = (index, now)
			return True

		self._last_icon_click = None
		if self.active is not None:
			self.active = None
			return True
		return False

	def _panel_click(self, mx, my):
		for hx, hy, hw, hh, action in getattr(self, "_panel_hits", []):
			if hx <= mx < hx + hw and hy <= my < hy + hh:
				if action == "prev":
					self.calendar_offset -= 1
				elif action == "next":
					self.calendar_offset += 1
				elif action == "clear":
					self.clear_notifications()
				elif action == "today":
					self.calendar_offset = 0
				return True
		return False

	# ---------- rendering ----------

	def render(self):
		w, h = self._current_size()
		self.width, self.height = w, h
		canvas = Canvas(w, h)
		if self.locked:
			draw_lock_screen(
				canvas, self.settings.version,
				accent=self.accent, username=self.prefs.username,
				clock24=self.prefs.clock24, wallpaper=self.prefs.wallpaper,
			)
			return canvas
		if w < 72 or h < 22:
			self._draw_too_small(canvas)
			return canvas
		self._layout_windows()
		self._paint_wallpaper(canvas)
		self._draw_icons(canvas)
		if self.active is None and not self.menu_open and not self.panel_open and self._context is None:
			if self.prefs.show_desktop_hint:
				self._draw_desktop_hint(canvas)
		for win in self.windows:
			if not win.minimized:
				self._draw_window(canvas, win, win is self.active)
		self._draw_snap_preview(canvas)
		self._draw_context_menu(canvas)
		self._draw_top_bar(canvas)
		self._draw_taskbar(canvas)
		if self.menu_open:
			self._draw_start_menu(canvas)
		if self.panel_open:
			self._draw_panel(canvas)
		self._draw_toast(canvas)
		return canvas

	def _paint_wallpaper(self, canvas):
		key = (canvas.w, canvas.h, self.settings.version, self.prefs.wallpaper, self.accent)
		if self._wallpaper_key != key or self._wallpaper_rows is None:
			surface = Canvas(canvas.w, canvas.h)
			draw_wallpaper(
				surface, 1, canvas.h - 2, self.settings.version,
				style=self.prefs.wallpaper, accent=self.accent,
			)
			self._wallpaper_rows = surface.snapshot_rows(1, canvas.h - 1)
			self._wallpaper_key = key
		canvas.paste_rows(1, self._wallpaper_rows)

	def _draw_too_small(self, canvas):
		w, h = canvas.w, canvas.h
		canvas.fill(0, 0, w, h, " ", fg=MUTED, bg=rgb(7, 11, 24))
		lines = [
			("BoomerOS", self.accent, True),
			(f"Terminal is too small ({w} x {h})", WHITE, True),
			("Resize the window to at least 72 x 22", MUTED, False),
			("Ctrl+Q quits BoomerOS", DIM, False),
		]
		top = max(0, (h - len(lines)) // 2)
		for i, (text, fg, bold) in enumerate(lines):
			y = top + i
			if 0 <= y < h:
				canvas.text(max(0, (w - len(text)) // 2), y, text, fg=fg, bg=rgb(7, 11, 24), bold=bold)

	def _draw_icons(self, canvas):
		first = self.icon_scroll * ICON_COLS
		last = min(len(self.registry), first + self._icon_visible_rows() * ICON_COLS)
		for index in range(first, last):
			cls = self.registry[index]
			cell_x, cell_y = self._icon_draw_cell(index)
			selected = index == self.selected_icon and self.active is None
			color = cls.color or self.accent
			tile_bg = color if selected else mix(color, DARK, 0.55)
			tile_fg = BLACK if selected else WHITE
			tile_x = cell_x + (ICON_CELL_W - 5) // 2
			canvas.fill(tile_x, cell_y, 5, 3, " ", fg=tile_fg, bg=tile_bg)
			for r in range(3):
				line = cls.icon[r] if r < len(cls.icon) else ""
				line = line[:3]
				if line:
					lx = tile_x + (5 - len(line)) // 2
					canvas.text(lx, cell_y + r, line, fg=tile_fg, bg=tile_bg, bold=True)
			label = cls.title
			label_y = cell_y + 3
			label_x = cell_x + max(0, (ICON_CELL_W - len(label)) // 2)
			if selected:
				canvas.fill(cell_x + 1, label_y, ICON_CELL_W - 2, 1, " ", bg=self.accent)
				canvas.text(label_x, label_y, label[: ICON_CELL_W - 2], fg=BLACK, bg=self.accent, bold=True)
			else:
				canvas.text(label_x, label_y, label[: ICON_CELL_W - 1], fg=WHITE, bold=True)
		if self._icon_max_scroll() > 0:
			arrow_x = min(self.width - 2, ICON_START_X + ICON_COLS * ICON_CELL_W - 1)
			if self.icon_scroll > 0:
				canvas.text(arrow_x, 1, "▲", fg=self.accent, bold=True)
			if self.icon_scroll < self._icon_max_scroll():
				canvas.text(arrow_x, max(1, self.height - 4), "▼", fg=self.accent, bold=True)

	def _draw_desktop_hint(self, canvas):
		hint = " F1 Start  ·  Click/double-click icons  ·  F6 Windows  ·  Ctrl+Q Quit "
		w = canvas.w
		x = max(0, (w - len(hint)) // 2)
		y = canvas.h - 2
		shown = hint[: w - x] if x + len(hint) > w else hint
		canvas.fill(x, y, len(shown), 1, " ", bg=TASKBAR_BG)
		canvas.text(x, y, shown, fg=MUTED, bg=TASKBAR_BG)

	def _draw_top_bar(self, canvas):
		w = canvas.w
		version = self.settings.version
		canvas.fill(0, 0, w, 1, " ", bg=TOP_BG)
		canvas.text(1, 0, "◆", fg=self.accent, bg=TOP_BG, bold=True)
		canvas.text(3, 0, "BoomerOS", fg=WHITE, bg=TOP_BG, bold=True)
		left_end = 3 + len("BoomerOS")
		canvas.text(left_end + 1, 0, version, fg=self.accent, bg=TOP_BG)
		now = time.localtime()
		right = self._format_clock_title(now)
		right_x = max(0, w - len(right) - 2)
		canvas.text(right_x, 0, right, fg=TEXT, bg=TOP_BG)
		center = "F1 Start  ·  F6 Switch  ·  F3 Minimize  ·  F4 Close"
		avail_start = left_end + 1 + len(version) + 2
		avail = right_x - avail_start - 1
		if avail >= len(center):
			cx = avail_start + max(0, (avail - len(center)) // 2)
			canvas.text(cx, 0, center, fg=mix(TOP_BG, WHITE, 0.55), bg=TOP_BG)

	def _draw_taskbar(self, canvas):
		w, h = canvas.w, canvas.h
		y = h - 1
		canvas.fill(0, y, w, 1, " ", bg=TASKBAR_BG)
		start_bg = self.accent if self.menu_open else mix(TASKBAR_BG, self.accent, 0.22)
		start_fg = BLACK if self.menu_open else self.accent
		canvas.text(1, y, START_LABEL, fg=start_fg, bg=start_bg, bold=True)

		buttons, tray_x = self._taskbar_layout()
		text = self._tray_text()
		unread = self.unread_count()
		badge = f"•{unread}" if unread > 0 else ""
		if badge:
			canvas.text(tray_x, y, badge, fg=self.accent, bg=TASKBAR_BG, bold=True)
			dot_x = tray_x + len(badge) + 1
		else:
			dot_x = tray_x
		canvas.text(dot_x, y, "●", fg=GREEN, bg=TASKBAR_BG, bold=True)
		canvas.text(dot_x + 2, y, text, fg=MUTED, bg=TASKBAR_BG)

		for win, bx, bw in buttons:
			title = win.display_title
			label = fit_pad(title, bw - 2, "center")
			if win is self.active:
				bg, fg, bold = self.accent, BLACK, True
			elif win.minimized:
				bg, fg, bold = rgb(15, 23, 38), MUTED, False
			else:
				bg, fg, bold = TASKBAR_BTN, TEXT, False
			canvas.text(bx, y, " " + label + " ", fg=fg, bg=bg, bold=bold)

	def _draw_frame(self, canvas, x, y, w, h, border, bg):
		if w < 2 or h < 2:
			return
		canvas.fill(x, y, w, h, " ", fg=TEXT, bg=bg)
		canvas.text(x + 1, y, "─" * (w - 2), fg=border, bg=bg)
		canvas.text(x + 1, y + h - 1, "─" * (w - 2), fg=border, bg=bg)
		canvas.put(x, y, "╭", fg=border, bg=bg)
		canvas.put(x + w - 1, y, "╮", fg=border, bg=bg)
		canvas.put(x, y + h - 1, "╰", fg=border, bg=bg)
		canvas.put(x + w - 1, y + h - 1, "╯", fg=border, bg=bg)
		for ry in range(y + 1, y + h - 1):
			canvas.put(x, ry, "│", fg=border, bg=bg)
			canvas.put(x + w - 1, ry, "│", fg=border, bg=bg)

	def _draw_start_menu(self, canvas):
		items = self.menu_items
		menu_w = MENU_W
		inner_w = menu_w - 2
		x, y, _, menu_h = self._start_menu_rect()
		if x + menu_w > canvas.w or y < 1:
			return
		# shadow
		canvas.fill(x + 1, y + 1, min(menu_w, canvas.w - x - 1), min(menu_h, canvas.h - y - 1), " ", fg=SHADOW_BG, bg=SHADOW_BG)
		self._draw_frame(canvas, x, y, menu_w, menu_h, self.accent, MENU_BG)
		# header
		header_y = y + 1
		canvas.fill(x + 1, header_y, inner_w, 1, " ", bg=PANEL_HI)
		canvas.text(x + 2, header_y, fit_pad(f"◆ BoomerOS {self.settings.version}", inner_w - 1, "left"), fg=self.accent, bg=PANEL_HI, bold=True)
		# divider
		divider = mix(MENU_BG, WHITE, 0.18)
		canvas.fill(x + 1, y + 2, inner_w, 1, "─", fg=divider, bg=MENU_BG)
		self.menu_scroll = max(0, min(self.menu_scroll, self._menu_max_scroll()))
		rows = self._menu_display_rows()
		visible = self._menu_visible_rows()
		row = y + 3
		if not rows:
			canvas.text(x + 2, row, fit_pad("No matching apps", inner_w - 2, "center"), fg=MUTED, bg=MENU_BG)
		for item in rows[self.menu_scroll:self.menu_scroll + visible]:
			if item is None:
				canvas.fill(x + 1, row, inner_w, 1, "─", fg=divider, bg=MENU_BG)
				row += 1
				continue
			kind, value, label, color = items[item]
			selected = item == self.menu_index
			bg = self.accent if selected else MENU_BG
			fg = BLACK if selected else TEXT
			if selected:
				canvas.fill(x + 1, row, inner_w, 1, " ", bg=bg)
			bullet_fg = BLACK if selected else color
			canvas.text(x + 3, row, "■", fg=bullet_fg, bg=bg)
			canvas.text(x + 5, row, fit_pad(label, inner_w - 12, "left"), fg=fg, bg=bg, bold=selected)
			if selected:
				canvas.text(x + menu_w - 8, row, "Enter", fg=BLACK, bg=bg, bold=True)
			row += 1
		# footer
		footer_y = y + menu_h - 2
		canvas.fill(x + 1, footer_y, inner_w, 1, " ", bg=MENU_BG)
		if self.menu_query:
			canvas.text(x + 2, footer_y, fit_pad(" Find: " + self.menu_query + "█", inner_w - 2, "left"), fg=self.accent, bg=MENU_BG, bold=True)
		elif self._menu_max_scroll() > 0:
			up = "▲" if self.menu_scroll > 0 else " "
			down = "▼" if self.menu_scroll < self._menu_max_scroll() else " "
			footer = f"{up}{down} Up/Down Wheel Type Esc"
			canvas.text(x + 2, footer_y, fit_pad(footer, inner_w - 2, "center"), fg=MUTED, bg=MENU_BG)
		else:
			footer = "Up/Down/Click  Type  Esc"
			canvas.text(x + 2, footer_y, fit_pad(footer, inner_w - 2, "center"), fg=MUTED, bg=MENU_BG)

	def _draw_window(self, canvas, win, active):
		x, y, w, h = win.x, win.y, win.w, win.h
		if w < 6 or h < 3:
			return
		# drop shadow
		canvas.fill(x + 1, y + 1, w, h, " ", fg=SHADOW_BG, bg=SHADOW_BG)
		border_fg = self.accent if active else INACTIVE_BORDER
		title_bg = self.accent if active else PANEL_HI
		title_fg = BLACK if active else MUTED

		# interior
		canvas.fill(x + 1, y + 1, w - 2, h - 2, " ", fg=TEXT, bg=DARK)
		# top bar
		canvas.fill(x, y, w, 1, " ", fg=title_fg, bg=title_bg)
		canvas.put(x, y, "╭", fg=border_fg, bg=title_bg)
		canvas.put(x + w - 1, y, "╮", fg=border_fg, bg=title_bg)
		buttons_w = 0
		if w >= 18:
			buttons_w = 9
			close_bg = CLOSE_BG if active else CLOSE_BG_IDLE
			canvas.put(x + w - 8, y, "─", fg=title_fg, bg=title_bg, bold=True)
			canvas.put(x + w - 7, y, " ", fg=title_fg, bg=title_bg)
			canvas.put(x + w - 6, y, "□", fg=title_fg, bg=title_bg, bold=True)
			canvas.put(x + w - 5, y, " ", fg=title_fg, bg=title_bg)
			canvas.fill(x + w - 4, y, 3, 1, " ", bg=close_bg)
			canvas.put(x + w - 3, y, "✕", fg=WHITE if active else MUTED, bg=close_bg, bold=True)
		title = win.display_title
		avail = max(0, w - 4 - buttons_w)
		if avail > 0:
			canvas.text(x + 2, y, fit_pad(title, avail, "left"), fg=title_fg, bg=title_bg, bold=True)

		# sides and bottom
		for ry in range(y + 1, y + h - 1):
			if 0 <= ry < canvas.h:
				canvas.put(x, ry, "│", fg=border_fg, bg=FRAME_BG)
				canvas.put(x + w - 1, ry, "│", fg=border_fg, bg=FRAME_BG)
		bottom_y = y + h - 1
		if 0 <= bottom_y < canvas.h:
			canvas.fill(x, bottom_y, w, 1, "─", fg=border_fg, bg=FRAME_BG)
			canvas.put(x, bottom_y, "╰", fg=border_fg, bg=FRAME_BG)
			canvas.put(x + w - 1, bottom_y, "◢", fg=border_fg, bg=FRAME_BG, bold=active)

		# app content
		cw, ch = w - 2, h - 2
		if cw > 0 and ch > 0:
			win.app.render(canvas, x + 1, y + 1, cw, ch, active)

	def _draw_snap_preview(self, canvas):
		side = self._snap_preview
		if not side:
			return
		if side == "left":
			rx, ry, rw, rh = 0, 1, max(20, canvas.w // 2), canvas.h - 2
			label = "◀ Snap Left"
		elif side == "right":
			half = max(20, canvas.w // 2)
			rx, ry, rw, rh = canvas.w - half, 1, half, canvas.h - 2
			label = "Snap Right ▶"
		else:
			rx, ry, rw, rh = 0, 1, canvas.w, canvas.h - 2
			label = "▲ Maximize"
		if rw < 4 or rh < 3:
			return
		border = self.accent
		bg = mix(DARK, border, 0.16)
		canvas.fill(rx + 1, ry + 1, rw - 2, rh - 2, " ", bg=bg)
		canvas.text(rx + 1, ry, "─" * (rw - 2), fg=border, bg=bg, bold=True)
		canvas.text(rx + 1, ry + rh - 1, "─" * (rw - 2), fg=border, bg=bg, bold=True)
		for yy in range(ry + 1, ry + rh - 1):
			canvas.put(rx, yy, "│", fg=border, bg=bg, bold=True)
			canvas.put(rx + rw - 1, yy, "│", fg=border, bg=bg, bold=True)
		canvas.put(rx, ry, "╭", fg=border, bg=bg, bold=True)
		canvas.put(rx + rw - 1, ry, "╮", fg=border, bg=bg, bold=True)
		canvas.put(rx, ry + rh - 1, "╰", fg=border, bg=bg, bold=True)
		canvas.put(rx + rw - 1, ry + rh - 1, "╯", fg=border, bg=bg, bold=True)
		lx = rx + max(1, (rw - len(label)) // 2)
		canvas.text(lx, ry + 1, label, fg=border, bg=bg, bold=True)

	def _draw_context_menu(self, canvas):
		ctx = self._context
		if not ctx:
			return
		x, y, w, h = ctx["x"], ctx["y"], ctx["w"], ctx["h"]
		if x + w > canvas.w or y + h > canvas.h:
			return
		canvas.fill(x + 1, y + 1, w, h, " ", fg=SHADOW_BG, bg=SHADOW_BG)
		self._draw_frame(canvas, x, y, w, h, self.accent, MENU_BG)
		divider = mix(MENU_BG, WHITE, 0.18)
		for i, (label, _callback) in enumerate(ctx["items"]):
			row = y + 1 + i
			if label == "-":
				canvas.fill(x + 1, row, w - 2, 1, "─", fg=divider, bg=MENU_BG)
				canvas.put(x, row, "├", fg=self.accent, bg=MENU_BG)
				canvas.put(x + w - 1, row, "┤", fg=self.accent, bg=MENU_BG)
				continue
			selected = i == ctx.get("index")
			bg = self.accent if selected else MENU_BG
			fg = BLACK if selected else TEXT
			if selected:
				canvas.fill(x + 1, row, w - 2, 1, " ", bg=bg)
			canvas.text(x + 2, row, fit_pad(label, w - 4, "left"), fg=fg, bg=bg, bold=selected)

	def _draw_panel(self, canvas):
		self._panel_hits = []
		x, y, w, h = self._panel_rect()
		if x + w > canvas.w:
			w = canvas.w - x
		if w < 20 or h < 8:
			return
		canvas.fill(x + 1, y + 1, w, h, " ", fg=SHADOW_BG, bg=SHADOW_BG)
		self._draw_frame(canvas, x, y, w, h, self.accent, MENU_BG)
		inner_w = w - 2
		divider = mix(MENU_BG, WHITE, 0.18)

		# The calendar block is fixed at 9 rows: divider, month, weekdays and
		# six possible week rows. The notification list gets the space above.
		cal_h = 9
		cal_top = y + h - 1 - cal_h
		notif_top = y + 1
		notif_bottom = cal_top
		count = len(self.notifications)
		canvas.text(x + 2, notif_top, fit_pad(f"Notifications ({count})", inner_w - 10, "left"), fg=self.accent, bg=MENU_BG, bold=True)
		clear_label = "c Clear"
		canvas.text(x + w - 2 - len(clear_label), notif_top, clear_label, fg=RED if count else DIM, bg=MENU_BG, bold=bool(count))
		if count:
			self._panel_hits.append((x + w - 2 - len(clear_label), notif_top, len(clear_label), 1, "clear"))
		if notif_top + 1 < cal_top:
			canvas.fill(x + 1, notif_top + 1, inner_w, 1, "─", fg=divider, bg=MENU_BG)

		list_y = notif_top + 2
		list_end = notif_bottom
		if list_y >= list_end:
			pass
		elif not self.notifications:
			canvas.text(x + 2, list_y, fit_pad("No notifications", inner_w - 4, "center"), fg=MUTED, bg=MENU_BG)
		else:
			row = list_y
			for item in reversed(self.notifications[-10:]):
				if row + 2 > list_end:
					break
				fg = item.get("fg") or self.accent
				stamp = time.strftime("%H:%M", time.localtime(item.get("time", time.time())))
				canvas.fill(x + 2, row, inner_w - 4, 1, " ", bg=MENU_BG)
				title_room = max(1, inner_w - 9 - len(stamp))
				canvas.text(x + 2, row, fit(item.get("title", ""), title_room), fg=fg, bg=MENU_BG, bold=True)
				canvas.text(x + w - 2 - len(stamp), row, stamp, fg=MUTED, bg=MENU_BG)
				body = item.get("body", "")
				if body:
					canvas.text(x + 4, row + 1, fit(body, inner_w - 6), fg=MUTED, bg=MENU_BG)
				row += 2

		# Calendar
		canvas.fill(x + 1, cal_top, inner_w, 1, "─", fg=divider, bg=MENU_BG)
		now = time.localtime()
		total = now.tm_year * 12 + (now.tm_mon - 1) + self.calendar_offset
		cal_year, cal_month0 = divmod(total, 12)
		cal_month = cal_month0 + 1
		month_title = f"{calendar.month_name[cal_month]} {cal_year}"
		month_row = cal_top + 1
		canvas.text(x + 2, month_row, "<", fg=self.accent, bg=MENU_BG, bold=True)
		canvas.text(x + 4, month_row, ">", fg=self.accent, bg=MENU_BG, bold=True)
		self._panel_hits.append((x + 2, month_row, 1, 1, "prev"))
		self._panel_hits.append((x + 4, month_row, 1, 1, "next"))
		# Leave room for the navigation arrows on the left and the hint on the right.
		hint = "←/→ Month  t Today"
		show_hint = inner_w >= 34 and len(month_title) + len(hint) + 10 <= inner_w
		hint_x = x + w - 2 - len(hint) if show_hint else None
		title_span_start = x + 6
		title_span_end = (hint_x - 1) if show_hint else (x + w - 2)
		title_span = max(1, title_span_end - title_span_start)
		title_x = title_span_start + max(0, (title_span - len(month_title)) // 2)
		title = fit(month_title, title_span)
		canvas.text(title_x, month_row, title, fg=TEXT, bg=MENU_BG, bold=True)
		if show_hint:
			canvas.text(hint_x, month_row, hint, fg=DIM, bg=MENU_BG)
			today_offset = hint.rfind("t Today")
			self._panel_hits.append((hint_x + today_offset, month_row, len("t Today"), 1, "today"))
		week_row = month_row + 1
		head = "Mo Tu We Th Fr Sa Su"
		grid_x = x + 2 + max(0, (inner_w - 2 - len(head)) // 2)
		canvas.text(grid_x, week_row, head, fg=MUTED, bg=MENU_BG)
		weeks = calendar.Calendar(firstweekday=0).monthdayscalendar(cal_year, cal_month)
		weeks = (weeks + [[0] * 7] * 6)[:6]
		row = week_row + 1
		for week in weeks:
			for col, day in enumerate(week):
				if day == 0:
					continue
				cx = grid_x + col * 3
				cy = row
				is_today = self.calendar_offset == 0 and day == now.tm_mday
				if is_today:
					canvas.fill(cx - 1, cy, 2, 1, " ", bg=self.accent)
					canvas.text(cx, cy, f"{day:2d}", fg=BLACK, bg=self.accent, bold=True)
				elif col >= 5:
					canvas.text(cx, cy, f"{day:2d}", fg=DIM, bg=MENU_BG)
				else:
					canvas.text(cx, cy, f"{day:2d}", fg=TEXT, bg=MENU_BG)
			row += 1

	def _draw_toast(self, canvas):
		rect = self._toast_rect()
		if not rect:
			return
		x, y, w, h, lines = rect
		if x + w > canvas.w or y + h > canvas.h:
			return
		fg = self.toast.get("fg") or self.accent
		canvas.fill(x + 1, y + 1, w, h, " ", fg=SHADOW_BG, bg=SHADOW_BG)
		self._draw_frame(canvas, x, y, w, h, fg, MENU_BG)
		inner_w = w - 4
		canvas.text(x + 2, y + 1, fit(self.toast.get("title", ""), inner_w), fg=fg, bg=MENU_BG, bold=True)
		for i, line in enumerate(lines):
			canvas.text(x + 2, y + 2 + i, fit(line, inner_w), fg=MUTED, bg=MENU_BG)

	# ---------- main loop ----------

	def _tick_interval(self):
		interval = None
		for win in self.windows:
			if win.minimized:
				continue
			getter = getattr(win.app, "tick_interval", None)
			if not callable(getter):
				continue
			try:
				value = getter()
			except Exception:
				value = None
			if value is not None and value > 0:
				interval = value if interval is None else min(interval, float(value))
		return interval

	def _tick_apps(self, now=None):
		"""Run due background ticks for visible apps; returns True if any changed."""
		now = time.monotonic() if now is None else now
		changed = False
		for win in list(self.windows):
			if win.minimized or win not in self.windows:
				continue
			getter = getattr(win.app, "tick_interval", None)
			if not callable(getter):
				continue
			try:
				interval = getter()
			except Exception:
				interval = None
			if interval is None:
				continue
			try:
				interval = float(interval)
			except (TypeError, ValueError):
				continue
			if interval <= 0:
				continue
			last = getattr(win, "_last_tick", None)
			if last is None or now - last >= interval:
				win._last_tick = now
				tick = getattr(win.app, "tick", None)
				if callable(tick):
					try:
						if tick():
							changed = True
					except Exception:
						pass
		return changed

	def _run_boot(self):
		start = time.monotonic()
		while True:
			elapsed = time.monotonic() - start
			progress = min(1.0, elapsed / 0.9)
			w, h = self._current_size()
			canvas = Canvas(w, h)
			draw_boot_screen(canvas, progress, self.settings.version, accent=self.accent)
			self.terminal.draw(canvas)
			if elapsed > 0.12:
				key = self.terminal.read_key(0.01)
				if key is not None:
					break
			if progress >= 1.0:
				break
			time.sleep(0.01)
		time.sleep(0.2)

	def run(self):
		self.terminal.enter()
		try:
			self._run_boot()
			self.start_time = time.monotonic()
			self.running = True
			self.exit_action = "shutdown"
			last_minute = time.strftime("%H:%M")
			last_size = None
			last_toast = False
			last_tick = time.monotonic()
			dirty = True
			while self.running:
				tick = self._tick_interval()
				timeout = 0.25 if tick is None else min(0.25, tick)
				event = self.terminal.read_key(timeout)
				if event is None:
					now = time.monotonic()
					size = self._current_size()
					minute = time.strftime("%H:%M")
					toast_now = self.toast_active()
					periodic = minute != last_minute or size != last_size or toast_now != last_toast
					if self._tick_apps(now):
						periodic = True
					if tick is not None and now - last_tick >= tick:
						periodic = True
					if dirty or periodic:
						self.terminal.draw(self.render())
						last_minute = minute
						last_size = size
						last_toast = self.toast_active()
						last_tick = now
						dirty = False
					continue
				batch = [event]
				while len(batch) < 256:
					more = self.terminal.read_key(0)
					if more is None:
						break
					batch.append(more)
				changed = False
				for ev in batch:
					if isinstance(ev, Mouse):
						if self.handle_mouse(ev):
							changed = True
					else:
						self.handle_key(ev)
						changed = True
					if not self.running:
						break
				if self._tick_apps():
					changed = True
				if changed:
					now = time.monotonic()
					self.terminal.draw(self.render())
					last_minute = time.strftime("%H:%M")
					last_size = self._current_size()
					last_toast = self.toast_active()
					last_tick = now
					dirty = False
		finally:
			self.terminal.leave()

		if self.exit_action == "shutdown":
			from .ui import clear
			clear()
			print("Shutting down BoomerOS...")
			time.sleep(0.7)
			clear()
			print("BoomerOS stopped")
		return self.exit_action
