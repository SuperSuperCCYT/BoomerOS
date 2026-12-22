"""App Store: browse, download, rate and publish BoomerOS apps."""

from ..appstore import (
	StoreClient, language_label, rating_summary, stars_text,
)
from ..terminal import (
	ACCENT, BLACK, DARK, DIM, GREEN, MUTED, PANEL, PANEL_HI, PURPLE, RED, TEXT,
	WHITE, YELLOW, mix,
)
from . import fit, wrap_text, draw_scrollbar
from .async_base import AsyncApp


def _hit(rect, x, y):
	rx, ry, rw, rh = rect
	return rx <= x < rx + rw and ry <= y < ry + rh


class AppStoreApp(AsyncApp):
	app_id = "app_store"
	title = "App Store"
	description = "Download and publish community apps"
	default_size = (80, 24)
	min_size = (48, 14)
	icon = ["▄▀▄", "█↓█", "▀▄▀"]
	color = GREEN

	def __init__(self, desktop):
		super().__init__(desktop)
		self.store = getattr(desktop, "store", None)
		if self.store is None:
			self.store = StoreClient(getattr(desktop, "settings", None))
		self.apps = []
		self.selected = 0
		self.list_scroll = 0
		self.loading = False
		self.busy = ""
		self.error = ""
		self.notice = ""
		self._seq = 0
		self._request_id = None
		self._pending_refresh = False
		self._hits = []
		self._ox = 0
		self._oy = 0
		self._pending_open = None
		self._refresh()

	# ----- hit testing / helper -----

	def _add_hit(self, action, ax, ay, aw, ah):
		self._hits.append((action, (ax - self._ox, ay - self._oy, aw, ah)))

	def hit_rect(self, action):
		for act, rect in self._hits:
			if act == action:
				return rect
		return None

	# ----- background work -----

	def _refresh(self):
		if self.loading:
			self._pending_refresh = True
			return
		self.loading = True
		self._pending_refresh = False
		self._seq += 1
		seq = self._seq
		self._spawn(self._worker_list, seq)

	def _refresh_if_idle(self):
		if self._pending_refresh and not self.loading and not self.busy:
			self._refresh()

	def _worker_list(self, seq):
		try:
			items = self.store.list_apps()
			self._post("list", seq, items, "")
		except Exception as error:
			self._post("list", seq, None, str(error) or error.__class__.__name__)

	def _worker_download(self, app_id, request_id):
		try:
			entry = self.store.download(app_id)
			self._post("downloaded", request_id, entry, "")
		except Exception as error:
			self._post("downloaded", request_id, None, str(error) or error.__class__.__name__)

	def _worker_rate(self, app_id, stars, request_id):
		try:
			entry = self.store.rate(app_id, stars)
			self._post("rated", request_id, entry, "", stars)
		except Exception as error:
			self._post("rated", request_id, None, str(error) or error.__class__.__name__, stars)

	def _handle_message(self, kind, args):
		if kind == "list":
			seq, items, error = args[0], args[1], args[2]
			if seq != self._seq:
				return
			self.loading = False
			if error:
				self.error = error
				self._refresh_if_idle()
				return
			previous = self._selected_id()
			self.apps = [entry for entry in (items or []) if isinstance(entry, dict) and entry.get("id")]
			self.error = ""
			if previous:
				for index, entry in enumerate(self.apps):
					if entry.get("id") == previous:
						self.selected = index
						break
			self._clamp_selection()
			self._refresh_if_idle()
		elif kind == "downloaded":
			request_id, entry, error = args[0], args[1], args[2]
			if request_id != self._request_id:
				return
			self.busy = ""
			if error:
				self.error = error
				self.notice = ""
				self._refresh_if_idle()
				return
			self.error = ""
			self._apply_entry(entry)
			notice = f'Installed "{entry.get("name", "App")}" v{entry.get("version", 1)}. Look for it on the desktop!'
			self.notice = notice
			pending = self._pending_open
			self._pending_open = None
			self._notify_registry()
			if pending == entry.get("id"):
				self._open_app_id(entry.get("id"))
			self._refresh_if_idle()
		elif kind == "rated":
			request_id, entry, error, stars = args[0], args[1], args[2], args[3]
			if request_id != self._request_id:
				return
			self.busy = ""
			if error:
				self.error = error
				self.notice = ""
				self._refresh_if_idle()
				return
			self.error = ""
			self._apply_entry(entry)
			self.notice = f'Rated "{entry.get("name", "App")}" {stars} star{"s" if stars != 1 else ""}.'
			self._refresh_if_idle()
		elif kind == "worker_error":
			self.busy = ""
			self.loading = False
			self.error = str(args[0]) if args else "Worker failed."
			self._refresh_if_idle()

	def on_registry_refresh(self):
		if self.loading or self.busy:
			self._pending_refresh = True
			return
		self._refresh()

	def _notify_registry(self):
		refresh = getattr(self.desktop, "refresh_registry", None)
		if callable(refresh):
			try:
				refresh()
			except Exception:
				pass

	# ----- state helpers -----

	def _selected_id(self):
		app = self._selected_app()
		return app.get("id") if app else None

	def _selected_app(self):
		if 0 <= self.selected < len(self.apps):
			return self.apps[self.selected]
		return None

	def _find_index(self, app_id):
		for index, entry in enumerate(self.apps):
			if entry.get("id") == app_id:
				return index
		return None

	def _clamp_selection(self):
		if not self.apps:
			self.selected = 0
			self.list_scroll = 0
			return
		self.selected = max(0, min(self.selected, len(self.apps) - 1))

	def _apply_entry(self, entry):
		if not isinstance(entry, dict) or not entry.get("id"):
			return
		index = self._find_index(entry["id"])
		if index is None:
			self.apps.insert(0, dict(entry))
			self.selected = 0
		else:
			self.apps[index] = dict(entry)
		self._clamp_selection()

	def _move_selection(self, name):
		if not self.apps:
			return False
		before = self.selected
		if name == "up":
			self.selected = max(0, self.selected - 1)
		elif name == "down":
			self.selected = min(len(self.apps) - 1, self.selected + 1)
		elif name == "pgup":
			self.selected = max(0, self.selected - 5)
		elif name == "pgdn":
			self.selected = min(len(self.apps) - 1, self.selected + 5)
		elif name == "home":
			self.selected = 0
		elif name == "end":
			self.selected = len(self.apps) - 1
		return self.selected != before

	# ----- actions -----

	def _download(self, app_id=None, open_after=False):
		if self.busy:
			return
		entry = None
		if app_id is not None:
			index = self._find_index(app_id)
			if index is not None:
				self.selected = index
				entry = self.apps[index]
		else:
			entry = self._selected_app()
		if entry is None:
			return
		entry_id = entry["id"]
		self.busy = "download"
		self.error = ""
		self.notice = ""
		self._pending_open = entry_id if open_after else None
		self._request_id = entry_id
		self._spawn(self._worker_download, entry_id, entry_id)

	def _rate(self, stars, app_id=None):
		if self.busy:
			return
		entry = None
		if app_id is not None:
			index = self._find_index(app_id)
			if index is not None:
				self.selected = index
				entry = self.apps[index]
		else:
			entry = self._selected_app()
		if entry is None:
			return
		try:
			stars = int(stars)
		except (TypeError, ValueError):
			return
		if not 1 <= stars <= 5:
			return
		self.busy = "rate"
		self.error = ""
		self.notice = ""
		request_id = entry["id"]
		self._request_id = request_id
		self._spawn(self._worker_rate, request_id, stars, request_id)

	def _open_app_id(self, app_id):
		if not app_id:
			return
		refresh = getattr(self.desktop, "refresh_registry", None)
		if callable(refresh):
			try:
				refresh()
			except Exception:
				pass
		try:
			if not self.desktop.open_app(app_id):
				self.notice = "Could not open the app."
		except Exception as error:
			self.error = f"Could not open the app: {error}"

	def _open_selected(self):
		entry = self._selected_app()
		if entry is None:
			return
		if not self.store.is_installed(entry["id"]):
			self.notice = "Download this app first, then press Open."
			return
		self._open_app_id(entry["id"])

	def _uninstall(self, app_id=None):
		"""Remove an installed app from this system only (never from the App Store)."""
		if self.busy:
			return False
		entry = None
		if app_id is not None:
			index = self._find_index(app_id)
			if index is not None:
				self.selected = index
				entry = self.apps[index]
			else:
				entry = self.store.installed_entry(app_id)
		else:
			entry = self._selected_app()
		if entry is None:
			return False
		target_id = entry.get("id") or app_id
		if not target_id or not self.store.is_installed(target_id):
			self.error = "That app is not installed on this system."
			self.notice = ""
			return False
		name = str(entry.get("name") or target_id)
		try:
			removed = bool(self.store.uninstall(target_id))
		except Exception as error:
			self.error = f"Could not uninstall the app: {error}"
			self.notice = ""
			return False
		if not removed:
			self.error = "That app is not installed on this system."
			self.notice = ""
			return False
		self.error = ""
		self.notice = f'Uninstalled "{name}" from this system. It is still in the App Store.'
		close_window = getattr(self.desktop, "close_window", None)
		if callable(close_window):
			for win in list(getattr(self.desktop, "windows", []) or []):
				if getattr(getattr(win, "app", None), "app_id", None) == target_id:
					try:
						close_window(win, force=True)
					except TypeError:
						close_window(win)
					except Exception:
						pass
		self._notify_registry()
		self._refresh_if_idle()
		return True

	def _edit_selected(self):
		entry = self._selected_app()
		if entry is None:
			return
		if not self.store.is_mine_entry(entry):
			self.error = "You can only edit apps you made yourself."
			return
		if not self.store.has_published:
			self.error = "Publish an app in App Maker first."
			return
		try:
			if not self.desktop.open_app("app_editor"):
				self.error = "App Editor is not available."
				return
		except Exception as error:
			self.error = f"Could not open App Editor: {error}"
			return
		for win in getattr(self.desktop, "windows", []):
			if getattr(win.app, "app_id", "") == "app_editor":
				selector = getattr(win.app, "select_app", None)
				if callable(selector):
					selector(entry["id"])
				break

	def _dispatch_action(self, action):
		kind = action[0]
		if kind == "select":
			index = self._find_index(action[1])
			if index is not None:
				self.selected = index
		elif kind == "refresh":
			self._refresh()
		elif kind == "maker":
			self.desktop.open_app("app_maker")
		elif kind == "download":
			self._download(action[1])
		elif kind == "open":
			index = self._find_index(action[1])
			if index is not None:
				self.selected = index
			app = self._selected_app()
			if app and self.store.is_installed(app["id"]):
				self._open_app_id(app["id"])
			else:
				self.notice = "Download this app first, then press Open."
		elif kind == "edit":
			index = self._find_index(action[1])
			if index is not None:
				self.selected = index
			self._edit_selected()
		elif kind == "rate":
			self._rate(action[2], action[1])
		elif kind == "uninstall":
			index = self._find_index(action[1])
			if index is not None:
				self.selected = index
			self._uninstall(action[1])

	# ----- input -----

	def handle_key(self, key):
		self._drain()
		name = key.name
		if name == "ctrl+r":
			self._refresh()
			return None
		if name == "ctrl+m":
			self.desktop.open_app("app_maker")
			return None
		if name == "ctrl+e":
			self._edit_selected()
			return None
		if name in ("up", "down", "pgup", "pgdn", "home", "end"):
			self._move_selection(name)
			return None
		if name == "enter":
			entry = self._selected_app()
			if entry is None:
				return None
			if self.store.is_installed(entry["id"]):
				self._open_selected()
			else:
				self._download(entry["id"], open_after=False)
			return None
		if name == "char" and key.char in ("1", "2", "3", "4", "5"):
			self._rate(int(key.char))
			return None
		if name == "esc":
			if self.error:
				self.error = ""
			elif self.notice:
				self.notice = ""
			return None
		return None

	def handle_mouse(self, mouse, x, y, w, h):
		self._drain()
		if mouse.kind == "wheel":
			delta = 1 if mouse.button == "down" else (-1 if mouse.button == "up" else 0)
			if not delta:
				return False
			if mouse.button == "up":
				return self._move_selection("up")
			return self._move_selection("down")
		if mouse.kind != "press" or mouse.button != "left":
			return False
		for action, rect in self._hits:
			if _hit(rect, x, y):
				self._dispatch_action(action)
				return True
		return False

	# ----- rendering -----

	def _chip(self, canvas, ax, ay, label, action, bg, fg, bold=True):
		canvas.text(ax, ay, label, fg=fg, bg=bg, bold=bold)
		self._add_hit(action, ax, ay, len(label), 1)
		return ax + len(label)

	def _button(self, canvas, bx, by, label, action, bg, fg, limit):
		label = " " + label + " "
		if limit is not None and bx + len(label) > limit:
			return None
		canvas.text(bx, by, label, fg=fg, bg=bg, bold=True)
		self._add_hit(action, bx, by, len(label), 1)
		return bx + len(label)

	def render(self, canvas, x, y, w, h, active):
		self._drain()
		self._hits = []
		self._ox, self._oy = x, y
		canvas.fill(x, y, w, h, " ", fg=TEXT, bg=DARK)
		if w < 24 or h < 8:
			return
		self._last_w, self._last_h = w, h
		accent = self.color if active else MUTED
		# Header
		canvas.fill(x, y, w, 1, " ", bg=PANEL_HI)
		canvas.text(x + 1, y, fit("◆ App Store", max(1, w - 2)), fg=accent, bg=PANEL_HI, bold=True)
		bx = x + w - 1
		for label, action, bg, fg in (
			(" Make an App ", ("maker",), PANEL, GREEN),
			(" Refresh ", ("refresh",), PANEL, TEXT),
		):
			chip_w = len(label)
			bx -= chip_w
			if bx > x + 1 + len("◆ App Store") + 1:
				canvas.text(bx, y, label, fg=fg, bg=bg, bold=True)
				self._add_hit(action, bx, y, chip_w, 1)
			bx -= 1
		# Layout
		two_pane = w >= 54
		if two_pane:
			left_w = max(20, min(30, w // 3))
			list_x, list_y, list_w, list_h = x, y + 1, left_w, h - 3
			detail_x, detail_y, detail_w, detail_h = x + left_w + 1, y + 1, w - left_w - 2, h - 3
			sep_fg = mix(DARK, WHITE, 0.16)
			for sy in range(list_y, list_y + list_h):
				canvas.put(x + left_w, sy, "│", fg=sep_fg, bg=DARK)
		else:
			list_h = max(3, (h - 3) // 2)
			list_x, list_y, list_w = x, y + 1, w
			detail_x, detail_y, detail_w, detail_h = x, y + 1 + list_h, w, max(1, h - 3 - list_h)
		self._render_list(canvas, list_x, list_y, list_w, list_h, active)
		self._render_detail(canvas, detail_x, detail_y, detail_w, detail_h)
		# Footer
		status_y = y + h - 2
		hint_y = y + h - 1
		canvas.fill(x, status_y, w, 1, " ", bg=PANEL)
		text, fg = self._status()
		canvas.text(x + 1, status_y, fit(text, max(1, w - 2)), fg=fg, bg=PANEL)
		canvas.fill(x, hint_y, w, 1, " ", bg=DARK)
		hint = "Up/Down Pick · Enter Download/Open · 1-5 Rate · Ctrl+R Refresh · Ctrl+M Make an App"
		canvas.text(x + 1, hint_y, fit(hint, max(1, w - 2)), fg=DIM, bg=DARK)

	def _status(self):
		if self.busy == "download":
			return f"{self.spinner()} Downloading app...", YELLOW
		if self.busy == "rate":
			return f"{self.spinner()} Sending rating...", YELLOW
		if self.error:
			return "Error: " + self.error, RED
		if self.notice:
			return self.notice, GREEN
		if self.loading:
			return f"{self.spinner()} Refreshing App Store...", MUTED
		installed = sum(1 for app in self.apps if self.store.is_installed(app.get("id")))
		word = "app" if len(self.apps) == 1 else "apps"
		return f"Ready · {len(self.apps)} {word} · {installed} installed · anyone can publish!", MUTED

	def _render_list(self, canvas, lx, ly, lw, lh, active):
		canvas.fill(lx, ly, lw, lh, " ", bg=PANEL)
		if lw < 4 or lh < 1:
			return
		header = f"Apps ({len(self.apps)})"
		canvas.text(lx + 1, ly, fit(header, lw - 2), fg=ACCENT, bg=PANEL, bold=True)
		visible = max(1, lh - 1)
		if self.apps:
			self._clamp_selection()
			if self.selected < self.list_scroll:
				self.list_scroll = self.selected
			elif self.selected >= self.list_scroll + visible:
				self.list_scroll = self.selected - visible + 1
			self.list_scroll = max(0, min(self.list_scroll, max(0, len(self.apps) - visible)))
			for row in range(visible):
				index = self.list_scroll + row
				if index >= len(self.apps):
					break
				entry = self.apps[index]
				ry = ly + 1 + row
				selected = index == self.selected
				bg = self.color if selected else PANEL
				fg = BLACK if selected else TEXT
				canvas.fill(lx, ry, lw, 1, " ", bg=bg)
				installed = self.store.is_installed(entry.get("id"))
				mine = self.store.is_mine_entry(entry)
				marker = "●" if installed else ("★" if mine else " ")
				canvas.text(lx + 1, ry, marker, fg=BLACK if selected else (GREEN if installed else YELLOW), bg=bg, bold=True)
				dl = f"↓{int(entry.get('downloads', 0) or 0)}"
				show_dl = lw >= 24
				name_room = lw - 4 - (len(dl) + 1 if show_dl else 0)
				name = fit(str(entry.get("name") or "App"), max(1, name_room))
				canvas.text(lx + 3, ry, name, fg=fg, bg=bg, bold=selected)
				if show_dl:
					canvas.text(lx + lw - len(dl) - 1, ry, dl, fg=BLACK if selected else MUTED, bg=bg)
				self._add_hit(("select", entry.get("id")), lx, ry, lw, 1)
			if len(self.apps) > visible:
				draw_scrollbar(canvas, lx + lw - 1, ly + 1, visible, len(self.apps), visible, self.list_scroll, mix(PANEL, ACCENT, 0.5), PANEL)
		else:
			if self.loading:
				msg, fg = f"{self.spinner()} Loading...", MUTED
			elif self.error:
				msg, fg = "Could not load apps.", RED
			else:
				msg, fg = "No apps yet.", MUTED
			canvas.text(lx + 1, ly + 2, fit(msg, lw - 2), fg=fg, bg=PANEL)

	def _render_detail(self, canvas, dx, dy, dw, dh):
		if dw < 8 or dh < 1:
			return
		entry = self._selected_app()
		if entry is None:
			lines = [
				("App Store", WHITE, True),
				("", TEXT, False),
				("Browse community apps made in BoomerOS.", MUTED, False),
				("Download anything you like, rate it, or", MUTED, False),
				("publish your own app with App Maker.", MUTED, False),
			]
			if self.error:
				lines = [("Could not load the App Store", RED, True), ("", TEXT, False)]
				lines += [(line, RED, False) for line in wrap_text(self.error, max(8, dw - 2))]
			row = dy
			for text, fg, bold in lines:
				if row >= dy + dh:
					break
				if text:
					canvas.text(dx + 1, row, fit(text, dw - 2), fg=fg, bg=DARK, bold=bold)
				row += 1
			if row + 1 < dy + dh and not self.error:
				self._button(canvas, dx + 1, row + 1, "Make an App", ("maker",), GREEN, BLACK, dx + dw - 1)
			return
		app_id = entry.get("id")
		installed = self.store.is_installed(app_id)
		mine = self.store.is_mine_entry(entry)
		row = dy
		limit = dy + dh
		# Title
		canvas.text(dx + 1, row, fit(str(entry.get("name") or "App"), dw - 2), fg=WHITE, bg=DARK, bold=True)
		row += 1
		if row < limit:
			meta = f"by {entry.get('author', 'BoomerOS user')}  ·  v{int(entry.get('version', 1) or 1)}  ·  {language_label(entry.get('language'))}"
			canvas.text(dx + 1, row, fit(meta, dw - 2), fg=MUTED, bg=DARK)
			row += 1
		if row < limit:
			canvas.text(dx + 1, row, fit("Rating: " + rating_summary(entry), dw - 2), fg=YELLOW, bg=DARK)
			row += 1
		if row < limit:
			downloads = int(entry.get("downloads", 0) or 0)
			line = f"Downloads: {downloads}"
			if installed:
				line += "  ·  Installed"
			if mine:
				line += "  ·  Your app"
			canvas.text(dx + 1, row, fit(line, dw - 2), fg=GREEN if installed else ACCENT, bg=DARK, bold=installed)
			row += 1
		row += 1
		description = str(entry.get("description") or "").strip()
		if description and row < limit:
			for part in wrap_text(description, max(8, dw - 2))[:3]:
				if row >= limit:
					break
				canvas.text(dx + 1, row, fit(part, dw - 2), fg=TEXT, bg=DARK)
				row += 1
		row = max(row + 1, dy + 6)
		# Action buttons
		if row < limit:
			bx = dx + 1
			limit_x = dx + dw - 1
			next_x = self._button(canvas, bx, row, "Download", ("download", app_id), ACCENT, BLACK, limit_x)
			if next_x is not None:
				bx = next_x + 1
			if bx < limit_x:
				open_bg = PANEL_HI if installed else PANEL
				open_fg = TEXT if installed else DIM
				next_x = self._button(canvas, bx, row, "Open", ("open", app_id), open_bg, open_fg, limit_x)
				if next_x is not None:
					bx = next_x + 1
			if installed and bx < limit_x:
				next_x = self._button(canvas, bx, row, "Uninstall", ("uninstall", app_id), RED, WHITE, limit_x)
				if next_x is not None:
					bx = next_x + 1
			if mine and self.store.has_published and bx < limit_x:
				self._button(canvas, bx, row, "Edit", ("edit", app_id), PURPLE, WHITE, limit_x)
			row += 1
		# Rating buttons
		if row < limit:
			canvas.text(dx + 1, row, "Rate:", fg=MUTED, bg=DARK)
			bx = dx + 7
			my_rating = self.store.get_rating(app_id)
			for stars in range(1, 6):
				label = f" {stars}★ "
				if bx + len(label) > dx + dw - 1:
					break
				selected_rating = my_rating == stars
				bg = YELLOW if selected_rating else PANEL_HI
				fg = BLACK if selected_rating else TEXT
				canvas.text(bx, row, label, fg=fg, bg=bg, bold=selected_rating)
				self._add_hit(("rate", app_id, stars), bx, row, len(label), 1)
				bx += len(label) + 1
			row += 1
		if row < limit and mine:
			canvas.text(dx + 1, row, fit("Your app - use Edit to update it in App Editor.", dw - 2), fg=GREEN, bg=DARK)
			row += 1
		elif row < limit and not installed:
			canvas.text(dx + 1, row, fit("Press Enter or Download to install it on your desktop.", dw - 2), fg=DIM, bg=DARK)
			row += 1
		row += 1
		# Code preview
		if row < limit - 1:
			canvas.text(dx + 1, row, "Code preview", fg=ACCENT, bg=DARK, bold=True)
			row += 1
			code_lines = str(entry.get("code") or "").split("\n")
			max_lines = limit - row
			for i, line in enumerate(code_lines[:max_lines]):
				if row >= limit:
					break
				shown = fit(line.replace("\t", "  "), max(1, dw - 2))
				canvas.text(dx + 1, row, shown, fg=mix(DARK, WHITE, 0.55), bg=DARK)
				row += 1
