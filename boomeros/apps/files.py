import time

from ..terminal import ACCENT, BLACK, BLUE, DARK, DIM, MUTED, PANEL, PANEL_HI, RED, TEXT, WHITE
from ..vfs import VFSError, format_size, format_time
from . import App, fit

FOLDER_ICON = "▸"
FILE_ICON = "≡"
TRASH_FOLDER_ICON = "▹"
TRASH_FILE_ICON = "≣"


class FilesApp(App):
	app_id = "files"
	title = "Files"
	description = "Browse folders, manage files and empty the Trash"
	default_size = (58, 18)
	min_size = (32, 9)
	icon = ["╭─╮", "│▸│", "╰─╯"]
	color = BLUE

	def __init__(self, desktop):
		super().__init__(desktop)
		self.cwd = "/"
		self.selected = 0
		self.scroll = 0
		self.new_name = None
		self.prompt_mode = None
		self.confirm = None
		self.properties = None
		self.message = ""
		self.view = "files"
		self.search_query = ""
		self.clipboard = None
		self._rename_target = None
		self._entries = []
		self._last_click = None
		self.refresh()

	# ---------- views and entries ----------

	@property
	def vfs(self):
		return self.desktop.vfs

	def _is_trash(self):
		return self.view == "trash"

	def _is_search(self):
		return self.view == "search"

	def refresh(self, keep=None):
		if self._is_trash():
			self._entries = [
				(
					item.get("name", "?"),
					item.get("kind") == "dir",
					"trash:%s" % item.get("id"),
				)
				for item in self.vfs.list_trash()
			]
		elif self._is_search():
			self._entries = self.vfs.search(self.search_query, "/", content=True)
		else:
			self._entries = self.vfs.list_dir(self.cwd)
		if keep is not None:
			for i, entry in enumerate(self._entries):
				if entry[2] == keep:
					self.selected = i
					break
		self.selected = max(0, min(self.selected, max(0, len(self._entries) - 1)))
		self.scroll = min(self.scroll, self.selected)

	def window_title(self):
		return "Files - " + self.breadcrumb()

	def breadcrumb(self):
		if self._is_trash():
			return "Trash"
		if self._is_search():
			return "Search"
		if self.cwd == "/":
			return "Home"
		return "Home > " + " > ".join(part for part in self.cwd.split("/") if part)

	def _selected_entry(self):
		entries = self._entries
		if not entries or not (0 <= self.selected < len(entries)):
			return None
		return entries[self.selected]

	def _activate_entry(self, index):
		entries = self._entries
		if not entries or not (0 <= index < len(entries)):
			return
		self.selected = index
		name, is_dir, full = entries[index]
		if self._is_trash():
			try:
				trash_id = int(str(full).split(":", 1)[1])
				restored = self.vfs.restore(trash_id)
			except (ValueError, FileNotFoundError) as error:
				self.message = "Could not restore " + name
				self.refresh()
				return
			self.message = "Restored " + name
			self.refresh(keep=restored)
			return
		if self._is_search():
			if is_dir:
				self.view = "files"
				self.cwd = full
				self.selected = 0
				self.scroll = 0
				self.message = ""
				self.refresh()
			else:
				self.message = ""
				self.desktop.open_document(full)
			return
		if is_dir:
			self.cwd = full
			self.selected = 0
			self.scroll = 0
			self.refresh()
		else:
			self.message = ""
			self.desktop.open_document(full)

	def _open_selected(self):
		if self._entries:
			self._activate_entry(self.selected)

	def _go_up(self):
		if self.view != "files":
			self._leave_view()
			return
		if self.cwd != "/":
			old = self.cwd
			self.cwd = self.vfs.parent(self.cwd)
			self.selected = 0
			self.scroll = 0
			self.refresh(keep=old)

	def _leave_view(self):
		self.view = "files"
		self.confirm = None
		self.selected = 0
		self.scroll = 0
		self.message = ""
		self.refresh()

	def _refresh_from_menu(self):
		self.refresh()
		self.message = "Refreshed"

	# ---------- error helpers ----------

	def _error_message(self, error):
		if isinstance(error, FileExistsError):
			return "An item with that name already exists"
		if isinstance(error, FileNotFoundError):
			return "That item no longer exists"
		if isinstance(error, IsADirectoryError):
			return "That path is a folder"
		return str(error) or error.__class__.__name__

	# ---------- prompts ----------

	def _start_prompt(self, mode, initial=""):
		self.prompt_mode = mode
		self.new_name = str(initial)
		self.confirm = None
		self.properties = None
		self.message = ""

	def _prompt_label(self):
		mode = getattr(self, "prompt_mode", None) or "note"
		if mode == "folder":
			return "New folder: "
		if mode == "rename":
			return "Rename to: "
		if mode == "search":
			return "Find: "
		return "New note: "

	def _close_prompt(self):
		self.new_name = None
		self.prompt_mode = None
		self._rename_target = None

	def _handle_new_name(self, key):
		mode = getattr(self, "prompt_mode", None) or "note"
		if key.name == "esc":
			self._close_prompt()
			self.message = ""
			return None
		if key.name == "enter":
			self._submit_prompt(mode)
			return None
		if key.name == "backspace":
			self.new_name = self.new_name[:-1]
			self.message = ""
		elif key.name == "char" and len(self.new_name) < 60:
			self.new_name += key.char
			self.message = ""
		return None

	def _submit_prompt(self, mode):
		value = (self.new_name or "").strip()
		if mode == "search":
			self._close_prompt()
			if not value:
				self.message = "Search cancelled"
				return
			self.search_query = value
			self.view = "search"
			self.selected = 0
			self.scroll = 0
			self.refresh()
			self.message = '%d result(s) for "%s"' % (len(self._entries), value)
			return
		if not value:
			self._close_prompt()
			return
		problem = self.vfs.validate_name(value)
		if problem:
			self.message = problem
			return
		if mode == "folder":
			path = self.vfs.join(self.cwd, value)
			try:
				self.vfs.mkdir(path)
			except (VFSError, OSError) as error:
				self.message = self._error_message(error)
				return
			self._close_prompt()
			self.message = "Created " + value + "/"
			self.view = "files"
			self.refresh(keep=path)
			return
		if mode == "rename":
			target = self._rename_target
			if not target or not self.vfs.exists(target):
				self._close_prompt()
				self.message = "That item no longer exists"
				self.refresh()
				return
			name = value
			if "/" in name or "\\" in name or name in (".", ".."):
				self.message = "Names cannot contain slashes."
				return
			new_path = self.vfs.join(self.vfs.parent(target), name)
			if new_path == target:
				self._close_prompt()
				self.message = ""
				return
			try:
				self.vfs.rename(target, new_path)
			except (VFSError, OSError) as error:
				self.message = self._error_message(error)
				return
			self._close_prompt()
			self.message = "Renamed to " + name
			self.view = "files"
			self.refresh(keep=new_path)
			return
		# New note
		name = value
		if "." not in name:
			name += ".txt"
		path = self.vfs.join(self.cwd, name)
		if self.vfs.exists(path):
			self.message = "A file with that name already exists"
			return
		try:
			self.vfs.write(path, "")
		except (VFSError, OSError) as error:
			self.message = self._error_message(error)
			return
		self._close_prompt()
		self.message = "Created " + name
		self.view = "files"
		self.refresh(keep=path)
		self.desktop.open_document(path)

	def _begin_rename(self):
		if self.view != "files":
			self.message = "Renaming is only available in folders"
			return
		entry = self._selected_entry()
		if entry is None:
			self.message = "Nothing selected"
			return
		name, _is_dir, full = entry
		self._start_prompt("rename", name)
		self._rename_target = full

	# ---------- file actions ----------

	def _copy_selected(self, cut=False):
		if self.view != "files":
			self.message = "Switch back to Files to copy items"
			return
		entry = self._selected_entry()
		if entry is None:
			self.message = "Nothing selected"
			return
		name, _is_dir, full = entry
		self.clipboard = ("cut" if cut else "copy", full)
		self.message = ("Cut " if cut else "Copied ") + name

	def _trash_selected(self):
		if self.view != "files":
			return
		entry = self._selected_entry()
		if entry is None:
			self.message = "Nothing selected"
			return
		name, _is_dir, full = entry
		try:
			self.vfs.delete(full)
		except (VFSError, OSError) as error:
			self.message = self._error_message(error)
			return
		self.message = 'Moved "%s" to Trash' % name
		self.refresh()

	def _permanent_delete_selected(self):
		if not self._is_trash():
			return
		entry = self._selected_entry()
		if entry is None:
			self.message = "Nothing selected"
			return
		name, _is_dir, full = entry
		try:
			trash_id = int(str(full).split(":", 1)[1])
			self.vfs.delete_permanent(trash_id)
		except (ValueError, FileNotFoundError):
			self.message = "Could not delete " + name
		else:
			self.message = "Deleted " + name + " permanently"
		self.refresh()

	def _ask_empty_trash(self):
		if not self.vfs.trash_count():
			self.message = "Trash is already empty"
			return
		self.view = "trash"
		self.selected = 0
		self.scroll = 0
		self.confirm = "empty_trash"
		self._close_prompt()
		self.properties = None
		self.refresh()

	def _handle_confirm(self, key):
		if self.confirm == "empty_trash":
			if key.name == "esc" or (key.name == "char" and key.char.lower() == "n"):
				self.confirm = None
				self.message = "Cancelled"
				return None
			if key.name in ("enter", "y") or (key.name == "char" and key.char.lower() == "y"):
				count = self.vfs.empty_trash()
				self.confirm = None
				self.message = "Emptied Trash (%d item%s)" % (count, "" if count == 1 else "s")
				self.refresh()
		return None

	def _paste(self):
		clip = self.clipboard
		if not clip:
			self.message = "Clipboard is empty"
			return
		mode, source = clip
		if not self.vfs.exists(source):
			self.message = "The copied item no longer exists"
			if mode == "cut":
				self.clipboard = None
			return
		name = source.rsplit("/", 1)[-1] or "Item"
		if mode == "cut" and self.vfs.parent(source) == self.cwd:
			self.clipboard = None
			self.message = "Item is already in this folder"
			return
		try:
			if mode == "cut":
				dest = self.vfs.join(self.cwd, name)
				if self.vfs.exists(dest) and self.vfs.is_dir(source):
					raise FileExistsError(dest)
				dest = self.vfs.move(source, dest)
				self.clipboard = None
				self.message = "Moved " + name
			else:
				dest = self._unique_dest(source, name)
				dest = self.vfs.copy(source, dest, overwrite=False)
				self.message = "Copied " + dest.rsplit("/", 1)[-1]
		except (VFSError, OSError) as error:
			self.message = self._error_message(error)
			return
		self.view = "files"
		self.refresh(keep=dest)

	def _unique_dest(self, source, name):
		direct = self.vfs.join(self.cwd, name)
		if not self.vfs.exists(direct):
			return direct
		if self.vfs.is_dir(source):
			return self.vfs.unique_name(self.cwd, name)
		stem, dot, ext = name.rpartition(".")
		if dot and stem:
			return self.vfs.unique_name(self.cwd, stem, "." + ext)
		return self.vfs.unique_name(self.cwd, name)

	def _show_properties(self):
		entry = self._selected_entry()
		if entry is None:
			self.message = "Nothing selected"
			return
		name, _is_dir, full = entry
		if self._is_trash():
			for item in self.vfs.list_trash():
				if "trash:%s" % item.get("id") == full:
					size = sum(len(str(c).encode("utf-8")) for c in item.get("entries", {}).values())
					kind = "Folder" if item.get("kind") == "dir" else "File"
					self.properties = {
						"name": item.get("name", name),
						"kind": kind + " (in Trash)",
						"path": item.get("original", "-"),
						"size": size,
						"created": 0,
						"modified": item.get("deleted", 0),
					}
					self.message = ""
					return
		info = self.vfs.stat(full)
		if info is None:
			self.message = "That item no longer exists"
			self.refresh()
			return
		self.properties = {
			"name": info["name"],
			"kind": "Folder" if info["kind"] == "dir" else "File",
			"path": info["path"],
			"size": info["size"],
			"created": info["created"],
			"modified": info["modified"],
		}
		self.message = ""

	# ---------- context menus ----------

	def _show_entry_context(self, abs_x, abs_y):
		entry = self._selected_entry()
		if entry is None:
			self._show_background_context(abs_x, abs_y)
			return
		if self._is_trash():
			items = [
				("Restore", self._open_selected),
				("Delete Permanently", self._permanent_delete_selected),
				"-",
				("Empty Trash", self._ask_empty_trash),
				"-",
				("Back to Files", self._leave_view),
			]
		elif self._is_search():
			items = [
				("Open", self._open_selected),
				"-",
				("Copy", lambda: self._copy_selected(False)),
				("Properties", self._show_properties),
				"-",
				("Back to Files", self._leave_view),
			]
		else:
			items = [
				("Open", self._open_selected),
				"-",
				("Copy", lambda: self._copy_selected(False)),
				("Cut", lambda: self._copy_selected(True)),
				("Rename", self._begin_rename),
				("Move to Trash", self._trash_selected),
				("Properties", self._show_properties),
				"-",
				("New Folder", lambda: self._start_prompt("folder", "")),
				("New Note", lambda: self._start_prompt("note", "")),
				("Paste", self._paste),
			]
		self.desktop.show_context_menu(abs_x, abs_y, items)

	def _show_background_context(self, abs_x, abs_y):
		if self._is_trash():
			items = [
				("Empty Trash", self._ask_empty_trash),
				("Refresh", self._refresh_from_menu),
				"-",
				("Back to Files", self._leave_view),
			]
		elif self._is_search():
			items = [
				("Back to Files", self._leave_view),
				("Refresh", self._refresh_from_menu),
			]
		else:
			items = [
				("New Folder", lambda: self._start_prompt("folder", "")),
				("New Note", lambda: self._start_prompt("note", "")),
				("Paste", self._paste),
			]
			if self.cwd != "/":
				items.append(("Up One Folder", self._go_up))
			items += [
				"-",
				("Refresh", self._refresh_from_menu),
				("Empty Trash", self._ask_empty_trash),
			]
		self.desktop.show_context_menu(abs_x, abs_y, items)

	# ---------- input ----------

	def handle_mouse(self, mouse, x, y, w, h):
		if self.new_name is not None or self.confirm is not None:
			return False
		if self.properties is not None:
			if mouse.kind == "press":
				self.properties = None
				return True
			return False
		footer_h = 2 if h >= 6 else 1
		list_h = max(0, h - 1 - footer_h)
		if mouse.kind == "wheel":
			if not self._entries:
				return False
			delta = -3 if mouse.button == "up" else (3 if mouse.button == "down" else 0)
			if not delta:
				return False
			self.selected = max(0, min(len(self._entries) - 1, self.selected + delta))
			self._last_click = None
			return True
		in_list = 0 <= x < w and 1 <= y < 1 + list_h
		row_index = (self.scroll + (y - 1)) if in_list else None
		if mouse.kind == "press" and mouse.button == "left":
			if row_index is not None and 0 <= row_index < len(self._entries):
				now = time.monotonic()
				last = getattr(self, "_last_click", None)
				self.selected = row_index
				if last is not None and last[0] == row_index and now - last[1] <= 0.45:
					self._last_click = None
					self._activate_entry(row_index)
				else:
					self._last_click = (row_index, now)
				return True
			return False
		if mouse.kind == "press" and mouse.button == "right":
			if row_index is not None and 0 <= row_index < len(self._entries):
				self.selected = row_index
				self._last_click = None
				self._show_entry_context(mouse.x, mouse.y)
				return True
			if 1 <= y < 1 + list_h:
				self._show_background_context(mouse.x, mouse.y)
				return True
			return False
		return False

	def handle_key(self, key):
		self._last_click = None
		if self.confirm is not None:
			return self._handle_confirm(key)
		if self.properties is not None:
			self.properties = None
			return None
		if self.new_name is not None:
			return self._handle_new_name(key)

		name = key.name
		if name == "ctrl+c":
			self._copy_selected(False)
			return None
		if name == "ctrl+x":
			self._copy_selected(True)
			return None
		if name == "ctrl+v":
			self._paste()
			return None
		if name == "esc":
			if self.view != "files":
				self._leave_view()
			return None
		entries = self._entries
		if name == "up":
			if entries:
				self.selected = max(0, self.selected - 1)
		elif name == "down":
			if entries:
				self.selected = min(len(entries) - 1, self.selected + 1)
		elif name in ("pgup",):
			self.selected = max(0, self.selected - 8)
		elif name in ("pgdn",):
			if entries:
				self.selected = min(len(entries) - 1, self.selected + 8)
		elif name == "home":
			self.selected = 0
		elif name == "end":
			if entries:
				self.selected = len(entries) - 1
		elif name == "backspace":
			if self.view != "files":
				self._leave_view()
			elif self.cwd != "/":
				self._go_up()
		elif name == "enter":
			if entries:
				self._activate_entry(self.selected)
		elif name == "delete":
			if self._is_trash():
				self._permanent_delete_selected()
			else:
				self._trash_selected()
		elif name == "char":
			ch = key.char.lower()
			if ch == "n":
				if self._is_trash() or self._is_search():
					self.message = "Switch back to Files to create a note"
				else:
					self._start_prompt("note", "")
			elif ch == "f":
				if self._is_trash() or self._is_search():
					self.message = "Switch back to Files to create a folder"
				else:
					self._start_prompt("folder", "")
			elif ch == "e":
				self._begin_rename()
			elif ch == "x":
				if self._is_trash():
					self._permanent_delete_selected()
				else:
					self._trash_selected()
			elif ch == "t":
				self.view = "files" if self.view == "trash" else "trash"
				self.selected = 0
				self.scroll = 0
				self.message = ""
				self.refresh()
			elif ch == "c":
				self._ask_empty_trash()
			elif ch == "/":
				self._start_prompt("search", "")
			elif ch == "p":
				self._show_properties()
			elif ch == "r":
				self.refresh()
				if self._is_search():
					self.message = '%d result(s) for "%s"' % (len(self._entries), self.search_query)
				else:
					self.message = "Refreshed"
		return None

	# ---------- rendering ----------

	def _draw_properties(self, canvas, x, y, w, list_top, list_h):
		props = self.properties
		rows = [
			("Name", props.get("name", "")),
			("Kind", props.get("kind", "")),
			("Path", props.get("path", "")),
			("Size", "%s (%s bytes)" % (format_size(props.get("size", 0)), int(props.get("size", 0)))),
			("Created", format_time(props.get("created", 0))),
			("Modified", format_time(props.get("modified", 0))),
		]
		for row in range(list_h):
			cy = list_top + row
			canvas.fill(x, cy, w, 1, " ", bg=DARK)
			if row >= len(rows):
				continue
			label, value = rows[row]
			canvas.text(x + 1, cy, (label + ":").ljust(9), fg=MUTED, bg=DARK)
			canvas.text(x + 10, cy, fit(value, max(1, w - 11)), fg=TEXT, bg=DARK, bold=row == 0)

	def render(self, canvas, x, y, w, h, active):
		if w < 10 or h < 3:
			return
		# Toolbar / current location
		location = self.breadcrumb()
		canvas.fill(x, y, w, 1, " ", bg=PANEL)
		canvas.text(x, y, fit(location, w), fg=ACCENT, bg=PANEL, bold=True, max_width=w)
		list_top = y + 1
		footer_h = 2 if h >= 6 else 1
		list_h = max(0, h - 1 - footer_h)
		entries = self._entries

		if list_h > 0:
			if self.selected < self.scroll:
				self.scroll = self.selected
			if self.selected >= self.scroll + max(1, list_h):
				self.scroll = self.selected - list_h + 1
			self.scroll = max(0, min(self.scroll, max(0, len(entries) - list_h)))

		if self.properties is not None:
			self._draw_properties(canvas, x, y, w, list_top, list_h)
		else:
			for row in range(list_h):
				cy = list_top + row
				canvas.fill(x, cy, w, 1, " ", bg=DARK)
				index = self.scroll + row
				if index >= len(entries):
					continue
				name, is_dir, full = entries[index]
				selected = index == self.selected
				fg = BLACK if selected else (BLUE if is_dir else TEXT)
				bg = ACCENT if selected else DARK
				if self._is_trash():
					prefix = (TRASH_FOLDER_ICON + " ") if is_dir else (TRASH_FILE_ICON + " ")
				else:
					prefix = (FOLDER_ICON + " ") if is_dir else (FILE_ICON + " ")
				canvas.fill(x, cy, w, 1, " ", fg=fg, bg=bg)
				canvas.text(x + 1, cy, prefix, fg=fg, bg=bg, bold=True)
				icon_w = len(prefix)
				label = name + ("/" if is_dir and self._is_trash() else "")
				canvas.text(x + 1 + icon_w, cy, fit(label, max(1, w - icon_w - 2)), fg=fg, bg=bg, bold=selected)
				if self._is_search() and not selected and w > 24:
					folder = full.rsplit("/", 1)[0] or "/"
					room = w - icon_w - len(name) - 5
					if room >= 6 and folder != "/":
						canvas.text(x + w - 2 - min(len(folder), room), cy, fit(folder, room), fg=DIM, bg=DARK)

		footer_y = y + h - footer_h
		canvas.fill(x, footer_y, w, footer_h, " ", bg=PANEL)
		if self.confirm == "empty_trash":
			canvas.fill(x, footer_y, w, 1, " ", bg=PANEL_HI)
			canvas.text(x + 1, footer_y, fit("Empty all items in Trash?", w - 2), fg=RED, bg=PANEL_HI, bold=True)
			if footer_h > 1:
				canvas.text(x + 1, footer_y + 1, fit("y / Enter confirm   Esc cancel", w - 2), fg=DIM, bg=PANEL)
			return
		if self.new_name is not None:
			label = self._prompt_label()
			canvas.text(x + 1, footer_y, fit(label, max(1, w - 2)), fg=MUTED, bg=PANEL)
			input_x = x + 1 + len(label)
			room = max(1, w - 2 - len(label))
			if room > 1:
				shown = self.new_name
				if len(shown) > room - 1:
					shown = shown[-(room - 1):]
				canvas.fill(input_x, footer_y, room, 1, " ", bg=PANEL_HI)
				canvas.text(input_x, footer_y, shown + "█", fg=WHITE, bg=PANEL_HI, bold=True, max_width=room)
			if footer_h > 1:
				second = self.message if self.message else "Enter confirm  Esc cancel"
				canvas.text(x + 1, footer_y + 1, fit(second, w - 2), fg=RED if self.message else DIM, bg=PANEL)
			return

		if self.properties is not None:
			info = "Properties"
		elif self.message:
			info = self.message
		elif self._is_trash():
			info = f"Trash - {len(entries)} item(s)"
		elif self._is_search():
			info = '%d result(s) for "%s"' % (len(entries), self.search_query)
		else:
			info = f"{len(entries)} item(s)"
			if self.clipboard:
				clip_name = self.clipboard[1].rsplit("/", 1)[-1]
				info += "  [%s: %s]" % ("cut" if self.clipboard[0] == "cut" else "copy", clip_name)
		canvas.text(x + 1, footer_y, fit(info, w - 2), fg=MUTED, bg=PANEL)
		if footer_h > 1:
			if self.properties is not None:
				hint = "Any key closes"
			elif self._is_trash():
				hint = "Enter Restore  Del Delete  c Empty  t Files"
			elif self._is_search():
				hint = "Enter Open  Esc Files  r Refresh"
			else:
				hint = "Enter Open  n Note  f Folder  e Rename  Del Trash  t Trash  / Find  ^C/^X/^V"
			canvas.text(x + 1, footer_y + 1, fit(hint, w - 2), fg=DIM, bg=PANEL)
