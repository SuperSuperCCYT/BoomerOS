import time

from .apps import ALIASES, APPS, apps_for_desktop
from .appstore import StoreClient
from .desktop_art import draw_boot_screen, draw_lock_screen, draw_wallpaper
from .terminal import (
	ACCENT, BLACK, DARK, DIM, GREEN, MUTED, PANEL_HI, PURPLE, RED, TEXT, WHITE,
	YELLOW, Canvas, Mouse, Terminal, mix, rgb,
)
from .updater import Updater
from .vfs import VFS, default_storage

TOP_BG = rgb(11, 18, 34)
TASKBAR_BG = rgb(9, 15, 28)
TASKBAR_BTN = rgb(22, 34, 56)
MENU_BG = rgb(13, 21, 38)
SHADOW_BG = rgb(4, 7, 15)
FRAME_BG = rgb(8, 13, 23)
INACTIVE_BORDER = rgb(74, 92, 116)
CLOSE_BG = rgb(178, 52, 64)
CLOSE_BG_IDLE = rgb(92, 44, 54)

ICON_COLS = 3
ICON_CELL_W = 13
ICON_CELL_H = 5
ICON_START_X = 2
ICON_START_Y = 2
MENU_W = 30
MENU_MAX_H = 16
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
	def __init__(self, settings, terminal=None, vfs=None, registry=None, size=None, store=None, store_state_path=None):
		self.settings = settings
		self.terminal = terminal or Terminal()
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
		self.locked = False
		self.running = True
		self.exit_action = "shutdown"
		self.start_time = time.monotonic()
		self._cascade = 0
		self._drag = None
		self._last_icon_click = None
		self._last_title_click = None
		self._wallpaper_key = None
		self._wallpaper_rows = None
		self.menu_items = []
		self.menu_app_count = 0
		self._notifying_registry = False
		self.refresh_registry()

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
			("app", cls.app_id, cls.title, cls.color or ACCENT) for cls in self.registry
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

	def _menu_display_rows(self):
		rows = []
		for i in range(len(self.menu_items)):
			if i == self.menu_app_count:
				rows.append(None)
			rows.append(i)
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

	def close_window(self, win):
		if win not in self.windows:
			return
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
		if self._last_title_click is not None and self._last_title_click[0] is win:
			self._last_title_click = None
		if was_active:
			visible = [w for w in self.windows if not w.minimized]
			self.active = visible[-1] if visible else None
		if not self.windows:
			self._cascade = 0
		self._layout_windows()

	def close_active(self):
		if self.active is not None:
			self.close_window(self.active)

	def minimize_active(self):
		if self.active is None:
			return
		self.active.minimized = True
		visible = [w for w in self.windows if not w.minimized]
		self.active = visible[-1] if visible else None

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

	def request_shutdown(self):
		self.exit_action = "shutdown"
		self.running = False

	def request_restart(self):
		self.exit_action = "restart"
		self.running = False

	def request_logout(self):
		self.menu_open = False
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

		if self.menu_open:
			self._handle_menu_key(key)
			return

		if key.name == "f1":
			self.menu_open = True
			self.menu_index = 0
			self.menu_scroll = 0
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
		kind, value, label, color = self.menu_items[index]
		self.menu_open = False
		if kind == "app":
			self.open_app(value)
		elif value == "lock":
			self.request_logout()
		elif value == "restart":
			self.request_restart()
		elif value == "shutdown":
			self.request_shutdown()

	def _handle_menu_key(self, key):
		count = len(self.menu_items)
		if key.name in ("esc", "f1"):
			self.menu_open = False
		elif key.name == "up":
			self.menu_index = (self.menu_index - 1) % count
		elif key.name == "down":
			self.menu_index = (self.menu_index + 1) % count
		elif key.name == "home":
			self.menu_index = 0
		elif key.name == "end":
			self.menu_index = count - 1
		elif key.name == "enter":
			self._activate_menu_item(self.menu_index)
		self._ensure_menu_visible()

	# ---------- mouse input ----------

	def _taskbar_start_rect(self):
		return (1, self.height - 1, len(START_LABEL), 1)

	def _taskbar_layout(self):
		w = self.width
		y = self.height - 1
		tray_x = max(0, w - len(" online  00:00") - 3)
		bx = 1 + len(START_LABEL) + 1
		limit = tray_x - 1
		buttons = []
		for win in self.windows:
			avail = limit - bx
			if avail < 7:
				break
			title = win.title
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
		if not win.maximized:
			self._drag = (win, mx - win.x, my - win.y)

	def _drag_window(self, mouse):
		if self._drag is None or mouse.button != "left":
			return False
		win, off_x, off_y = self._drag
		if win not in self.windows or win.maximized:
			return False
		nx = mouse.x - off_x
		ny = mouse.y - off_y
		nx = max(0, min(max(0, self.width - win.w), nx))
		ny = max(1, min(max(1, self.height - 1 - win.h), ny))
		if (nx, ny) != (win.x, win.y):
			win.x, win.y = nx, ny
			return True
		return False

	def _mouse_move(self, mouse):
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
			return self._drag_window(mouse)
		if kind == "release":
			self._drag = None
			return False
		if kind == "move":
			return self._mouse_move(mouse)
		if kind == "wheel":
			return self._mouse_wheel(mouse)
		if kind != "press":
			return False

		mx, my = mouse.x, mouse.y
		if mouse.button != "left":
			if self.menu_open:
				self.menu_open = False
				return True
			win = self._window_at(mx, my)
			if win is not None and self._in_interior(win, mx, my):
				self.focus_window(win)
				self._dispatch_mouse(win, mouse)
				return True
			return False

		if self.menu_open:
			if in_rect(mx, my, self._taskbar_start_rect()):
				self.menu_open = False
				return True
			item = self._menu_item_at(mx, my)
			if item is not None:
				self.menu_index = item
				self._activate_menu_item(item)
				return True
			self.menu_open = False
			return True

		if my == self.height - 1:
			if in_rect(mx, my, self._taskbar_start_rect()):
				self.menu_open = True
				self.menu_index = 0
				self.menu_scroll = 0
				return True
			buttons, _ = self._taskbar_layout()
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
				self._dispatch_mouse(win, mouse, focus=True)
			else:
				self.focus_window(win)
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

	# ---------- rendering ----------

	def render(self):
		w, h = self._current_size()
		self.width, self.height = w, h
		canvas = Canvas(w, h)
		if self.locked:
			draw_lock_screen(canvas, self.settings.version)
			return canvas
		if w < 72 or h < 22:
			self._draw_too_small(canvas)
			return canvas
		self._layout_windows()
		self._paint_wallpaper(canvas)
		self._draw_icons(canvas)
		if self.active is None and not self.menu_open:
			self._draw_desktop_hint(canvas)
		for win in self.windows:
			if not win.minimized:
				self._draw_window(canvas, win, win is self.active)
		self._draw_top_bar(canvas)
		self._draw_taskbar(canvas)
		if self.menu_open:
			self._draw_start_menu(canvas)
		return canvas

	def _paint_wallpaper(self, canvas):
		key = (canvas.w, canvas.h, self.settings.version)
		if self._wallpaper_key != key or self._wallpaper_rows is None:
			surface = Canvas(canvas.w, canvas.h)
			draw_wallpaper(surface, 1, canvas.h - 2, self.settings.version)
			self._wallpaper_rows = surface.snapshot_rows(1, canvas.h - 1)
			self._wallpaper_key = key
		canvas.paste_rows(1, self._wallpaper_rows)

	def _draw_too_small(self, canvas):
		w, h = canvas.w, canvas.h
		canvas.fill(0, 0, w, h, " ", fg=MUTED, bg=rgb(7, 11, 24))
		lines = [
			("BoomerOS", ACCENT, True),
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
			color = cls.color or ACCENT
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
				canvas.fill(cell_x + 1, label_y, ICON_CELL_W - 2, 1, " ", bg=ACCENT)
				canvas.text(label_x, label_y, label[: ICON_CELL_W - 2], fg=BLACK, bg=ACCENT, bold=True)
			else:
				canvas.text(label_x, label_y, label[: ICON_CELL_W - 1], fg=WHITE, bold=True)
		if self._icon_max_scroll() > 0:
			arrow_x = min(self.width - 2, ICON_START_X + ICON_COLS * ICON_CELL_W - 1)
			if self.icon_scroll > 0:
				canvas.text(arrow_x, 1, "▲", fg=ACCENT, bold=True)
			if self.icon_scroll < self._icon_max_scroll():
				canvas.text(arrow_x, max(1, self.height - 4), "▼", fg=ACCENT, bold=True)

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
		canvas.text(1, 0, "◆", fg=ACCENT, bg=TOP_BG, bold=True)
		canvas.text(3, 0, "BoomerOS", fg=WHITE, bg=TOP_BG, bold=True)
		left_end = 3 + len("BoomerOS")
		canvas.text(left_end + 1, 0, version, fg=ACCENT, bg=TOP_BG)
		now = time.localtime()
		right = time.strftime("%a %b %d  %H:%M", now)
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
		start_bg = ACCENT if self.menu_open else rgb(18, 58, 64)
		start_fg = BLACK if self.menu_open else ACCENT
		canvas.text(1, y, START_LABEL, fg=start_fg, bg=start_bg, bold=True)

		now = time.localtime()
		clock = time.strftime("%H:%M", now)
		tray_text = f" online  {clock}"
		buttons, tray_x = self._taskbar_layout()
		canvas.text(tray_x, y, "●", fg=GREEN, bg=TASKBAR_BG, bold=True)
		canvas.text(tray_x + 2, y, tray_text, fg=MUTED, bg=TASKBAR_BG)

		for win, bx, bw in buttons:
			title = win.title
			label = fit_pad(title, bw - 2, "center")
			if win is self.active:
				bg, fg, bold = ACCENT, BLACK, True
			elif win.minimized:
				bg, fg, bold = rgb(15, 23, 38), MUTED, False
			else:
				bg, fg, bold = TASKBAR_BTN, TEXT, False
			canvas.text(bx, y, " " + label + " ", fg=fg, bg=bg, bold=bold)

	def _draw_start_menu(self, canvas):
		items = self.menu_items
		menu_w = MENU_W
		inner_w = menu_w - 2
		x, y, _, menu_h = self._start_menu_rect()
		if x + menu_w > canvas.w or y < 1:
			return
		# shadow
		canvas.fill(x + 1, y + 1, min(menu_w, canvas.w - x - 1), min(menu_h, canvas.h - y - 1), " ", fg=SHADOW_BG, bg=SHADOW_BG)
		# frame
		canvas.fill(x, y, menu_w, menu_h, " ", fg=TEXT, bg=MENU_BG)
		border = ACCENT
		canvas.text(x + 1, y, "─" * (menu_w - 2), fg=border, bg=MENU_BG)
		canvas.text(x + 1, y + menu_h - 1, "─" * (menu_w - 2), fg=border, bg=MENU_BG)
		canvas.put(x, y, "╭", fg=border, bg=MENU_BG)
		canvas.put(x + menu_w - 1, y, "╮", fg=border, bg=MENU_BG)
		canvas.put(x, y + menu_h - 1, "╰", fg=border, bg=MENU_BG)
		canvas.put(x + menu_w - 1, y + menu_h - 1, "╯", fg=border, bg=MENU_BG)
		for ry in range(y + 1, y + menu_h - 1):
			canvas.put(x, ry, "│", fg=border, bg=MENU_BG)
			canvas.put(x + menu_w - 1, ry, "│", fg=border, bg=MENU_BG)
		# header
		header_y = y + 1
		canvas.fill(x + 1, header_y, inner_w, 1, " ", bg=PANEL_HI)
		canvas.text(x + 2, header_y, fit_pad(f"◆ BoomerOS {self.settings.version}", inner_w - 1, "left"), fg=ACCENT, bg=PANEL_HI, bold=True)
		# divider
		divider = mix(MENU_BG, WHITE, 0.18)
		canvas.fill(x + 1, y + 2, inner_w, 1, "─", fg=divider, bg=MENU_BG)
		self.menu_scroll = max(0, min(self.menu_scroll, self._menu_max_scroll()))
		rows = self._menu_display_rows()
		visible = self._menu_visible_rows()
		row = y + 3
		for item in rows[self.menu_scroll:self.menu_scroll + visible]:
			if item is None:
				canvas.fill(x + 1, row, inner_w, 1, "─", fg=divider, bg=MENU_BG)
				row += 1
				continue
			kind, value, label, color = items[item]
			selected = item == self.menu_index
			bg = ACCENT if selected else MENU_BG
			fg = BLACK if selected else TEXT
			if selected:
				canvas.fill(x + 1, row, inner_w, 1, " ", bg=bg)
			bullet_fg = BLACK if selected else color
			canvas.text(x + 3, row, "■", fg=bullet_fg, bg=bg)
			canvas.text(x + 5, row, fit_pad(label, inner_w - 6, "left"), fg=fg, bg=bg, bold=selected)
			if selected:
				canvas.text(x + menu_w - 8, row, "Enter", fg=BLACK, bg=bg, bold=True)
			row += 1
		# footer
		footer_y = y + menu_h - 2
		canvas.fill(x + 1, footer_y, inner_w, 1, " ", bg=MENU_BG)
		if self._menu_max_scroll() > 0:
			up = "▲" if self.menu_scroll > 0 else " "
			down = "▼" if self.menu_scroll < self._menu_max_scroll() else " "
			footer = f"{up}{down} Up/Down  Enter  Esc"
		else:
			footer = "Up/Down/Click  Enter  Esc"
		canvas.text(x + 2, footer_y, fit_pad(footer, inner_w - 2, "center"), fg=MUTED, bg=MENU_BG)

	def _draw_window(self, canvas, win, active):
		x, y, w, h = win.x, win.y, win.w, win.h
		if w < 6 or h < 3:
			return
		# drop shadow
		canvas.fill(x + 1, y + 1, w, h, " ", fg=SHADOW_BG, bg=SHADOW_BG)
		border_fg = ACCENT if active else INACTIVE_BORDER
		title_bg = ACCENT if active else PANEL_HI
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
			canvas.put(x + w - 1, bottom_y, "╯", fg=border_fg, bg=FRAME_BG)

		# app content
		cw, ch = w - 2, h - 2
		if cw > 0 and ch > 0:
			win.app.render(canvas, x + 1, y + 1, cw, ch, active)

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

	def _run_boot(self):
		start = time.monotonic()
		while True:
			elapsed = time.monotonic() - start
			progress = min(1.0, elapsed / 0.9)
			w, h = self._current_size()
			canvas = Canvas(w, h)
			draw_boot_screen(canvas, progress, self.settings.version)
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
					periodic = minute != last_minute or size != last_size
					if tick is not None and now - last_tick >= tick:
						periodic = True
					if dirty or periodic:
						self.terminal.draw(self.render())
						last_minute = minute
						last_size = size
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
				if changed:
					now = time.monotonic()
					self.terminal.draw(self.render())
					last_minute = time.strftime("%H:%M")
					last_size = self._current_size()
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
