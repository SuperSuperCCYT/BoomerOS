import time

from ..terminal import ACCENT, DARK, DIM, MUTED, PANEL, PURPLE, TEXT, YELLOW
from ..vfs import format_size
from . import App, fit


def format_uptime(seconds):
	seconds = int(max(0, seconds))
	hours, rem = divmod(seconds, 3600)
	minutes, secs = divmod(rem, 60)
	return f"{hours:02d}:{minutes:02d}:{secs:02d}"


class SystemApp(App):
	app_id = "system"
	title = "System"
	description = "About this computer and settings"
	default_size = (58, 20)
	min_size = (38, 12)
	icon = ["╭─╮", "│i│", "╰─╯"]
	color = PURPLE

	def __init__(self, desktop):
		super().__init__(desktop)
		self.message = "System is ready."
		self._buttons = []

	def tick_interval(self):
		return 0.5

	def _trigger(self, action):
		if action == "update":
			self.message = "Checking for updates..."
			error = self.desktop.run_updater()
			self.message = f"Update error: {error}" if error else "Update check finished."
		elif action == "restart":
			self.desktop.request_restart()
		elif action == "lock":
			self.desktop.request_logout()

	def handle_key(self, key):
		if key.name == "char":
			ch = key.char.lower()
			if ch == "u":
				self._trigger("update")
			elif ch == "r":
				self._trigger("restart")
			elif ch == "l":
				self._trigger("lock")
		return None

	def handle_mouse(self, mouse, x, y, w, h):
		if mouse.kind != "press" or mouse.button != "left":
			return False
		for bx, by, bw, action in self._buttons:
			if bx <= x < bx + bw and by <= y < by + 1:
				self._trigger(action)
				return True
		return False

	def render(self, canvas, x, y, w, h, active):
		if w < 20 or h < 6:
			return
		canvas.fill(x, y, w, h, " ", bg=DARK)
		# Header band
		header_h = 2 if h >= 8 else 1
		canvas.fill(x, y, w, header_h, " ", bg=PANEL)
		version = self.desktop.settings.version
		canvas.text(x + 2, y, fit(f"BoomerOS {version}", w - 4), fg=ACCENT, bg=PANEL, bold=True)
		if header_h >= 2:
			canvas.text(x + 2, y + 1, fit("Small enough to fit on a floppy disk!", w - 4), fg=MUTED, bg=PANEL)

		row = y + header_h + 1
		bottom = y + h - 2
		uptime = format_uptime(time.monotonic() - self.desktop.start_time)
		open_count = sum(1 for win in self.desktop.windows if not win.minimized)
		vfs = self.desktop.vfs
		storage = "%d files, %d folders, %s" % (
			vfs.file_count(), vfs.dir_count(), format_size(vfs.total_size()),
		)
		info = [
			("Version", version),
			("Edition", "Desktop Edition"),
			("Creator", "FishFeel Studios/SuperSuperCCYT"),
			("User", self.desktop.prefs.username),
			("Host", self.desktop.prefs.hostname),
			("Uptime", uptime),
			("Display", f"{self.desktop.width} x {self.desktop.height} characters"),
			("Windows", str(open_count)),
			("Storage", storage),
		]
		label_w = 10
		for label, value in info:
			if row >= bottom:
				break
			canvas.text(x + 2, row, f"{label:<{label_w}}", fg=MUTED, bg=DARK)
			canvas.text(x + 2 + label_w, row, fit(value, w - label_w - 4), fg=TEXT, bg=DARK, bold=label == "Version")
			row += 1

		if row < bottom:
			row += 1
		if row < bottom:
			canvas.text(x + 2, row, "Keyboard shortcuts", fg=ACCENT, bg=DARK, bold=True)
			row += 1
		shortcuts = [
			"F1  Start menu       F6  Switch windows",
			"F2  Maximize         F3  Minimize window",
			"F4  Close window     F7  Notifications",
			"Ctrl+Q  Shut down    Right-click  Context menu",
		]
		for line in shortcuts:
			if row >= bottom:
				break
			canvas.text(x + 2, row, fit(line, w - 4), fg=MUTED, bg=DARK)
			row += 1

		# Footer buttons and status
		footer_y = y + h - 2
		canvas.fill(x, footer_y, w, 2, " ", bg=PANEL)
		buttons = [
			(" u ", "Check updates", ACCENT, "update"),
			(" r ", "Restart", YELLOW, "restart"),
			(" l ", "Lock screen", PURPLE, "lock"),
		]
		bx = x + 2
		hit = []
		rel_y = footer_y - y
		for badge, label, color, action in buttons:
			width = len(badge) + 1 + len(label)
			if bx + width >= x + w - 1:
				break
			canvas.text(bx, footer_y, badge, fg=DARK, bg=color, bold=True)
			canvas.text(bx + len(badge) + 1, footer_y, label, fg=TEXT, bg=PANEL)
			hit.append((bx - x, rel_y, width, action))
			bx += width + 3
		self._buttons = hit
		canvas.text(x + 2, footer_y + 1, fit(self.message, w - 4), fg=DIM, bg=PANEL)
