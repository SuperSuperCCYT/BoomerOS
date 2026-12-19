import os
import select
import shutil
import sys
import time
from dataclasses import dataclass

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

def rgb(r, g, b):
	r6 = max(0, min(5, round(r / 255 * 5)))
	g6 = max(0, min(5, round(g / 255 * 5)))
	b6 = max(0, min(5, round(b / 255 * 5)))
	return 16 + 36 * r6 + 6 * g6 + b6


def gray(level):
	"""level 0..23 -> grayscale ramp entry."""
	return 232 + max(0, min(23, level))


def mix(a, b, t):
	"""Mix two xterm color indices."""
	t = max(0.0, min(1.0, t))
	return rgb(
		_rgb_of(a)[0] * (1 - t) + _rgb_of(b)[0] * t,
		_rgb_of(a)[1] * (1 - t) + _rgb_of(b)[1] * t,
		_rgb_of(a)[2] * (1 - t) + _rgb_of(b)[2] * t,
	)


def _cube_value(index):
	if index < 16:
		return 0
	index -= 16
	return (index // 36 % 6) * 51, (index // 6 % 6) * 51, (index % 6) * 51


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
		for yy in range(max(0, y), min(self.h, y + h)):
			for xx in range(max(0, x), min(self.w, x + w)):
				self.ch[yy][xx] = ch
				if fg is not None:
					self.fg[yy][xx] = fg
				if bg is not None:
					self.bg[yy][xx] = bg
				self.bold[yy][xx] = bold

	def text(self, x, y, s, fg=None, bg=None, bold=False, max_width=None):
		if y < 0 or y >= self.h:
			return
		limit = self.w if max_width is None else min(self.w, x + max_width)
		for i, ch in enumerate(s):
			xx = x + i
			if xx >= limit:
				break
			if xx < 0:
				continue
			if ch == "\n":
				break
			self.ch[y][xx] = ch
			if fg is not None:
				self.fg[y][xx] = fg
			if bg is not None:
				self.bg[y][xx] = bg
			self.bold[y][xx] = bold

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


# ---------- keys ----------

@dataclass(frozen=True)
class Key:
	name: str
	char: str = ""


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


class Terminal:
	def __init__(self):
		self._active = False
		self._old_termios = None
		self._win_modes = None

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

		if os.name == "nt":
			self._enable_windows_vt()
			self._active = True
		else:
			fd = sys.stdin.fileno()
			self._old_termios = termios.tcgetattr(fd)
			tty.setraw(fd)
			self._active = True

		self.write("\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[2J\x1b[H")

	def leave(self):
		if not self._active:
			return
		# Restore the terminal screen first: on Windows the output mode that
		# enables ANSI/VT processing must still be active for these sequences.
		self.write("\x1b[0m\x1b[?7h\x1b[?25h\x1b[?1049l")
		if os.name == "nt":
			self._restore_windows_modes()
		elif self._old_termios is not None:
			try:
				termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._old_termios)
			except (OSError, termios.error):
				pass
			self._old_termios = None
		self._active = False

	def _enable_windows_vt(self):
		"""Turn on VT output and raw-ish input; disable QuickEdit while active."""
		saved = []
		try:
			import ctypes
			kernel32 = ctypes.windll.kernel32
			kernel32.GetStdHandle.restype = ctypes.c_void_p
			kernel32.GetStdHandle.argtypes = [ctypes.c_int]
			kernel32.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
			kernel32.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_uint32]

			input_handle = kernel32.GetStdHandle(-10)
			input_mode = ctypes.c_uint32()
			if input_handle and kernel32.GetConsoleMode(input_handle, ctypes.byref(input_mode)):
				# Clear PROCESSED_INPUT (Ctrl+C arrives as a key) and
				# QUICK_EDIT_MODE (clicking the console must not pause us),
				# and enable EXTENDED_FLAGS so those changes take effect.
				new_mode = (input_mode.value & ~0x0001 & ~0x0040) | 0x0080
				if kernel32.SetConsoleMode(input_handle, new_mode):
					saved.append((input_handle, input_mode.value))

			output_handle = kernel32.GetStdHandle(-11)
			output_mode = ctypes.c_uint32()
			if output_handle and kernel32.GetConsoleMode(output_handle, ctypes.byref(output_mode)):
				# VT output is intentionally left enabled after BoomerOS exits
				# so ANSI clear/screen-restore sequences keep working.
				kernel32.SetConsoleMode(output_handle, output_mode.value | 0x0004)
		except Exception:
			pass
		self._win_modes = saved or None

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
		self.write("\x1b[?2026h" + canvas.render() + "\x1b[?2026l")

	def read_key(self, timeout=0.2):
		if os.name == "nt":
			return self._read_key_windows(timeout)
		return self._read_key_posix(timeout)

	# ----- Windows input -----

	def _read_key_windows(self, timeout):
		deadline = time.monotonic() + timeout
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
			time.sleep(0.015)

	# ----- POSIX input -----

	_SEQ_KEYS = {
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

	def _read_key_posix(self, timeout):
		fd = sys.stdin.fileno()
		ready, _, _ = select.select([fd], [], [], timeout)
		if not ready:
			return None
		data = os.read(fd, 1)
		if not data:
			return Key("esc")
		byte = data[0]
		if byte == 0x1b:
			return self._read_escape_posix(fd)
		if byte < 0x80:
			return _normalize(chr(byte))
		# UTF-8 multibyte character
		if byte & 0xE0 == 0xC0:
			need = 1
		elif byte & 0xF0 == 0xE0:
			need = 2
		elif byte & 0xF8 == 0xF0:
			need = 3
		else:
			need = 0
		buf = data
		for _ in range(need):
			more, _, _ = select.select([fd], [], [], 0.05)
			if not more:
				break
			buf += os.read(fd, 1)
		try:
			text = buf.decode("utf-8")
		except UnicodeDecodeError:
			text = "?"
		return Key("char", text)

	def _read_escape_posix(self, fd):
		ready, _, _ = select.select([fd], [], [], 0.03)
		if not ready:
			return Key("esc")
		first = os.read(fd, 1).decode("latin-1")
		if first == "O":
			ready, _, _ = select.select([fd], [], [], 0.03)
			if not ready:
				return Key("esc")
			code = os.read(fd, 1).decode("latin-1")
			return Key(self._SEQ_KEYS.get(code, "unknown"))
		if first != "[":
			return Key("esc")
		seq = ""
		while len(seq) < 8:
			ready, _, _ = select.select([fd], [], [], 0.03)
			if not ready:
				break
			ch = os.read(fd, 1).decode("latin-1")
			seq += ch
			if ch.isalpha() or ch == "~":
				break
		if not seq:
			return Key("esc")
		if seq[0] == "<":
			return Key("unknown")
		final = seq[-1]
		if final == "~":
			return Key(self._TILDE_KEYS.get(seq[:-1], "unknown"))
		if len(seq) >= 2 and seq[0].isdigit():
			return Key("unknown")
		return Key(self._SEQ_KEYS.get(final, "unknown"))
