"""BoomerOS virtual file system.

BoomerOS Drive is a small but real file system: directories (including empty
ones), metadata, recursive copy/move, search, and a recycle bin. Everything is
stored in one portable JSON document.
"""

import json
import posixpath
import time
from pathlib import Path

from . import VERSION


class VFSError(ValueError):
	"""A user-facing virtual file system error."""


DEFAULT_DIRS = (
	"/Documents",
	"/Music",
	"/Notes",
	"/Pictures",
	"/System",
	"/Videos",
)

PROTECTED_PATHS = frozenset({"/", *DEFAULT_DIRS})


def _sample_paint():
	"""A small 48x16 pixel-art picture that ships with BoomerOS."""
	width, height = 48, 16
	pixels = [0] * (width * height)

	def plot(x, y, color):
		if 0 <= x < width and 0 <= y < height:
			pixels[y * width + x] = color

	# A smiley face with a sunset sky and rolling ground.
	for y in range(height):
		for x in range(width):
			if y < 10:
				pixels[y * width + x] = 11 if y < 3 else 10
			else:
				pixels[y * width + x] = 8 if (x + y) % 7 else 9
	for x in range(30, 42):
		plot(x, 7, 6)
	for y in range(3, 10):
		plot(36, y, 6)
	for x in range(35, 38):
		plot(x, 9, 6)
	# Face.
	for y in range(4, 12):
		for x in range(6, 22):
			dx, dy = x - 14, y - 8
			if dx * dx + (dy * 1.15) ** 2 <= 26:
				pixels[y * width + x] = 6
	plot(10, 7, 1)
	plot(11, 7, 1)
	plot(17, 7, 1)
	plot(18, 7, 1)
	for x in range(10, 19):
		plot(x, 11, 4)
	return json.dumps({
		"format": "boomer-paint",
		"version": 1,
		"width": width,
		"height": height,
		"pixels": pixels,
	}, separators=(",", ":"))


WELCOME_TEXT = (
	"Welcome to BoomerOS 2.0!\n\n"
	"This is a complete little operating system that lives in your terminal.\n"
	"Everything you see is drawn with text and colors - no GUI toolkit.\n\n"
	"Try these:\n"
	"- Double-click a desktop icon, or press F1 to open the Start menu.\n"
	"- Right-click the desktop for New Folder, New Note, Terminal and more.\n"
	"- Drag a window to an edge of the screen to snap it into place.\n"
	"- Drag the bottom-right corner of a window to resize it.\n"
	"- Open Files to make folders, rename files, and use the Trash.\n"
	"- Open Terminal and type 'help' to explore a real little shell.\n"
	"- Open Settings to change the wallpaper, accent color and user name.\n"
	"- Paint, Browser, Clock and Task Manager are installed too.\n\n"
	"Keyboard:\n"
	"- F1 Start menu        F2 Maximize/restore\n"
	"- F3 Minimize          F4 Close window\n"
	"- F6 Switch windows    F7 Notifications and calendar\n"
	"- Ctrl+Q Shut down\n\n"
	"Files and settings are saved in ~/.boomeros. Have fun exploring!"
)

DEFAULT_FILES = {
	"/Documents/Welcome.txt": WELCOME_TEXT,
	"/Documents/Todo.txt": (
		"BoomerOS todo list\n"
		"------------------\n"
		"[x] Build a desktop\n"
		"[x] Add windows and a taskbar\n"
		"[x] Add a real file system\n"
		"[x] Add Calculator, Paint and a Browser\n"
		"[x] Add Settings, Clock and Task Manager\n"
		"[ ] Beat Minesweeper\n"
		"[ ] Draw a masterpiece in Paint\n"
		"[ ] Show a friend\n"
	),
	"/Documents/Projects/readme.txt": (
		"Projects\n"
		"========\n\n"
		"This folder is a place for your own work. Make a folder in Files,\n"
		"write a note in Notepad, or publish an app with App Maker.\n"
	),
	"/Notes/Ideas.txt": (
		"Ideas for BoomerOS\n\n"
		"* A paint app (done!)\n"
		"* A browser (done!)\n"
		"* A clock with alarms and a timer (done!)\n"
		"* Desktop pets\n"
		"* More games\n"
		"* Even more wallpapers\n"
	),
	"/Music/playlist.txt": (
		"My playlist\n"
		"-----------\n"
		"1. Terminal Dreams\n"
		"2. Midnight Cursor\n"
		"3. Floppy Disk Sunset\n"
	),
	"/System/readme.txt": (
		f"BoomerOS {VERSION}\n"
		"Creator: FishFeel Studios/SuperSuperCCYT\n\n"
		"Type 'help' in the built-in Terminal app to see shell commands.\n"
		"Use the System app to check for updates.\n"
		"Settings controls the wallpaper, accent color, clock and account.\n"
	),
	"/Pictures/Hello BoomerOS.paint": _sample_paint(),
}


def default_storage():
	return Path.home() / ".boomeros" / "vfs.json"


def format_size(size):
	size = max(0, int(size))
	if size < 1024:
		return f"{size} B"
	if size < 1024 * 1024:
		value = size / 1024
		return f"{value:.1f} KB" if value < 100 else f"{value:.0f} KB"
	if size < 1024 * 1024 * 1024:
		value = size / (1024 * 1024)
		return f"{value:.1f} MB" if value < 100 else f"{value:.0f} MB"
	return f"{size / (1024 ** 3):.1f} GB"


def format_time(timestamp, with_date=True):
	try:
		when = time.localtime(float(timestamp))
	except (TypeError, ValueError, OSError):
		return "-"
	return time.strftime("%b %d %H:%M" if with_date else "%H:%M", when)


class VFS:
	def __init__(self, storage_path=None, load=True):
		self.storage_path = Path(storage_path) if storage_path else None
		self.files = {}
		self.dirs = set()
		self.meta = {}
		self.trash = []
		self._next_trash_id = 1
		now = time.time()
		self._seed_defaults(now)
		if load and self.storage_path is not None:
			self._load()
		self._ensure_integrity()

	# ---------- persistence and integrity ----------

	def _seed_defaults(self, now=None):
		now = time.time() if now is None else now
		self.files = dict(DEFAULT_FILES)
		self.dirs = {"/", *DEFAULT_DIRS}
		self.meta = {}
		for path in self.files:
			self.meta[path] = {"created": now, "modified": now}
			self._add_parent_dirs(path)
		for path in self.dirs:
			self.meta.setdefault(path, {"created": now, "modified": now})

	def _load(self):
		try:
			if not self.storage_path.is_file():
				return
			data = json.loads(self.storage_path.read_text(encoding="utf-8"))
		except (OSError, ValueError):
			return
		if not isinstance(data, dict):
			return
		files = data.get("files")
		if isinstance(files, dict):
			self.files = {
				self.normalize(path): str(content)
				for path, content in files.items()
			}
		dirs = data.get("dirs")
		if isinstance(dirs, list):
			self.dirs = {self.normalize(path) for path in dirs if str(path).strip()}
		meta = data.get("meta")
		if isinstance(meta, dict):
			for path, item in meta.items():
				if isinstance(item, dict):
					normalized = self.normalize(path)
					created = item.get("created")
					modified = item.get("modified")
					self.meta[normalized] = {
						"created": float(created) if isinstance(created, (int, float)) else time.time(),
						"modified": float(modified) if isinstance(modified, (int, float)) else time.time(),
					}
		trash = data.get("trash")
		if isinstance(trash, list):
			self.trash = [item for item in trash if isinstance(item, dict)]
		next_id = data.get("next_trash_id")
		if isinstance(next_id, int) and next_id > 0:
			self._next_trash_id = next_id

	def _ensure_integrity(self):
		self.dirs.add("/")
		renamed = {}
		for path in list(self.files):
			normalized = self.normalize(path)
			if normalized != path:
				renamed[path] = normalized
				self.files[normalized] = self.files.pop(path)
			if normalized == "/":
				self.files.pop(normalized, None)
				continue
			self._add_parent_dirs(normalized)
			self.meta.setdefault(normalized, {"created": time.time(), "modified": time.time()})
		for old, new in renamed.items():
			if old in self.meta:
				self.meta[new] = self.meta.pop(old)
		for path in list(self.dirs):
			normalized = self.normalize(path)
			self.dirs.discard(path)
			if normalized:
				self.dirs.add(normalized)
				self._add_parent_dirs(normalized)
		self.dirs.update(DEFAULT_DIRS)
		for path in list(self.dirs):
			self.meta.setdefault(path, {"created": time.time(), "modified": time.time()})
		for path in list(self.meta):
			if path not in self.files and path not in self.dirs:
				self.meta.pop(path, None)
		cleaned = []
		for item in self.trash:
			if not isinstance(item, dict):
				continue
			if not isinstance(item.get("id"), int):
				item["id"] = self._next_trash_id
				self._next_trash_id += 1
			if not isinstance(item.get("entries"), dict):
				item["entries"] = {}
			if not isinstance(item.get("dirs"), list):
				item["dirs"] = []
			cleaned.append(item)
			self._next_trash_id = max(self._next_trash_id, item["id"] + 1)
		self.trash = cleaned

	def _add_parent_dirs(self, path):
		parent = posixpath.dirname(path)
		while parent and parent != "/":
			self.dirs.add(parent)
			self.meta.setdefault(parent, {"created": time.time(), "modified": time.time()})
			parent = posixpath.dirname(parent)
		self.dirs.add("/")

	def save(self):
		if self.storage_path is None:
			return
		try:
			self.storage_path.parent.mkdir(parents=True, exist_ok=True)
			payload = {
				"schema": 2,
				"files": self.files,
				"dirs": sorted(self.dirs),
				"meta": self.meta,
				"trash": self.trash,
				"next_trash_id": self._next_trash_id,
			}
			text = json.dumps(payload, ensure_ascii=False, indent=1)
			self.storage_path.write_text(text, encoding="utf-8")
		except OSError:
			pass

	# ---------- paths and metadata ----------

	@staticmethod
	def normalize(path):
		if path is None:
			return "/"
		text = str(path).replace("\\", "/").strip()
		if not text:
			return "/"
		if not text.startswith("/"):
			text = "/" + text
		text = posixpath.normpath(text)
		while text.startswith("//"):
			text = text[1:]
		if text in ("", "."):
			return "/"
		if not text.startswith("/"):
			text = "/" + text
		return text

	@staticmethod
	def validate_name(name):
		name = str(name or "").strip()
		if not name:
			return "Enter a name."
		if name in (".", ".."):
			return "That name is reserved."
		if "/" in name or "\\" in name or "\x00" in name:
			return "Names cannot contain slashes."
		if len(name) > 80:
			return "That name is too long."
		return ""

	def exists(self, path):
		path = self.normalize(path)
		return path in self.files or self.is_dir(path)

	def is_dir(self, path):
		path = self.normalize(path)
		return path == "/" or path in self.dirs

	def is_file(self, path):
		return self.normalize(path) in self.files

	def read(self, path):
		return self.files.get(self.normalize(path), "")

	def stat(self, path):
		path = self.normalize(path)
		if path in self.files:
			content = self.files[path]
			info = self.meta.get(path, {})
			return {
				"path": path,
				"name": posixpath.basename(path) or "/",
				"kind": "file",
				"size": len(content.encode("utf-8")),
				"created": info.get("created", 0.0),
				"modified": info.get("modified", 0.0),
				"extension": posixpath.splitext(path)[1].lower(),
			}
		if self.is_dir(path):
			info = self.meta.get(path, {})
			return {
				"path": path,
				"name": posixpath.basename(path) or "Home",
				"kind": "dir",
				"size": self.dir_size(path),
				"created": info.get("created", 0.0),
				"modified": info.get("modified", 0.0),
				"extension": "",
			}
		return None

	def touch_meta(self, path):
		now = time.time()
		info = self.meta.setdefault(path, {"created": now, "modified": now})
		info["modified"] = now
		return info

	def write(self, path, content):
		path = self.normalize(path)
		if path == "/" or self.is_dir(path):
			raise VFSError("That path is a folder.")
		parent = self.parent(path)
		if not self.is_dir(parent):
			raise VFSError("The folder does not exist.")
		self._add_parent_dirs(path)
		now = time.time()
		info = self.meta.setdefault(path, {"created": now, "modified": now})
		info["modified"] = now
		self.files[path] = str(content)
		self.save()
		return path

	def touch(self, path):
		path = self.normalize(path)
		if self.is_dir(path):
			raise IsADirectoryError(path)
		if path not in self.files:
			if not self.is_dir(self.parent(path)):
				raise FileNotFoundError(path)
			self.write(path, "")
		else:
			self.touch_meta(path)
			self.save()
		return path

	def mkdir(self, path, parents=False):
		path = self.normalize(path)
		if path == "/" or path in self.dirs:
			raise FileExistsError(path)
		if path in self.files:
			raise FileExistsError(path)
		parent = self.parent(path)
		if not self.is_dir(parent):
			if not parents:
				raise FileNotFoundError(parent)
			self._add_parent_dirs(path)
		now = time.time()
		self.dirs.add(path)
		self.meta.setdefault(path, {"created": now, "modified": now})
		self.save()
		return path

	def list_dir(self, path):
		path = self.normalize(path)
		if not self.is_dir(path):
			return []
		prefix = "/" if path == "/" else path + "/"
		dirs = set()
		files = []
		for folder in self.dirs:
			if folder == "/" or not folder.startswith(prefix):
				continue
			rest = folder[len(prefix):]
			if not rest:
				continue
			if "/" in rest:
				dirs.add(rest.split("/", 1)[0])
			else:
				dirs.add(rest)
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

	def join(self, base, name):
		base = self.normalize(base)
		name = str(name)
		if name.startswith("/"):
			return self.normalize(name)
		return self.normalize(base.rstrip("/") + "/" + name)

	def is_protected(self, path):
		return self.normalize(path) in PROTECTED_PATHS

	def rename(self, path, new_path):
		path = self.normalize(path)
		new_path = self.normalize(new_path)
		if path == "/":
			raise VFSError("You cannot rename Home.")
		if self.is_protected(path):
			raise VFSError("This is a system folder and cannot be renamed.")
		if not self.exists(path):
			raise FileNotFoundError(path)
		if new_path == path:
			return path
		if self.exists(new_path):
			raise FileExistsError(new_path)
		if not self.is_dir(self.parent(new_path)):
			raise FileNotFoundError(self.parent(new_path))
		now = time.time()
		if self.is_dir(path):
			if new_path.startswith(path + "/"):
				raise VFSError("You cannot move a folder inside itself.")
			moved_files = {}
			for file_path, content in list(self.files.items()):
				if file_path.startswith(path + "/"):
					suffix = file_path[len(path):]
					moved_files[new_path + suffix] = content
					self.files.pop(file_path)
			moved_dirs = set()
			moved_meta = {}
			for folder in list(self.dirs):
				if folder == path or folder.startswith(path + "/"):
					suffix = folder[len(path):]
					moved_dirs.add(new_path + suffix)
					if folder in self.meta:
						moved_meta[new_path + suffix] = self.meta.pop(folder)
					self.dirs.discard(folder)
			self.dirs.update(moved_dirs)
			self._add_parent_dirs(new_path)
			for dest, content in moved_files.items():
				self.files[dest] = content
				self._add_parent_dirs(dest)
				old = path + dest[len(new_path):]
				if old in self.meta:
					moved_meta[dest] = self.meta.pop(old)
			for dest in moved_files:
				self.meta.setdefault(dest, {"created": now, "modified": now})
			for folder in moved_dirs:
				self.meta.setdefault(folder, {"created": now, "modified": now})
			self.meta.update(moved_meta)
		else:
			content = self.files.pop(path)
			self.files[new_path] = content
			self._add_parent_dirs(new_path)
			info = self.meta.pop(path, {"created": now, "modified": now})
			info["modified"] = now
			self.meta[new_path] = info
		self.meta.pop(path, None)
		self.save()
		return new_path

	def copy(self, src, dst, overwrite=True):
		src = self.normalize(src)
		dst = self.normalize(dst)
		if not self.exists(src):
			raise FileNotFoundError(src)
		if self.is_dir(src):
			if dst == src or dst.startswith(src + "/"):
				raise VFSError("You cannot copy a folder inside itself.")
			if self.is_file(dst):
				raise FileExistsError(dst)
			if not self.is_dir(dst):
				self._add_parent_dirs(dst)
				self.dirs.add(dst)
			now = time.time()
			self.meta.setdefault(dst, {"created": now, "modified": now})
			for folder in sorted(self.dirs):
				if folder.startswith(src + "/"):
					target = dst + folder[len(src):]
					self.dirs.add(target)
					self.meta.setdefault(target, {"created": now, "modified": now})
			for file_path in sorted(self.files):
				if not file_path.startswith(src + "/"):
					continue
				target = dst + file_path[len(src):]
				if self.is_dir(target):
					continue
				if self.exists(target) and not overwrite:
					raise FileExistsError(target)
				self.files[target] = self.files[file_path]
				self.meta[target] = {
					"created": self.meta.get(file_path, {}).get("created", now),
					"modified": now,
				}
			self.save()
			return dst
		if self.is_dir(dst):
			raise IsADirectoryError(dst)
		if self.exists(dst) and not overwrite:
			raise FileExistsError(dst)
		self._add_parent_dirs(dst)
		now = time.time()
		self.files[dst] = self.files[src]
		self.meta[dst] = {"created": now, "modified": now}
		self.save()
		return dst

	def move(self, src, dst):
		src = self.normalize(src)
		dst = self.normalize(dst)
		if not self.exists(src):
			raise FileNotFoundError(src)
		try:
			return self.rename(src, dst)
		except FileExistsError:
			if self.is_file(src) and self.is_file(dst):
				self.delete(dst, permanent=True)
				return self.rename(src, dst)
			raise

	def delete(self, path, permanent=False):
		path = self.normalize(path)
		if path == "/":
			raise VFSError("You cannot delete Home.")
		if self.is_protected(path):
			raise VFSError("This is a system folder and cannot be deleted.")
		if not self.exists(path):
			raise FileNotFoundError(path)
		if not permanent:
			return self._trash_path(path)
		if self.is_dir(path):
			for folder in list(self.dirs):
				if folder == path or folder.startswith(path + "/"):
					self.dirs.discard(folder)
					self.meta.pop(folder, None)
			for file_path in list(self.files):
				if file_path.startswith(path + "/"):
					self.files.pop(file_path, None)
					self.meta.pop(file_path, None)
		self.meta.pop(path, None)
		if path in self.files:
			self.files.pop(path, None)
		self.save()
		return path

	def _trash_path(self, path):
		now = time.time()
		name = posixpath.basename(path) or "Home"
		entry = {
			"id": self._next_trash_id,
			"name": name,
			"original": path,
			"kind": "dir" if self.is_dir(path) else "file",
			"deleted": now,
			"entries": {},
			"dirs": [],
			"meta": {},
		}
		self._next_trash_id += 1
		if self.is_dir(path):
			for folder in sorted(self.dirs):
				if folder.startswith(path + "/"):
					rel = folder[len(path) + 1:]
					entry["dirs"].append(rel)
					if folder in self.meta:
						entry["meta"][rel] = dict(self.meta[folder])
			for file_path in sorted(self.files):
				if file_path.startswith(path + "/"):
					rel = file_path[len(path) + 1:]
					entry["entries"][rel] = self.files[file_path]
					if file_path in self.meta:
						entry["meta"][rel] = dict(self.meta[file_path])
			for folder in list(self.dirs):
				if folder == path or folder.startswith(path + "/"):
					self.dirs.discard(folder)
			for file_path in list(self.files):
				if file_path.startswith(path + "/"):
					self.files.pop(file_path, None)
			for meta_path in list(self.meta):
				if meta_path == path or meta_path.startswith(path + "/"):
					self.meta.pop(meta_path, None)
		else:
			entry["entries"][name] = self.files.pop(path)
			if path in self.meta:
				entry["meta"][name] = dict(self.meta[path])
			self.meta.pop(path, None)
		self.trash.insert(0, entry)
		self.save()
		return entry

	def list_trash(self):
		return [dict(item) for item in sorted(self.trash, key=lambda item: item.get("deleted", 0), reverse=True)]

	def trash_entry(self, trash_id):
		for item in self.trash:
			if item.get("id") == trash_id:
				return item
		return None

	def restore(self, trash_id):
		entry = self.trash_entry(trash_id)
		if entry is None:
			raise FileNotFoundError(trash_id)
		original = self.normalize(entry.get("original") or "/")
		parent = self.parent(original)
		if not self.is_dir(parent):
			parent = "/"
			original = self.join(parent, entry.get("name") or "Restored")
		target = original if not self.exists(original) else self._unique_path(original)
		now = time.time()
		if entry.get("kind") == "file":
			name = entry.get("name") or posixpath.basename(target)
			content = entry.get("entries", {}).get(name, "")
			self._add_parent_dirs(target)
			self.files[target] = str(content)
			info = entry.get("meta", {}).get(name, {})
			self.meta[target] = {
				"created": info.get("created", now),
				"modified": now,
			}
		else:
			self._add_parent_dirs(target)
			self.dirs.add(target)
			self.meta.setdefault(target, {"created": now, "modified": now})
			for rel in entry.get("dirs", []):
				path = self.join(target, rel)
				self.dirs.add(path)
				info = entry.get("meta", {}).get(rel, {})
				self.meta[path] = {
					"created": info.get("created", now),
					"modified": now,
				}
			for rel, content in entry.get("entries", {}).items():
				path = self.join(target, rel)
				self._add_parent_dirs(path)
				self.files[path] = str(content)
				info = entry.get("meta", {}).get(rel, {})
				self.meta[path] = {
					"created": info.get("created", now),
					"modified": now,
				}
		self.trash.remove(entry)
		self.save()
		return target

	def delete_permanent(self, trash_id):
		entry = self.trash_entry(trash_id)
		if entry is None:
			raise FileNotFoundError(trash_id)
		self.trash.remove(entry)
		self.save()

	def empty_trash(self):
		count = len(self.trash)
		self.trash = []
		self.save()
		return count

	def _unique_path(self, path):
		path = self.normalize(path)
		parent = self.parent(path)
		name = posixpath.basename(path) or "Restored"
		stem, extension = posixpath.splitext(name)
		index = 2
		while True:
			candidate = self.join(parent, f"{stem} ({index}){extension}")
			if not self.exists(candidate):
				return candidate
			index += 1

	# ---------- queries ----------

	def walk(self, path="/"):
		path = self.normalize(path)
		if not self.is_dir(path):
			return
		for name, is_dir, full in self.list_dir(path):
			if is_dir:
				yield full, True
				yield from self.walk(full)
			else:
				yield full, False

	def search(self, query, base="/", content=False):
		query = str(query or "").strip().casefold()
		base = self.normalize(base)
		if not query:
			return []
		results = []
		for full, is_dir in self.walk(base):
			name = posixpath.basename(full) or full
			if query in name.casefold():
				results.append((name, is_dir, full))
				continue
			if content and not is_dir and query in self.read(full).casefold():
				results.append((name, is_dir, full))
		return results

	def dir_size(self, path):
		path = self.normalize(path)
		if self.is_file(path):
			return len(self.read(path).encode("utf-8"))
		if not self.is_dir(path):
			return 0
		prefix = path.rstrip("/") + "/"
		return sum(len(content.encode("utf-8")) for file_path, content in self.files.items() if file_path.startswith(prefix))

	def total_size(self):
		return sum(len(content.encode("utf-8")) for content in self.files.values())

	def file_count(self):
		return len(self.files)

	def dir_count(self):
		return max(0, len(self.dirs) - 1)

	def trash_count(self):
		return len(self.trash)

	def resolve(self, path, cwd="/"):
		path = str(path or "").strip()
		if not path:
			return self.normalize(cwd)
		if path == "~":
			return "/"
		if path.startswith("~/"):
			path = "/" + path[2:]
		if not path.startswith("/"):
			path = posixpath.join(self.normalize(cwd), path)
		return self.normalize(path)

	def unique_name(self, directory, base="New Folder", extension=""):
		directory = self.normalize(directory)
		candidate = self.join(directory, base + extension)
		if not self.exists(candidate):
			return candidate
		index = 2
		while True:
			candidate = self.join(directory, f"{base} ({index}){extension}")
			if not self.exists(candidate):
				return candidate
			index += 1
