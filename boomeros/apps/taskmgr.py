"""Task Manager: see open windows, switch or end tasks, and check system stats."""

import time

from ..terminal import (
	DARK, DIM, GREEN, MUTED, ORANGE, PANEL, PANEL_HI, RED, TEXT, WHITE, YELLOW,
)
from ..vfs import format_size
from . import App, draw_scrollbar, fit
from .system import format_uptime


class TaskManagerApp(App):
	app_id = "taskmgr"
	title = "Task Manager"
	description = "See open windows, end tasks, and check system activity"
	default_size = (66, 20)
	min_size = (40, 10)
	icon = ["┌─┐", "│▤│", "└─┘"]
	color = ORANGE

	def __init__(self, desktop):
		super().__init__(desktop)
		self.selected = 0
		self.selected_win = None
		self.scroll = 0
		self.message = ""
		self.message_fg = TEXT
		self._hits = []
		self._last_snapshot = None

	# ---------- data helpers ----------

	def _windows(self):
		return list(self.desktop.windows)

	def _selected_index(self, windows=None):
		windows = self._windows() if windows is None else list(windows)
		if not windows:
			self.selected = 0
			self.selected_win = None
			return -1
		if self.selected_win in windows:
			self.selected = windows.index(self.selected_win)
		else:
			self.selected = max(0, min(self.selected, len(windows) - 1))
			self.selected_win = windows[self.selected]
		return self.selected

	def _select(self, index, windows=None):
		windows = self._windows() if windows is None else list(windows)
		if not windows:
			self.selected = 0
			self.selected_win = None
			return False
		index = max(0, min(int(index), len(windows) - 1))
		self.selected = index
		self.selected_win = windows[index]
		return True

	def _set_message(self, text, fg=TEXT):
		self.message = str(text)
		self.message_fg = fg

	def _state(self, win):
		if win is self.desktop.active and not win.minimized:
			return "Active", GREEN
		if win.minimized:
			return "Minimized", DIM
		return "Running", TEXT

	def _services(self):
		store = getattr(self.desktop, "store", None)
		return [
			("Shell", True),
			("File System", True),
			("App Store", store is not None),
			("Bit AI", True),
			("Updater", getattr(self.desktop, "updater", None) is not None),
		]

	def _snapshot(self):
		windows = []
		for win in self.desktop.windows:
			windows.append((
				id(win), win.x, win.y, win.w, win.h,
				bool(win.minimized), bool(win.maximized),
				win is self.desktop.active, win.title, win.display_title,
			))
		vfs = self.desktop.vfs
		storage = (vfs.file_count(), vfs.dir_count(), vfs.trash_count(), vfs.total_size())
		uptime = int(max(0.0, time.monotonic() - self.desktop.start_time))
		return tuple(windows), storage, uptime

	# ---------- actions ----------

	def _refresh(self):
		self._last_snapshot = None
		self._set_message("Refreshed.", self.color)
		return True

	def _switch_selected(self):
		windows = self._windows()
		index = self._selected_index(windows)
		if index < 0:
			self._set_message("No window selected.", DIM)
			return False
		win = windows[index]
		self.selected_win = win
		title = win.title
		self.desktop.focus_window(win)
		self._set_message("Switched to %s" % title, GREEN)
		return True

	def _end_selected(self):
		windows = self._windows()
		index = self._selected_index(windows)
		if index < 0:
			self._set_message("No window selected.", DIM)
			return False
		win = windows[index]
		title = win.title
		self.desktop.close_window(win, force=True)
		remaining = self._windows()
		if remaining:
			self._select(min(index, len(remaining) - 1), remaining)
		else:
			self.selected = 0
			self.selected_win = None
		self._set_message("Ended %s" % title, YELLOW)
		return True

	# ---------- input ----------

	def tick_interval(self):
		return 0.5

	def tick(self):
		windows = self._windows()
		if self.selected_win is not None and self.selected_win not in windows:
			self._selected_index(windows)
		snap = self._snapshot()
		if snap == self._last_snapshot:
			return False
		self._last_snapshot = snap
		return True

	def handle_key(self, key):
		name = key.name
		if name == "up":
			windows = self._windows()
			index = self._selected_index(windows)
			if index > 0:
				self._select(index - 1, windows)
			return None
		if name == "down":
			windows = self._windows()
			index = self._selected_index(windows)
			if 0 <= index < len(windows) - 1:
				self._select(index + 1, windows)
			return None
		if name == "home":
			windows = self._windows()
			if windows:
				self._select(0, windows)
			return None
		if name == "end":
			windows = self._windows()
			if windows:
				self._select(len(windows) - 1, windows)
			return None
		if name == "enter":
			self._switch_selected()
			return None
		if name in ("delete", "backspace"):
			self._end_selected()
			return None
		if name == "char":
			ch = key.char.lower()
			if ch == "k":
				self._end_selected()
			elif ch == "r":
				self._refresh()
		return None

	def handle_mouse(self, mouse, x, y, w, h):
		if mouse.kind != "press" or mouse.button != "left":
			return False
		for x0, y0, x1, y1, action, arg in self._hits:
			if not (x0 <= x < x1 and y0 <= y < y1):
				continue
			if action == "select":
				windows = self._windows()
				if 0 <= arg < len(windows):
					self._select(arg, windows)
					return True
				return False
			if action == "switch":
				return self._switch_selected()
			if action == "end":
				return self._end_selected()
			if action == "refresh":
				return self._refresh()
		return False

	# ---------- rendering ----------

	def render(self, canvas, x, y, w, h, active):
		self._hits = []
		if w <= 0 or h <= 0:
			return
		canvas.fill(x, y, w, h, " ", fg=TEXT, bg=DARK)
		if w < 24 or h < 6:
			return
		accent = self.color if active else MUTED
		windows = self._windows()
		selected = self._selected_index(windows)

		# Header bar with live uptime.
		canvas.fill(x, y, w, 1, " ", bg=PANEL)
		canvas.text(x + 2, y, fit("Task Manager", w - 4), fg=accent, bg=PANEL, bold=True)
		uptime = "Uptime " + format_uptime(time.monotonic() - self.desktop.start_time)
		if len("Task Manager") + len(uptime) + 6 <= w:
			canvas.text(x + w - len(uptime) - 2, y, uptime, fg=MUTED, bg=PANEL)

		footer_y = y + h - 2
		row = y + 1

		# Stats lines.
		vfs = self.desktop.vfs
		stats = "Windows %d  Files %d  Folders %d  Trash %d  Disk %s" % (
			len(windows), vfs.file_count(), vfs.dir_count(), vfs.trash_count(),
			format_size(vfs.total_size()),
		)
		if row < footer_y:
			canvas.text(x + 2, row, fit(stats, w - 4), fg=TEXT, bg=DARK)
			row += 1
		services = self._services()
		running = sum(1 for _name, ok in services if ok)
		service_line = "Services %d/%d  %s" % (
			running, len(services), " · ".join(name for name, ok in services if ok),
		)
		if h >= 10 and row < footer_y:
			canvas.text(x + 2, row, fit(service_line, w - 4), fg=MUTED, bg=DARK)
			row += 1

		# Window list.
		list_h = footer_y - row
		if list_h < 1:
			list_h = 0
		rows_top = row
		usable = max(1, w - 4)
		state_w = 10 if usable >= 34 else 0
		size_w = 6 if usable >= 28 else 0
		title_w = max(1, usable - 3 - state_w - size_w)
		if list_h >= 1:
			header_bg = PANEL_HI
			canvas.fill(x, rows_top, w, 1, " ", bg=header_bg)
			canvas.text(x + 2, rows_top, fit("#", usable), fg=MUTED, bg=header_bg, bold=True)
			canvas.text(x + 2 + 3, rows_top, fit("Window", title_w), fg=MUTED, bg=header_bg, bold=True)
			if state_w:
				canvas.text(x + 2 + 3 + title_w, rows_top, fit("State", state_w - 1), fg=MUTED, bg=header_bg, bold=True)
			if size_w:
				canvas.text(x + 2 + 3 + title_w + state_w, rows_top, fit("Size", size_w - 1), fg=MUTED, bg=header_bg, bold=True)
			entries_top = rows_top + 1
			visible = max(0, footer_y - entries_top)
			if selected >= 0 and visible > 0:
				if selected < self.scroll:
					self.scroll = selected
				elif selected >= self.scroll + visible:
					self.scroll = selected - visible + 1
			self.scroll = max(0, min(self.scroll, max(0, len(windows) - visible)))
			if not windows:
				if visible > 0:
					canvas.text(x + 3, entries_top, fit("No open windows.", w - 6), fg=DIM, bg=DARK)
					if visible > 1:
						canvas.text(x + 3, entries_top + 1, fit("Open an app from the Start menu to see it here.", w - 6), fg=DIM, bg=DARK)
			else:
				shown = windows[self.scroll:self.scroll + visible]
				for offset, win in enumerate(shown):
					index = self.scroll + offset
					row_y = entries_top + offset
					chosen = index == selected
					row_bg = PANEL_HI if chosen else DARK
					if chosen:
						canvas.fill(x + 1, row_y, w - 2, 1, " ", bg=row_bg)
					marker_fg = accent if chosen else MUTED
					canvas.text(x + 2, row_y, ">" if chosen else " ", fg=marker_fg, bg=row_bg, bold=chosen)
					canvas.text(x + 3, row_y, "%2d" % (index + 1), fg=TEXT if chosen else MUTED, bg=row_bg, bold=chosen)
					title = fit(win.display_title, title_w)
					canvas.text(x + 2 + 3, row_y, title, fg=WHITE if chosen else TEXT, bg=row_bg, bold=chosen)
					if state_w:
						state, state_fg = self._state(win)
						canvas.text(x + 2 + 3 + title_w, row_y, fit(state, state_w - 1), fg=state_fg, bg=row_bg, bold=chosen and state == "Active")
					if size_w:
						canvas.text(x + 2 + 3 + title_w + state_w, row_y, fit("%dx%d" % (win.w, win.h), size_w - 1), fg=MUTED, bg=row_bg)
					self._hits.append((0, row_y - y, w, row_y - y + 1, "select", index))
				if len(windows) > visible:
					draw_scrollbar(canvas, x + w - 1, entries_top, visible, len(windows), visible,
						self.scroll, accent, DARK)

		# Footer: buttons and message/hint line.
		canvas.fill(x, footer_y, w, 2, " ", bg=PANEL)
		buttons = [
			("[ Switch ]", "switch", GREEN),
			("[ End task ]", "end", RED),
			("[ Refresh ]", "refresh", accent),
		]
		bx = x + 2
		for label, action, color in buttons:
			if bx + len(label) > x + w - 1:
				break
			canvas.text(bx, footer_y, label, fg=color, bg=PANEL, bold=True)
			self._hits.append((bx - x, footer_y - y, bx - x + len(label), footer_y - y + 1, action, None))
			bx += len(label) + 2
		if self.message:
			line, fg = self.message, self.message_fg
		else:
			line = "Enter Switch   Del End task   R Refresh   Up/Down Select"
			fg = DIM
		canvas.text(x + 2, footer_y + 1, fit(line, w - 4), fg=fg, bg=PANEL)
