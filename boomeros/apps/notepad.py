import time

from ..terminal import ACCENT, BLACK, DARK, DIM, MUTED, PANEL, PANEL_HI, RED, TEXT, WHITE, YELLOW
from ..vfs import VFSError
from . import App, fit


class NotepadApp(App):
	app_id = "notepad"
	title = "Notepad"
	description = "Write and save notes"
	default_size = (74, 20)
	min_size = (36, 9)
	icon = ["┌──", "│≡ ", "└──"]
	color = YELLOW

	def __init__(self, desktop):
		super().__init__(desktop)
		self.path = None
		self.text = ""
		self.cursor = 0
		self.dirty = False
		self.scroll = 0
		self.follow = True
		self.message = ""
		self._saved_text = ""
		self._undo = []
		self._redo = []
		self.prompt = None
		self.confirm_close = False
		self.load_document("/Documents/Welcome.txt")

	@property
	def vfs(self):
		return self.desktop.vfs

	def window_title(self):
		title = f"Notepad - {self.path.rsplit('/', 1)[-1]}" if self.path else "Notepad"
		return title + (" *" if self.dirty else "")

	def load_document(self, path):
		path = self.vfs.normalize(path)
		self.path = path
		self.text = self.vfs.read(path)
		self.cursor = 0
		self.dirty = False
		self._saved_text = self.text
		self._undo = []
		self._redo = []
		self.prompt = None
		self.confirm_close = False
		self.scroll = 0
		self.follow = True
		self.message = "Opened " + path.rsplit("/", 1)[-1]

	def _new_document(self):
		self.path = None
		self.text = ""
		self.cursor = 0
		self.dirty = False
		self._saved_text = ""
		self._undo = []
		self._redo = []
		self.prompt = None
		self.confirm_close = False
		self.scroll = 0
		self.follow = True
		self.message = "New document"

	def _layout(self, width):
		"""Return (visual_lines, segments, cursor_line, cursor_col)."""
		width = max(1, width)
		lines = []
		segments = []
		text = self.text
		n = len(text)
		logical = []
		start = 0
		for i, ch in enumerate(text):
			if ch == "\n":
				logical.append((start, i))
				start = i + 1
		logical.append((start, n))

		for ls, le in logical:
			if ls == le:
				lines.append("")
				segments.append((ls, le))
				continue
			p = ls
			while p < le:
				q = min(le, p + width)
				lines.append(text[p:q])
				segments.append((p, q))
				p = q

		# A cursor sitting exactly on a soft-wrap boundary belongs to the
		# start of the next visual line, not the end of the previous one.
		cursor_line, cursor_col = len(segments) - 1, len(lines[-1])
		for i, (ss, se) in enumerate(segments):
			if ss <= self.cursor < se:
				cursor_line = i
				cursor_col = self.cursor - ss
				break
			if self.cursor == se and (i + 1 >= len(segments) or segments[i + 1][0] != se):
				cursor_line = i
				cursor_col = se - ss
		return lines, segments, cursor_line, cursor_col

	# ---------- editing history ----------

	def _push_undo(self):
		self._undo.append((self.text, self.cursor))
		if len(self._undo) > 100:
			self._undo = self._undo[-100:]
		self._redo = []

	def _replace(self, text, cursor):
		self._push_undo()
		self.text = text
		self.cursor = cursor
		self.dirty = True
		self.message = ""

	def undo(self):
		if not self._undo:
			self.message = "Nothing to undo"
			return
		self._redo.append((self.text, self.cursor))
		self.text, self.cursor = self._undo.pop()
		self.dirty = self.text != self._saved_text
		self.follow = True
		self.message = "Undone"

	def redo(self):
		if not self._redo:
			self.message = "Nothing to redo"
			return
		self._undo.append((self.text, self.cursor))
		self.text, self.cursor = self._redo.pop()
		self.dirty = self.text != self._saved_text
		self.follow = True
		self.message = "Redone"

	# ---------- saving and prompts ----------

	def save(self):
		if not self.path:
			return False
		try:
			self.desktop.vfs.write(self.path, self.text)
		except (VFSError, OSError) as error:
			self.message = str(error) or "Could not save"
			return False
		self.dirty = False
		self._saved_text = self.text
		self.message = "Saved " + time.strftime("%H:%M:%S")
		return True

	def _default_dir(self):
		if self.path and "/" in self.path:
			return self.vfs.parent(self.path)
		return "/Documents"

	def _prompt_label(self):
		if not self.prompt:
			return ""
		mode = self.prompt[0]
		if mode == "find":
			return "Find: "
		if mode == "open":
			return "Open: "
		if mode == "save_as":
			return "Save as: "
		return ""

	def _open_prompt(self, mode, initial=""):
		self.prompt = (mode, str(initial))
		self.confirm_close = False
		self.message = ""

	def _submit_prompt(self):
		mode, value = self.prompt
		value = value.strip()
		self.prompt = None
		if mode == "find":
			if not value:
				self.message = "Find cancelled"
				return
			needle = value.casefold()
			haystack = self.text.casefold()
			if needle not in haystack:
				self.message = 'Not found: "%s"' % value
				return
			index = haystack.find(needle, min(len(self.text), self.cursor + 1))
			if index < 0:
				index = haystack.find(needle)
			self.cursor = index
			self.follow = True
			self.message = 'Found "%s" at %d' % (value, index)
			return
		if mode == "open":
			if not value:
				self.message = "Open cancelled"
				return
			target = self.vfs.resolve(value, self._default_dir())
			if not self.vfs.exists(target) and "." not in target.rsplit("/", 1)[-1]:
				if self.vfs.exists(target + ".txt"):
					target = target + ".txt"
			if not self.vfs.exists(target):
				self.message = "File not found: " + value
				return
			if self.vfs.is_dir(target):
				self.message = "That path is a folder: " + value
				return
			known = self.window_title()
			self.load_document(target)
			self.message = "Opened " + target.rsplit("/", 1)[-1]
			return
		if mode == "save_as":
			if not value:
				self.message = "Save cancelled"
				return
			target = self.vfs.resolve(value, self._default_dir())
			if self.vfs.is_dir(target) or target == "/":
				self.message = "That path is a folder."
				return
			if "/" not in target.lstrip("/") and target.count("/") == 1 and not value.startswith("/"):
				target = self.vfs.resolve(value, self._default_dir())
			old_path = self.path
			self.path = target
			if not self.save():
				self.path = old_path
				return

	def can_close(self):
		if not self.dirty:
			return True
		self.confirm_close = True
		self.prompt = None
		return False

	def _handle_close_confirm(self, key):
		if key.name == "esc":
			self.confirm_close = False
			return None
		if key.name == "char":
			ch = key.char.lower()
			if ch == "s":
				if not self.path:
					self.confirm_close = False
					self._open_prompt("save_as", "/Documents/Untitled.txt")
					return None
				if self.save():
					self.confirm_close = False
					return "close"
				self.confirm_close = False
				return None
			if ch == "d":
				self.dirty = False
				self.confirm_close = False
				return "close"
		return None

	def _handle_prompt_key(self, key):
		mode, value = self.prompt
		if key.name == "esc":
			self.prompt = None
			self.message = ""
		elif key.name == "enter":
			self._submit_prompt()
		elif key.name == "backspace":
			self.prompt = (mode, value[:-1])
		elif key.name == "char" and len(value) < 160:
			self.prompt = (mode, value + key.char)
		return None

	# ---------- input ----------

	def handle_mouse(self, mouse, x, y, w, h):
		if self.prompt is not None or self.confirm_close:
			return False
		width = max(1, w - 2)
		editor_h = max(1, h - 2)
		if mouse.kind == "wheel":
			delta = -3 if mouse.button == "up" else (3 if mouse.button == "down" else 0)
			if not delta:
				return False
			lines, _, _, _ = self._layout(width)
			new_scroll = max(0, min(max(0, len(lines) - editor_h), self.scroll + delta))
			if new_scroll == self.scroll:
				return False
			self.follow = False
			self.scroll = new_scroll
			return True
		if mouse.kind == "press" and mouse.button == "left":
			row = y - 1
			if 0 <= row < editor_h and 0 <= x < w:
				lines, segments, _, _ = self._layout(width)
				self.follow = True
				index = self.scroll + row
				if index < len(lines):
					ss, se = segments[index]
					col = max(0, min(x - 1, se - ss))
					self.cursor = ss + col
				else:
					self.cursor = len(self.text)
				return True
		return False

	def handle_key(self, key):
		name = key.name
		if self.confirm_close:
			return self._handle_close_confirm(key)
		if self.prompt is not None:
			return self._handle_prompt_key(key)
		if name == "ctrl+s":
			if not self.path:
				self._open_prompt("save_as", "/Documents/Untitled.txt")
			else:
				self.save()
			return None
		if name == "ctrl+t":
			initial = self.path or "/Documents/Untitled.txt"
			self._open_prompt("save_as", initial)
			return None
		if name == "ctrl+o":
			initial = self._default_dir().rstrip("/") + "/"
			self._open_prompt("open", initial)
			return None
		if name == "ctrl+n":
			self._new_document()
			return None
		if name == "ctrl+f":
			self._open_prompt("find", "")
			return None
		if name == "ctrl+z":
			self.undo()
			return None
		if name == "ctrl+y":
			self.redo()
			return None

		self.follow = True
		width = max(1, getattr(self, "_last_width", 60))
		lines, segments, cline, ccol = self._layout(width)

		if name == "char":
			self._replace(self.text[:self.cursor] + key.char + self.text[self.cursor:], self.cursor + len(key.char))
		elif name == "tab":
			insert = "  "
			self._replace(self.text[:self.cursor] + insert + self.text[self.cursor:], self.cursor + len(insert))
		elif name == "enter":
			self._replace(self.text[:self.cursor] + "\n" + self.text[self.cursor:], self.cursor + 1)
		elif name == "backspace":
			if self.cursor > 0:
				self._replace(self.text[:self.cursor - 1] + self.text[self.cursor:], self.cursor - 1)
		elif name == "delete":
			if self.cursor < len(self.text):
				self._replace(self.text[:self.cursor] + self.text[self.cursor + 1:], self.cursor)
		elif name == "left":
			self.cursor = max(0, self.cursor - 1)
		elif name == "right":
			self.cursor = min(len(self.text), self.cursor + 1)
		elif name == "up":
			if cline > 0:
				ss, se = segments[cline - 1]
				self.cursor = ss + min(ccol, se - ss)
		elif name == "down":
			if cline + 1 < len(segments):
				ss, se = segments[cline + 1]
				self.cursor = ss + min(ccol, se - ss)
		elif name == "home":
			ss, _ = segments[cline]
			self.cursor = ss
		elif name == "end":
			ss, se = segments[cline]
			self.cursor = se
		elif name == "pgup":
			self.cursor = self._page_cursor(segments, cline, -max(1, getattr(self, "_last_editor_h", 10)))
		elif name == "pgdn":
			self.cursor = self._page_cursor(segments, cline, max(1, getattr(self, "_last_editor_h", 10)))
		return None

	def _page_cursor(self, segments, cline, delta):
		target = max(0, min(len(segments) - 1, cline + delta))
		width = max(1, getattr(self, "_last_width", 60))
		_lines, _segments, _cl, ccol = self._layout(width)
		ss, se = segments[target]
		return ss + min(ccol, se - ss)

	# ---------- rendering ----------

	def render(self, canvas, x, y, w, h, active):
		if w < 10 or h < 3:
			return
		self._last_width = max(1, w - 2)
		header_fg = ACCENT if active else MUTED
		name = self.path.rsplit("/", 1)[-1] if self.path else "Untitled"
		mark = "*" if self.dirty else ""
		header = f"{mark}{name}  {self.path or ''}"
		canvas.fill(x, y, w, 1, " ", bg=PANEL)
		canvas.text(x + 1, y, fit(header, w - 2), fg=header_fg, bg=PANEL, bold=True)

		editor_top = y + 1
		footer_h = 1
		editor_h = max(1, h - 1 - footer_h)
		self._last_editor_h = editor_h
		width = max(1, w - 2)
		lines, segments, cline, ccol = self._layout(width)

		if self.follow:
			if cline < self.scroll:
				self.scroll = cline
			if cline >= self.scroll + editor_h:
				self.scroll = cline - editor_h + 1
		self.scroll = max(0, min(self.scroll, max(0, len(lines) - editor_h)))

		for row in range(editor_h):
			cy = editor_top + row
			canvas.fill(x, cy, w, 1, " ", bg=DARK)
			index = self.scroll + row
			if index >= len(lines):
				continue
			line = lines[index]
			canvas.text(x + 1, cy, fit(line, width), fg=TEXT, bg=DARK, max_width=width)
			if index == cline:
				# The right padding column can show the cursor at line end.
				if ccol <= width:
					ch = line[ccol] if ccol < len(line) else " "
					canvas.put(x + 1 + ccol, cy, ch, fg=BLACK, bg=ACCENT, bold=True)

		footer_y = y + h - 1
		canvas.fill(x, footer_y, w, 1, " ", bg=PANEL)
		if self.confirm_close:
			canvas.fill(x, footer_y, w, 1, " ", bg=PANEL_HI)
			canvas.text(
				x + 1, footer_y,
				fit("Unsaved changes:  s Save   d Discard   Esc Cancel", w - 2),
				fg=YELLOW, bg=PANEL_HI, bold=True,
			)
			return
		if self.prompt is not None:
			mode, value = self.prompt
			label = self._prompt_label()
			canvas.text(x + 1, footer_y, label, fg=ACCENT, bg=PANEL, bold=True)
			room = max(1, w - 2 - len(label))
			shown = value
			if len(shown) > room - 1:
				shown = shown[-(room - 1):]
			canvas.fill(x + 1 + len(label), footer_y, room, 1, " ", bg=PANEL_HI)
			canvas.text(x + 1 + len(label), footer_y, shown + "█", fg=WHITE, bg=PANEL_HI, bold=True, max_width=room)
			return
		if self.message:
			status = self.message
			fg = RED if self.message.startswith(("File not found", "That path", "Not found", "Could not", "The folder")) else MUTED
		else:
			state = "Modified" if self.dirty else "Saved"
			status = f"Ln {cline + 1}, Col {ccol + 1}  {state}  Ctrl+S Save  Ctrl+F Find  Ctrl+Z Undo"
			fg = MUTED
		canvas.text(x + 1, footer_y, fit(status, w - 2), fg=fg, bg=PANEL)
