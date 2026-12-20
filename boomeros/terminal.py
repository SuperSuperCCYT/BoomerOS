import os
import select
import shutil
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from functools import lru_cache

try:
	import msvcrt
except ImportError:
	msvcrt = None

try:
	import termios
	import tty
except ImportError:
	termios = None
	tty = None


# ---------- colors (xterm 256) ----------

@lru_cache(maxsize=2048)
def rgb(r, g, b):
	r6 = max(0, min(5, round(r / 255 * 5)))
	g6 = max(0, min(5, round(g / 255 * 5)))
	b6 = max(0, min(5, round(b / 255 * 5)))
	return 16 + 36 * r6 + 6 * g6 + b6


def gray(level):
	"""level 0..23 -> grayscale ramp entry."""
	return 232 + max(0, min(23, level))

@lru_cache(maxsize=2048)
def mix(a, b, t):
	"""Mix two xterm color indices."""
	t = max(0.0, min(1.0, t))
	ra, ga, ba = _rgb_of(a)
	rb, gb, bb = _rgb_of(b)
	return rgb(
		ra * (1 - t) + rb * t,
		ga * (1 - t) + gb * t,
		ba * (1 - t) + bb * t,
	)


@lru_cache(maxsize=2048)
def _cube_value(index):
	if index < 16:
		return 0
	index -= 16
	return ((index // 36 % 6) * 51, (index // 6 % 6) * 51, (index % 6) * 51)

@lru_cache(maxsize=512)
def _rgb_of(index):
	if index >= 232:
		level = 8 + (index - 232) * 10
		return level, level, level
	if index >= 16:
		return _cube_value(index)
	return (0, 0, 0)


# ---------- palette ----------

WHITE = 255
TEXT = 252
MUTED = 245
DIM = 240
BLACK = 16
DARK = 233
PANEL = 235
PANEL_HI = 238
ACCENT = rgb(94, 234, 212)      # teal
ACCENT_DIM = rgb(45, 140, 130)
BLUE = rgb(96, 165, 250)
PURPLE = rgb(167, 139, 250)
PINK = rgb(244, 114, 182)
GREEN = rgb(74, 222, 128)
YELLOW = rgb(250, 204, 21)
ORANGE = rgb(251, 146, 60)
RED = rgb(248, 113, 113)
VIOLET = rgb(139, 92, 246)


# ---------- canvas ----------

class Canvas:
	def __init__(self, width, height):
		self.w = max(1, width)
		self.h = max(1, height)
		self.ch = [[" "] * self.w for _ in range(self.h)]
		self.fg = [[TEXT] * self.w for _ in range(self.h)]
		self.bg = [[BLACK] * self.w for _ in range(self.h)]
		self.bold = [[False] * self.w for _ in range(self.h)]

	def put(self, x, y, ch, fg=None, bg=None, bold=False):
		if 0 <= x < self.w and 0 <= y < self.h:
			self.ch[y][x] = ch[0] if ch else " "
			if fg is not None:
				self.fg[y][x] = fg
			if bg is not None:
				self.bg[y][x] = bg
			self.bold[y][x] = bold

	def fill(self, x, y, w, h, ch=" ", fg=None, bg=None, bold=False):
		x0 = max(0, x)
		x1 = min(self.w, x + w)
		y0 = max(0, y)
		y1 = min(self.h, y + h)
		if x0 >= x1 or y0 >= y1:
			return
		n = x1 - x0
		ch_row = [ch] * n
		fg_row = [fg] * n if fg is not None else None
		bg_row = [bg] * n if bg is not None else None
		bold_row = [bold] * n
		for yy in range(y0, y1):
			self.ch[yy][x0:x1] = ch_row
			if fg_row is not None:
				self.fg[yy][x0:x1] = fg_row
			if bg_row is not None:
				self.bg[yy][x0:x1] = bg_row
			self.bold[yy][x0:x1] = bold_row

	def text(self, x, y, s, fg=None, bg=None, bold=False, max_width=None):
		if y < 0 or y >= self.h or not s:
			return
		limit = self.w if max_width is None else min(self.w, x + max_width)
		if x >= limit:
			return
		nl = s.find("\n")
		if nl >= 0:
			s = s[:nl]
		x0 = max(0, x)
		x1 = min(limit, x + len(s))
		if x0 >= x1:
			return
		n = x1 - x0
		self.ch[y][x0:x1] = s[x0 - x:x1 - x]
		if fg is not None:
			self.fg[y][x0:x1] = [fg] * n
		if bg is not None:
			self.bg[y][x0:x1] = [bg] * n
		self.bold[y][x0:x1] = [bold] * n

	def plain(self):
		return "\n".join("".join(row) for row in self.ch)

	def render(self):
		parts = []
		for y in range(self.h):
			parts.append(f"\x1b[{y + 1};1H")
			run = []
			cur = None
			for x in range(self.w):
				style = (self.fg[y][x], self.bg[y][x], self.bold[y][x])
				if style != cur:
					if run:
						parts.append("".join(run))
						run = []
					cur = style
					fg, bg, bold = style
					prefix = "\x1b[0;1;" if bold else "\x1b[0;"
					parts.append(f"{prefix}38;5;{fg};48;5;{bg}m")
				run.append(self.ch[y][x])
			if run:
				parts.append("".join(run))
		parts.append("\x1b[0m")
		return "".join(parts)

	def snapshot_rows(self, y0, y1):
		y0 = max(0, y0)
		y1 = min(self.h, y1)
		return [
			(self.ch[y][:], self.fg[y][:], self.bg[y][:], self.bold[y][:])
			for y in range(y0, y1)
		]

	def paste_rows(self, y0, rows):
		for i, (ch, fg, bg, bold) in enumerate(rows):
			y = y0 + i
			if 0 <= y < self.h and len(ch) == self.w:
				self.ch[y][:] = ch
				self.fg[y][:] = fg
				self.bg[y][:] = bg
				self.bold[y][:] = bold


class ScreenRenderer:
	"""Diff renderer: only emits cells that changed since the previous frame."""

	def __init__(self):
		self.prev = None
		self.w = 0
		self.h = 0

	def reset(self):
		self.prev = None
		self.w = 0
		self.h = 0

	def _store(self, canvas):
		self.w = canvas.w
		self.h = canvas.h
		self.prev = [
			(canvas.ch[y][:], canvas.fg[y][:], canvas.bg[y][:], canvas.bold[y][:])
			for y in range(canvas.h)
		]

	def render(self, canvas):
		if self.prev is None or self.w != canvas.w or self.h != canvas.h:
			self._store(canvas)
			return "\x1b[2J\x1b[H" + canvas.render()
		parts = []
		width = canvas.w
		for y in range(canvas.h):
			p_ch, p_fg, p_bg, p_bold = self.prev[y]
			c_ch, c_fg, c_bg, c_bold = canvas.ch[y], canvas.fg[y], canvas.bg[y], canvas.bold[y]
			if p_ch == c_ch and p_fg == c_fg and p_bg == c_bg and p_bold == c_bold:
				continue
			x = 0
			while x < width:
				if (p_ch[x] == c_ch[x] and p_fg[x] == c_fg[x]
						and p_bg[x] == c_bg[x] and p_bold[x] == c_bold[x]):
					x += 1
					continue
				parts.append(f"\x1b[{y + 1};{x + 1}H")
				style = None
				run = []
				while x < width and not (
					p_ch[x] == c_ch[x] and p_fg[x] == c_fg[x]
					and p_bg[x] == c_bg[x] and p_bold[x] == c_bold[x]
				):
					st = (c_fg[x], c_bg[x], c_bold[x])
					if st != style:
						if run:
							parts.append("".join(run))
							run = []
						style = st
						fg, bg, bold = st
						prefix = "\x1b[0;1;" if bold else "\x1b[0;"
						parts.append(f"{prefix}38;5;{fg};48;5;{bg}m")
					run.append(c_ch[x])
					x += 1
				if run:
					parts.append("".join(run))
		if not parts:
			return ""
		parts.append("\x1b[0m")
		out = "".join(parts)
		self._store(canvas)
		return out


# ---------- keys and mouse ----------

@dataclass(frozen=True)
class Key:
	name: str
	char: str = ""


@dataclass(frozen=True)
class Mouse:
	"""A mouse event in 0-based terminal cell coordinates."""
	kind: str          # press, release, drag, move, wheel
	x: int
	y: int
	button: str = ""   # left, middle, right, up, down, or "" for plain motion


_SCAN_CODES = {
	"H": "up", "P": "down", "K": "left", "M": "right",
	"G": "home", "O": "end", "I": "pgup", "Q": "pgdn",
	"S": "delete", "R": "insert",
}

_WIN_FKEYS = {
	59: "f1", 60: "f2", 61: "f3", 62: "f4", 63: "f5", 64: "f6",
	65: "f7", 66: "f8", 67: "f9", 68: "f10", 133: "f11", 134: "f12",
}

_CTRL_NAMES = {
	1: "ctrl+a", 2: "ctrl+b", 3: "ctrl+c", 4: "ctrl+d", 5: "ctrl+e",
	6: "ctrl+f", 7: "ctrl+g", 11: "ctrl+k", 12: "ctrl+l", 14: "ctrl+n",
	15: "ctrl+o", 16: "ctrl+p", 17: "ctrl+q", 18: "ctrl+r", 19: "ctrl+s",
	20: "ctrl+t", 21: "ctrl+u", 22: "ctrl+v", 23: "ctrl+w", 24: "ctrl+x",
	25: "ctrl+y", 26: "ctrl+z",
}

_SEQ_KEYS = {
	"A": "up", "B": "down", "C": "right", "D": "left",
	"H": "home", "F": "end", "P": "f1", "Q": "f2", "R": "f3", "S": "f4",
}

_SS3_KEYS = {
	"A": "up", "B": "down", "C": "right", "D": "left",
	"H": "home", "F": "end", "P": "f1", "Q": "f2", "R": "f3", "S": "f4",
}

_TILDE_KEYS = {
	"1": "home", "2": "insert", "3": "delete", "4": "end",
	"5": "pgup", "6": "pgdn", "7": "home", "8": "end",
	"11": "f1", "12": "f2", "13": "f3", "14": "f4", "15": "f5",
	"17": "f6", "18": "f7", "19": "f8", "20": "f9", "21": "f10",
	"23": "f11", "24": "f12",
}

_BUTTONS = {0: "left", 1: "middle", 2: "right"}


def _normalize(ch):
	if ch in "\r\n":
		return Key("enter")
	if ch == "\t":
		return Key("tab")
	if ch in ("\x08", "\x7f"):
		return Key("backspace")
	if ch == "\x1b":
		return Key("esc")
	code = ord(ch)
	if code in _CTRL_NAMES:
		return Key(_CTRL_NAMES[code])
	if ch == " " or code >= 32:
		return Key("char", ch)
	return Key("unknown")


def _mouse_from_sgr(params, press):
	parts = params.split(";")
	if len(parts) < 3:
		return None
	try:
		pb = int(parts[0])
		px = int(parts[1])
		py = int(parts[2])
	except ValueError:
		return None
	x, y = px - 1, py - 1
	if x < 0 or y < 0:
		return None
	base = pb & 0x3
	if pb & 0x40:
		if not press:
			return None
		if base == 0:
			return Mouse("wheel", x, y, "up")
		if base == 1:
			return Mouse("wheel", x, y, "down")
		if base == 2:
			return Mouse("wheel", x, y, "left")
		return Mouse("wheel", x, y, "right")
	button = _BUTTONS.get(base, "")
	if press:
		if pb & 0x20:
			if base == 3:
				return Mouse("move", x, y, "")
			return Mouse("drag", x, y, button)
		if base == 3:
			return None
		return Mouse("press", x, y, button)
	if base == 3:
		return Mouse("release", x, y, "")
	return Mouse("release", x, y, button)


def _mouse_from_x10(cb, cx, cy):
	cb -= 32
	x, y = cx - 33, cy - 33
	if x < 0 or y < 0:
		return None
	base = cb & 0x3
	if cb & 0x40:
		return Mouse("wheel", x, y, {0: "up", 1: "down", 2: "left", 3: "right"}[base])
	button = _BUTTONS.get(base, "")
	if cb & 0x20:
		if base == 3:
			return Mouse("move", x, y, "")
		return Mouse("drag", x, y, button)
	if base == 3:
		return Mouse("release", x, y, "")
	return Mouse("press", x, y, button)


def _parse_csi(body, final):
	if body.startswith("<") and final in ("M", "m"):
		return _mouse_from_sgr(body[1:], final == "M")
	if final == "~":
		name = _TILDE_KEYS.get(body.split(";", 1)[0])
		return Key(name) if name else None
	if final in _SEQ_KEYS:
		return Key(_SEQ_KEYS[final])
	return None


class InputParser:
	"""Incrementally decodes raw terminal bytes into Key and Mouse events."""

	def __init__(self):
		self.buf = bytearray()
		self.events = deque()

	def feed(self, data):
		self.buf.extend(data)
		self._parse()

	def next_event(self):
		return self.events.popleft() if self.events else None

	def has_buffered(self):
		return bool(self.events)

	def has_incomplete(self):
		return bool(self.buf)

	def flush_incomplete(self):
		if not self.buf:
			return None
		if self.buf[0] == 0x1b:
			self.buf.clear()
			return Key("esc")
		text = bytes(self.buf).decode("utf-8", "replace")
		self.buf.clear()
		if text:
			return Key("char", text)
		return None

	def _parse(self):
		buf = self.buf
		while buf:
			b0 = buf[0]
			if b0 == 0x1b:
				if len(buf) == 1:
					return
				b1 = buf[1]
				if b1 == 0x5b:  # '['
					i = 2
					while i < len(buf) and not (0x40 <= buf[i] <= 0x7e):
						i += 1
					if i >= len(buf):
						return
					# Legacy X10 mouse: ESC [ M cb cx cy
					if i == 2 and buf[2] == 0x4d:
						if len(buf) < 6:
							return
						event = _mouse_from_x10(buf[3], buf[4], buf[5])
						del buf[:6]
						if event is not None:
							self.events.append(event)
						continue
					body = bytes(buf[2:i]).decode("latin-1")
					final = chr(buf[i])
					del buf[:i + 1]
					event = _parse_csi(body, final)
					if event is not None:
						self.events.append(event)
					continue
				if b1 == 0x4f:  # 'O'
					if len(buf) < 3:
						return
					code = chr(buf[2])
					del buf[:3]
					name = _SS3_KEYS.get(code)
					if name:
						self.events.append(Key(name))
					continue
				# Alt+key or a bare ESC followed by another byte.
				del buf[:1]
				self.events.append(Key("esc"))
				continue
			if b0 < 0x80:
				del buf[:1]
				if b0 == 0:
					continue
				event = _normalize(chr(b0))
				if event.name != "unknown":
					self.events.append(event)
				continue
			if b0 & 0xE0 == 0xC0:
				need = 2
			elif b0 & 0xF0 == 0xE0:
				need = 3
			elif b0 & 0xF8 == 0xF0:
				need = 4
			else:
				del buf[:1]
				continue
			if len(buf) < need:
				return
			chunk = bytes(buf[:need])
			del buf[:need]
			try:
				text = chunk.decode("utf-8")
			except UnicodeDecodeError:
				text = "?"
			self.events.append(Key("char", text))


class Terminal:
	def __init__(self):
		self._active = False
		self._old_termios = None
		self._win_modes = None
		self._win_input = None
		self._win_thread = None
		self._win_cond = threading.Condition()
		self._win_bytes = bytearray()
		self._parser = InputParser()
		self._screen = ScreenRenderer()

	@staticmethod
	def interactive():
		try:
			return sys.stdin.isatty() and sys.stdout.isatty()
		except (AttributeError, ValueError):
			return False

	def enter(self):
		if self._active:
			return
		if not self.interactive():
			raise RuntimeError("BoomerOS needs an interactive terminal. Run it directly from a terminal window.")

		try:
			sys.stdout.reconfigure(encoding="utf-8", errors="replace")
		except (AttributeError, OSError, ValueError):
			pass
		try:
			sys.stdin.reconfigure(encoding="utf-8", errors="replace")
		except (AttributeError, OSError, ValueError):
			pass

		self._parser = InputParser()
		self._screen.reset()
		if os.name == "nt":
			self._enable_windows_vt()
			self._clear_windows_bytes()
			self._start_windows_reader()
			self._active = True
		else:
			fd = sys.stdin.fileno()
			self._old_termios = termios.tcgetattr(fd)
			tty.setraw(fd)
			self._active = True

		# Alternate screen, hide cursor, disable autowrap, report all mouse
		# events as SGR sequences (press, release, drag, motion and wheel).
		self.write("\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[?1003h\x1b[?1006h\x1b[2J\x1b[H")

	def leave(self):
		if not self._active:
			return
		# Restore the terminal screen first: on Windows the output mode that
		# enables ANSI/VT processing must still be active for these sequences.
		self.write("\x1b[?1006l\x1b[?1003l\x1b[?1002l\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l")
		if os.name == "nt":
			self._restore_windows_modes()
			self._win_input = None
			self._clear_windows_bytes()
		elif self._old_termios is not None:
			try:
				termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._old_termios)
			except (OSError, termios.error):
				pass
			self._old_termios = None
		self._parser = InputParser()
		self._screen.reset()
		self._active = False

	def _enable_windows_vt(self):
		"""Turn on VT output and raw VT input (including SGR mouse events)."""
		saved = []
		win_input = None
		try:
			import ctypes
			kernel32 = ctypes.windll.kernel32
			kernel32.GetStdHandle.restype = ctypes.c_void_p
			kernel32.GetStdHandle.argtypes = [ctypes.c_int]
			kernel32.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
			kernel32.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
			kernel32.ReadFile.argtypes = [
				ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
				ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p,
			]
			kernel32.ReadFile.restype = ctypes.c_int
			kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
			kernel32.WaitForSingleObject.restype = ctypes.c_uint32

			input_handle = kernel32.GetStdHandle(-10)
			input_mode = ctypes.c_uint32()
			if input_handle and kernel32.GetConsoleMode(input_handle, ctypes.byref(input_mode)):
				# Raw VT input: clear line/echo/processed/window/quick-edit
				# flags and enable extended flags, mouse and VT input so
				# ReadFile delivers keys and mouse sequences as bytes.
				new_mode = (
					input_mode.value
					& ~0x0001 & ~0x0002 & ~0x0004 & ~0x0008 & ~0x0040
				) | 0x0080 | 0x0010 | 0x0200
				if kernel32.SetConsoleMode(input_handle, new_mode):
					saved.append((input_handle, input_mode.value))
					win_input = input_handle

			output_handle = kernel32.GetStdHandle(-11)
			output_mode = ctypes.c_uint32()
			if output_handle and kernel32.GetConsoleMode(output_handle, ctypes.byref(output_mode)):
				# VT output is intentionally left enabled after BoomerOS exits
				# so ANSI clear/screen-restore sequences keep working.
				kernel32.SetConsoleMode(output_handle, output_mode.value | 0x0004)
		except Exception:
			pass
		self._win_modes = saved or None
		self._win_input = win_input

	def _clear_windows_bytes(self):
		with self._win_cond:
			self._win_bytes.clear()
			self._win_cond.notify_all()

	def _start_windows_reader(self):
		"""Run a persistent daemon thread that blocks in ReadFile.

		ConPTY reports a phantom pending input event after switching to the
		alternate screen, which makes WaitForSingleObject signal immediately
		and a synchronous ReadFile stall the UI until the next keypress.
		Reading on a dedicated thread keeps read_key non-blocking on timeout.
		"""
		handle = self._win_input
		if not handle:
			return
		if self._win_thread is not None and self._win_thread.is_alive():
			return
		thread = threading.Thread(
			target=self._windows_reader_loop, args=(handle,),
			name="boomeros-input", daemon=True,
		)
		try:
			thread.start()
		except RuntimeError:
			self._win_input = None
			return
		self._win_thread = thread

	def _windows_reader_loop(self, handle):
		try:
			import ctypes
			kernel32 = ctypes.windll.kernel32
			kernel32.ReadFile.argtypes = [
				ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32,
				ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p,
			]
			kernel32.ReadFile.restype = ctypes.c_int
			buf = ctypes.create_string_buffer(4096)
			while True:
				count = ctypes.c_uint32(0)
				ok = kernel32.ReadFile(handle, buf, 4096, ctypes.byref(count), None)
				if not ok:
					if self._win_input != handle:
						break
					time.sleep(0.01)
					continue
				if not count.value:
					break
				chunk = buf.raw[:count.value]
				with self._win_cond:
					self._win_bytes.extend(chunk)
					self._win_cond.notify_all()
		except Exception:
			pass
		finally:
			with self._win_cond:
				self._win_cond.notify_all()

	def _restore_windows_modes(self):
		saved = self._win_modes
		self._win_modes = None
		if not saved:
			return
		try:
			import ctypes
			kernel32 = ctypes.windll.kernel32
			kernel32.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
			for handle, mode in saved:
				kernel32.SetConsoleMode(handle, mode)
		except Exception:
			pass

	def size(self):
		fallback = (100, 30)
		try:
			size = shutil.get_terminal_size(fallback)
			return max(1, size.columns), max(1, size.lines)
		except OSError:
			return fallback

	def write(self, data):
		try:
			sys.stdout.write(data)
			sys.stdout.flush()
		except (OSError, ValueError):
			pass

	def draw(self, canvas):
		out = self._screen.render(canvas)
		if out:
			self.write("\x1b[?2026h" + out + "\x1b[?2026l")

	# ----- input -----

	def read_key(self, timeout=0.2):
		"""Wait for and return one Key/Mouse event, or None on timeout."""
		if os.name == "nt" and self._win_input is None:
			return self._read_fallback_windows(timeout)
		deadline = time.monotonic() + max(0.0, timeout)
		while True:
			event = self._parser.next_event()
			if event is not None:
				return event
			now = time.monotonic()
			remaining = deadline - now
			if self._parser.has_incomplete():
				if remaining <= 0:
					return None
				data = self._read_bytes(min(0.03, remaining))
				if data:
					self._parser.feed(data)
					continue
				event = self._parser.flush_incomplete()
				if event is not None:
					return event
				if time.monotonic() >= deadline:
					return None
				continue
			if remaining <= 0:
				data = self._read_bytes(0)
				if data:
					self._parser.feed(data)
					continue
				return None
			data = self._read_bytes(remaining)
			if data:
				self._parser.feed(data)
				continue
			return None

	read_event = read_key

	def _read_bytes(self, wait):
		wait = max(0.0, wait)
		if os.name == "nt":
			deadline = time.monotonic() + wait
			with self._win_cond:
				while not self._win_bytes:
					remaining = deadline - time.monotonic()
					if remaining <= 0 or self._win_input is None:
						return b""
					self._win_cond.wait(remaining)
				data = bytes(self._win_bytes)
				self._win_bytes.clear()
				return data
		try:
			fd = sys.stdin.fileno()
			ready, _, _ = select.select([fd], [], [], wait)
			if not ready:
				return b""
			return os.read(fd, 4096)
		except (OSError, ValueError):
			return b""

	def _read_fallback_windows(self, timeout):
		if msvcrt is None:
			return None
		deadline = time.monotonic() + max(0.0, timeout)
		while True:
			if msvcrt.kbhit():
				ch = msvcrt.getwch()
				if ch in ("\x00", "\xe0"):
					code = msvcrt.getwch()
					if code in _SCAN_CODES:
						return Key(_SCAN_CODES[code])
					value = ord(code) if code else 0
					if value in _WIN_FKEYS:
						return Key(_WIN_FKEYS[value])
					return Key("unknown")
				return _normalize(ch)
			if time.monotonic() >= deadline:
				return None
			time.sleep(0.01)
