import time

from .apps import APPS
from .desktop_art import draw_boot_screen, draw_lock_screen, draw_wallpaper
from .terminal import (
	ACCENT, BLACK, DARK, DIM, GREEN, MUTED, PANEL_HI, PURPLE, RED, TEXT, WHITE,
	YELLOW, Canvas, Terminal, mix, rgb,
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
	def __init__(self, settings, terminal=None, vfs=None, registry=None, size=None):
		self.settings = settings
		self.terminal = terminal or Terminal()
		self.registry = list(registry or APPS)
		self.apps_by_id = {cls.app_id: cls for cls in self.registry}
		self.vfs = vfs if vfs is not None else VFS(default_storage())
		self.updater = Updater(settings)
		self._size_override = size
		self.width, self.height = size or (100, 30)
		self.windows = []
		self.active = None
		self.selected_icon = 0
		self.menu_open = False
		self.menu_index = 0
		self.locked = False
		self.running = True
		self.exit_action = "shutdown"
		self.start_time = time.monotonic()
		self._cascade = 0
		self.menu_items = [
			("app", cls.app_id, cls.title, cls.color or ACCENT) for cls in self.registry
		] + [
			("lock", "lock", "Lock screen", PURPLE),
			("restart", "restart", "Restart BoomerOS", YELLOW),
			("shutdown", "shutdown", "Shut Down", RED),
		]
		self.menu_app_count = len(self.registry)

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
		cls = self.apps_by_id.get(str(app_id).lower())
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
		was_active = self.active is win
		self.windows.remove(win)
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

	# ---------- input ----------

	def handle_key(self, key):
		if self.locked:
			self.locked = False
			return

		if self.menu_open:
			self._handle_menu_key(key)
			return

		if key.name == "f1":
			self.menu_open = True
			self.menu_index = 0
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
		count = min(len(self.registry), ICON_COLS * 2)
		if count == 0:
			return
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
				row = min(1, row + 1)
			index = row * ICON_COLS + col
			if index >= count:
				index = count - 1
			self.selected_icon = index
		elif key.name == "enter":
			if self.selected_icon < len(self.registry):
				self.open_app(self.registry[self.selected_icon].app_id)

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
			kind, value, label, color = self.menu_items[self.menu_index]
			self.menu_open = False
			if kind == "app":
				self.open_app(value)
			elif value == "lock":
				self.request_logout()
			elif value == "restart":
				self.request_restart()
			elif value == "shutdown":
				self.request_shutdown()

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
		draw_wallpaper(canvas, 1, h - 2, self.settings.version)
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

	def _icon_cell(self, index):
		col = index % ICON_COLS
		row = index // ICON_COLS
		return ICON_START_X + col * ICON_CELL_W, ICON_START_Y + row * ICON_CELL_H

	def _draw_icons(self, canvas):
		for index, cls in enumerate(self.registry[: ICON_COLS * 2]):
			cell_x, cell_y = self._icon_cell(index)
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

	def _draw_desktop_hint(self, canvas):
		hint = " F1 Start  Arrows Select  Enter Open  F6 Windows  Ctrl+Q Quit "
		w = canvas.w
		x = max(0, (w - len(hint)) // 2)
		y = canvas.h - 2
		canvas.fill(x, y, len(hint), 1, " ", bg=TASKBAR_BG)
		canvas.text(x, y, hint, fg=MUTED, bg=TASKBAR_BG)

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
		start_label = " ◆ Start "
		start_bg = ACCENT if self.menu_open else rgb(18, 58, 64)
		start_fg = BLACK if self.menu_open else ACCENT
		canvas.text(1, y, start_label, fg=start_fg, bg=start_bg, bold=True)

		now = time.localtime()
		clock = time.strftime("%H:%M", now)
		tray_text = f" online  {clock}"
		tray_x = max(0, w - len(tray_text) - 3)
		canvas.text(tray_x, y, "●", fg=GREEN, bg=TASKBAR_BG, bold=True)
		canvas.text(tray_x + 2, y, tray_text, fg=MUTED, bg=TASKBAR_BG)

		bx = 1 + len(start_label) + 1
		limit = tray_x - 1
		for win in self.windows:
			avail = limit - bx
			if avail < 7:
				break
			title = win.title
			bw = min(max(8, len(title) + 4), 15, avail)
			label = fit_pad(title, bw - 2, "center")
			if win is self.active:
				bg, fg, bold = ACCENT, BLACK, True
			elif win.minimized:
				bg, fg, bold = rgb(15, 23, 38), MUTED, False
			else:
				bg, fg, bold = TASKBAR_BTN, TEXT, False
			canvas.text(bx, y, " " + label + " ", fg=fg, bg=bg, bold=bold)
			bx += bw + 1

	def _draw_start_menu(self, canvas):
		items = self.menu_items
		menu_w = 30
		inner_w = menu_w - 2
		menu_h = len(items) + 6
		x = 1
		y = max(1, canvas.h - 1 - menu_h)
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
		row = y + 3
		for i, (kind, value, label, color) in enumerate(items):
			if i == self.menu_app_count:
				canvas.fill(x + 1, row, inner_w, 1, "─", fg=divider, bg=MENU_BG)
				row += 1
			selected = i == self.menu_index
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
		canvas.text(x + 2, footer_y, fit_pad("Up/Down  Enter  Esc", inner_w - 2, "center"), fg=MUTED, bg=MENU_BG)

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
			canvas.put(x + w - 6, y, "□", fg=title_fg, bg=title_bg, bold=True)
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
			last_clock = ""
			dirty = True
			while self.running:
				clock = time.strftime("%H:%M:%S")
				if dirty or clock != last_clock:
					self.terminal.draw(self.render())
					last_clock = clock
					dirty = False
				key = self.terminal.read_key(0.15)
				if key is not None:
					self.handle_key(key)
					dirty = True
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
