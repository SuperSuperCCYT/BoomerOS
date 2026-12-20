"""App Editor: update the code of apps you published to the App Store."""

from ..appstore import (
	OWNERSHIP_ERROR, StoreClient, StoreError, language_label, rating_summary,
	validate_app_fields,
)
from ..terminal import (
	ACCENT, BLACK, DARK, DIM, GREEN, MUTED, PANEL, PANEL_HI, PURPLE, RED, TEXT,
	WHITE, YELLOW, mix,
)
from . import draw_scrollbar, fit, wrap_text
from .async_base import AsyncApp
from .code_editor import CodeEditor


def _hit(rect, x, y):
	rx, ry, rw, rh = rect
	return rx <= x < rx + rw and ry <= y < ry + rh


class AppEditorApp(AsyncApp):
	app_id = "app_editor"
	title = "App Editor"
	description = "Edit and update apps you published"
	default_size = (78, 24)
	min_size = (48, 14)
	icon = ["╭─╮", "│<>│", "╰─╯"]
	color = PURPLE

	def __init__(self, desktop):
		super().__init__(desktop)
		self.store = getattr(desktop, "store", None)
		if self.store is None:
			self.store = StoreClient(getattr(desktop, "settings", None))
		self.apps = []
		self.selected = 0
		self.list_scroll = 0
		self.loading = False
		self.busy = False
		self.error = ""
		self.notice = ""
		self.focus = "code"
		self.editor = CodeEditor("")
		self.current_id = None
		self.draft_dirty = False
		self._seq = 0
		self._busy_app_id = None
		self._hits = []
		self._ox = self._oy = 0
		self._code_rect = None
		self._list_rect = None
		self._last_w = 60
		self._load_local()
		self._refresh()

	# ----- background work -----

	def _refresh(self):
		if self.loading:
			return
		self.loading = True
		self._seq += 1
		seq = self._seq
		self._spawn(self._worker_list, seq)

	def _worker_list(self, seq):
		try:
			items = self.store.list_apps()
			own = [
				entry for entry in items
				if isinstance(entry, dict) and entry.get("id") and self.store.is_mine_entry(entry)
			]
			self._post("list", seq, own, "")
		except Exception as error:
			self._post("list", seq, None, str(error) or error.__class__.__name__)

	def _worker_update(self, app_id, fields):
		try:
			entry = self.store.update_app(app_id, fields)
			self._post("updated", app_id, entry, "")
		except Exception as error:
			self._post("updated", app_id, None, str(error) or error.__class__.__name__)

	def _handle_message(self, kind, args):
		if kind == "list":
			seq, items, error = args[0], args[1], args[2]
			if seq != self._seq:
				return
			self.loading = False
			if error:
				self.error = error
				return
			self.error = ""
			previous = self.current_id
			self.apps = [dict(entry) for entry in (items or []) if isinstance(entry, dict) and entry.get("id")]
			index = self._find_index(previous)
			if index is None:
				self.selected = 0
			else:
				self.selected = index
			self._clamp_selection()
			current = self._current_entry()
			if current is None:
				self.current_id = None
				self.editor.set_text("")
				self.editor.mark_clean()
				self.draft_dirty = False
			elif current.get("id") != previous or not self.editor.dirty:
				# Keep unsaved typing, but refresh clean text/version from the server.
				if current.get("id") != previous or not self._has_local_changes():
					self._load_selected()
		elif kind == "updated":
			app_id = args[0]
			entry = args[1]
			error = args[2]
			if self._busy_app_id is not None and app_id != self._busy_app_id:
				return
			self.busy = False
			self._busy_app_id = None
			if error:
				self.error = error
				self.notice = ""
				return
			self.error = ""
			index = self._find_index(app_id)
			if index is None:
				self.apps.insert(0, dict(entry))
				self.selected = 0
			else:
				self.apps[index] = dict(entry)
				self.selected = index
			self.current_id = app_id
			if self.editor.text != str(entry.get("code") or ""):
				self.editor.set_text(str(entry.get("code") or ""))
				self.editor.cursor = len(self.editor.text)
			self.editor.mark_clean()
			self.draft_dirty = False
			self.notice = f'Updated "{entry.get("name", "App")}" to v{int(entry.get("version", 1) or 1)} on the App Store!'
			self._after_update(entry)
		elif kind == "worker_error":
			self.busy = False
			self.loading = False
			self._busy_app_id = None
			self.error = str(args[0]) if args else "Worker failed."
			self.notice = ""

	def tick_interval(self):
		with self._lock:
			if self._inbox or self._workers > 0:
				return 0.04
		if self.busy or self.loading:
			return 0.1
		return None

	def _after_update(self, entry):
		refresh = getattr(self.desktop, "refresh_registry", None)
		if callable(refresh):
			try:
				refresh()
			except Exception:
				pass
		# Relaunch any open copy of the updated app so it runs the new code.
		app_id = entry.get("id")
		for win in list(getattr(self.desktop, "windows", [])):
			if getattr(win.app, "app_id", "") == app_id:
				reload = getattr(win.app, "reload_entry", None)
				if callable(reload):
					try:
						reload(entry)
					except Exception:
						pass

	# ----- state helpers -----

	def _sort_own(self, entries):
		seen = set()
		out = []
		for entry in entries:
			if not isinstance(entry, dict):
				continue
			app_id = entry.get("id")
			if not app_id or app_id in seen:
				continue
			seen.add(app_id)
			out.append(dict(entry))
		out.sort(key=lambda e: (str(e.get("updated_at") or ""), str(e.get("name") or "").lower()), reverse=True)
		return out

	def _load_local(self):
		local = self.store.local_own_apps()
		self.apps = self._sort_own(local)
		self.selected = 0
		self._clamp_selection()
		self._load_selected()

	def _current_entry(self):
		if 0 <= self.selected < len(self.apps):
			return self.apps[self.selected]
		return None

	def _find_index(self, app_id):
		if not app_id:
			return None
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

	def _has_local_changes(self):
		entry = self._current_entry()
		if entry is None:
			return False
		return self.editor.text != str(entry.get("code") or "")

	def _persist_draft(self):
		entry = self._current_entry()
		if entry is None:
			return
		app_id = entry["id"]
		code = self.editor.text
		if code == str(entry.get("code") or ""):
			self.store.clear_draft(app_id)
		else:
			self.store.save_draft(app_id, {
				"name": entry.get("name", ""),
				"description": entry.get("description", ""),
				"author": entry.get("author", ""),
				"code": code,
			})
		self.draft_dirty = False

	def _load_selected(self):
		entry = self._current_entry()
		if entry is None:
			self.current_id = None
			self.editor.set_text("")
			self.editor.mark_clean()
			self.draft_dirty = False
			return
		app_id = entry["id"]
		self.current_id = app_id
		draft = self.store.get_draft(app_id)
		text = entry.get("code") or ""
		if isinstance(draft, dict) and isinstance(draft.get("code"), str):
			text = draft["code"]
		self.editor.set_text(text)
		self.editor.cursor = len(self.editor.text)
		self.editor.follow = True
		self.editor.mark_clean()
		self.draft_dirty = bool(draft is not None)

	def _select_index(self, index, focus=None):
		if not self.apps:
			return False
		index = max(0, min(index, len(self.apps) - 1))
		if index != self.selected:
			if self._current_entry() is not None and (self.editor.dirty or self._has_local_changes()):
				self._persist_draft()
			self.selected = index
			self._load_selected()
			self.error = ""
			self.notice = ""
		if focus is not None:
			self.focus = focus
			if focus == "code":
				self.editor.follow = True
		return True

	def _move_selection(self, delta):
		if not self.apps:
			return False
		before = self.selected
		self._select_index(self.selected + delta)
		return self.selected != before

	def select_app(self, app_id):
		"""Select one of the user's apps (called from the App Store)."""
		index = self._find_index(app_id)
		if index is None:
			entry = self.store.installed_entry(app_id)
			if entry is None:
				for candidate in self.store.local_own_apps():
					if candidate.get("id") == app_id:
						entry = candidate
						break
			if entry is None or not self.store.is_mine_entry(entry):
				return False
			if self._current_entry() is not None and (self.editor.dirty or self._has_local_changes()):
				self._persist_draft()
			self.apps.insert(0, dict(entry))
			index = 0
		self._select_index(index, focus="code")
		return True

	def _update(self):
		self._drain()
		if self.busy:
			return
		entry = self._current_entry()
		if entry is None:
			return
		if not self.store.is_mine_entry(entry):
			self.error = OWNERSHIP_ERROR
			self.notice = ""
			return
		app_id = entry["id"]
		fields = {
			"name": entry.get("name", ""),
			"description": entry.get("description", ""),
			"language": entry.get("language", "python"),
			"author": entry.get("author", ""),
			"code": self.editor.text,
		}
		if str(fields["code"]) == str(entry.get("code") or ""):
			self.notice = "No changes to update - edit the code first."
			self.error = ""
			self.focus = "code"
			return
		try:
			clean = validate_app_fields(fields)
		except StoreError as error:
			self.error = str(error)
			self.notice = ""
			self.focus = "code"
			return
		self.busy = True
		self._busy_app_id = app_id
		self.error = ""
		self.notice = "Publishing update to the App Store..."
		self._spawn(self._worker_update, app_id, clean)

	def _open_maker(self):
		try:
			self.desktop.open_app("app_maker")
		except Exception as error:
			self.error = f"Could not open App Maker: {error}"

	# ----- input -----

	def handle_key(self, key):
		self._drain()
		name = key.name
		if name == "ctrl+r":
			self._refresh()
			return None
		if name in ("ctrl+m", "ctrl+n"):
			self._open_maker()
			return None
		if name in ("ctrl+s", "ctrl+u", "f5"):
			self._update()
			return None
		if self.focus == "list":
			if name in ("up", "pgup"):
				self._move_selection(-1 if name == "up" else -5)
				return None
			if name in ("down", "pgdn"):
				self._move_selection(1 if name == "down" else 5)
				return None
			if name == "home":
				self._select_index(0)
				return None
			if name == "end":
				self._select_index(len(self.apps) - 1 if self.apps else 0)
				return None
			if name in ("enter", "tab", "esc", "right"):
				if self._current_entry() is not None:
					self.focus = "code"
					self.editor.follow = True
				return None
			return None
		# focus == "code"
		if name == "esc":
			self.focus = "list"
			return None
		if self.focus == "code" and self._current_entry() is not None:
			before = self.editor.text
			handled = self.editor.handle_key(key)
			if handled and self.editor.text != before:
				self.editor.dirty = True
				if self._current_entry() is not None:
					self._persist_draft()
				if not self.busy:
					self.error = ""
					if self.editor.text == str(self._current_entry().get("code") or ""):
						self.notice = "Back to the published version."
					else:
						self.notice = "Draft saved locally - press Update to publish changes."
			return None
		return None

	def handle_mouse(self, mouse, x, y, w, h):
		self._drain()
		if mouse.kind == "wheel":
			rect = self._code_rect
			if rect is not None and _hit(rect, x, y):
				rel_x = x - rect[0]
				rel_y = y - rect[1]
				return bool(self.editor.handle_mouse(mouse, rel_x, rel_y, rect[2], rect[3]))
			rect = self._list_rect
			if rect is not None and _hit(rect, x, y):
				if mouse.button == "up":
					return self._move_selection(-1)
				if mouse.button == "down":
					return self._move_selection(1)
			return False
		if mouse.kind != "press" or mouse.button != "left":
			return False
		for action, rect in self._hits:
			if not _hit(rect, x, y):
				continue
			kind = action[0]
			if kind == "select":
				index = self._find_index(action[1])
				if index is not None:
					self._select_index(index, focus="list")
			elif kind == "focus_code":
				if self._current_entry() is not None:
					self.focus = "code"
					self.editor.follow = True
					rect = self._code_rect
					if rect is not None:
						self.editor.handle_mouse(mouse, x - rect[0], y - rect[1], rect[2], rect[3])
			elif kind == "update":
				self._update()
			elif kind == "refresh":
				self._refresh()
			elif kind == "maker":
				self._open_maker()
			return True
		return False

	# ----- rendering -----

	def _add_hit(self, action, ax, ay, aw, ah):
		self._hits.append((action, (ax - self._ox, ay - self._oy, aw, ah)))

	def hit_rect(self, action):
		for act, rect in self._hits:
			if act == action:
				return rect
		return None

	def _button(self, canvas, bx, by, label, action, bg, fg, limit):
		label = " " + label + " "
		if limit is not None and bx + len(label) > limit:
			return None
		canvas.text(bx, by, label, fg=fg, bg=bg, bold=True)
		self._add_hit(action, bx, by, len(label), 1)
		return bx + len(label)

	def _status(self):
		if self.busy:
			return f"{self.spinner()} {self.notice or 'Publishing update...'}", YELLOW
		if self.error:
			return "Error: " + self.error, RED
		if self.notice:
			fg = GREEN if self.notice.startswith(("Updated", "Back to", "No changes")) else MUTED
			if self.notice.startswith("Draft saved"):
				fg = YELLOW
			return self.notice, fg
		if self.loading:
			return f"{self.spinner()} Checking the App Store for your apps...", MUTED
		if not self.apps:
			return "No published apps yet - make one in App Maker, then come back here to update it.", MUTED
		return "Edits are saved as a local draft. Press Update to publish them to the App Store.", MUTED

	def render(self, canvas, x, y, w, h, active):
		self._drain()
		self._hits = []
		self._ox, self._oy = x, y
		self._last_w = w
		canvas.fill(x, y, w, h, " ", fg=TEXT, bg=DARK)
		self._code_rect = None
		self._list_rect = None
		if w < 24 or h < 8:
			return
		accent = self.color if active else MUTED
		# Header
		canvas.fill(x, y, w, 1, " ", bg=PANEL_HI)
		canvas.text(x + 1, y, fit("◆ App Editor", max(1, w - 2)), fg=accent, bg=PANEL_HI, bold=True)
		bx = x + w - 1
		update_label = " Updating... " if self.busy else " Update "
		chips = [
			(update_label, ("update",), PANEL_HI if self.busy else GREEN, MUTED if self.busy else BLACK),
			(" Refresh ", ("refresh",), PANEL, TEXT),
			(" New App ", ("maker",), PANEL, TEXT),
		]
		for label, action, bg, fg in chips:
			chip_w = len(label)
			bx -= chip_w
			if bx <= x + 1 + len("◆ App Editor") + 1:
				break
			canvas.text(bx, y, label, fg=fg, bg=bg, bold=True)
			self._add_hit(action, bx, y, chip_w, 1)
			bx -= 1
		# Layout
		two_pane = w >= 40
		if two_pane:
			list_w = max(16, min(24, w // 3))
			list_x, list_y, list_w, list_h = x, y + 1, list_w, h - 3
			detail_x, detail_y = x + list_w + 1, y + 1
			detail_w, detail_h = w - list_w - 2, h - 3
			sep_fg = mix(DARK, WHITE, 0.16)
			for sy in range(list_y, list_y + list_h):
				canvas.put(x + list_w, sy, "│", fg=sep_fg, bg=DARK)
		else:
			list_h = min(max(3, len(self.apps) + 1), 4)
			list_x, list_y, list_w = x, y + 1, w
			detail_x, detail_y = x, y + 1 + list_h
			detail_w, detail_h = w, max(1, h - 3 - list_h)
		self._render_list(canvas, list_x, list_y, list_w, list_h)
		self._render_detail(canvas, detail_x, detail_y, detail_w, detail_h)
		# Footer
		status_y = y + h - 2
		hint_y = y + h - 1
		canvas.fill(x, status_y, w, 1, " ", bg=PANEL)
		text, fg = self._status()
		canvas.text(x + 1, status_y, fit(text, max(1, w - 2)), fg=fg, bg=PANEL)
		canvas.fill(x, hint_y, w, 1, " ", bg=DARK)
		if not self.apps:
			hint = "Ctrl+M or New App to make your first app"
		elif self.focus == "list":
			hint = "Up/Down Pick app · Enter Edit code · Ctrl+S Update · Ctrl+R Refresh"
		else:
			hint = "Type to edit · Esc App list · Ctrl+S or Update publish · Tab indent"
		canvas.text(x + 1, hint_y, fit(hint, max(1, w - 2)), fg=DIM, bg=DARK)

	def _render_list(self, canvas, lx, ly, lw, lh):
		canvas.fill(lx, ly, lw, lh, " ", bg=PANEL)
		if lw < 4 or lh < 1:
			return
		self._list_rect = (lx - self._ox, ly - self._oy, lw, lh)
		canvas.text(lx + 1, ly, fit(f"My Apps ({len(self.apps)})", lw - 2), fg=ACCENT, bg=PANEL, bold=True)
		visible = max(1, lh - 1)
		if not self.apps:
			if self.loading:
				msg, fg = f"{self.spinner()} Loading...", MUTED
			else:
				msg, fg = "No apps yet", MUTED
			if lh > 1:
				canvas.text(lx + 1, ly + 1, fit(msg, lw - 2), fg=fg, bg=PANEL)
			return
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
			has_draft = self.store.get_draft(entry.get("id")) is not None or (
				entry.get("id") == self.current_id and self._has_local_changes()
			)
			marker = "•" if has_draft else "★"
			canvas.text(lx + 1, ry, marker, fg=BLACK if selected else (YELLOW if has_draft else self.color), bg=bg, bold=True)
			version = f"v{int(entry.get('version', 1) or 1)}"
			show_version = lw >= 20
			name_room = lw - 4 - (len(version) + 1 if show_version else 0)
			name = fit(str(entry.get("name") or "App"), max(1, name_room))
			canvas.text(lx + 3, ry, name, fg=fg, bg=bg, bold=selected)
			if show_version:
				canvas.text(lx + lw - len(version) - 1, ry, version, fg=BLACK if selected else MUTED, bg=bg)
			self._add_hit(("select", entry.get("id")), lx, ry, lw, 1)
		if len(self.apps) > visible:
			draw_scrollbar(
				canvas, lx + lw - 1, ly + 1, visible, len(self.apps), visible,
				self.list_scroll, mix(PANEL, self.color, 0.6), PANEL,
			)

	def _render_detail(self, canvas, dx, dy, dw, dh):
		if dw < 8 or dh < 1:
			return
		entry = self._current_entry()
		limit_y = dy + dh
		if entry is None:
			lines = [
				("App Editor", WHITE, True),
				("", TEXT, False),
				("Update apps you published to the App Store.", MUTED, False),
				("Only apps you made yourself show up here.", MUTED, False),
			]
			if self.loading and not self.apps:
				lines = [
					(f"{self.spinner()} Looking for your apps...", MUTED, False),
				]
			row = dy + 1
			for text, fg, bold in lines:
				if row >= limit_y:
					break
				if text:
					canvas.text(dx + 1, row, fit(text, dw - 2), fg=fg, bg=DARK, bold=bold)
				row += 1
			row += 1
			if row < limit_y:
				canvas.text(dx + 1, row, "Write a new app in App Maker and publish it:", fg=ACCENT, bg=DARK)
				row += 1
			if row < limit_y:
				self._button(canvas, dx + 1, row, "Open App Maker", ("maker",), GREEN, BLACK, dx + dw - 1)
			return
		app_id = entry.get("id")
		mine = self.store.is_mine_entry(entry)
		row = dy
		canvas.text(dx + 1, row, fit(str(entry.get("name") or "App"), max(1, dw - 2)), fg=WHITE, bg=DARK, bold=True)
		row += 1
		if row < limit_y:
			meta = f"by {entry.get('author', 'BoomerOS user')}  ·  {language_label(entry.get('language'))}  ·  v{int(entry.get('version', 1) or 1)}"
			canvas.text(dx + 1, row, fit(meta, dw - 2), fg=MUTED, bg=DARK)
			row += 1
		if row < limit_y:
			downloads = int(entry.get("downloads", 0) or 0)
			stats = f"Downloads: {downloads}  ·  Rating: {rating_summary(entry)}"
			canvas.text(dx + 1, row, fit(stats, dw - 2), fg=YELLOW, bg=DARK)
			row += 1
		if row < limit_y:
			focused = self.focus == "code"
			canvas.text(dx + 1, row, "Code", fg=self.color if focused else ACCENT, bg=DARK, bold=True)
			changed = self._has_local_changes()
			meta_parts = [f"{self.editor._line_count()} lines"]
			if changed:
				meta_parts.append("Draft (unpublished)")
			else:
				meta_parts.append(f"{len(self.editor.text)} chars")
			meta_fg = YELLOW if changed else MUTED
			meta_x = dx + 6
			update_label = " Updating... " if self.busy else " Update "
			upd_w = len(update_label) + 1
			right_limit = dx + dw - 1
			meta_room = max(1, right_limit - upd_w - meta_x)
			canvas.text(meta_x, row, fit("  ·  ".join(meta_parts), meta_room), fg=meta_fg, bg=DARK)
			upd_bg = PANEL_HI if self.busy else GREEN
			upd_fg = MUTED if self.busy else BLACK
			canvas.text(right_limit - len(update_label), row, update_label, fg=upd_fg, bg=upd_bg, bold=True)
			self._add_hit(("update",), right_limit - len(update_label), row, len(update_label), 1)
			row += 1
		code_y = dy + 4
		code_x = dx + 1
		code_w = max(10, dw - 2)
		code_h = max(1, limit_y - code_y)
		self._code_rect = (code_x - self._ox, code_y - self._oy, code_w, code_h)
		if code_h > 0 and mine:
			self.editor.render(canvas, code_x, code_y, code_w, code_h, focused=self.focus == "code")
		if code_h > 0:
			self._add_hit(("focus_code",), code_x, code_y, code_w, code_h)
		if not mine and row < limit_y:
			canvas.text(dx + 1, row, fit(OWNERSHIP_ERROR, dw - 2), fg=RED, bg=DARK, bold=True)
