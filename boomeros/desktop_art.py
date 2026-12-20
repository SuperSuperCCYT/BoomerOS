"""Wallpaper, boot screen and lock screen artwork for BoomerOS."""

import time

from .terminal import ACCENT, BLACK, DARK, MUTED, PANEL, PANEL_HI, TEXT, WHITE, mix, rgb


BIG_FONT = {
	"B": ["██ ", "█ █", "██ ", "█ █", "██ "],
	"O": ["███", "█ █", "█ █", "█ █", "███"],
	"M": ["█ █", "███", "█ █", "█ █", "█ █"],
	"E": ["███", "█  ", "██ ", "█  ", "███"],
	"R": ["██ ", "█ █", "██ ", "█ █", "█ █"],
	"S": ["███", "█  ", "███", "  █", "███"],
	"L": ["█  ", "█  ", "█  ", "█  ", "███"],
	"C": ["███", "█  ", "█  ", "█  ", "███"],
	"K": ["█ █", "█ █", "██ ", "█ █", "█ █"],
	"D": ["██ ", "█ █", "█ █", "█ █", "██ "],
	"0": ["███", "█ █", "█ █", "█ █", "███"],
	"1": [" █ ", "██ ", " █ ", " █ ", "███"],
	"2": ["███", "  █", "███", "█  ", "███"],
	"3": ["███", "  █", "███", "  █", "███"],
	"4": ["█ █", "█ █", "███", "  █", "  █"],
	"5": ["███", "█  ", "███", "  █", "███"],
	"6": ["███", "█  ", "███", "█ █", "███"],
	"7": ["███", "  █", "  █", "  █", "  █"],
	"8": ["███", "█ █", "███", "█ █", "███"],
	"9": ["███", "█ █", "███", "  █", "███"],
	":": [" ", "█", " ", "█", " "],
	" ": ["  ", "  ", "  ", "  ", "  "],
	"-": ["   ", "   ", "███", "   ", "   "],
	".": [" ", " ", " ", " ", "█"],
}

SKY_STOPS = [
	(0.00, (6, 10, 30)),
	(0.42, (22, 24, 66)),
	(0.70, (58, 28, 88)),
	(0.88, (128, 46, 96)),
	(1.00, (24, 34, 78)),
]


def sky_color(t):
	t = max(0.0, min(1.0, t))
	for i in range(len(SKY_STOPS) - 1):
		t0, c0 = SKY_STOPS[i]
		t1, c1 = SKY_STOPS[i + 1]
		if t0 <= t <= t1:
			local = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
			return rgb(
				c0[0] + (c1[0] - c0[0]) * local,
				c0[1] + (c1[1] - c0[1]) * local,
				c0[2] + (c1[2] - c0[2]) * local,
			)
	return rgb(*SKY_STOPS[-1][1])


def art_width(text, gap=1):
	return sum(len(BIG_FONT.get(ch, BIG_FONT[" "])[0]) for ch in text) + gap * max(0, len(text) - 1)


def draw_big_text(canvas, x, y, text, fg, bold=False, gap=1, bg=None):
	cx = x
	for ch in text:
		glyph = BIG_FONT.get(ch, BIG_FONT[" "])
		for row, line in enumerate(glyph):
			for col, block in enumerate(line):
				if block != " ":
					canvas.put(cx + col, y + row, block, fg=fg, bg=bg, bold=bold)
		cx += len(glyph[0]) + gap


def draw_gradient(canvas, top, bottom, width):
	rows = max(1, bottom - top + 1)
	colors = {}
	for y in range(top, bottom + 1):
		t = (y - top) / max(1, rows - 1)
		color = sky_color(t)
		colors[y] = color
		canvas.fill(0, y, width, 1, " ", fg=TEXT, bg=color)
	return colors


def draw_stars(canvas, colors, top, height, width):
	sky_h = max(1, int(height * 0.68))
	symbols = ["·", ".", "+", " ", "·", "*"]
	for i in range(max(8, width * sky_h // 24)):
		x = (i * 37 + 11) % width
		yr = (i * 53 + 7) % sky_h
		y = top + yr
		ch = symbols[i % len(symbols)]
		if ch == " " or x < 2 or x >= width - 1:
			continue
		base = colors.get(y)
		if base is None:
			continue
		strength = 0.72 if ch in "+*" else 0.45
		canvas.put(x, y, ch, fg=mix(base, WHITE, strength), bg=base, bold=ch == "*")


def draw_wallpaper(canvas, top, bottom, version):
	width = canvas.w
	height = max(1, bottom - top + 1)
	colors = draw_gradient(canvas, top, bottom, width)
	draw_stars(canvas, colors, top, height, width)

	# Big translucent-style watermark logo on the right half.
	logo = "BOOMER OS"
	wm_w = art_width(logo)
	wm_h = 5
	x = max(38, (width + 38 - wm_w) // 2)
	y = top + max(1, (height - 9) // 2)
	for row in range(5):
		if y + row > bottom:
			break
		base = colors.get(y + row)
		if base is None:
			continue
		# Clear stars behind the glyph row so they do not show through letters.
		canvas.fill(x, y + row, wm_w, 1, " ", fg=TEXT, bg=base)
		fg = mix(base, WHITE, 0.20)
		cx = x
		for ch in logo:
			glyph = BIG_FONT.get(ch, BIG_FONT[" "])
			line = glyph[row]
			for col, block in enumerate(line):
				if block != " ":
					canvas.put(cx + col, y + row, block, fg=fg, bg=base, bold=False)
			cx += len(glyph[0]) + 1
	if version and y + 7 <= bottom:
		sub = f"v{version}  -  desktop edition"
		bg = colors.get(y + 7)
		if bg is not None:
			sub_x = max(x, x + (wm_w - len(sub)) // 2)
			canvas.fill(sub_x, y + 7, len(sub), 1, " ", fg=TEXT, bg=bg)
			canvas.text(sub_x, y + 7, sub, fg=mix(bg, WHITE, 0.5), bg=bg)


def draw_boot_screen(canvas, progress, version):
	width, height = canvas.w, canvas.h
	colors = draw_gradient(canvas, 0, height - 1, width)
	draw_stars(canvas, colors, 0, height, width)

	logo = "BOOMER OS"
	logo_w = art_width(logo)
	lx = max(0, (width - logo_w) // 2)
	ly = max(2, height // 2 - 7)
	for row in range(5):
		if 0 <= ly + row < height:
			base = colors.get(ly + row)
			if base is not None:
				canvas.fill(lx, ly + row, logo_w, 1, " ", fg=ACCENT, bg=base)
	draw_big_text(canvas, lx, ly, logo, fg=ACCENT, bold=True, gap=1)

	sub = f"BoomerOS {version}  -  Desktop Edition"
	sub_y = ly + 7
	if 0 <= sub_y < height:
		sub_bg = colors.get(sub_y, DARK)
		canvas.fill(0, sub_y, width, 1, " ", fg=WHITE, bg=sub_bg)
		canvas.text(max(0, (width - len(sub)) // 2), sub_y, sub, fg=WHITE, bg=sub_bg, bold=True)

	bar_w = min(36, max(10, width - 10))
	bar_x = (width - bar_w) // 2
	bar_y = ly + 10
	if 0 <= bar_y < height:
		bar_bg = colors.get(bar_y, DARK)
		canvas.fill(0, bar_y, width, 1, " ", fg=MUTED, bg=bar_bg)
		filled = int(bar_w * max(0.0, min(1.0, progress)))
		canvas.text(bar_x - 1, bar_y, "[", fg=MUTED, bg=bar_bg)
		for i in range(bar_w):
			if i < filled:
				canvas.put(bar_x + i, bar_y, "█", fg=ACCENT, bg=PANEL_HI, bold=True)
			else:
				canvas.put(bar_x + i, bar_y, "░", fg=MUTED, bg=PANEL)
		canvas.text(bar_x + bar_w, bar_y, "]", fg=MUTED, bg=bar_bg)
	if 0 <= bar_y + 2 < height:
		label = "Starting BoomerOS..." if progress < 1.0 else "Welcome!"
		label_bg = colors.get(bar_y + 2, DARK)
		canvas.fill(0, bar_y + 2, width, 1, " ", fg=MUTED, bg=label_bg)
		canvas.text(max(0, (width - len(label)) // 2), bar_y + 2, label, fg=MUTED, bg=label_bg)


def draw_lock_screen(canvas, version):
	width, height = canvas.w, canvas.h
	colors = draw_gradient(canvas, 0, height - 1, width)
	draw_stars(canvas, colors, 0, height, width)

	now = time.localtime()
	title = "LOCKED"
	tx = max(0, (width - len(title)) // 2)
	ty = max(1, height // 2 - 9)
	title_bg = colors.get(ty, DARK)
	canvas.fill(max(0, tx - 4), ty, len(title) + 8, 1, " ", fg=ACCENT, bg=title_bg)
	canvas.text(tx, ty, title, fg=ACCENT, bg=title_bg, bold=True)
	for x in range(max(0, tx - 4), min(width, tx + len(title) + 4)):
		if x < tx or x >= tx + len(title):
			canvas.put(x, ty, "─", fg=mix(title_bg, ACCENT, 0.5), bg=title_bg)

	clock = time.strftime("%H:%M", now)
	clock_w = art_width(clock)
	cx = max(0, (width - clock_w) // 2)
	cy = ty + 2
	for row in range(5):
		if 0 <= cy + row < height:
			base = colors.get(cy + row)
			if base is not None:
				canvas.fill(cx, cy + row, clock_w, 1, " ", fg=WHITE, bg=base)
	draw_big_text(canvas, cx, cy, clock, fg=WHITE, bold=True, gap=1)

	date = time.strftime("%A, %B %d", now)
	date_y = cy + 7
	if 0 <= date_y < height:
		date_bg = colors.get(date_y, DARK)
		canvas.fill(0, date_y, width, 1, " ", fg=TEXT, bg=date_bg)
		canvas.text(max(0, (width - len(date)) // 2), date_y, date, fg=mix(date_bg, WHITE, 0.85), bg=date_bg, bold=False)

	user = f"guest  ·  BoomerOS {version}"
	uy = cy + 9
	if uy < height - 2:
		user_bg = colors.get(uy, DARK)
		canvas.fill(0, uy, width, 1, " ", fg=TEXT, bg=user_bg)
		canvas.text(max(0, (width - len(user)) // 2), uy, user, fg=muted_on(user_bg), bg=user_bg)

	msg = " Press Enter to unlock  (or click) "
	my = min(height - 2, cy + 12)
	if my >= 0 and height >= 10:
		mx = max(0, (width - len(msg)) // 2)
		canvas.fill(mx, my, len(msg), 1, " ", fg=BLACK, bg=ACCENT, bold=True)
		canvas.text(mx, my, msg, fg=BLACK, bg=ACCENT, bold=True)


def muted_on(bg):
	return mix(bg, WHITE, 0.65)
