from ..terminal import ACCENT, DIM, PANEL_HI, TEXT, WHITE, rgb
from . import App, fit


DISPLAY_BG = rgb(8, 38, 48)
OP_BG = rgb(24, 72, 88)
EQ_BG = rgb(20, 120, 105)
CLEAR_BG = rgb(120, 42, 52)

KEYS = [
	["C", "+/-", "%", "÷"],
	["7", "8", "9", "×"],
	["4", "5", "6", "-"],
	["1", "2", "3", "+"],
	["0", ".", "Bksp", "="],
]


def fmt(value):
	if abs(value) < 1e-12:
		value = 0.0
	if value == int(value) and abs(value) < 1e15:
		return str(int(value))
	text = f"{value:.10g}"
	if len(text) > 15:
		text = f"{value:.6g}"
	return text


class CalculatorApp(App):
	app_id = "calculator"
	title = "Calculator"
	description = "Do quick math"
	default_size = (34, 17)
	min_size = (24, 10)
	icon = ["+-×", "÷= ", "   "]
	color = ACCENT

	def __init__(self, desktop):
		super().__init__(desktop)
		self.reset()

	def reset(self):
		self.entry = "0"
		self.acc = None
		self.op = None
		self.fresh = True
		self.error = False
		self.history = ""

	def _value(self):
		try:
			return float(self.entry)
		except ValueError:
			return 0.0

	@staticmethod
	def _apply(a, b, op):
		if op == "+":
			return a + b
		if op == "-":
			return a - b
		if op == "×":
			return a * b
		if op == "÷":
			if b == 0:
				raise ZeroDivisionError
			return a / b
		return b

	def _error(self):
		self.entry = "Error"
		self.error = True
		self.acc = None
		self.op = None
		self.fresh = True
		self.history = "Cannot divide by zero"

	def _digit(self, ch):
		if self.error:
			self.reset()
		if self.fresh:
			self.entry = ch
			self.fresh = False
			self.history = ""
		elif self.entry == "0":
			self.entry = ch
		elif len(self.entry) < 16:
			self.entry += ch

	def _dot(self):
		if self.error:
			self.reset()
		if self.fresh:
			self.entry = "0."
			self.fresh = False
		elif "." not in self.entry and len(self.entry) < 15:
			self.entry += "."

	def _operator(self, op):
		if self.error:
			return
		value = self._value()
		if self.op is not None and not self.fresh:
			try:
				self.acc = self._apply(self.acc, value, self.op)
			except ZeroDivisionError:
				self._error()
				return
			self.entry = fmt(self.acc)
		elif self.acc is None or self.fresh:
			if self.acc is None:
				self.acc = value
			else:
				self.acc = value
		self.op = op
		self.fresh = True
		self.history = ""

	def _equals(self):
		if self.error or self.op is None or self.acc is None:
			return
		value = self._value()
		try:
			result = self._apply(self.acc, value, self.op)
		except ZeroDivisionError:
			self._error()
			return
		self.history = f"{fmt(self.acc)} {self.op} {fmt(value)} ="
		self.entry = fmt(result)
		self.acc = None
		self.op = None
		self.fresh = True

	def _percent(self):
		if self.error:
			return
		value = self._value()
		if self.op is not None and self.acc is not None:
			value = self.acc * value / 100.0
		else:
			value = value / 100.0
		self.entry = fmt(value)
		self.fresh = True

	def _negate(self):
		if self.error:
			return
		if self.entry.startswith("-"):
			self.entry = self.entry[1:]
		elif self.entry not in ("0", ""):
			self.entry = "-" + self.entry

	def _backspace(self):
		if self.error:
			self.reset()
			return
		if self.fresh:
			return
		self.entry = self.entry[:-1] or "0"

	def handle_key(self, key):
		name = key.name
		if name == "char":
			ch = key.char
			if ch.isdigit():
				self._digit(ch)
			elif ch == ".":
				self._dot()
			elif ch in "+-":
				self._operator(ch)
			elif ch in "*/xX":
				self._operator("×" if ch in "*xX" else "÷")
			elif ch == "=":
				self._equals()
			elif ch == "%":
				self._percent()
			elif ch in "cC":
				self.reset()
			elif ch == "_":
				self._negate()
		elif name == "enter":
			self._equals()
		elif name == "backspace":
			self._backspace()
		elif name == "delete":
			if not self.error:
				self.entry = "0"
				self.fresh = True
		elif name == "esc":
			self.reset()
		return None

	def press_key_label(self, label):
		if label == "C":
			self.reset()
		elif label == "+/-":
			self._negate()
		elif label == "%":
			self._percent()
		elif label in ("÷", "×", "-", "+"):
			self._operator(label)
		elif label == "=":
			self._equals()
		elif label == "Bksp":
			self._backspace()
		elif label == ".":
			self._dot()
		elif label and label.isdigit():
			self._digit(label)

	def handle_mouse(self, mouse, x, y, w, h):
		if mouse.kind != "press" or mouse.button != "left":
			return None
		hit = getattr(self, "_hit", None)
		if not hit:
			return None
		for label, (bx, by, bw, bh) in hit.items():
			if bx <= x < bx + bw and by <= y < by + bh:
				self.press_key_label(label)
				return True
		return False

	def render(self, canvas, x, y, w, h, active):
		if w < 12 or h < 6:
			return
		# Display
		disp_h = 3 if h >= 10 else 2
		canvas.fill(x, y, w, disp_h, " ", bg=DISPLAY_BG)
		if self.op is not None and self.acc is not None and not self.error:
			expr = f"{fmt(self.acc)} {self.op} {'' if self.fresh else self.entry}"
		elif self.history:
			expr = self.history
		else:
			expr = ""
		canvas.text(x + 1, y, fit(expr, w - 2), fg=DIM, bg=DISPLAY_BG)
		fg = ACCENT if not self.error else rgb(248, 113, 113)
		canvas.text(x + 1, y + disp_h - 1, fit(self.entry, w - 2), fg=fg, bg=DISPLAY_BG, bold=True)
		# Align entry to the right for a real calculator feel.
		canvas.fill(x, y + disp_h - 1, w, 1, " ", bg=DISPLAY_BG)
		entry_text = fit(self.entry, w - 2)
		canvas.text(x + w - 1 - len(entry_text), y + disp_h - 1, entry_text, fg=fg, bg=DISPLAY_BG, bold=True)

		grid_top = y + disp_h + 1
		avail_h = max(5, h - disp_h - 1)
		gap = 1
		cell_h = max(1, (avail_h - 4 * gap) // 5)
		cell_w = max(3, (w - 3 * gap) // 4)
		if cell_h > 3:
			cell_h = 3
		used_h = 5 * cell_h + 4 * gap
		if used_h < avail_h:
			grid_top += (avail_h - used_h) // 2
		used_w = 4 * cell_w + 3 * gap
		left = x + max(0, (w - used_w) // 2)

		hit = {}
		for r, row in enumerate(KEYS):
			for c, label in enumerate(row):
				bx = left + c * (cell_w + gap)
				by = grid_top + r * (cell_h + gap)
				hit[label] = (bx - x, by - y, cell_w, cell_h)
				is_eq = label == "="
				is_op = label in ("÷", "×", "-", "+")
				is_clear = label == "C"
				if is_eq:
					bg, fg = EQ_BG, WHITE
				elif is_clear:
					bg, fg = CLEAR_BG, WHITE
				elif is_op:
					bg, fg = OP_BG, ACCENT
				else:
					bg, fg = PANEL_HI, TEXT
				# Simulate a pressed look for the key just used.
				canvas.fill(bx, by, cell_w, cell_h, " ", bg=bg)
				if cell_h >= 3:
					canvas.text(bx, by, "╭" + "─" * max(0, cell_w - 2) + "╮", fg=bg, bg=bg)
				text = fit(label, cell_w)
				off = max(0, (cell_w - len(text)) // 2)
				ty = by + (cell_h - 1) // 2
				canvas.text(bx + off, ty, text, fg=fg, bg=bg, bold=True)
		self._hit = hit
