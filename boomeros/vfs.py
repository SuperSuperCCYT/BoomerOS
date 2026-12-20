import json
import posixpath
from pathlib import Path

from . import VERSION


DEFAULT_FILES = {
	"/Documents/Welcome.txt": (
		"Welcome to BoomerOS 2.0!\n\n"
		"This is a tiny fake operating system that lives in your terminal.\n"
		"Everything you see is drawn with text and colors - no GUI toolkit.\n\n"
		"Mouse:\n"
		"- Click or double-click a desktop icon to open an app.\n"
		"- Click the Start button or a taskbar app button to switch windows.\n"
		"- Drag a window by its titlebar; click its buttons to minimize,\n"
		"  maximize or close it.\n"
		"- Use the mouse wheel to scroll documents, lists and chat history.\n\n"
		"Keyboard:\n"
		"- Press F1 to open the Start menu.\n"
		"- Press F6 to switch between open windows.\n"
		"- Press F3 to minimize the active window.\n"
		"- Press F4 or Ctrl+W to close the active window.\n"
		"- Press F2 to maximize or restore the active window.\n\n"
		"Try the Bit AI app to chat with an AI assistant over the internet.\n\n"
		"App Store:\n"
		"- Browse and download apps that anyone published, and rate them 1-5 stars.\n"
		"- Open App Maker to write your own app in Python, BoomerScript,\n"
		"  JavaScript, Lua or Ruby and publish it to the App Store.\n"
		"- After your first publish, App Editor appears so you can edit the\n"
		"  code of apps you made yourself. Edits stay a local draft until you\n"
		"  press Update to send the new version to the App Store.\n"
		"- You can only edit apps you made yourself.\n\n"
		"Have fun exploring!"
	),
	"/Documents/Todo.txt": (
		"BoomerOS todo list\n"
		"------------------\n"
		"[x] Build a desktop\n"
		"[x] Add windows\n"
		"[x] Add calculator\n"
		"[ ] Beat Minesweeper\n"
		"[ ] Write a cool note in Notepad\n"
		"[ ] Show a friend\n"
	),
	"/Notes/Ideas.txt": (
		"Ideas for BoomerOS\n\n"
		"* A paint app\n"
		"* A music player\n"
		"* Desktop pets\n"
		"* More games\n"
		"* Wallpaper picker\n"
	),
	"/System/readme.txt": (
		f"BoomerOS {VERSION}\n"
		"Creator: FishFeel Studios/SuperSuperCCYT\n\n"
		"Type 'help' in the built-in Terminal app to see terminal commands.\n"
		"Use the System app to check for updates.\n"
	),
}


def default_storage():
	return Path.home() / ".boomeros" / "vfs.json"


class VFS:
	def __init__(self, storage_path=None, load=True):
		self.storage_path = Path(storage_path) if storage_path else None
		self.files = dict(DEFAULT_FILES)
		if load and self.storage_path is not None:
			self._load()

	def _load(self):
		try:
			if self.storage_path.is_file():
				data = json.loads(self.storage_path.read_text(encoding="utf-8"))
				if isinstance(data, dict):
					files = data.get("files")
					if isinstance(files, dict):
						self.files = {str(k): str(v) for k, v in files.items()}
		except (OSError, ValueError):
			pass

	def save(self):
		if self.storage_path is None:
			return
		try:
			self.storage_path.parent.mkdir(parents=True, exist_ok=True)
			payload = json.dumps({"files": self.files}, indent=2)
			self.storage_path.write_text(payload, encoding="utf-8")
		except OSError:
			pass

	@staticmethod
	def normalize(path):
		path = "/" + str(path).replace("\\", "/").strip("/")
		if path != "/":
			path = posixpath.normpath(path)
			if not path.startswith("/"):
				path = "/" + path
		return path

	def exists(self, path):
		return self.normalize(path) in self.files

	def is_dir(self, path):
		path = self.normalize(path)
		if path == "/":
			return True
		prefix = path + "/"
		return any(name.startswith(prefix) for name in self.files)

	def read(self, path):
		return self.files.get(self.normalize(path), "")

	def write(self, path, content):
		path = self.normalize(path)
		self.files[path] = str(content)
		self.save()

	def list_dir(self, path):
		path = self.normalize(path)
		prefix = "/" if path == "/" else path + "/"
		dirs = set()
		files = []
		for file_path in self.files:
			if not file_path.startswith(prefix):
				continue
			rest = file_path[len(prefix):]
			if not rest:
				continue
			if "/" in rest:
				dirs.add(rest.split("/", 1)[0])
			else:
				files.append(rest)
		entries = [(name, True, prefix + name) for name in sorted(dirs, key=str.lower)]
		entries += [(name, False, prefix + name) for name in sorted(files, key=str.lower)]
		return entries

	def parent(self, path):
		path = self.normalize(path)
		if path == "/":
			return "/"
		parent = posixpath.dirname(path)
		return parent or "/"
