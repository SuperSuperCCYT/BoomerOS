"""App Maker: write an app in your favorite language and publish it to the App Store."""

from ..appstore import (
	LANGUAGES, MAX_AUTHOR, MAX_DESCRIPTION, MAX_NAME, StoreClient, StoreError,
	language_label, language_template, validate_app_fields,
)
from ..terminal import (
	ACCENT, BLACK, DARK, DIM, GREEN, MUTED, PANEL, PANEL_HI, RED, TEXT, WHITE,
	YELLOW, mix,
)
from . import fit
from .async_base import AsyncApp
from .code_editor import CodeEditor

FOCUS_ORDER = ["name", "author", "description", "language", "code"]
FIELD_LABELS = {
	"name": "Name",
	"author": "Author",
	"description": "Description",
	"language": "Language",
}
FIELD_LIMITS = {
	"name": MAX_NAME,
	"author": MAX_AUTHOR,
	"description": MAX_DESCRIPTION,
}
FIELD_PLACEHOLDERS = {
	"name": "My awesome app",
	"author": "Your name on the App Store",
	"description": "What does your app do?",
}
LABEL_WIDTH = 12


def _hit(rect, x, y):
	rx, ry, rw, rh = rect
	return rx <= x < rx + rw and ry <= y < ry + rh


class AppMakerApp(AsyncApp):
	app_id = "app_maker"
	title = "App Maker"
	description = "Code your own app and publish it"
	default_size = (74, 24)
	min_size = (46, 13)
	icon = ["╭─╮", "│✎│", "╰─╯"]
	color = YELLOW

	def __init__(self, desktop):
		super().__init__(desktop)
		self.store = getattr(desktop, "store", None)
		if self.store is None:
			self.store = StoreClient(getattr(desktop, "settings", None))
		self.fields = {
			"name": "",
			"author": self.store.author or "",
			"description": "",
		}
		self.language_index = 0
		self.editor = CodeEditor(language_template(self.language))
		self.editor.set_text(language_template(self.language))
		self.editor.cursor = len(self.editor.text)
		self.focus = "name"
		self._replace_on_type = False
		self.busy = False
		self.error = ""
		self.notice = ""
		self.published_entry = None
		self._hits = []
		self._ox = self._oy = 0
		self._code_rect = None
		self._last_w = 60

	@property
	def language(self):
		return LANGUAGES[self.language_index]["id"]

	def hit_rect(self, action):
		for act, rect in self._hits:
			if act == action:
				return rect
		return None

	def _add_hit(self, action, ax, ay, aw, ah):
		self._hits.append((action, (ax - self._ox, ay - self._oy, aw, ah)))

	# ----- background work -----

	def _publish(self):
		if self.busy:
			return
		fields = {
			"name": self.fields["name"],
			"author": self.fields["author"] or self.store.author or "BoomerOS user",
			"description": self.fields["description"],
			"language": self.language,
			"code": self.editor.text,
		}
		try:
			clean = validate_app_fields(fields)
		except StoreError as error:
			self.error = str(error)
			self.notice = ""
			self._focus_for_error(str(error))
			return
		self.busy = True
		self.error = ""
		self.notice = "Publishing to the App Store..."
		self._spawn(self._worker_publish, clean)

	def _worker_publish(self, fields):
		try:
			entry = self.store.publish(fields)
			self._post("published", entry, "")
		except Exception as error:
			self._post("published", None, str(error) or error.__class__.__name__)

	def _handle_message(self, kind, args):
		if kind == "published":
			entry, error = args[0], args[1]
			self.busy = False
			if error:
				self.error = error
				self.notice = ""
				return
			self.error = ""
			self.published_entry = entry
			name = entry.get("name", "App")
			version = entry.get("version", 1)
			self.notice = f'Published "{name}" v{version} to the App Store! App Editor is now unlocked.'
			refresh = getattr(self.desktop, "refresh_registry", None)
			if callable(refresh):
				try:
					refresh()
				except Exception:
					pass
		elif kind == "worker_error":
			self.busy = False
			self.error = str(args[0]) if args else "Worker failed."
			self.notice = ""

	def tick_interval(self):
		with self._lock:
			if self._inbox or self._workers > 0:
				return 0.04
		if self.busy:
			return 0.1
		return None

	# ----- focus / form helpers -----

	def _focus_for_error(self, message):
		low = message.lower()
		if "code" in low:
			self.focus = "code"
		elif "language" in low:
			self.focus = "language"
		elif "name" in low:
			self.focus = "name"
		elif "author" in low:
			self.focus = "author"
		elif "description" in low:
			self.focus = "description"

	def _next_focus(self, step=1):
		index = FOCUS_ORDER.index(self.focus)
		target = FOCUS_ORDER[(index + step) % len(FOCUS_ORDER)]
		self._set_focus(target)

	def _set_focus(self, target, via_keyboard=True):
		self.focus = target
		self._replace_on_type = False
		if target == "code":
			self.editor.cursor = len(self.editor.text)
			self.editor.follow = True
			if via_keyboard and self._editor_is_pristine():
				self._replace_on_type = True

	def _editor_is_pristine(self):
		return (not self.editor.dirty) and self.editor.text == language_template(self.language)

	def _set_language(self, index):
		index = max(0, min(len(LANGUAGES) - 1, index))
		if index == self.language_index:
			return
		old_template = language_template(self.language)
		custom = self.editor.dirty or self.editor.text.strip() not in ("", old_template.strip())
		self.language_index = index
		new_template = language_template(self.language)
		if not custom:
			self.editor.set_text(new_template)
			self.editor.cursor = len(new_template)
			if self.focus == "code" and self._editor_is_pristine():
				self._replace_on_type = True
		self.notice = f"Language: {language_label(self.language)} - {LANGUAGES[index]['hint']}."

	def _apply_template(self):
		template = language_template(self.language)
		self.editor.set_text(template)
		self.editor.cursor = len(template)
		self._replace_on_type = False
		self.notice = f"Loaded the {language_label(self.language)} starter template."
		self.error = ""

	def _clear_form(self):
		self.fields["name"] = ""
		self.fields["author"] = self.store.author or self.fields["author"]
		self.fields["description"] = ""
		self.language_index = 0
		template = language_template(self.language)
		self.editor.set_text(template)
		self.editor.cursor = len(template)
		self._replace_on_type = False
		self.focus = "name"
		self.error = ""
		self.notice = "Cleared. Ready for a new app."

	# ----- input -----

	def handle_key(self, key):
		self._drain()
		name = key.name
		if name in ("ctrl+s", "f5"):
			self._publish()
			return None
		if name == "ctrl+t":
			self._apply_template()
			return None
		if self.focus == "code":
			if name == "esc":
				self.focus = "language"
				self._replace_on_type = False
				return None
			if self._replace_on_type and name == "char" and key.char and not any(ord(c) < 32 for c in key.char):
				self.editor.set_text(key.char)
				self.editor.cursor = len(key.char)
				self.editor.dirty = True
				self._replace_on_type = False
				self.notice = ""
				self.error = ""
				return None
			if name in ("left", "right", "home", "end", "backspace", "delete", "enter", "tab"):
				self._replace_on_type = False
			if self.editor.handle_key(key):
				if self.notice and not self.busy:
					self.notice = ""
				self.error = ""
			return None
		# Form navigation
		if name == "tab":
			self._next_focus(1)
			return None
		if name == "down":
			self._next_focus(1)
			return None
		if name == "up":
			self._next_focus(-1)
			return None
		if name == "enter":
			if self.focus == "language":
				self._set_focus("code")
			else:
				self._next_focus(1)
			return None
		if self.focus == "language":
			if name == "left":
				self._set_language(self.language_index - 1)
			elif name == "right":
				self._set_language(self.language_index + 1)
			elif name == "char" and key.char in ("1", "2", "3", "4", "5"):
				self._set_language(int(key.char) - 1)
			return None
		if self.focus in self.fields:
			if name == "backspace":
				self.fields[self.focus] = self.fields[self.focus][:-1]
				return None
			if name == "ctrl+u":
				self.fields[self.focus] = ""
				return None
			if name == "char" and key.char and not any(ord(c) < 32 for c in key.char):
				limit = FIELD_LIMITS.get(self.focus, 100)
				if len(self.fields[self.focus]) + len(key.char) <= limit:
					self.fields[self.focus] += key.char
				if self.notice and not self.busy:
					self.notice = ""
				self.error = ""
		return None

	def handle_mouse(self, mouse, x, y, w, h):
		self._drain()
		if mouse.kind == "wheel":
			rect = self._code_rect
			if rect is not None and _hit(rect, x, y):
				rel_x = x - rect[0]
				rel_y = y - rect[1]
				return bool(self.editor.handle_mouse(mouse, rel_x, rel_y, rect[2], rect[3]))
			return False
		if mouse.kind != "press" or mouse.button != "left":
			return False
		for action, rect in self._hits:
			if not _hit(rect, x, y):
				continue
			kind = action[0]
			if kind == "field":
				self._set_focus(action[1], via_keyboard=False)
			elif kind == "lang":
				self._set_focus("language", via_keyboard=False)
				self._set_language(action[1])
			elif kind == "publish":
				self._publish()
			elif kind == "template":
				self._apply_template()
			elif kind == "clear":
				self._clear_form()
			elif kind == "code":
				self._set_focus("code", via_keyboard=False)
				rect = self._code_rect
				if rect is not None:
					self.editor.handle_mouse(mouse, x - rect[0], y - rect[1], rect[2], rect[3])
			return True
		return False

	# ----- rendering -----

	def _button(self, canvas, bx, by, label, action, bg, fg, limit):
		label = " " + label + " "
		if bx + len(label) > limit:
			return None
		canvas.text(bx, by, label, fg=fg, bg=bg, bold=True)
		self._add_hit(action, bx, by, len(label), 1)
		return bx + len(label)

	def render(self, canvas, x, y, w, h, active):
		self._drain()
		self._hits = []
		self._ox, self._oy = x, y
		self._last_w = w
		canvas.fill(x, y, w, h, " ", fg=TEXT, bg=DARK)
		if w < 24 or h < 8:
			return
		accent = self.color if active else MUTED
		# Header
		canvas.fill(x, y, w, 1, " ", bg=PANEL_HI)
		canvas.text(x + 1, y, fit("◆ App Maker", max(1, w - 2)), fg=accent, bg=PANEL_HI, bold=True)
		bx = x + w - 1
		publish_label = " Publishing... " if self.busy else " Publish "
		chips = [
			(publish_label, ("publish",), PANEL_HI if self.busy else GREEN, MUTED if self.busy else BLACK),
			(" Template ", ("template",), PANEL, TEXT),
			(" New ", ("clear",), PANEL, TEXT),
		]
		for label, action, bg, fg in chips:
			chip_w = len(label)
			bx -= chip_w
			if bx <= x + 1 + len("◆ App Maker") + 1:
				break
			canvas.text(bx, y, label, fg=fg, bg=bg, bold=True)
			self._add_hit(action, bx, y, chip_w, 1)
			bx -= 1
		# Form rows
		row = y + 1
		box_x = x + 1 + LABEL_WIDTH
		box_w = max(6, w - 2 - LABEL_WIDTH)
		for key in ("name", "author", "description"):
			if row >= y + h - 2:
				break
			focused = self.focus == key
			canvas.text(x + 1, row, fit(FIELD_LABELS[key], LABEL_WIDTH - 1), fg=YELLOW if focused else MUTED, bg=DARK, bold=focused)
			canvas.fill(box_x, row, box_w, 1, " ", bg=PANEL_HI)
			value = self.fields[key]
			room = max(1, box_w - 2)
			shown = value[-room:] if len(value) > room else value
			if shown:
				canvas.text(box_x + 1, row, shown, fg=WHITE, bg=PANEL_HI)
			elif not focused:
				canvas.text(box_x + 1, row, fit(FIELD_PLACEHOLDERS[key], room), fg=DIM, bg=PANEL_HI)
			if focused and len(shown) < room:
				canvas.put(box_x + 1 + len(shown), row, " ", fg=BLACK, bg=YELLOW)
			self._add_hit(("field", key), box_x, row, box_w, 1)
			row += 1
		# Language row
		if row < y + h - 2:
			focused = self.focus == "language"
			canvas.text(x + 1, row, fit("Language", LABEL_WIDTH - 1), fg=YELLOW if focused else MUTED, bg=DARK, bold=focused)
			cx = box_x
			limit_x = x + w - 1
			for index, item in enumerate(LANGUAGES):
				label = " " + item["label"] + " "
				if cx + len(label) > limit_x:
					break
				is_active = index == self.language_index
				bg = YELLOW if is_active else PANEL_HI
				fg = BLACK if is_active else TEXT
				canvas.text(cx, row, label, fg=fg, bg=bg, bold=is_active and focused)
				self._add_hit(("lang", index), cx, row, len(label), 1)
				cx += len(label) + 1
			if cx < limit_x and focused:
				canvas.text(cx, row, "‹ ›", fg=MUTED, bg=DARK)
			row += 1
		# Code label
		code_y = y + 6
		if code_y > y + h - 2:
			code_y = y + h - 2
		canvas.text(x + 1, code_y - 1, "Code", fg=YELLOW if self.focus == "code" else ACCENT, bg=DARK, bold=True)
		meta = f"{language_label(self.language)}  ·  {self.editor._line_count()} lines  ·  {len(self.editor.text)} chars"
		canvas.text(x + 1 + 6, code_y - 1, fit(meta, max(1, w - 8)), fg=MUTED, bg=DARK)
		code_h = max(1, (y + h - 2) - code_y)
		code_x = x + 1
		code_w = max(10, w - 2)
		self._code_rect = (code_x - x, code_y - y, code_w, code_h)
		self.editor.render(canvas, code_x, code_y, code_w, code_h, focused=self.focus == "code")
		self._add_hit(("code",), code_x, code_y, code_w, code_h)
		# Footer
		status_y = y + h - 2
		hint_y = y + h - 1
		canvas.fill(x, status_y, w, 1, " ", bg=PANEL)
		text, fg = self._status()
		canvas.text(x + 1, status_y, fit(text, max(1, w - 2)), fg=fg, bg=PANEL)
		canvas.fill(x, hint_y, w, 1, " ", bg=DARK)
		if self.focus == "code":
			hint = "Type code · Esc Form fields · Ctrl+T Template · Ctrl+S or F5 Publish"
		elif self.focus == "language":
			hint = "Left/Right Choose language · Tab Code · Ctrl+S or F5 Publish"
		else:
			hint = "Tab Next field · Enter Next · Ctrl+S or F5 Publish · Click Code to edit"
		canvas.text(x + 1, hint_y, fit(hint, max(1, w - 2)), fg=DIM, bg=DARK)

	def _status(self):
		if self.busy:
			return f"{self.spinner()} {self.notice or 'Publishing...'}", YELLOW
		if self.error:
			return "Error: " + self.error, RED
		if self.notice:
			fg = GREEN if self.notice.startswith(("Published", "Language:", "Loaded", "Cleared")) else MUTED
			return self.notice, fg
		return "Write your app, then press Publish. Anyone can download it from the App Store!", MUTED
