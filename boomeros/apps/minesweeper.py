import random

from ..terminal import (
	ACCENT, DARK, GREEN, MUTED, PANEL, RED, WHITE, YELLOW, rgb,
)
from . import App, fit

SIZE = 9
MINES = 10

HIDDEN_BG = rgb(52, 74, 112)
HIDDEN_HI_BG = rgb(84, 122, 180)
OPEN_BG = rgb(24, 32, 46)
OPEN_HI_BG = rgb(40, 62, 76)
MINE_BG = rgb(120, 36, 46)
WIN_BG = rgb(22, 96, 72)

NUMBER_COLORS = {
	1: rgb(96, 165, 250),
	2: rgb(74, 222, 128),
	3: rgb(248, 113, 113),
	4: rgb(167, 139, 250),
	5: rgb(251, 146, 60),
	6: rgb(45, 212, 191),
	7: rgb(244, 114, 182),
	8: rgb(226, 232, 240),
}


class MinesweeperApp(App):
	app_id = "minesweeper"
	title = "Minesweeper"
	description = "Clear the field without hitting a mine"
	default_size = (40, 16)
	min_size = (25, 14)
	icon = ["* .", ". *", "* ."]
	color = RED

	def __init__(self, desktop):
		super().__init__(desktop)
		self.reset()

	def reset(self):
		self.mines = set()
		self.revealed = set()
		self.flags = set()
		self.cursor = (4, 4)
		self.started = False
		self.status = "playing"  # playing / won / lost

	def _place_mines(self, safe):
		cells = [(r, c) for r in range(SIZE) for c in range(SIZE) if (r, c) != safe]
		self.mines = set(random.sample(cells, MINES))
		self.started = True

	def _neighbors(self, r, c):
		for dr in (-1, 0, 1):
			for dc in (-1, 0, 1):
				if dr == 0 and dc == 0:
					continue
				nr, nc = r + dr, c + dc
				if 0 <= nr < SIZE and 0 <= nc < SIZE:
					yield nr, nc

	def _count(self, r, c):
		return sum(1 for pos in self._neighbors(r, c) if pos in self.mines)

	def _reveal(self, r, c):
		if self.status != "playing":
			return
		if (r, c) in self.revealed or (r, c) in self.flags:
			return
		if not self.started:
			self._place_mines((r, c))
		if (r, c) in self.mines:
			self.revealed.add((r, c))
			self.status = "lost"
			return
		stack = [(r, c)]
		while stack:
			cr, cc = stack.pop()
			if (cr, cc) in self.revealed:
				continue
			if (cr, cc) in self.mines or (cr, cc) in self.flags:
				continue
			self.revealed.add((cr, cc))
			if self._count(cr, cc) == 0:
				for nr, nc in self._neighbors(cr, cc):
					if (nr, nc) not in self.revealed and (nr, nc) not in self.mines:
						stack.append((nr, nc))
		if len(self.revealed) == SIZE * SIZE - MINES:
			self.status = "won"
			self.flags = set(self.mines)

	def _flag(self, r, c):
		if self.status != "playing" or (r, c) in self.revealed:
			return
		if (r, c) in self.flags:
			self.flags.remove((r, c))
		else:
			self.flags.add((r, c))

	def _board_geometry(self, w, h):
		cell_w = 2
		board_w = SIZE * cell_w
		available_h = h - 2
		board_top = 1 + max(0, (available_h - SIZE) // 2)
		left = max(0, (w - board_w) // 2)
		return left, board_top, cell_w

	def _cell_at(self, mx, my, w, h):
		left, top, cell_w = self._board_geometry(w, h)
		if mx < left or mx >= left + SIZE * cell_w:
			return None
		if my < top or my >= top + SIZE:
			return None
		return (my - top, (mx - left) // cell_w)

	def handle_mouse(self, mouse, x, y, w, h):
		cell = self._cell_at(x, y, w, h)
		if mouse.kind == "move":
			if self.status == "playing" and cell is not None and cell != self.cursor:
				self.cursor = cell
				return True
			return False
		if mouse.kind != "press":
			return False
		if cell is None:
			return False
		if mouse.button == "left":
			self.cursor = cell
			if self.status != "playing":
				self.reset()
			else:
				self._reveal(*cell)
			return True
		if mouse.button == "right":
			if self.status != "playing":
				return False
			self.cursor = cell
			self._flag(*cell)
			return True
		return False

	def handle_key(self, key):
		name = key.name
		if name == "char" and key.char.lower() == "r":
			self.reset()
			return None
		if self.status != "playing":
			if name == "enter":
				self.reset()
			return None
		r, c = self.cursor
		if name == "up":
			self.cursor = (max(0, r - 1), c)
		elif name == "down":
			self.cursor = (min(SIZE - 1, r + 1), c)
		elif name == "left":
			self.cursor = (r, max(0, c - 1))
		elif name == "right":
			self.cursor = (r, min(SIZE - 1, c + 1))
		elif name == "enter":
			self._reveal(r, c)
		elif name == "char" and key.char in (" ",):
			self._reveal(r, c)
		elif name == "char" and key.char.lower() == "f":
			self._flag(r, c)
		return None

	def render(self, canvas, x, y, w, h, active):
		if w < 20 or h < 11:
			return
		flags_left = max(0, MINES - len(self.flags))
		if self.status == "playing":
			status_text = f"Flags {flags_left:02d}  Minefield {SIZE}x{SIZE}"
			status_fg = ACCENT
		elif self.status == "won":
			status_text = "YOU WIN!  Click or press r to play again"
			status_fg = GREEN
		else:
			status_text = "BOOM! Game over - click or press r to retry"
			status_fg = RED
		canvas.fill(x, y, w, 1, " ", bg=PANEL)
		canvas.text(x + 1, y, fit(status_text, w - 2), fg=status_fg, bg=PANEL, bold=True)

		cell_w = 2
		rel_left, rel_top, _ = self._board_geometry(w, h)
		board_top = y + rel_top
		left = x + rel_left

		for r in range(SIZE):
			for c in range(SIZE):
				pos = (r, c)
				cx = left + c * cell_w
				cy = board_top + r
				hover = pos == self.cursor and self.status == "playing"
				if pos in self.revealed:
					bg = OPEN_HI_BG if hover else OPEN_BG
					if pos in self.mines:
						canvas.fill(cx, cy, cell_w, 1, " ", bg=MINE_BG)
						canvas.text(cx, cy, " *", fg=YELLOW, bg=MINE_BG, bold=True)
					else:
						count = self._count(r, c)
						canvas.fill(cx, cy, cell_w, 1, " ", bg=bg)
						if count:
							ch = str(count)
							canvas.text(cx, cy, " " + ch, fg=NUMBER_COLORS.get(count, WHITE), bg=bg, bold=True)
						elif hover:
							canvas.text(cx, cy, " ·", fg=ACCENT, bg=bg)
				elif pos in self.flags:
					bg = HIDDEN_HI_BG if hover else HIDDEN_BG
					canvas.fill(cx, cy, cell_w, 1, " ", bg=bg)
					canvas.text(cx, cy, " F", fg=RED if not (self.status == "won") else GREEN, bg=bg, bold=True)
				else:
					bg = HIDDEN_HI_BG if hover else HIDDEN_BG
					canvas.fill(cx, cy, cell_w, 1, "░", fg=ACCENT if hover else rgb(86, 110, 150), bg=bg)
					if self.status == "lost" and pos in self.mines:
						canvas.fill(cx, cy, cell_w, 1, " ", bg=HIDDEN_BG)
						canvas.text(cx, cy, " *", fg=RED, bg=HIDDEN_BG, bold=True)
					elif hover:
						canvas.fill(cx, cy, cell_w, 1, " ", bg=bg)
						canvas.text(cx, cy, " ·", fg=ACCENT, bg=bg, bold=True)

		footer_y = y + h - 1
		canvas.fill(x, footer_y, w, 1, " ", bg=DARK)
		hint = "Click:Open R-Click:Flag r:New Arrows"
		canvas.text(x + max(1, (w - len(hint)) // 2), footer_y, hint[: w - 1], fg=MUTED, bg=DARK)
