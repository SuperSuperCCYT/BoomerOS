"""Runtime wrapper that turns an installed App Store entry into a desktop app."""

import collections
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from ..appstore import get_language, language_label
from ..terminal import (
	ACCENT, BLACK, BLUE, DARK, DIM, GREEN, MUTED, ORANGE, PANEL, PINK, PURPLE,
	RED, TEXT, VIOLET, WHITE, YELLOW, mix,
)
from . import App, fit, wrap_text

PACKAGE_ROOT = str(Path(__file__).resolve().parent.parent.parent)
_ICON = ["╭─╮", "│>│", "╰─╯"]
_COLORS = [ACCENT, BLUE, PURPLE, PINK, GREEN, YELLOW, ORANGE, VIOLET]
_MAX_OUTPUT = 2000


def resolve_runtime(language_id):
	"""Return (argv_prefix_builder, error). The builder takes the script path."""
	language_id = str(language_id or "").lower()
	item = get_language(language_id)
	if item is None:
		return None, f"Unknown language '{language_id}'."
	kind = item["runtime"]
	if kind == "python":
		return lambda script: [sys.executable, "-u", "-X", "utf8", script], ""
	if kind == "builtin":
		return lambda script: [sys.executable, "-u", "-X", "utf8", "-m", "boomeros.boomerscript", script], ""
	if kind == "node":
		exe = shutil.which("node") or shutil.which("nodejs")
		if not exe:
			return None, "JavaScript apps need Node.js, but 'node' was not found on this computer."
		return lambda script, exe=exe: [exe, script], ""
	if kind == "lua":
		exe = None
		for name in ("lua", "lua5.4", "lua5.3", "lua5.2", "lua54"):
			exe = shutil.which(name)
			if exe:
				break
		if not exe:
			return None, "Lua apps need a Lua interpreter, but 'lua' was not found on this computer."
		return lambda script, exe=exe: [exe, script], ""
	if kind == "ruby":
		exe = shutil.which("ruby")
		if not exe:
			return None, "Ruby apps need Ruby, but 'ruby' was not found on this computer."
		return lambda script, exe=exe: [exe, script], ""
	return None, "This app's language is not supported by this computer."


def language_file_name(language_id, entry_id="app"):
	item = get_language(language_id)
	ext = item["extension"] if item else "txt"
	safe = "".join(ch for ch in str(entry_id or "app") if ch.isalnum() or ch in "-_") or "app"
	return f"{safe}.{ext}"


def user_app_icon():
	return list(_ICON)


def user_app_color(app_id):
	digest = hashlib.sha256(str(app_id).encode("utf-8")).hexdigest()
	return _COLORS[int(digest[:8], 16) % len(_COLORS)]


class UserApp(App):
	"""Runs an installed app's code as a subprocess with its own mini terminal."""

	app_id = "user_app"
	title = "App"
	description = ""
	default_size = (64, 20)
	min_size = (36, 10)
	icon = _ICON

	def __init__(self, desktop):
		super().__init__(desktop)
		self.entry = dict(getattr(type(self), "entry", {}) or {})
		self.language = self.entry.get("language", "python")
		self.language_title = language_label(self.language)
		self.input = ""
		self.scroll = 0
		self._lock = threading.Lock()
		self._proc = None
		self._reader = None
		self._closed = False
		self._workdir = None
		self._gen = 0
		self._out_lines = collections.deque(maxlen=_MAX_OUTPUT)
		self._partial = ""
		self._done = False
		self._exit_code = None
		self._version = 0
		self.lines = []
		self.partial = ""
		self.done = False
		self.exit_code = None
		self.error = ""
		self.running = False
		self._cache_key = None
		self._visual = []
		self._prompt_line = ""
		self._start()

	# ----- process plumbing -----

	def _cleanup_process(self):
		proc = self._proc
		self._proc = None
		if proc is not None:
			try:
				if proc.poll() is None:
					proc.terminate()
					try:
						proc.wait(timeout=1.0)
					except Exception:
						proc.kill()
						try:
							proc.wait(timeout=1.0)
						except Exception:
							pass
			except Exception:
				pass
		try:
			if proc is not None and proc.stdin is not None:
				proc.stdin.close()
		except Exception:
			pass
		try:
			if proc is not None and proc.stdout is not None:
				proc.stdout.close()
		except Exception:
			pass
		workdir = self._workdir
		self._workdir = None
		if workdir:
			shutil.rmtree(workdir, ignore_errors=True)

	def _start(self):
		self._cleanup_process()
		self._gen += 1
		gen = self._gen
		with self._lock:
			self._out_lines.clear()
			self._partial = ""
			self._done = False
			self._exit_code = None
			self._version += 1
		self.lines = []
		self.partial = ""
		self.done = False
		self.exit_code = None
		self.error = ""
		self.scroll = 0
		self.input = ""
		self.running = False
		if self._closed:
			return
		builder, error = resolve_runtime(self.language)
		if builder is None:
			self.error = error
			self.done = True
			return
		try:
			self._workdir = tempfile.mkdtemp(prefix="boomeros-app-")
			script = os.path.join(self._workdir, language_file_name(self.language, self.app_id))
			with open(script, "w", encoding="utf-8", newline="\n") as handle:
				handle.write(str(self.entry.get("code") or ""))
			self._script_path = script
			argv = builder(script)
			env = os.environ.copy()
			old_path = env.get("PYTHONPATH", "")
			env["PYTHONPATH"] = PACKAGE_ROOT + ((os.pathsep + old_path) if old_path else "")
			env["PYTHONIOENCODING"] = "utf-8"
			env["PYTHONUNBUFFERED"] = "1"
			creationflags = 0
			if os.name == "nt":
				creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
			proc = subprocess.Popen(
				argv,
				stdin=subprocess.PIPE,
				stdout=subprocess.PIPE,
				stderr=subprocess.STDOUT,
				cwd=self._workdir,
				env=env,
				text=True,
				encoding="utf-8",
				errors="replace",
				bufsize=1,
				creationflags=creationflags,
			)
		except Exception as exc:
			self.error = f"Could not start the app: {exc}"
			self.done = True
			return
		self._proc = proc
		self.running = True
		self._reader = threading.Thread(target=self._read_loop, args=(proc, gen), daemon=True)
		self._reader.start()

	def _read_loop(self, proc, gen):
		stream = proc.stdout
		try:
			while not self._closed and gen == self._gen:
				ch = stream.read(1)
				if not ch:
					break
				with self._lock:
					if gen != self._gen:
						return
					if ch == "\n":
						line = self._partial.rstrip("\r")
						self._out_lines.append(line)
						self._partial = ""
					elif ch == "\r":
						continue
					else:
						self._partial += ch
					self._version += 1
		except Exception:
			pass
		try:
			code = proc.wait(timeout=5)
		except Exception:
			code = None
		if gen != self._gen:
			return
		with self._lock:
			if gen != self._gen:
				return
			if self._partial:
				self._out_lines.append(self._partial.rstrip("\r"))
				self._partial = ""
			self._done = True
			self._exit_code = code
			self._version += 1

	def reload_entry(self, entry):
		"""Swap in updated store data and restart the app."""
		self.entry = dict(entry or {})
		type(self).entry = dict(self.entry)
		self.title = str(self.entry.get("name") or "App")
		self.description = str(self.entry.get("description") or "Installed from the App Store")
		self.language = self.entry.get("language", "python")
		self.language_title = language_label(self.language)
		self._start()

	def on_close(self):
		self._closed = True
		self._cleanup_process()

	def tick_interval(self):
		if self.running and not self.done:
			return 0.05
		return None

	def _sync(self):
		with self._lock:
			if self._version == getattr(self, "_seen_version", -1):
				return
			self._seen_version = self._version
			lines = list(self._out_lines)
			partial = self._partial
			done = self._done
			code = self._exit_code
		self.lines = lines
		self.partial = partial
		if done:
			self.done = True
			self.exit_code = code
			self.running = False
		self._cache_key = None

	def _wrapped_lines(self, wrap_w):
		key = (wrap_w, len(self.lines), self.partial, self.done, self.exit_code, len(self.input))
		if key == self._cache_key:
			return self._visual
		visual = []
		for line in self.lines:
			if line == "":
				visual.append("")
			else:
				visual.extend(wrap_text(line, wrap_w) or [""])
		if self.partial:
			visual.extend(wrap_text(self.partial, wrap_w))
		if self.done and not self.error:
			if self.exit_code not in (0, None):
				visual.append(f"[finished with exit code {self.exit_code}]")
			else:
				visual.append("[finished]")
		self._cache_key = key
		self._visual = visual
		return visual

	# ----- input -----

	def _send_line(self):
		text = self.input
		self.input = ""
		proc = self._proc
		if self.done or proc is None or proc.poll() is not None:
			return
		with self._lock:
			if self._partial:
				self._out_lines.append(self._partial.rstrip("\r"))
				self._partial = ""
			self._out_lines.append("› " + text)
			self._version += 1
		try:
			proc.stdin.write(text + "\n")
			proc.stdin.flush()
		except Exception as exc:
			with self._lock:
				self._out_lines.append(f"[could not send input: {exc}]")
				self._version += 1
			return
		self.scroll = 0

	def handle_key(self, key):
		self._sync()
		name = key.name
		if name == "f5" or name == "ctrl+r":
			self._start()
			return None
		if name == "char":
			if not key.char or any(ord(c) < 32 for c in key.char):
				return None
			if len(self.input) < 1000:
				self.input += key.char
			self.scroll = 0
			return None
		if name == "backspace":
			self.input = self.input[:-1]
			return None
		if name == "ctrl+u":
			self.input = ""
			return None
		if name == "enter":
			self._send_line()
			return None
		if name == "up":
			self.scroll += 1
			return None
		if name == "down":
			self.scroll = max(0, self.scroll - 1)
			return None
		if name == "pgup":
			self.scroll += max(1, getattr(self, "_last_height", 10) - 2)
			return None
		if name == "pgdn":
			self.scroll = max(0, self.scroll - max(1, getattr(self, "_last_height", 10) - 2))
			return None
		if name == "home":
			self.scroll = 10 ** 6
			return None
		if name == "end":
			self.scroll = 0
			return None
		return None

	def handle_mouse(self, mouse, x, y, w, h):
		self._sync()
		if mouse.kind != "wheel":
			return False
		delta = 3 if mouse.button == "up" else (-3 if mouse.button == "down" else 0)
		if not delta:
			return False
		before = self.scroll
		self.scroll = max(0, self.scroll + delta)
		return self.scroll != before

	# ----- rendering -----

	def render(self, canvas, x, y, w, h, active):
		self._sync()
		canvas.fill(x, y, w, h, " ", fg=TEXT, bg=DARK)
		accent = self.color or ACCENT
		# tiny title strip
		bar_fg = accent if active else MUTED
		canvas.text(x + 1, y, fit(f"◆ {self.title}  ·  {self.language_title}", max(1, w - 2)), fg=bar_fg, bg=DARK, bold=True)
		body_y = y + 1
		body_h = max(0, h - 3)
		self._last_height = body_h
		if self.error:
			lines = wrap_text(self.error, max(8, w - 4))
			top = body_y + max(0, (body_h - len(lines)) // 2)
			for i, line in enumerate(lines):
				if i >= body_h:
					break
				lx = x + max(1, (w - len(line)) // 2)
				canvas.text(lx, top + i, line, fg=RED, bg=DARK, bold=(i == 0))
			self._render_footer(canvas, x, y + h - 1, w, accent, "F5 Retry")
			return
		if body_h > 0 and body_w_ok(w):
			wrap_w = max(8, w - 3)
			visual = self._wrapped_lines(wrap_w)
			total = len(visual)
			max_scroll = max(0, total - body_h)
			self.scroll = max(0, min(self.scroll, max_scroll))
			end = total - self.scroll
			start = max(0, end - body_h)
			shown = visual[start:end]
			scroll_col = mix(DARK, accent, 0.55)
			for i, line in enumerate(shown):
				if i >= body_h:
					break
				canvas.text(x + 1, body_y + i, fit(line, w - 2), fg=TEXT, bg=DARK)
			if total > body_h:
				from . import draw_scrollbar
				draw_scrollbar(canvas, x + w - 1, body_y, body_h, total, body_h, start, scroll_col, DARK)
		# input line
		input_y = y + h - 2
		canvas.fill(x, input_y, w, 1, " ", bg=PANEL)
		live = not self.done
		if live:
			canvas.text(x + 1, input_y, "›", fg=accent, bg=PANEL, bold=True)
			room = max(0, w - 4)
			shown = self.input[-room:] if room and len(self.input) > room else self.input
			if shown and room:
				canvas.text(x + 2, input_y, shown, fg=WHITE, bg=PANEL)
			if active and room and len(shown) < room:
				canvas.put(x + 2 + len(shown), input_y, " ", fg=BLACK, bg=accent)
		else:
			canvas.text(x + 1, input_y, fit("Finished · F5 to run again", w - 2), fg=MUTED, bg=PANEL)
		footer = "Enter Send  ·  Up/Down Scroll  ·  F5 Run again" if live and not self.done else "F5 Run again  ·  F4 Close"
		self._render_footer(canvas, x, y + h - 1, w, accent, footer)

	@staticmethod
	def _render_footer(canvas, x, y, w, accent, text):
		canvas.fill(x, y, w, 1, " ", bg=DARK)
		canvas.text(x + 1, y, fit(text, max(1, w - 2)), fg=DIM, bg=DARK)


def body_w_ok(w):
	return w >= 8


def make_user_app_class(entry):
	"""Build an App subclass for an installed store entry."""
	entry = dict(entry or {})
	app_id = str(entry.get("id") or "user_app")
	title = str(entry.get("name") or "App")

	class DynamicUserApp(UserApp):
		pass

	DynamicUserApp.__name__ = "UserApp_" + "".join(ch if ch.isalnum() else "_" for ch in app_id)
	DynamicUserApp.app_id = app_id
	DynamicUserApp.title = title
	DynamicUserApp.description = str(entry.get("description") or "Installed from the App Store")
	DynamicUserApp.icon = user_app_icon()
	DynamicUserApp.color = user_app_color(app_id)
	DynamicUserApp.entry = entry
	return DynamicUserApp
