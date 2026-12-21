from ..preferences import (
	ACCENTS, DEFAULTS, WALLPAPERS, accent_label, wallpaper_label,
)
from ..terminal import (
	ACCENT, DARK, DIM, GREEN, MUTED, PANEL, PANEL_HI, RED, TEXT, WHITE, YELLOW,
)
from . import App, fit

FIELDS = [
	("wallpaper", "Wallpaper", "cycle"),
	("accent", "Accent color", "cycle"),
	("username", "User name", "text"),
	("hostname", "Host name", "text"),
	("clock24", "24-hour clock", "toggle"),
	("show_desktop_hint", "Desktop hint", "toggle"),
	("reset", "Reset defaults", "reset"),
]


class SettingsApp(App):
	app_id = "settings"
	title = "Settings"
	description = "Wallpaper, accent color, account and desktop options"
	default_size = (64, 21)
	min_size = (44, 13)
	icon = ["╭─╮", "│⚙│", "╰─╯"]
	color = ACCENT

	def __init__(self, desktop):
		super().__init__(desktop)
		self.selected = 0
		self.edit_key = None
		self.edit_text = ""
		self.message = ""
		self._hits = []
		self._message_fg = MUTED

	@property
	def prefs(self):
		return self.desktop.prefs

	def _set_message(self, text, fg=MUTED):
		self.message = text
		self._message_fg = fg

	def _field(self, index=None):
		index = self.selected if index is None else index
		index = max(0, min(index, len(FIELDS) - 1))
		return FIELDS[index]

	# ---------- actions ----------

	def _cycle(self, key, step):
		if key == "wallpaper":
			name = self.desktop.cycle_wallpaper(step)
			self._set_message("Wallpaper set to %s." % wallpaper_label(name), GREEN)
		elif key == "accent":
			name = self.desktop.cycle_accent(step)
			self._set_message("Accent color set to %s." % accent_label(name), GREEN)

	def _toggle(self, key):
		value = not bool(self.prefs.get(key))
		self.desktop.set_preference(key, value)
		label = "24-hour clock" if key == "clock24" else "Desktop hint"
		self._set_message("%s %s." % (label, "on" if value else "off"), GREEN)

	def _begin_edit(self, key):
		self.edit_key = key
		self.edit_text = str(self.prefs.get(key, ""))
		self._set_message("")

	def _cancel_edit(self):
		self.edit_key = None
		self.edit_text = ""
		self._set_message("Edit cancelled.")

	def _commit_edit(self):
		key = self.edit_key
		value = self.edit_text.strip()
		if key == "username":
			if not value:
				self._set_message("User name cannot be empty.", RED)
				return
			if any(ch.isspace() for ch in value):
				self._set_message("User name cannot contain spaces.", RED)
				return
			value = value[:20]
			self.desktop.set_preference(key, value)
			self._set_message("User name set to %s." % value, GREEN)
		elif key == "hostname":
			if not value:
				self._set_message("Host name cannot be empty.", RED)
				return
			if any(ch.isspace() for ch in value):
				self._set_message("Host name cannot contain spaces.", RED)
				return
			value = value[:24]
			self.desktop.set_preference(key, value)
			self._set_message("Host name set to %s." % value, GREEN)
		self.edit_key = None
		self.edit_text = ""

	def _reset(self):
		for key, value in DEFAULTS.items():
			self.prefs.set(key, value, save=False)
		self.prefs.save()
		self.desktop.apply_preferences()
		self.desktop.refresh_registry()
		self.edit_key = None
		self.edit_text = ""
		self._set_message("Settings reset to defaults.", GREEN)

	def _activate(self, index=None):
		key, _label, kind = self._field(index)
		if kind == "cycle":
			self._cycle(key, 1)
		elif kind == "toggle":
			self._toggle(key)
		elif kind == "text":
			self._begin_edit(key)
		elif kind == "reset":
			self._reset()

	def _adjust(self, step):
		key, _label, kind = self._field()
		if kind == "cycle":
			self._cycle(key, step)
		elif kind == "toggle":
			self._toggle(key)

	# ---------- input ----------

	def handle_key(self, key):
		name = key.name
		if self.edit_key is not None:
			if name == "char":
				if len(self.edit_text) < 32 and key.char.isprintable():
					self.edit_text += key.char
			elif name == "backspace":
				self.edit_text = self.edit_text[:-1]
			elif name == "ctrl+u":
				self.edit_text = ""
			elif name == "enter":
				self._commit_edit()
			elif name == "esc":
				self._cancel_edit()
			return None
		if name == "up":
			self.selected = (self.selected - 1) % len(FIELDS)
			self._set_message("")
		elif name == "down":
			self.selected = (self.selected + 1) % len(FIELDS)
			self._set_message("")
		elif name == "left":
			self._adjust(-1)
		elif name == "right":
			self._adjust(1)
		elif name == "enter":
			self._activate()
		elif name == "char" and key.char == " ":
			key_name, _label, kind = self._field()
			if kind == "toggle":
				self._toggle(key_name)
			else:
				self._activate()
		elif name == "char" and key.char.lower() == "r":
			self._reset()
		return None

	def handle_mouse(self, mouse, x, y, w, h):
		if mouse.kind != "press" or mouse.button != "left":
			return False
		for x0, y0, x1, y1, action, arg in reversed(self._hits):
			if x0 <= x < x1 and y0 <= y < y1:
				if action == "select":
					self.selected = arg
					self._set_message("")
				elif action == "prev":
					self.selected = arg
					self._cycle(FIELDS[arg][0], -1)
				elif action == "next":
					self.selected = arg
					self._cycle(FIELDS[arg][0], 1)
				elif action == "toggle":
					self.selected = arg
					self._toggle(FIELDS[arg][0])
				elif action == "edit":
					self.selected = arg
					self._begin_edit(FIELDS[arg][0])
				elif action == "reset":
					self.selected = arg
					self._reset()
				return True
		return False

	# ---------- rendering ----------

	def _value_text(self, key, kind):
		if key == "wallpaper":
			return wallpaper_label(self.prefs.wallpaper)
		if key == "accent":
			return accent_label(self.prefs.accent_name)
		if kind == "toggle":
			return "On" if self.prefs.get(key) else "Off"
		return str(self.prefs.get(key, ""))

	def render(self, canvas, x, y, w, h, active):
		if w < 24 or h < 6:
			return
		self._hits = []
		header_fg = ACCENT if active else MUTED
		canvas.fill(x, y, w, 2, " ", bg=PANEL)
		canvas.text(x + 2, y, fit("Settings", w - 4), fg=header_fg, bg=PANEL, bold=True)
		subtitle = "Personalize BoomerOS - changes are saved automatically"
		canvas.text(x + 2, y + 1, fit(subtitle, w - 4), fg=MUTED, bg=PANEL)

		top = y + 3
		footer_y = y + h - 1
		label_w = 15
		for index, (key, label, kind) in enumerate(FIELDS):
			row = top + index
			if row >= footer_y:
				break
			selected = index == self.selected
			bg = PANEL_HI if selected else DARK
			canvas.fill(x, row, w, 1, " ", bg=bg)
			label_fg = ACCENT if selected else MUTED
			canvas.text(x + 2, row, fit(label, label_w), fg=label_fg, bg=bg, bold=selected)
			self._hits.append((1, row - y, w - 1, row - y + 1, "select", index))
			cx = x + 2 + label_w + 1
			room = max(4, x + w - 2 - cx)
			if kind == "cycle":
				value = fit(self._value_text(key, kind), max(4, room - 8))
				left = "[<]"
				right = "[>]"
				canvas.text(cx, row, left, fg=ACCENT if selected else MUTED, bg=bg, bold=True)
				canvas.text(cx + 4, row, fit(value, max(1, room - 8)), fg=WHITE if selected else TEXT, bg=bg)
				rx = cx + 4 + len(value) + 1
				canvas.text(rx, row, right, fg=ACCENT if selected else MUTED, bg=bg, bold=True)
				self._hits.append((cx - x, row - y, cx - x + 3, row - y + 1, "prev", index))
				self._hits.append((rx - x, row - y, rx - x + 3, row - y + 1, "next", index))
			elif kind == "text":
				if self.edit_key == key:
					shown = self.edit_text
					if len(shown) > room - 2:
						shown = shown[-(room - 2):]
					canvas.fill(cx, row, room, 1, " ", bg=PANEL if selected else PANEL_HI)
					canvas.text(cx, row, fit(shown + "█", room), fg=WHITE, bg=PANEL if selected else PANEL_HI, bold=True)
				else:
					value = self._value_text(key, kind)
					canvas.text(cx, row, fit(value, room), fg=WHITE if selected else TEXT, bg=bg)
					hint = "  Enter to edit" if selected and len(value) + 17 < room else ""
					if hint:
						canvas.text(cx + len(value), row, hint, fg=MUTED, bg=bg)
					self._hits.append((cx - x, row - y, cx - x + room, row - y + 1, "edit", index))
			elif kind == "toggle":
				on = bool(self.prefs.get(key))
				badge = "[ ON  ]" if on else "[ OFF ]"
				canvas.text(cx, row, badge, fg=GREEN if on else MUTED, bg=bg, bold=True)
				canvas.text(cx + 8, row, "   Space or click to toggle" if selected and room > 34 else "", fg=DIM, bg=bg)
				self._hits.append((cx - x - 1, row - y, cx - x + 9, row - y + 1, "toggle", index))
			elif kind == "reset":
				button = "[ Reset to defaults ]"
				canvas.text(cx, row, button, fg=YELLOW if selected else MUTED, bg=bg, bold=selected)
				self._hits.append((cx - x - 1, row - y, cx - x + len(button) + 1, row - y + 1, "reset", index))

		# Footer
		canvas.fill(x, footer_y, w, 1, " ", bg=PANEL)
		if self.edit_key is not None:
			key, label, _kind = FIELDS[self.selected]
			prompt = label + ": "
			canvas.text(x + 1, footer_y, prompt, fg=ACCENT, bg=PANEL, bold=True)
			room = max(1, w - 2 - len(prompt))
			shown = self.edit_text
			if len(shown) > room - 1:
				shown = shown[-(room - 1):]
			canvas.fill(x + 1 + len(prompt), footer_y, room, 1, " ", bg=PANEL_HI)
			canvas.text(x + 1 + len(prompt), footer_y, fit(shown + "█", room), fg=WHITE, bg=PANEL_HI, bold=True)
			return
		if self.message:
			canvas.text(x + 1, footer_y, fit(self.message, w - 2), fg=self._message_fg, bg=PANEL)
		else:
			hint = "Up/Down Move  Left/Right Change  Enter Edit  r Reset"
			canvas.text(x + 1, footer_y, fit(hint, w - 2), fg=MUTED, bg=PANEL)
