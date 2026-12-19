from ..terminal import ACCENT, BLACK, BLUE, DARK, DIM, MUTED, PANEL, PANEL_HI, TEXT
from . import App, fit

FOLDER_ICON = "▸"
FILE_ICON = "≡"


class FilesApp(App):
	app_id = "files"
	title = "Files"
	description = "Browse folders and open notes"
	default_size = (58, 18)
	min_size = (32, 9)
	icon = ["╭─╮", "│▸│", "╰─╯"]
	color = BLUE

	def __init__(self, desktop):
		super().__init__(desktop)
		self.cwd = "/"
		self.selected = 0
		self.scroll = 0
		self.new_name = None
		self.message = ""
		self._entries = []
		self.refresh()

	def refresh(self, keep=None):
		self._entries = self.desktop.vfs.list_dir(self.cwd)
		if keep is not None:
			for i, entry in enumerate(self._entries):
				if entry[2] == keep:
					self.selected = i
					break
		self.selected = max(0, min(self.selected, max(0, len(self._entries) - 1)))
		self.scroll = min(self.scroll, self.selected)

	@property
	def vfs(self):
		return self.desktop.vfs

	def window_title(self):
		return "Files - " + self.breadcrumb()

	def breadcrumb(self):
		if self.cwd == "/":
			return "Home"
		return "Home > " + " > ".join(part for part in self.cwd.split("/") if part)

	def handle_key(self, key):
		if self.new_name is not None:
			return self._handle_new_name(key)

		entries = self._entries
		if key.name == "up":
			if entries:
				self.selected = max(0, self.selected - 1)
		elif key.name == "down":
			if entries:
				self.selected = min(len(entries) - 1, self.selected + 1)
		elif key.name in ("pgup",):
			self.selected = max(0, self.selected - 8)
		elif key.name in ("pgdn",):
			if entries:
				self.selected = min(len(entries) - 1, self.selected + 8)
		elif key.name == "home":
			self.selected = 0
		elif key.name == "end":
			if entries:
				self.selected = len(entries) - 1
		elif key.name == "backspace":
			if self.cwd != "/":
				old = self.cwd
				self.cwd = self.vfs.parent(self.cwd)
				self.selected = 0
				self.scroll = 0
				self.refresh(keep=old)
		elif key.name == "enter":
			if entries:
				name, is_dir, full = entries[self.selected]
				if is_dir:
					self.cwd = full
					self.selected = 0
					self.scroll = 0
					self.refresh()
				else:
					self.message = ""
					self.desktop.open_document(full)
		elif key.name == "char" and key.char.lower() == "n":
			self.new_name = ""
			self.message = ""
		elif key.name == "char" and key.char.lower() == "r":
			self.refresh()
			self.message = "Refreshed"
		return None

	def _handle_new_name(self, key):
		if key.name == "esc":
			self.new_name = None
		elif key.name == "enter":
			name = self.new_name.strip()
			if not name:
				self.new_name = None
				return None
			if "/" in name or "\\" in name or name in (".", ".."):
				self.message = "Invalid name"
				return None
			if "." not in name:
				name += ".txt"
			base = "" if self.cwd == "/" else self.cwd
			path = base + "/" + name
			if self.vfs.exists(path) or self.vfs.is_dir(path):
				self.message = "A file with that name already exists"
				return None
			self.vfs.write(path, "")
			self.new_name = None
			self.message = "Created " + name
			self.refresh(keep=path)
			self.desktop.open_document(path)
		elif key.name == "backspace":
			self.new_name = self.new_name[:-1]
		elif key.name == "char" and len(self.new_name) < 40:
			self.new_name += key.char
		return None

	def render(self, canvas, x, y, w, h, active):
		if w < 10 or h < 3:
			return
		# Toolbar / current path
		canvas.text(x, y, fit(self.breadcrumb(), w), fg=ACCENT, bg=PANEL, bold=True, max_width=w)
		list_top = y + 1
		footer_h = 2 if h >= 6 else 1
		list_h = max(0, h - 1 - footer_h)
		entries = self._entries

		if self.selected < self.scroll:
			self.scroll = self.selected
		if self.selected >= self.scroll + max(1, list_h):
			self.scroll = self.selected - list_h + 1
		self.scroll = max(0, min(self.scroll, max(0, len(entries) - list_h)))

		for row in range(list_h):
			cy = list_top + row
			canvas.fill(x, cy, w, 1, " ", bg=DARK)
			index = self.scroll + row
			if index >= len(entries):
				continue
			name, is_dir, full = entries[index]
			selected = index == self.selected
			fg = BLACK if selected else (BLUE if is_dir else TEXT)
			bg = ACCENT if selected else DARK
			prefix = (FOLDER_ICON + " ") if is_dir else (FILE_ICON + " ")
			bg_text = bg
			canvas.fill(x, cy, w, 1, " ", fg=fg, bg=bg_text)
			canvas.text(x + 1, cy, prefix, fg=fg, bg=bg, bold=True)
			icon_w = len(prefix)
			canvas.text(x + 1 + icon_w, cy, fit(name, max(1, w - icon_w - 2)), fg=fg, bg=bg, bold=selected)

		footer_y = y + h - footer_h
		canvas.fill(x, footer_y, w, footer_h, " ", bg=PANEL)
		if self.new_name is not None:
			canvas.text(x + 1, footer_y, "New note: ", fg=MUTED, bg=PANEL)
			label = fit(self.new_name + "█", max(1, w - 13))
			canvas.text(x + 11, footer_y, label, fg=WHITE, bg=PANEL_HI, bold=True)
			if footer_h > 1:
				canvas.text(x + 1, footer_y + 1, "Enter create  Esc cancel", fg=DIM, bg=PANEL)
		else:
			info = self.message or f"{len(entries)} item(s)"
			canvas.text(x + 1, footer_y, fit(info, w - 2), fg=MUTED, bg=PANEL)
			if footer_h > 1:
				hint = "Enter Open  Bksp Up  n New note  r Refresh"
				canvas.text(x + 1, footer_y + 1, fit(hint, w - 2), fg=DIM, bg=PANEL)
