"""Paint: a pixel-art editor that stores pictures as boomer-paint JSON files."""

import json
import posixpath

from ..terminal import (
	ACCENT, BLUE, DARK, DIM, GREEN, MUTED, ORANGE, PANEL, PANEL_HI, PINK, RED, TEXT,
	WHITE, YELLOW, rgb,
)
from ..vfs import VFSError
from . import App, fit

# Palette index 0 means "empty / eraser". Indices 1..15 are paint colours and
# match the colours used by the sample picture shipped in /Pictures.
PALETTE = [
	("Eraser", rgb(26, 26, 32)),
	("Black", rgb(28, 28, 34)),
	("White", WHITE),
	("Red", RED),
	("Orange", ORANGE),
	("Pink", PINK),
	("Yellow", YELLOW),
	("Lime", rgb(163, 230, 53)),
	("Green", rgb(52, 148, 82)),
	("Forest", rgb(26, 92, 58)),
	("Dusk", rgb(96, 132, 200)),
	("Sky", rgb(160, 196, 255)),
	("Blue", BLUE),
	("Purple", rgb(150, 90, 220)),
	("Brown", rgb(180, 120, 80)),
	("Gray", rgb(140, 140, 150)),
]
EMPTY_BG = rgb(20, 20, 26)
TOOLS = ["draw", "erase", "fill"]
TOOL_LABELS = {"draw": "Draw", "erase": "Erase", "fill": "Fill"}
DEFAULT_W, DEFAULT_H = 48, 16


class PaintApp(App):
	app_id = "paint"
	title = "Paint"
	description = "Draw pixel art and save it as .paint files"
	default_size = (74, 20)
	min_size = (40, 12)
	icon = ["▄▀▄", "█▀█", "▀▄▀"]
	color = PINK

	def __init__(self, desktop):
		super().__init__(desktop)
		self.path = None
		self.width = DEFAULT_W
		self.height = DEFAULT_H
		self.pixels = [0] * (DEFAULT_W * DEFAULT_H)
		self.tool = "draw"
		self.color = 12
		self.dirty = False
		self.message = ""
		self.prompt = None
		self.confirm_close = False
		self._close_after_save = False
		self._last_cell = None
		self.ox = 0
		self.oy = 0
		if not self.load_path("/Pictures/Hello BoomerOS.paint", quiet=True):
			self.message = "New canvas - Tab switches tool, Ctrl+S saves."

	@property
	def vfs(self):
		return self.desktop.vfs

	def window_title(self):
		name = posixpath.basename(self.path) if self.path else "Untitled"
		return "Paint - %s%s" % (name, " *" if self.dirty else "")

	# ---------- document ----------

	def _reset_state(self, width, height, pixels, path):
		self.width = width
		self.height = height
		self.pixels = list(pixels)
		self.path = path
		self.dirty = False
		self.prompt = None
		self.confirm_close = False
		self._close_after_save = False
		self._last_cell = None
		self.ox = 0
		self.oy = 0

	def new_canvas(self, width=DEFAULT_W, height=DEFAULT_H):
		self._reset_state(width, height, [0] * (width * height), None)
		self.message = "New canvas %dx%d" % (width, height)

	def to_json(self):
		return json.dumps({
			"format": "boomer-paint",
			"version": 1,
			"width": self.width,
			"height": self.height,
			"pixels": self.pixels,
		}, separators=(",", ":"))

	def load_path(self, path, quiet=False):
		path = self.vfs.normalize(path)
		try:
			text = self.vfs.read(path)
		except (VFSError, OSError, FileNotFoundError):
			if not quiet:
				self.message = "File not found: " + path
			return False
		try:
			doc = json.loads(text)
			if not isinstance(doc, dict) or doc.get("format") != "boomer-paint":
				raise ValueError("not a boomer-paint picture")
			width = doc.get("width")
			height = doc.get("height")
			if isinstance(width, bool) or isinstance(height, bool) or not isinstance(width, int) or not isinstance(height, int):
				raise ValueError("invalid size")
			if not (1 <= width <= 200 and 1 <= height <= 120):
				raise ValueError("size is out of range")
			raw = doc.get("pixels")
			if not isinstance(raw, list) or len(raw) != width * height:
				raise ValueError("pixel data does not match size")
			pixels = []
			for value in raw:
				if isinstance(value, bool) or not isinstance(value, int):
					raise ValueError("invalid pixel data")
				pixels.append(max(0, min(len(PALETTE) - 1, value)))
		except (ValueError, TypeError):
			if not quiet:
				self.message = "Could not open %s: not a valid .paint picture." % posixpath.basename(path)
			return False
		self._reset_state(width, height, pixels, path)
		if not quiet:
			self.message = "Opened " + path
		return True

	def save_path(self, path):
		path = self.vfs.normalize(path)
		if path == "/" or self.vfs.is_dir(path):
			self.message = "That path is a folder."
			return False
		if not self.vfs.is_dir(self.vfs.parent(path)):
			self.message = "The folder does not exist: " + self.vfs.parent(path)
			return False
		try:
			self.vfs.write(path, self.to_json())
		except (VFSError, OSError) as error:
			self.message = "Could not save: %s" % error
			return False
		self.path = path
		self.dirty = False
		self.message = "Saved " + path
		refresh = getattr(self.desktop, "_refresh_files_views", None)
		if callable(refresh):
			refresh()
		return True

	# ---------- tools ----------

	def _cell_rows(self):
		return (self.height + 1) // 2

	def _cell_value(self, cx, cy):
		row = min(self.height - 1, cy * 2)
		if not (0 <= cx < self.width) or not (0 <= cy < self._cell_rows()):
			return 0
		return self.pixels[row * self.width + cx]

	def _set_cell(self, cx, cy, value):
		if not (0 <= cx < self.width) or not (0 <= cy < self._cell_rows()):
			return False
		changed = False
		for row in (cy * 2, cy * 2 + 1):
			if row >= self.height:
				continue
			index = row * self.width + cx
			if self.pixels[index] != value:
				self.pixels[index] = value
				changed = True
		if changed:
			self.dirty = True
		return changed

	def _flood_fill(self, cx, cy, value):
		target = self._cell_value(cx, cy)
		if target == value:
			return False
		rows = self._cell_rows()
		stack = [(cx, cy)]
		seen = set()
		while stack:
			x, y = stack.pop()
			if (x, y) in seen or not (0 <= x < self.width and 0 <= y < rows):
				continue
			seen.add((x, y))
			if self._cell_value(x, y) != target:
				continue
			self._set_cell(x, y, value)
			stack.extend(((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)))
		return True

	def _paint_cell(self, cx, cy, drag=False):
		if not (0 <= cx < self.width and 0 <= cy < self._cell_rows()):
			return False
		value = 0 if self.tool == "erase" else self.color
		if self.tool == "fill" and not drag:
			return self._flood_fill(cx, cy, value)
		last = self._last_cell
		changed = False
		if drag and last is not None:
			x0, y0 = last
			dx, dy = abs(cx - x0), abs(cy - y0)
			steps = max(dx, dy, 1)
			for i in range(1, steps + 1):
				x = round(x0 + (cx - x0) * i / steps)
				y = round(y0 + (cy - y0) * i / steps)
				changed = self._set_cell(x, y, value) or changed
		else:
			changed = self._set_cell(cx, cy, value)
		self._last_cell = (cx, cy)
		return changed

	def _picker(self, cx, cy):
		if not (0 <= cx < self.width and 0 <= cy < self._cell_rows()):
			return False
		self.color = self._cell_value(cx, cy)
		self.message = "Picked color: %s" % PALETTE[self.color][0]
		return True

	def _cycle_tool(self, step=1):
		index = TOOLS.index(self.tool) if self.tool in TOOLS else 0
		self.tool = TOOLS[(index + step) % len(TOOLS)]
		self.message = "Tool: " + TOOL_LABELS[self.tool]

	def _cycle_color(self, step=1):
		self.color = ((self.color - 1 + step) % (len(PALETTE) - 1)) + 1
		self.message = "Color: " + PALETTE[self.color][0]

	def _open_prompt(self, mode, initial=""):
		self.prompt = (mode, str(initial))
		self.confirm_close = False
		self.message = ""

	def _submit_prompt(self):
		mode, value = self.prompt
		value = value.strip()
		self.prompt = None
		if not value:
			self.message = "Cancelled"
			self._close_after_save = False
			return None
		if mode == "open":
			target = self.vfs.resolve(value, "/Pictures")
			if not self.vfs.exists(target) and "." not in posixpath.basename(target):
				target += ".paint"
			self.load_path(target)
			return None
		if mode == "save":
			target = self.vfs.resolve(value, "/Pictures")
			if "." not in posixpath.basename(target):
				target += ".paint"
			if not self.save_path(target):
				self._close_after_save = False
				return None
			if self._close_after_save:
				self._close_after_save = False
				self.confirm_close = False
				return "close"
		return None

	def _handle_prompt_key(self, key):
		mode, value = self.prompt
		if key.name == "esc":
			self.prompt = None
			self._close_after_save = False
			self.message = "Cancelled"
		elif key.name == "enter":
			return self._submit_prompt()
		elif key.name == "backspace":
			self.prompt = (mode, value[:-1])
		elif key.name == "ctrl+u":
			self.prompt = (mode, "")
		elif key.name == "char" and len(value) < 160:
			self.prompt = (mode, value + key.char)
		return None

	def can_close(self):
		if not self.dirty:
			return True
		self.prompt = None
		self.confirm_close = True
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
					self._close_after_save = True
					self._open_prompt("save", "/Pictures/art.paint")
					return None
				if self.save_path(self.path):
					self.confirm_close = False
					return "close"
				self.confirm_close = False
				return None
			if ch == "d":
				self.dirty = False
				self.confirm_close = False
				return "close"
		return None

	# ---------- input ----------

	def handle_key(self, key):
		if self.confirm_close:
			return self._handle_close_confirm(key)
		if self.prompt is not None:
			return self._handle_prompt_key(key)
		name = key.name
		if name == "ctrl+s":
			if not self.path:
				self._close_after_save = False
				self._open_prompt("save", "/Pictures/art.paint")
			else:
				self.save_path(self.path)
		elif name == "ctrl+o":
			self._open_prompt("open", self.path or "/Pictures/Hello BoomerOS.paint")
		elif name == "ctrl+n":
			self.new_canvas()
		elif name == "tab":
			self._cycle_tool(1)
		elif name == "delete":
			self.pixels = [0] * (self.width * self.height)
			self.dirty = True
			self.message = "Canvas cleared"
		elif name == "left":
			self._cycle_color(-1)
		elif name == "right":
			self._cycle_color(1)
		elif name == "char":
			ch = key.char.lower()
			if ch in ("d", "e", "f"):
				self.tool = {"d": "draw", "e": "erase", "f": "fill"}[ch]
				self.message = "Tool: " + TOOL_LABELS[self.tool]
			elif ch == "[":
				self._cycle_color(-1)
			elif ch == "]":
				self._cycle_color(1)
		return None

	def _view_geometry(self, w, h):
		view_w = max(1, w - 2)
		view_rows = max(1, h - 3)
		return view_w, view_rows

	def _clamp_view(self, w, h):
		view_w, view_rows = self._view_geometry(w, h)
		self.ox = max(0, min(self.ox, max(0, self.width - view_w)))
		self.oy = max(0, min(self.oy, max(0, self._cell_rows() - view_rows)))

	def handle_mouse(self, mouse, x, y, w, h):
		if self.confirm_close or self.prompt is not None:
			return False
		self._clamp_view(w, h)
		if mouse.kind == "wheel":
			delta = -3 if mouse.button == "up" else (3 if mouse.button == "down" else 0)
			if not delta:
				return False
			old = (self.ox, self.oy)
			if mouse.shift if hasattr(mouse, "shift") else False:
				self.ox += delta
			else:
				self.oy += delta
			self._clamp_view(w, h)
			return (self.ox, self.oy) != old
		if mouse.kind == "release":
			self._last_cell = None
			return False
		if mouse.kind not in ("press", "drag"):
			return False
		if y == 1 and mouse.kind == "press" and mouse.button == "left":
			index = (x - 1) // 2
			if 0 <= index < len(PALETTE):
				self.color = index
				self.message = "Color: " + PALETTE[index][0]
				return True
			return False
		if y < 2 or y > h - 2 or x < 1 or x > w - 2:
			if mouse.kind == "release":
				self._last_cell = None
			return False
		cx = self.ox + (x - 1)
		cy = self.oy + (y - 2)
		if mouse.button == "right":
			if mouse.kind == "press":
				return self._picker(cx, cy)
			return False
		if mouse.button != "left":
			return False
		if mouse.kind == "press":
			self._last_cell = None
			changed = self._paint_cell(cx, cy, drag=False)
			if self.tool == "fill":
				self._last_cell = None
			return changed or (0 <= cx < self.width and 0 <= cy < self._cell_rows()) and self.tool in ("draw", "erase", "fill")
		changed = self._paint_cell(cx, cy, drag=True)
		return changed

	def tick_interval(self):
		return None

	# ---------- rendering ----------

	def render(self, canvas, x, y, w, h, active):
		if w < 20 or h < 6:
			return
		self._clamp_view(w, h)
		header_fg = ACCENT if active else MUTED
		name = posixpath.basename(self.path) if self.path else "Untitled"
		mark = " *" if self.dirty else ""
		header = "Paint - %s%s   Tool: %s   Color: %s" % (
			name, mark, TOOL_LABELS.get(self.tool, self.tool), PALETTE[self.color][0],
		)
		canvas.fill(x, y, w, 1, " ", bg=PANEL)
		canvas.text(x + 1, y, fit(header, w - 2), fg=header_fg, bg=PANEL, bold=True)

		# Palette row: one 2-character swatch per colour, starting at local x=1.
		prow = y + 1
		canvas.fill(x, prow, w, 1, " ", bg=PANEL_HI)
		for index, (_label, color) in enumerate(PALETTE):
			sx = x + 1 + index * 2
			if sx + 1 >= x + w:
				break
			selected = index == self.color
			bg = WHITE if selected else PANEL_HI
			swatch = "▒▒" if index == 0 else "██"
			canvas.text(sx, prow, swatch, fg=color, bg=bg, bold=selected)

		top = y + 2
		footer_y = y + h - 1
		view_h = max(0, footer_y - top)
		view_w = max(0, w - 2)
		canvas.fill(x + 1, top, view_w, view_h, " ", bg=EMPTY_BG)
		for ry in range(view_h):
			cy = self.oy + ry
			if cy >= self._cell_rows():
				break
			top_row = cy * 2
			bottom_row = top_row + 1
			for rx in range(view_w):
				cx = self.ox + rx
				if cx >= self.width:
					break
				top_val = self.pixels[top_row * self.width + cx] if top_row < self.height else 0
				bottom_val = self.pixels[bottom_row * self.width + cx] if bottom_row < self.height else 0
				if top_val == 0 and bottom_val == 0:
					continue
				fg = PALETTE[top_val][1] if top_val else EMPTY_BG
				bg = PALETTE[bottom_val][1] if bottom_val else EMPTY_BG
				canvas.put(x + 1 + rx, top + ry, "▀", fg=fg, bg=bg, bold=False)

		# Scroll indicators if the picture is larger than the viewport.
		if self.width > view_w and view_h > 0:
			tag = "↔"
			canvas.put(x + w - 1, top, tag, fg=MUTED, bg=DARK)
		if self._cell_rows() > view_h and view_h > 0:
			tag = "↕"
			canvas.put(x + w - 1, footer_y - 1, tag, fg=MUTED, bg=DARK)

		# Footer
		canvas.fill(x, footer_y, w, 1, " ", bg=PANEL)
		if self.confirm_close:
			canvas.fill(x, footer_y, w, 1, " ", bg=PANEL_HI)
			canvas.text(x + 1, footer_y, fit("Unsaved changes:  s Save   d Discard   Esc Cancel", w - 2),
				fg=YELLOW, bg=PANEL_HI, bold=True)
			return
		if self.prompt is not None:
			mode, value = self.prompt
			label = "Save as: " if mode == "save" else "Open: "
			canvas.text(x + 1, footer_y, label, fg=ACCENT, bg=PANEL, bold=True)
			room = max(1, w - 2 - len(label))
			shown = value
			if len(shown) > room - 1:
				shown = shown[-(room - 1):]
			canvas.fill(x + 1 + len(label), footer_y, room, 1, " ", bg=PANEL_HI)
			canvas.text(x + 1 + len(label), footer_y, fit(shown + "█", room), fg=WHITE, bg=PANEL_HI, bold=True)
			return
		if self.message:
			fg = RED if self.message.startswith(("Could not", "File not found", "That path", "The folder")) else MUTED
			canvas.text(x + 1, footer_y, fit(self.message, w - 2), fg=fg, bg=PANEL)
		else:
			hint = "Tab Tool  [ ] Color  Ctrl+S Save  Ctrl+O Open  Del Clear"
			canvas.text(x + 1, footer_y, fit(hint, w - 2), fg=MUTED, bg=PANEL)
