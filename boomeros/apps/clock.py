"""Clock: world clock, stopwatch, countdown timer and alarms."""

import json
import math
import time
from pathlib import Path

from ..desktop_art import art_width, draw_big_text
from ..terminal import (
	ACCENT, BLACK, BLUE, DARK, DIM, GREEN, MUTED, ORANGE, PANEL, PANEL_HI, RED,
	TEXT, WHITE, YELLOW, mix,
)
from . import App, center_text, fit

MODES = ["clock", "stopwatch", "timer", "alarms"]
TAB_LABELS = {
	"clock": "Clock",
	"stopwatch": "Stopwatch",
	"timer": "Timer",
	"alarms": "Alarms",
}
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = [
	"January", "February", "March", "April", "May", "June",
	"July", "August", "September", "October", "November", "December",
]
TIMER_MIN_MINUTES = 1
TIMER_MAX_MINUTES = 99


def _format_elapsed(seconds):
	total_cs = int(max(0.0, seconds) * 100)
	cs = total_cs % 100
	total_s = total_cs // 100
	s = total_s % 60
	m = (total_s // 60) % 60
	h = total_s // 3600
	if h:
		return "%d:%02d:%02d.%02d" % (h, m, s, cs)
	return "%02d:%02d.%02d" % (m, s, cs)


def _format_remaining(seconds):
	total_s = int(math.ceil(max(0.0, seconds) - 1e-9))
	h, rem = divmod(total_s, 3600)
	m, s = divmod(rem, 60)
	if h:
		return "%d:%02d:%02d" % (h, m, s)
	return "%02d:%02d" % (m, s)


def _normalize_time(raw):
	"""Parse H:MM or HH:MM into (HH:MM, rest)."""
	text = str(raw or "").strip()
	if not text:
		return None
	parts = text.split(None, 1)
	clock = parts[0]
	rest = parts[1].strip() if len(parts) > 1 else ""
	if ":" not in clock:
		return None
	hour_text, minute_text = clock.split(":", 1)
	if not hour_text.isdigit() or not minute_text.isdigit():
		return None
	if len(hour_text) > 2 or len(minute_text) > 2:
		return None
	hour = int(hour_text)
	minute = int(minute_text)
	if not (0 <= hour <= 23 and 0 <= minute <= 59):
		return None
	return "%02d:%02d" % (hour, minute), rest


class ClockApp(App):
	app_id = "clock"
	title = "Clock"
	description = "Clock, stopwatch, timer and alarms"
	default_size = (60, 20)
	min_size = (34, 12)
	icon = [" ╷ ", "╶─┼─╴", " ╵ "]
	color = YELLOW

	def __init__(self, desktop):
		super().__init__(desktop)
		self.mode = "clock"
		self.message = ""
		self._message_fg = MUTED
		self.prompt_mode = None
		self.prompt_text = ""
		self._hits = []
		self._last_snapshot = None
		# Stopwatch
		self.sw_running = False
		self.sw_elapsed = 0.0
		self.sw_start = None
		self.sw_laps = []
		# Timer
		self.timer_total = 300
		self.timer_remaining = 300.0
		self.timer_running = False
		self.timer_end = None
		self.timer_done = False
		# Alarms
		self.alarms = []
		self.selected_alarm = 0
		self._fired = set()
		prefs = getattr(desktop, "prefs", None)
		prefs_path = getattr(prefs, "path", None) if prefs is not None else None
		self.alarms_path = (Path(prefs_path).parent / "alarms.json") if prefs_path else None
		self._load_alarms()

	# ---------- alarms persistence ----------

	def _load_alarms(self):
		if not self.alarms_path:
			return
		try:
			if not self.alarms_path.is_file():
				return
			data = json.loads(self.alarms_path.read_text(encoding="utf-8"))
		except (OSError, ValueError):
			return
		if not isinstance(data, list):
			return
		alarms = []
		for entry in data[:60]:
			if not isinstance(entry, dict):
				continue
			parsed = _normalize_time(entry.get("time"))
			if not parsed:
				continue
			clock, _rest = parsed
			label = " ".join(str(entry.get("label") or "").split())[:60]
			alarms.append({"time": clock, "label": label, "enabled": bool(entry.get("enabled", True))})
		self.alarms = alarms
		self._clamp_alarm_selection()

	def _save_alarms(self):
		if not self.alarms_path:
			return
		try:
			self.alarms_path.parent.mkdir(parents=True, exist_ok=True)
			self.alarms_path.write_text(json.dumps(self.alarms, indent=2), encoding="utf-8")
		except OSError:
			pass

	# ---------- helpers ----------

	def _set_message(self, text, fg=MUTED):
		self.message = text
		self._message_fg = fg

	def _clamp_alarm_selection(self):
		if not self.alarms:
			self.selected_alarm = 0
		else:
			self.selected_alarm = max(0, min(self.selected_alarm, len(self.alarms) - 1))

	def _set_mode(self, mode):
		if mode not in MODES:
			return
		self.mode = mode
		self.prompt_mode = None
		self.prompt_text = ""
		self.message = ""

	def _cycle_mode(self, step=1):
		index = MODES.index(self.mode)
		self._set_mode(MODES[(index + step) % len(MODES)])

	def _sw_elapsed_now(self):
		if self.sw_running and self.sw_start is not None:
			return self.sw_elapsed + max(0.0, time.monotonic() - self.sw_start)
		return self.sw_elapsed

	def _remaining_now(self):
		if self.timer_running and self.timer_end is not None:
			return max(0.0, self.timer_end - time.monotonic())
		return max(0.0, self.timer_remaining)

	# ---------- stopwatch ----------

	def stopwatch_toggle(self):
		if self.sw_running:
			self.sw_elapsed = self._sw_elapsed_now()
			self.sw_running = False
			self.sw_start = None
			self._set_message("Stopwatch paused.", YELLOW)
		else:
			self.sw_start = time.monotonic()
			self.sw_running = True
			self._set_message("Stopwatch running.", GREEN)

	def stopwatch_lap(self):
		elapsed = self._sw_elapsed_now()
		if elapsed <= 0:
			self._set_message("Start the stopwatch before taking a lap.", MUTED)
			return
		self.sw_laps.append(elapsed)
		self._set_message("Lap %d  %s" % (len(self.sw_laps), _format_elapsed(elapsed)), GREEN)

	def stopwatch_reset(self):
		self.sw_running = False
		self.sw_elapsed = 0.0
		self.sw_start = None
		self.sw_laps = []
		self._set_message("Stopwatch reset.", MUTED)

	# ---------- timer ----------

	def _timer_adjust(self, delta_minutes):
		if self.timer_running:
			self._set_message("Pause the timer before changing the time.", YELLOW)
			return
		minutes = self.timer_total // 60 + delta_minutes
		minutes = max(TIMER_MIN_MINUTES, min(TIMER_MAX_MINUTES, minutes))
		if minutes * 60 == self.timer_total:
			self._set_message("Timer limit reached.", MUTED)
			return
		self.timer_total = minutes * 60
		self.timer_remaining = float(self.timer_total)
		self.timer_done = False
		self._set_message("Timer set to %d min." % minutes, GREEN)

	def timer_set_minutes(self, minutes):
		minutes = max(TIMER_MIN_MINUTES, min(TIMER_MAX_MINUTES, int(minutes)))
		self.timer_running = False
		self.timer_end = None
		self.timer_total = minutes * 60
		self.timer_remaining = float(self.timer_total)
		self.timer_done = False
		self._set_message("Timer set to %d min." % minutes, GREEN)

	def timer_toggle(self):
		if self.timer_running:
			self.timer_remaining = self._remaining_now()
			self.timer_running = False
			self.timer_end = None
			self._set_message("Timer paused - %s left." % _format_remaining(self.timer_remaining), YELLOW)
		else:
			if self.timer_remaining <= 0.005:
				self.timer_remaining = float(self.timer_total)
			self.timer_done = False
			self.timer_end = time.monotonic() + self.timer_remaining
			self.timer_running = True
			self._set_message("Timer started - %s." % _format_remaining(self.timer_remaining), GREEN)

	def timer_reset(self):
		self.timer_running = False
		self.timer_end = None
		self.timer_remaining = float(self.timer_total)
		self.timer_done = False
		self._set_message("Timer reset.", MUTED)

	def _check_timer(self):
		if self.timer_running and self.timer_end is not None and time.monotonic() >= self.timer_end:
			self.timer_running = False
			self.timer_end = None
			self.timer_remaining = 0.0
			self.timer_done = True
			length = self.timer_total // 60
			self._set_message("Timer finished!", GREEN)
			self._notify("Timer finished", "Your %d minute timer is done." % length, GREEN)
			return True
		return False

	# ---------- alarms ----------

	def _notify(self, title, body="", fg=None):
		notify = getattr(self.desktop, "notify", None)
		if callable(notify):
			try:
				notify(title, body, fg=fg)
			except Exception:
				pass

	def add_alarm(self, raw):
		parsed = _normalize_time(raw)
		if not parsed:
			self._set_message("Use HH:MM and an optional label, e.g. 07:30 Wake up.", RED)
			return False
		clock, label = parsed
		label = " ".join(label.split())[:60]
		if len(self.alarms) >= 60:
			self._set_message("Alarm list is full (60 alarms).", RED)
			return False
		self.alarms.append({"time": clock, "label": label, "enabled": True})
		self.selected_alarm = len(self.alarms) - 1
		self._save_alarms()
		self._set_message("Alarm set for %s%s." % (clock, (" - " + label) if label else ""), GREEN)
		return True

	def toggle_alarm(self, index=None):
		index = self.selected_alarm if index is None else index
		if not (0 <= index < len(self.alarms)):
			return False
		alarm = self.alarms[index]
		alarm["enabled"] = not bool(alarm.get("enabled", True))
		self.selected_alarm = index
		self._save_alarms()
		self._set_message("Alarm %s %s." % (alarm["time"], "on" if alarm["enabled"] else "off"), GREEN)
		return True

	def delete_alarm(self, index=None):
		index = self.selected_alarm if index is None else index
		if not (0 <= index < len(self.alarms)):
			return False
		alarm = self.alarms.pop(index)
		self._clamp_alarm_selection()
		self._save_alarms()
		self._set_message("Deleted alarm %s." % alarm.get("time", ""), MUTED)
		return True

	def _check_alarms(self, now=None):
		lt = time.localtime(time.time() if now is None else now)
		clock = time.strftime("%H:%M", lt)
		day = time.strftime("%Y-%m-%d", lt)
		fired = False
		for index, alarm in enumerate(self.alarms):
			if not alarm.get("enabled", True) or alarm.get("time") != clock:
				continue
			key = (day, index, clock, alarm.get("label", ""))
			if key in self._fired:
				continue
			self._fired.add(key)
			label = alarm.get("label") or "Alarm"
			self._set_message("Alarm: %s (%s)" % (label, clock), YELLOW)
			self._notify("Alarm", "%s - %s" % (label, clock), YELLOW)
			fired = True
		if len(self._fired) > 400:
			self._fired = {key for key in self._fired if key[0] == day}
		return fired

	def _begin_prompt(self):
		self.prompt_mode = "add"
		self.prompt_text = ""
		self._set_message("")

	def _cancel_prompt(self):
		self.prompt_mode = None
		self.prompt_text = ""
		self._set_message("Cancelled.", MUTED)

	def _submit_prompt(self):
		text = self.prompt_text
		self.prompt_mode = None
		self.prompt_text = ""
		if not text.strip():
			self._set_message("Cancelled.", MUTED)
			return
		self.add_alarm(text)

	# ---------- ticking ----------

	def tick_interval(self):
		if (self.mode == "stopwatch" and self.sw_running) or (self.mode == "timer" and self.timer_running):
			return 0.05
		return 0.25

	def _snapshot(self, now):
		lt = time.localtime(now)
		clock24 = bool(getattr(getattr(self.desktop, "prefs", None), "clock24", True))
		clock_line = time.strftime("%H:%M:%S" if clock24 else "%I:%M:%S %p", lt)
		if self.mode == "clock":
			return ("clock", clock_line, time.strftime("%Y-%m-%d %a", lt))
		if self.mode == "stopwatch":
			return ("stopwatch", self.sw_running, _format_elapsed(self._sw_elapsed_now()), len(self.sw_laps))
		if self.mode == "timer":
			seconds = int(math.ceil(max(0.0, self._remaining_now()) - 1e-9))
			return ("timer", self.timer_running, seconds, self.timer_done, self.timer_total)
		return (
			"alarms",
			clock_line,
			tuple((a.get("time"), a.get("label"), bool(a.get("enabled", True))) for a in self.alarms),
		)

	def tick(self):
		now = time.time()
		changed = self._check_timer()
		if self._check_alarms(now):
			changed = True
		snapshot = self._snapshot(now)
		if snapshot != self._last_snapshot:
			self._last_snapshot = snapshot
			changed = True
		return changed

	# ---------- input ----------

	def handle_key(self, key):
		name = key.name
		if self.prompt_mode is not None:
			if name == "char":
				if len(self.prompt_text) < 60 and key.char.isprintable():
					self.prompt_text += key.char
			elif name == "backspace":
				self.prompt_text = self.prompt_text[:-1]
			elif name == "ctrl+u":
				self.prompt_text = ""
			elif name == "enter":
				self._submit_prompt()
			elif name == "esc":
				self._cancel_prompt()
			return None
		if name == "tab":
			self._cycle_mode(1)
			return None
		if name == "char" and key.char in ("1", "2", "3", "4"):
			self._set_mode(MODES[int(key.char) - 1])
			return None
		if self.mode == "stopwatch":
			if name == "char" and key.char == " " or name == "enter":
				self.stopwatch_toggle()
			elif name == "char" and key.char.lower() == "l":
				self.stopwatch_lap()
			elif name == "char" and key.char.lower() == "r":
				self.stopwatch_reset()
		elif self.mode == "timer":
			if name == "char" and key.char == " " or name == "enter":
				self.timer_toggle()
			elif name == "left" or (name == "char" and key.char == "-"):
				self._timer_adjust(-1)
			elif name == "right" or (name == "char" and key.char == "+"):
				self._timer_adjust(1)
			elif name == "char" and key.char.lower() == "r":
				self.timer_reset()
		elif self.mode == "alarms":
			if name == "up":
				if self.alarms:
					self.selected_alarm = (self.selected_alarm - 1) % len(self.alarms)
			elif name == "down":
				if self.alarms:
					self.selected_alarm = (self.selected_alarm + 1) % len(self.alarms)
			elif name == "char" and key.char == " " or name == "enter":
				self.toggle_alarm()
			elif name == "char" and key.char.lower() == "a":
				self._begin_prompt()
			elif name in ("delete", "backspace") or (name == "char" and key.char.lower() == "d"):
				self.delete_alarm()
		return None

	def _hit_at(self, x, y):
		for x0, y0, x1, y1, action, arg in reversed(self._hits):
			if x0 <= x < x1 and y0 <= y < y1:
				return action, arg
		return None, None

	def handle_mouse(self, mouse, x, y, w, h):
		if mouse.kind != "press" or mouse.button != "left":
			return False
		if self.prompt_mode is not None:
			return False
		action, arg = self._hit_at(x, y)
		if action is None:
			return False
		if action == "tab":
			self._set_mode(arg)
		elif action == "sw_toggle":
			self.stopwatch_toggle()
		elif action == "sw_lap":
			self.stopwatch_lap()
		elif action == "sw_reset":
			self.stopwatch_reset()
		elif action == "timer_dec":
			self._timer_adjust(-1)
		elif action == "timer_inc":
			self._timer_adjust(1)
		elif action == "timer_toggle":
			self.timer_toggle()
		elif action == "timer_reset":
			self.timer_reset()
		elif action == "timer_preset":
			self.timer_set_minutes(arg)
		elif action == "alarm_select":
			self.selected_alarm = max(0, min(arg, max(0, len(self.alarms) - 1)))
			self._set_message("")
		elif action == "alarm_toggle":
			self.toggle_alarm(arg)
		elif action == "alarm_delete":
			self.delete_alarm(arg)
		elif action == "alarm_add":
			self._begin_prompt()
		return True

	# ---------- rendering ----------

	def _button(self, canvas, ax, ay, label, action, arg, fg, bg, bold=True, limit=None):
		text = " " + label + " "
		if limit is not None and ax + len(text) > limit:
			return None
		canvas.text(ax, ay, text, fg=fg, bg=bg, bold=bold)
		return text

	def _draw_big(self, canvas, x, y, w, text, fg, bg=DARK):
		width = art_width(text)
		if width > w - 4:
			return False
		bx = x + max(0, (w - width) // 2)
		draw_big_text(canvas, bx, y, text, fg, bold=True, bg=bg)
		return True

	def render(self, canvas, x, y, w, h, active):
		self._hits = []
		canvas.fill(x, y, w, h, " ", fg=TEXT, bg=DARK)
		if w < 24 or h < 6:
			return
		accent = self.color if active else MUTED
		# Tab bar
		canvas.fill(x, y, w, 1, " ", bg=PANEL_HI)
		tx = x + 1
		for mode in MODES:
			label = " %s " % TAB_LABELS[mode]
			if tx + len(label) > x + w:
				break
			selected = mode == self.mode
			bg = accent if selected else PANEL_HI
			fg = BLACK if selected else TEXT
			canvas.text(tx, y, label, fg=fg, bg=bg, bold=selected)
			self._hits.append((tx - x, 0, tx - x + len(label), 1, "tab", mode))
			tx += len(label) + 1
		top = y + 1
		footer_y = y + h - 1
		area_h = max(0, footer_y - top)
		if self.mode == "clock":
			self._render_clock(canvas, x, top, w, area_h, accent)
		elif self.mode == "stopwatch":
			self._render_stopwatch(canvas, x, top, w, area_h, accent)
		elif self.mode == "timer":
			self._render_timer(canvas, x, top, w, area_h, accent)
		else:
			self._render_alarms(canvas, x, top, w, area_h, accent)
		self._render_footer(canvas, x, footer_y, w)

	def _render_clock(self, canvas, x, top, w, area_h, accent):
		if area_h <= 0:
			return
		now = time.time()
		lt = time.localtime(now)
		clock24 = bool(getattr(getattr(self.desktop, "prefs", None), "clock24", True))
		hour24 = lt.tm_hour
		minute = lt.tm_min
		second = lt.tm_sec
		if clock24:
			big = "%02d:%02d" % (hour24, minute)
			suffix = ""
		else:
			hour12 = hour24 % 12 or 12
			big = "%d:%02d" % (hour12, minute)
			suffix = "AM" if hour24 < 12 else "PM"
		date_line = "%s, %d %s %d" % (WEEKDAYS[lt.tm_wday], lt.tm_mday, MONTHS[lt.tm_mon - 1], lt.tm_year)
		seconds_line = "Seconds %02d   %s" % (second, suffix) if suffix else "Seconds %02d" % second
		big_w = art_width(big)
		use_big = area_h >= 11 and w >= big_w + 4
		if use_big:
			block_h = 5 + 3
			start = top + max(1, (area_h - block_h) // 2)
			self._draw_big(canvas, x, start, w, big, accent)
			if suffix:
				sx = x + (w - big_w) // 2 + big_w + 2
				canvas.text(sx, start + 3, suffix, fg=MUTED, bg=DARK, bold=True)
			center_text(canvas, x, start + 6, w, seconds_line, fg=MUTED, bg=DARK)
			center_text(canvas, x, start + 7, w, date_line, fg=TEXT, bg=DARK, bold=True)
		else:
			lines = [
				(("%02d:%02d:%02d" % (hour24, minute, second)) if clock24 else ("%d:%02d:%02d %s" % (hour24 % 12 or 12, minute, second, suffix)), accent, True),
				(seconds_line, MUTED, False),
				(date_line, TEXT, False),
			]
			start = top + max(0, (area_h - len(lines)) // 2)
			for i, (text, fg, bold) in enumerate(lines):
				if start + i >= top + area_h:
					break
				center_text(canvas, x, start + i, w, text, fg=fg, bg=DARK, bold=bold)

	def _render_stopwatch(self, canvas, x, top, w, area_h, accent):
		if area_h <= 0:
			return
		elapsed = self._sw_elapsed_now()
		text = _format_elapsed(elapsed)
		total_s = int(elapsed)
		main = "%02d:%02d" % ((total_s // 60) % 60, total_s % 60)
		hours = total_s // 3600
		cs = int(elapsed * 100) % 100
		big_w = art_width(main)
		use_big = area_h >= 11 and w >= big_w + 4 and hours == 0
		row = top + 1
		if use_big:
			self._draw_big(canvas, x, row, w, main, accent)
			sub_y = row + 6
			if sub_y < top + area_h:
				center_text(canvas, x, sub_y, w, ".%02d   %s" % (cs, "Running" if self.sw_running else ("Paused" if elapsed > 0 else "Ready")),
					fg=GREEN if self.sw_running else MUTED, bg=DARK, bold=self.sw_running)
			row = sub_y + 2
		else:
			center_text(canvas, x, row, w, text, fg=accent, bg=DARK, bold=True)
			row += 1
			if row < top + area_h:
				center_text(canvas, x, row, w, "Running" if self.sw_running else ("Paused" if elapsed > 0 else "Ready"),
					fg=GREEN if self.sw_running else MUTED, bg=DARK)
			row += 2
		# Buttons
		if row < top + area_h:
			bx = x + 2
			limit = x + w - 1
			specs = [
				("Stop" if self.sw_running else "Start", "sw_toggle", None, GREEN if not self.sw_running else RED),
				("Lap", "sw_lap", None, TEXT),
				("Reset", "sw_reset", None, TEXT),
			]
			for label, action, arg, fg in specs:
				text_label = " " + label + " "
				if bx + len(text_label) > limit:
					break
				canvas.text(bx, row, text_label, fg=BLACK if action == "sw_toggle" else fg, bg=fg if action == "sw_toggle" else PANEL_HI, bold=True)
				self._hits.append((bx - x, row - (top - 1), bx - x + len(text_label), row - (top - 1) + 1, action, arg))
				bx += len(text_label) + 1
			row += 2
		# Laps (newest first)
		if row < top + area_h:
			heading = "Laps (%d)" % len(self.sw_laps)
			canvas.text(x + 2, row, fit(heading, w - 4), fg=MUTED, bg=DARK, bold=True)
			row += 1
			if not self.sw_laps:
				if row < top + area_h:
					canvas.text(x + 2, row, fit("No laps yet - press L while running.", w - 4), fg=DIM, bg=DARK)
				return
			room = top + area_h - row
			shown = self.sw_laps[::-1][: max(0, room)]
			for offset, lap_time in enumerate(shown):
				number = len(self.sw_laps) - offset
				line = "Lap %-3d %s" % (number, _format_elapsed(lap_time))
				canvas.text(x + 2, row + offset, fit(line, w - 4), fg=TEXT, bg=DARK)

	def _render_timer(self, canvas, x, top, w, area_h, accent):
		if area_h <= 0:
			return
		remaining = self._remaining_now()
		text = _format_remaining(remaining)
		seconds = int(math.ceil(max(0.0, remaining) - 1e-9))
		minutes_part, secs_part = divmod(seconds, 60)
		big = "%02d:%02d" % (minutes_part, secs_part) if minutes_part <= 99 else None
		row = top + 1
		big_w = art_width(big) if big else 999
		use_big = big is not None and area_h >= 11 and w >= big_w + 4
		status = "Running" if self.timer_running else ("Finished" if self.timer_done else ("Paused" if remaining < self.timer_total and remaining > 0 else "Ready"))
		if use_big:
			self._draw_big(canvas, x, row, w, big, accent)
			sub_y = row + 6
			if sub_y < top + area_h:
				center_text(canvas, x, sub_y, w, "%s   %d min timer" % (status, self.timer_total // 60),
					fg=GREEN if self.timer_running else (YELLOW if self.timer_done else MUTED), bg=DARK, bold=self.timer_running or self.timer_done)
			row = sub_y + 1
		else:
			center_text(canvas, x, row, w, text, fg=accent, bg=DARK, bold=True)
			row += 1
			if row < top + area_h:
				center_text(canvas, x, row, w, "%s   %d min timer" % (status, self.timer_total // 60),
					fg=GREEN if self.timer_running else (YELLOW if self.timer_done else MUTED), bg=DARK)
			row += 1
		# Progress bar
		if row < top + area_h:
			bar_w = max(6, min(30, w - 8))
			fraction = 1.0 if self.timer_total <= 0 else max(0.0, min(1.0, 1.0 - remaining / self.timer_total))
			filled = int(round(bar_w * fraction))
			bx = x + max(2, (w - bar_w - 2) // 2)
			canvas.text(bx, row, "[", fg=MUTED, bg=DARK)
			canvas.text(bx + 1, row, "█" * filled, fg=accent, bg=DARK, bold=True)
			canvas.text(bx + 1 + filled, row, "░" * (bar_w - filled), fg=DIM, bg=DARK)
			canvas.text(bx + 1 + bar_w, row, "]", fg=MUTED, bg=DARK)
			row += 2
		# Buttons
		if row < top + area_h:
			bx = x + 2
			limit = x + w - 1
			specs = [
				("- Min", "timer_dec", None, PANEL_HI, TEXT),
				("+ Min", "timer_inc", None, PANEL_HI, TEXT),
				("Stop" if self.timer_running else "Start", "timer_toggle", None, RED if self.timer_running else GREEN, BLACK),
				("Reset", "timer_reset", None, PANEL_HI, TEXT),
			]
			for label, action, arg, bg, fg in specs:
				text_label = " " + label + " "
				if bx + len(text_label) > limit:
					break
				canvas.text(bx, row, text_label, fg=fg, bg=bg, bold=True)
				self._hits.append((bx - x, row - (top - 1), bx - x + len(text_label), row - (top - 1) + 1, action, arg))
				bx += len(text_label) + 1
			row += 2
		# Presets
		if row < top + area_h:
			canvas.text(x + 2, row, "Presets:", fg=MUTED, bg=DARK)
			bx = x + 11
			for minutes in (1, 5, 10, 25):
				label = " %d min " % minutes
				if bx + len(label) > x + w - 1:
					break
				canvas.text(bx, row, label, fg=TEXT, bg=PANEL_HI, bold=False)
				self._hits.append((bx - x, row - (top - 1), bx - x + len(label), row - (top - 1) + 1, "timer_preset", minutes))
				bx += len(label) + 1

	def _render_alarms(self, canvas, x, top, w, area_h, accent):
		if area_h <= 0:
			return
		row = top
		canvas.text(x + 2, row, fit("Alarms (%d)" % len(self.alarms), w - 4), fg=accent, bg=DARK, bold=True)
		row += 1
		add_label = " + Add alarm "
		add_y = top + area_h - 1
		if not self.alarms:
			canvas.text(x + 2, row + 1, fit("No alarms yet.", w - 4), fg=MUTED, bg=DARK)
			canvas.text(x + 2, row + 2, fit("Press A or click Add alarm to create one.", w - 4), fg=DIM, bg=DARK)
		else:
			room = max(0, add_y - row)
			if room > 0:
				self._clamp_alarm_selection()
				if self.selected_alarm >= room:
					start = self.selected_alarm - room + 1
				else:
					start = 0
				for offset in range(min(room, len(self.alarms) - start)):
					index = start + offset
					alarm = self.alarms[index]
					selected = index == self.selected_alarm
					bg = PANEL_HI if selected else DARK
					ry = row + offset
					canvas.fill(x, ry, w, 1, " ", bg=bg)
					enabled = bool(alarm.get("enabled", True))
					box = "[x]" if enabled else "[ ]"
					box_fg = GREEN if enabled else MUTED
					canvas.text(x + 2, ry, box, fg=box_fg, bg=bg, bold=True)
					self._hits.append((2, ry - (top - 1), 5, ry - (top - 1) + 1, "alarm_toggle", index))
					time_fg = accent if enabled else MUTED
					canvas.text(x + 6, ry, alarm.get("time", "--:--"), fg=time_fg, bg=bg, bold=True)
					label_text = alarm.get("label") or ""
					canvas.text(x + 13, ry, fit(label_text, max(1, w - 16)), fg=WHITE if (selected and enabled) else (TEXT if enabled else MUTED), bg=bg, bold=selected)
					self._hits.append((5, ry - (top - 1), w, ry - (top - 1) + 1, "alarm_select", index))
		if add_y >= row - 1:
			if x + 2 + len(add_label) <= x + w - 1:
				canvas.text(x + 2, add_y, add_label, fg=BLACK, bg=GREEN, bold=True)
				self._hits.append((2, add_y - (top - 1), 2 + len(add_label), add_y - (top - 1) + 1, "alarm_add", None))

	def _render_footer(self, canvas, x, footer_y, w):
		canvas.fill(x, footer_y, w, 1, " ", bg=PANEL)
		if self.prompt_mode == "add":
			label = "Add alarm (HH:MM label): "
			canvas.text(x + 1, footer_y, label, fg=ACCENT, bg=PANEL, bold=True)
			room = max(1, w - 2 - len(label))
			shown = self.prompt_text
			if len(shown) > room - 1:
				shown = shown[-(room - 1):]
			canvas.fill(x + 1 + len(label), footer_y, room, 1, " ", bg=PANEL_HI)
			canvas.text(x + 1 + len(label), footer_y, fit(shown + "█", room), fg=WHITE, bg=PANEL_HI, bold=True)
		elif self.message:
			canvas.text(x + 1, footer_y, fit(self.message, w - 2), fg=self._message_fg, bg=PANEL)
		else:
			hints = {
				"clock": "Tab Next tab  ·  1-4 Switch tab  ·  F7 Notifications",
				"stopwatch": "Space Start/Stop  ·  L Lap  ·  R Reset",
				"timer": "Space Start/Stop  ·  Left/Right Minutes  ·  R Reset",
				"alarms": "A Add alarm  ·  Space Toggle  ·  D Delete  ·  Up/Down Select",
			}
			canvas.text(x + 1, footer_y, fit(hints.get(self.mode, ""), w - 2), fg=DIM, bg=PANEL)
