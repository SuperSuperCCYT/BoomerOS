"""Reusable multi-line code editor widget used by App Maker and App Editor."""

import bisect

from ..terminal import ACCENT, BLACK, DARK, DIM, MUTED, PANEL, TEXT, WHITE, mix
from . import fit


class CodeEditor:
	def __init__(self, text="", show_numbers=True):
		self.show_numbers = show_numbers
		self.text = ""
		self.cursor = 0
		self.scroll = 0
		self.hscroll = 0
		self.follow = True
		self.dirty = False
		self._last_h = 8
		self._last_w = 40
		self.set_text(text)

	def set_text(self, text):
		text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
		self.text = text
		self.cursor = 0
		self.scroll = 0
		self.hscroll = 0
		self.follow = True
		self.dirty = False

	def mark_clean(self):
		self.dirty = False

	def _starts(self):
		starts = [0]
		index = self.text.find("\n")
		while index >= 0:
			starts.append(index + 1)
			index = self.text.find("\n", index + 1)
		return starts

	def _line_count(self):
		return self.text.count("\n") + 1

	def _bounds(self, starts, line):
		start = starts[line]
		if line + 1 < len(starts):
			end = starts[line + 1] - 1
		else:
			end = len(self.text)
		return start, end

	def cursor_line_col(self, starts=None):
		if starts is None:
			starts = self._starts()
		line = max(0, min(len(starts) - 1, bisect.bisect_right(starts, self.cursor) - 1))
		return line, self.cursor - starts[line]

	def _gutter_width(self, width, total_lines):
		if not self.show_numbers or width < 8:
			return 0, 0
		num_w = len(str(max(1, total_lines)))
		if num_w + 3 > width:
			return 0, 0
		return num_w + 1, num_w

	def _ensure_visible(self, width, height, starts, line, col):
		total = len(starts)
		height = max(1, height)
		if self.follow:
			if line < self.scroll:
				self.scroll = line
			elif line >= self.scroll + height:
				self.scroll = line - height + 1
		self.scroll = max(0, min(self.scroll, max(0, total - height)))
		gutter_w, _ = self._gutter_width(width, total)
		code_w = max(1, width - gutter_w)
		if col < self.hscroll:
			self.hscroll = col
		elif col >= self.hscroll + code_w:
			self.hscroll = col - code_w + 1
		self.hscroll = max(0, self.hscroll)

	def handle_key(self, key):
		name = key.name
		if name == "char":
			ch = key.char
			if not ch or any(ord(c) < 32 for c in ch):
				return False
			self.text = self.text[:self.cursor] + ch + self.text[self.cursor:]
			self.cursor += len(ch)
			self.dirty = True
			self.follow = True
			return True
		if name == "tab":
			self.text = self.text[:self.cursor] + "  " + self.text[self.cursor:]
			self.cursor += 2
			self.dirty = True
			self.follow = True
			return True
		if name == "enter":
			line_start = self.text.rfind("\n", 0, self.cursor) + 1
			before = self.text[line_start:self.cursor]
			indent = before[: len(before) - len(before.lstrip(" \t"))]
			if before.rstrip().endswith(":"):
				indent += "  "
			insert = "\n" + indent
			self.text = self.text[:self.cursor] + insert + self.text[self.cursor:]
			self.cursor += len(insert)
			self.dirty = True
			self.follow = True
			return True
		if name == "backspace":
			if self.cursor > 0:
				self.text = self.text[:self.cursor - 1] + self.text[self.cursor:]
				self.cursor -= 1
				self.dirty = True
			self.follow = True
			return True
		if name == "delete":
			if self.cursor < len(self.text):
				self.text = self.text[:self.cursor] + self.text[self.cursor + 1:]
				self.dirty = True
			return True
		if name in ("left", "right"):
			if name == "left":
				self.cursor = max(0, self.cursor - 1)
			else:
				self.cursor = min(len(self.text), self.cursor + 1)
			self.follow = True
			return True
		if name in ("up", "down"):
			starts = self._starts()
			line, col = self.cursor_line_col(starts)
			target = line - 1 if name == "up" else line + 1
			if 0 <= target < len(starts):
				start, end = self._bounds(starts, target)
				self.cursor = start + min(col, end - start)
			self.follow = True
			return True
		if name in ("pgup", "pgdn"):
			starts = self._starts()
			line, col = self.cursor_line_col(starts)
			step = max(1, self._last_h - 1)
			target = max(0, min(len(starts) - 1, line - step if name == "pgup" else line + step))
			start, end = self._bounds(starts, target)
			self.cursor = start + min(col, end - start)
			self.follow = True
			return True
		if name == "home":
			starts = self._starts()
			line, _ = self.cursor_line_col(starts)
			self.cursor = starts[line]
			self.follow = True
			return True
		if name == "end":
			starts = self._starts()
			line, _ = self.cursor_line_col(starts)
			_, end = self._bounds(starts, line)
			self.cursor = end
			self.follow = True
			return True
		return False

	def handle_mouse(self, mouse, x, y, width, height):
		starts = self._starts()
		if mouse.kind == "wheel":
			delta = -3 if mouse.button == "up" else (3 if mouse.button == "down" else 0)
			if not delta:
				return False
			max_scroll = max(0, len(starts) - max(1, height))
			new_scroll = max(0, min(max_scroll, self.scroll + delta))
			if new_scroll == self.scroll:
				return False
			self.scroll = new_scroll
			self.follow = False
			return True
		if mouse.kind == "press" and mouse.button == "left":
			if not (0 <= y < max(1, height)) or not (0 <= x < max(1, width)):
				return False
			line = self.scroll + y
			if line < len(starts):
				start, end = self._bounds(starts, line)
				gutter_w, _ = self._gutter_width(width, len(starts))
				col = self.hscroll + max(0, x - gutter_w)
				self.cursor = start + max(0, min(col, end - start))
			else:
				self.cursor = len(self.text)
			self.follow = True
			return True
		return False

	def render(self, canvas, x, y, width, height, focused=True):
		if width < 2 or height < 1:
			return
		self._last_w = width
		self._last_h = height
		canvas.fill(x, y, width, height, " ", bg=DARK)
		starts = self._starts()
		total = len(starts)
		line, col = self.cursor_line_col(starts)
		self._ensure_visible(width, height, starts, line, col)
		gutter_w, num_w = self._gutter_width(width, total)
		code_w = max(1, width - gutter_w)
		gutter_fg = mix(DARK, WHITE, 0.25)
		for row in range(height):
			row_y = y + row
			index = self.scroll + row
			if gutter_w:
				if index < total:
					number = str(index + 1).rjust(num_w)
					canvas.text(x, row_y, number, fg=DIM, bg=DARK)
					canvas.put(x + num_w, row_y, "│", fg=gutter_fg, bg=DARK)
			if index >= total:
				continue
			start, end = self._bounds(starts, index)
			raw = self.text[start:end].replace("\t", "    ")
			segment = raw[self.hscroll:self.hscroll + code_w]
			if segment:
				canvas.text(x + gutter_w, row_y, fit(segment, code_w), fg=TEXT, bg=DARK, max_width=code_w)
			if focused and index == line and self.hscroll <= col < self.hscroll + code_w:
				sx = x + gutter_w + (col - self.hscroll)
				ch = raw[col] if col < len(raw) else " "
				canvas.put(sx, row_y, ch, fg=BLACK, bg=ACCENT, bold=True)
