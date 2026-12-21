"""Shared helpers and app registry for BoomerOS applications."""


def wrap_text(text, width):
	"""Word-wrap text into lines that fit within width characters."""
	width = max(1, width)
	lines = []
	for raw in str(text).split("\n"):
		if raw == "":
			lines.append("")
			continue
		words = raw.split(" ")
		current = ""
		for word in words:
			while len(word) > width:
				if current:
					lines.append(current)
					current = ""
				lines.append(word[:width])
				word = word[width:]
			if not current:
				current = word
			elif len(current) + 1 + len(word) <= width:
				current += " " + word
			else:
				lines.append(current)
				current = word
		lines.append(current)
	return lines


def fit(text, width):
	text = str(text)
	if width <= 0:
		return ""
	if len(text) <= width:
		return text
	if width == 1:
		return "."
	return text[: width - 1] + "~"


def center_text(canvas, x, y, width, text, fg=None, bg=None, bold=False):
	text = fit(text, width)
	offset = max(0, (width - len(text)) // 2)
	canvas.text(x + offset, y, text, fg=fg, bg=bg, bold=bold, max_width=width)


def draw_scrollbar(canvas, x, y, height, total, visible, offset, fg, bg):
	if height <= 0:
		return
	track = "│" if height > 2 else "|"
	for i in range(height):
		canvas.put(x, y + i, track, fg=fg, bg=bg)
	if total <= visible or total <= 0:
		return
	thumb = max(1, round(height * visible / total))
	max_start = height - thumb
	start = round(max_start * offset / max(1, total - visible))
	for i in range(start, min(height, start + thumb)):
		canvas.put(x, y + i, "█", fg=fg, bg=bg, bold=True)


class App:
	app_id = "app"
	title = "App"
	description = ""
	default_size = (56, 18)
	min_size = (30, 8)
	icon = ["###", "###", "###"]
	color = None

	def __init__(self, desktop):
		self.desktop = desktop

	def render(self, canvas, x, y, w, h, active):
		raise NotImplementedError

	def handle_key(self, key):
		return None

	def handle_mouse(self, mouse, x, y, w, h):
		return False


# Imported last so submodules can import App/wrap_text/fit from this package.
from .files import FilesApp          # noqa: E402
from .notepad import NotepadApp      # noqa: E402
from .calculator import CalculatorApp  # noqa: E402
from .terminal_app import TerminalApp  # noqa: E402
from .minesweeper import MinesweeperApp  # noqa: E402
from .system import SystemApp        # noqa: E402
from .bit_ai import BitAiApp         # noqa: E402
from .app_store import AppStoreApp   # noqa: E402
from .app_maker import AppMakerApp   # noqa: E402
from .settings import SettingsApp     # noqa: E402
from .paint import PaintApp           # noqa: E402
from .browser import BrowserApp       # noqa: E402
from .clock import ClockApp           # noqa: E402
from .taskmgr import TaskManagerApp   # noqa: E402
from .app_editor import AppEditorApp  # noqa: E402
from .user_app import UserApp, make_user_app_class  # noqa: E402

APPS = [
	FilesApp,
	NotepadApp,
	CalculatorApp,
	TerminalApp,
	MinesweeperApp,
	SystemApp,
	BitAiApp,
	AppStoreApp,
	AppMakerApp,
	SettingsApp,
	PaintApp,
	BrowserApp,
	ClockApp,
	TaskManagerApp,
]

APPS_BY_ID = {cls.app_id: cls for cls in APPS}

ALIASES = {
	"store": "app_store",
	"maker": "app_maker",
	"editor": "app_editor",
	"code_editor": "app_editor",
	"task_manager": "taskmgr",
	"taskmanager": "taskmgr",
	"tasks": "taskmgr",
	"preferences": "settings",
	"web": "browser",
}


def apps_for_desktop(base_apps, store):
	"""Combine the base app list with installed store apps and unlocked apps."""
	apps = list(base_apps)
	known = {cls.app_id.lower() for cls in apps}
	if store is not None:
		for entry in store.installed_entries():
			app_id = str(entry.get("id") or "")
			if not app_id or app_id.lower() in known:
				continue
			cls = make_user_app_class(entry)
			apps.append(cls)
			known.add(app_id.lower())
		if getattr(store, "has_published", False) and "app_editor" not in known:
			apps.append(AppEditorApp)
			known.add("app_editor")
	return apps
