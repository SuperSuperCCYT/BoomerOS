import posixpath
import time

from ..terminal import ACCENT, BLACK, BLUE, DARK, DIM, GREEN, MUTED, PANEL, RED, TEXT, WHITE, YELLOW
from . import App, fit, wrap_text


class TerminalApp(App):
	app_id = "terminal"
	title = "Terminal"
	description = "Command line for BoomerOS"
	default_size = (64, 21)
	min_size = (38, 10)
	icon = ["$ _", "###", "   "]
	color = GREEN

	def __init__(self, desktop):
		super().__init__(desktop)
		self.cwd = "/"
		self.input = ""
		self.lines = [
			(f"BoomerOS Terminal {self.desktop.settings.version}", ACCENT),
			("Type 'help' for a list of commands. Try 'neofetch'.", MUTED),
			("", TEXT),
		]
		self.history = []
		self.history_pos = 0
		self.scroll = 0

	def prompt_text(self):
		where = "~" if self.cwd == "/" else "~" + self.cwd
		return f"guest@boomeros:{where}$ "

	def out(self, text="", fg=TEXT):
		self.lines.append((str(text), fg))
		if len(self.lines) > 400:
			self.lines = self.lines[-400:]
		self.scroll = 0

	@property
	def vfs(self):
		return self.desktop.vfs

	def run_command(self, raw):
		self.out(self.prompt_text() + raw, WHITE)
		raw = raw.strip()
		if not raw:
			return None
		parts = raw.split()
		cmd = parts[0].lower()
		args = parts[1:]
		rest = raw[len(parts[0]):].strip()

		if cmd == "help":
			self.out("Built-in commands:", ACCENT)
			for line in (
				"  help                 show this help",
				"  ls [path]            list files and folders",
				"  cd <path>            change folder",
				"  pwd                  show current folder",
				"  cat <file>           print a text file",
				"  echo <text>          print text",
				"  open <app>           launch an app (files, notepad, ...)",
				"  apps                 list installed apps",
				"  neofetch             show system info",
				"  date                 show date and time",
				"  whoami               show current user",
				"  ver                  show BoomerOS version",
				"  clear                clear the terminal",
				"  desktop              minimize terminal to the desktop",
				"  exit                 close the terminal window",
				"  reboot / shutdown    restart or power off BoomerOS",
			):
				self.out(line, TEXT)
		elif cmd == "echo":
			self.out(rest, TEXT)
		elif cmd == "pwd":
			self.out(self.cwd, TEXT)
		elif cmd == "ls":
			target = self._resolve(args[0] if args else ".")
			if not self.vfs.is_dir(target):
				self.out("ls: not a directory: " + (args[0] if args else "."), RED)
			elif target == "/":
				for name, is_dir, full in self.vfs.list_dir(target):
					self.out("  " + name + ("/" if is_dir else ""), BLUE if is_dir else TEXT)
			else:
				entries = self.vfs.list_dir(target)
				if not entries:
					self.out("  (empty)", DIM)
				for name, is_dir, full in entries:
					self.out("  " + name + ("/" if is_dir else ""), BLUE if is_dir else TEXT)
		elif cmd == "cd":
			target = self._resolve(args[0] if args else "/")
			if self.vfs.is_dir(target):
				self.cwd = target
			else:
				self.out("cd: no such folder: " + (args[0] if args else "/"), RED)
		elif cmd in ("cat", "type"):
			if not args:
				self.out("cat: missing file name", RED)
				return None
			target = self._resolve(args[0])
			if not self.vfs.exists(target):
				self.out("cat: no such file: " + args[0], RED)
			else:
				for line in self.vfs.read(target).split("\n"):
					self.out(line, TEXT)
		elif cmd == "clear":
			self.lines = []
		elif cmd == "date":
			self.out(time.strftime("%A, %B %d, %Y  %H:%M:%S"), TEXT)
		elif cmd == "whoami":
			self.out("guest", GREEN)
		elif cmd == "ver":
			self.out(f"BoomerOS {self.desktop.settings.version}", ACCENT)
		elif cmd == "apps":
			for cls in self.desktop.registry:
				self.out(f"  {cls.app_id:<12} {cls.title}", TEXT)
		elif cmd == "open":
			if not args:
				self.out("open: usage: open <app>", RED)
			elif self.desktop.open_app(args[0].lower()):
				self.out("Opening " + args[0].lower() + "...", GREEN)
			else:
				self.out("open: unknown app: " + args[0], RED)
		elif cmd == "neofetch":
			self._neofetch()
		elif cmd in ("desktop", "minimize"):
			return "minimize"
		elif cmd in ("exit", "quit"):
			return "close"
		elif cmd in ("reboot", "restart"):
			self.desktop.request_restart()
		elif cmd in ("shutdown", "poweroff"):
			self.desktop.request_shutdown()
		else:
			self.out(f"{cmd}: command not found. Type 'help'.", RED)
		self.out("", TEXT)
		return None

	def _resolve(self, path):
		if not path or path == "~":
			return "/"
		if path.startswith("~/"):
			path = "/" + path[2:]
		if not path.startswith("/"):
			path = posixpath.join(self.cwd, path)
		return self.vfs.normalize(path) if path != "/" else "/"

	def _neofetch(self):
		v = self.desktop.settings.version
		self.out("        ██████╗  ██████╗ ███████╗", ACCENT)
		self.out("        ██╔══██╗██╔═══██╗██╔════╝", ACCENT)
		self.out("        ██████╔╝██║   ██║███████╗", ACCENT)
		self.out("        ██╔══██╗██║   ██║╚════██║", ACCENT)
		self.out("        ██████╔╝╚██████╔╝███████║", ACCENT)
		self.out("        ╚═════╝  ╚═════╝ ╚══════╝", ACCENT)
		self.out(f"  guest@boomeros  BoomerOS {v}", WHITE)
		self.out("  ------------------------------", DIM)
		self.out(f"  OS:       BoomerOS {v}", TEXT)
		self.out("  Host:     Terminal PC (Floppy Edition)", TEXT)
		self.out("  Shell:    boomer-sh 1.0", TEXT)
		self.out("  Desktop:  Boomer Desktop", TEXT)
		self.out(f"  Size:     {getattr(self, '_last_w', 60)}x{getattr(self, '_last_h', 17)} chars", TEXT)
		self.out("  Apps:     Files, Notepad, Calculator, Terminal, Minesweeper, System, Bit AI", TEXT)
		self.out("  Theme:    Midnight Teal", TEXT)

	def _visual_lines(self, width):
		visual = []
		for text, fg in self.lines:
			if text == "":
				visual.append(("", fg))
				continue
			for part in wrap_text(text, width):
				visual.append((part, fg))
		return visual

	def handle_mouse(self, mouse, x, y, w, h):
		if mouse.kind != "wheel":
			return False
		delta = 3 if mouse.button == "up" else (-3 if mouse.button == "down" else 0)
		if not delta:
			return False
		rows = max(1, h - 1)
		width = max(1, w - 1)
		total = len(self._visual_lines(width))
		max_scroll = max(0, total - rows)
		new_scroll = max(0, min(max_scroll, self.scroll + delta))
		if new_scroll != self.scroll:
			self.scroll = new_scroll
			return True
		return False

	def handle_key(self, key):
		name = key.name
		if name == "pgup":
			self.scroll += max(1, getattr(self, "_last_h", 17) - 2)
			return None
		if name == "pgdn":
			self.scroll = max(0, self.scroll - max(1, getattr(self, "_last_h", 17) - 2))
			return None
		self.scroll = 0
		if name == "char":
			if len(self.input) < 400:
				self.input += key.char
		elif name == "enter":
			command = self.input
			if command.strip():
				self.history.append(command)
				if len(self.history) > 50:
					self.history = self.history[-50:]
			self.history_pos = len(self.history)
			self.input = ""
			action = self.run_command(command)
			return action
		elif name == "backspace":
			self.input = self.input[:-1]
		elif name == "ctrl+u":
			self.input = ""
		elif name == "ctrl+l":
			self.lines = []
		elif name == "ctrl+c":
			self.input = ""
			self.out("^C", DIM)
		elif name == "up":
			if self.history:
				self.history_pos = max(0, self.history_pos - 1)
				self.input = self.history[self.history_pos]
		elif name == "down":
			if self.history:
				self.history_pos = min(len(self.history), self.history_pos + 1)
				self.input = "" if self.history_pos >= len(self.history) else self.history[self.history_pos]
		return None

	def render(self, canvas, x, y, w, h, active):
		if w < 12 or h < 3:
			return
		self._last_w = w
		self._last_h = h
		canvas.fill(x, y, w, h, " ", bg=DARK)
		rows = max(1, h - 1)
		width = max(1, w - 1)
		visual = self._visual_lines(width)
		total = len(visual)
		max_scroll = max(0, total - rows)
		if self.scroll > max_scroll:
			self.scroll = max_scroll
		end = total - self.scroll
		start = max(0, end - rows)
		visible = visual[start:end]
		leading = rows - len(visible)
		for i, (text, fg) in enumerate(visible):
			canvas.text(x, y + leading + i, fit(text, width), fg=fg, bg=DARK)

		prompt_y = y + h - 1
		prefix = self.prompt_text()
		canvas.fill(x, prompt_y, w, 1, " ", bg=PANEL)
		room = max(1, w - len(prefix) - 1)
		shown = self.input[-room:] if len(self.input) > room else self.input
		canvas.text(x, prompt_y, fit(prefix, w), fg=GREEN, bg=PANEL, bold=True)
		input_x = x + len(prefix)
		if input_x < x + w:
			canvas.text(input_x, prompt_y, shown, fg=WHITE, bg=PANEL)
			cursor_x = input_x + len(shown)
			if cursor_x < x + w:
				canvas.put(cursor_x, prompt_y, " ", fg=PANEL, bg=ACCENT, bold=False)
		if self.scroll > 0:
			tag = f" SCROLL +{self.scroll} "
			if len(tag) < w:
				canvas.text(x + w - len(tag), prompt_y, tag, fg=BLACK, bg=YELLOW, bold=True)
