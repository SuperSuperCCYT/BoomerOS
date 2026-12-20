import time

from ..terminal import ACCENT, BLACK, DARK, MUTED, PANEL, TEXT, YELLOW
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
		self.load_document("/Documents/Welcome.txt")

	def window_title(self):
		return f"Notepad - {self.path.rsplit('/', 1)[-1]}" if self.path else "Notepad"

	def load_document(self, path):
		self.path = path
		self.text = self.desktop.vfs.read(path)
		self.cursor = 0
		self.dirty = False
		self.scroll = 0
		self.follow = True
		self.message = "Opened " + path.rsplit("/", 1)[-1]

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

	def handle_mouse(self, mouse, x, y, w, h):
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
		if name == "ctrl+s":
			self.save()
			return None

		self.follow = True
		width = max(1, getattr(self, "_last_width", 60))
		lines, segments, cline, ccol = self._layout(width)

		if name == "char":
			self.text = self.text[:self.cursor] + key.char + self.text[self.cursor:]
			self.cursor += len(key.char)
			self.dirty = True
			self.message = ""
		elif name == "enter":
			self.text = self.text[:self.cursor] + "\n" + self.text[self.cursor:]
			self.cursor += 1
			self.dirty = True
			self.message = ""
		elif name == "backspace":
			if self.cursor > 0:
				self.text = self.text[:self.cursor - 1] + self.text[self.cursor:]
				self.cursor -= 1
				self.dirty = True
				self.message = ""
		elif name == "delete":
			if self.cursor < len(self.text):
				self.text = self.text[:self.cursor] + self.text[self.cursor + 1:]
				self.dirty = True
				self.message = ""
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
		return None

	def save(self):
		if not self.path:
			self.message = "No file path"
			return
		self.desktop.vfs.write(self.path, self.text)
		self.dirty = False
		self.message = "Saved " + time.strftime("%H:%M:%S")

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
		status = self.message if self.message else "Ctrl+S Save  Click/Arrows Move  Enter New line  Wheel Scroll"
		canvas.text(x + 1, footer_y, fit(status, w - 2), fg=MUTED, bg=PANEL)
