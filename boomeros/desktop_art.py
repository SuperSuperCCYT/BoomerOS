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

SUNSET_STOPS = [
	(0.00, (18, 12, 40)),
	(0.40, (78, 28, 86)),
	(0.70, (176, 66, 76)),
	(0.88, (242, 132, 72)),
	(1.00, (60, 28, 58)),
]

OCEAN_STOPS = [
	(0.00, (4, 14, 34)),
	(0.45, (8, 42, 78)),
	(0.78, (12, 82, 116)),
	(1.00, (6, 28, 58)),
]

FOREST_STOPS = [
	(0.00, (4, 14, 20)),
	(0.48, (10, 38, 36)),
	(0.80, (20, 66, 52)),
	(1.00, (8, 26, 30)),
]

GRID_STOPS = [
	(0.00, (5, 9, 24)),
	(0.55, (12, 20, 48)),
	(0.82, (28, 22, 72)),
	(1.00, (8, 12, 30)),
]

STAR_STOPS = [
	(0.00, (3, 5, 18)),
	(0.50, (10, 12, 44)),
	(0.82, (28, 18, 62)),
	(1.00, (6, 8, 24)),
]

STYLE_STOPS = {
	"aurora": SKY_STOPS,
	"grid": GRID_STOPS,
	"sunset": SUNSET_STOPS,
	"ocean": OCEAN_STOPS,
	"forest": FOREST_STOPS,
	"stars": STAR_STOPS,
}


def sky_color(t, stops=None):
	stops = stops or SKY_STOPS
	t = max(0.0, min(1.0, t))
	for i in range(len(stops) - 1):
		t0, c0 = stops[i]
		t1, c1 = stops[i + 1]
		if t0 <= t <= t1:
			local = 0.0 if t1 == t0 else (t - t0) / (t1 - t0)
			return rgb(
				c0[0] + (c1[0] - c0[0]) * local,
				c0[1] + (c1[1] - c0[1]) * local,
				c0[2] + (c1[2] - c0[2]) * local,
			)
	return rgb(*stops[-1][1])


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


def draw_gradient(canvas, top, bottom, width, stops=None):
	rows = max(1, bottom - top + 1)
	colors = {}
	for y in range(top, bottom + 1):
		t = (y - top) / max(1, rows - 1)
		color = sky_color(t, stops)
		colors[y] = color
		canvas.fill(0, y, width, 1, " ", fg=TEXT, bg=color)
	return colors


def draw_stars(canvas, colors, top, height, width, density=24, seed=1):
	sky_h = max(1, int(height * 0.68))
	symbols = ["·", ".", "+", " ", "·", "*"]
	for i in range(max(8, width * sky_h // density)):
		x = (i * 37 + 11 * seed) % width
		yr = (i * 53 + 7 * seed) % sky_h
		y = top + yr
		ch = symbols[i % len(symbols)]
		if ch == " " or x < 2 or x >= width - 1:
			continue
		base = colors.get(y)
		if base is None:
			continue
		strength = 0.72 if ch in "+*" else 0.45
		canvas.put(x, y, ch, fg=mix(base, WHITE, strength), bg=base, bold=ch == "*")


def _draw_watermark(canvas, top, bottom, colors, version, accent=None):
	logo = "BOOMER OS"
	wm_w = art_width(logo)
	x = max(38, (canvas.w + 38 - wm_w) // 2)
	y = top + max(1, (bottom - top + 1 - 9) // 2)
	for row in range(5):
		if y + row > bottom:
			break
		base = colors.get(y + row)
		if base is None:
			continue
		canvas.fill(x, y + row, wm_w, 1, " ", fg=TEXT, bg=base)
		fg = mix(base, accent or WHITE, 0.20)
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


def _draw_peaks(canvas, top, bottom, colors, accent, sea=False):
	width = canvas.w
	height = max(1, bottom - top + 1)
	if sea:
		for offset in range(0, height, 2):
			y = bottom - offset
			base = colors.get(y)
			if base is None:
				continue
			wave_row = 3 + (offset // 2) % 4
			for x in range(width):
				if (x + offset * 3) % 9 == 0:
					canvas.put(x, y, "~", fg=mix(base, accent, 0.42), bg=base)
				elif (x + offset * 2) % 23 == 5:
					canvas.put(x, y, "≈", fg=mix(base, accent, 0.30), bg=base)
		return
	# Sunset: glowing sun low on the horizon and layered mountain silhouettes.
	horizon = top + int(height * 0.62)
	sun_y = horizon - max(2, height // 6)
	sun_x = min(width - 12, max(12, width // 3))
	SUN = rgb(255, 196, 110)
	for dy in range(-4, 5):
		for dx in range(-7, 8):
			if (dx / 7.0) ** 2 + (dy / 4.0) ** 2 <= 1.0:
				y = sun_y + dy
				if top <= y <= bottom:
					base = colors.get(y, DARK)
					canvas.put(sun_x + dx, y, "█", fg=mix(base, SUN, 0.62), bg=base)
	RIDGE_FG = rgb(8, 8, 24)
	RIDGE_BG = rgb(6, 8, 20)
	for layer, (amplitude, color_mix, shift) in enumerate(((0.30, 0.24, 0), (0.20, 0.12, 11))):
		for x in range(width):
			ridge = int(horizon + (height * 0.22) - abs(((x + shift) % 46) - 23) * amplitude) + layer * 2
			for y in range(max(top, ridge), bottom + 1):
				base = colors.get(y, DARK)
				canvas.put(x, y, "▄" if y == max(top, ridge) else " ", fg=mix(base, RIDGE_FG, 0.55 - layer * 0.15), bg=mix(base, RIDGE_BG, 0.60 - layer * 0.18))


def _draw_forest(canvas, top, bottom, colors, accent):
	width = canvas.w
	height = max(1, bottom - top + 1)
	LEAF_FG = rgb(4, 22, 18)
	LEAF_BG = rgb(4, 18, 18)
	for layer, (step, shade, lift) in enumerate(((13, 0.55, 0.22), (9, 0.42, 0.12))):
		for x in range(width):
			local = (x + layer * 4) % step
			center = step // 2
			tree_h = int(height * (lift + 0.10))
			peak_h = tree_h - abs(local - center) // 2
			top_y = bottom - peak_h
			for y in range(max(top, top_y), bottom + 1):
				base = colors.get(y, DARK)
				ch = "▲" if y == max(top, top_y) else "█"
				canvas.put(x, y, ch, fg=mix(base, LEAF_FG, shade), bg=mix(base, LEAF_BG, shade + 0.15))


def _draw_grid(canvas, top, bottom, colors, accent):
	width = canvas.w
	height = max(1, bottom - top + 1)
	horizon = top + int(height * 0.56)
	# Horizon glow.
	for x in range(width):
		for y in range(max(top, horizon - 2), min(bottom, horizon + 2) + 1):
			base = colors.get(y)
			if base is None:
				continue
			glow = 0.20 if y != horizon else 0.38
			canvas.put(x, y, "─" if y == horizon else " ", fg=mix(base, accent, glow), bg=mix(base, accent, glow * 0.45))
	# Perspective grid below the horizon.
	for i, y in enumerate(range(horizon + 2, bottom + 1, 2)):
		base = colors.get(y)
		if base is None:
			continue
		for x in range(0, width, 2):
			canvas.put(x, y, "─", fg=mix(base, accent, 0.28), bg=base)
	offset = 0
	while offset <= width // 2:
		for sign in (-1, 1):
			x0 = width // 2 + sign * offset
			for y in range(horizon, bottom + 1):
				depth = (y - horizon) / max(1, height * 0.44)
				x = int(width // 2 + sign * (offset + depth * max(6, width * 0.20)))
				base = colors.get(y)
				if base is not None and 0 <= x < width:
					canvas.put(x, y, "│", fg=mix(base, accent, 0.24), bg=base)
		offset += max(5, width // 12)


def draw_wallpaper(canvas, top, bottom, version, style="aurora", accent=None):
	width = canvas.w
	height = max(1, bottom - top + 1)
	style = style if style in STYLE_STOPS else "aurora"
	colors = draw_gradient(canvas, top, bottom, width, STYLE_STOPS[style])
	accent = accent or ACCENT
	if style == "aurora":
		draw_stars(canvas, colors, top, height, width)
	elif style == "stars":
		draw_stars(canvas, colors, top, height, width, density=9, seed=2)
		draw_stars(canvas, colors, top, height, width, density=17, seed=5)
		for cx, cy, r in ((width // 3, top + height // 3, 5), (width * 2 // 3, top + height // 2, 7)):
			for dy in range(-r, r + 1):
				for dx in range(-r * 2, r * 2 + 1):
					if (dx / (r * 2.0)) ** 2 + (dy / float(r)) ** 2 <= 1.0:
						y, x = cy + dy, cx + dx
						if 0 <= x < width and y in colors:
							base = colors[y]
							canvas.put(x, y, " ", bg=mix(base, accent, 0.10 + 0.04 * (r - abs(dy))))
	elif style == "grid":
		_draw_grid(canvas, top, bottom, colors, accent)
	elif style == "sunset":
		draw_stars(canvas, colors, top, max(1, height // 2), width, density=40, seed=3)
		_draw_peaks(canvas, top, bottom, colors, accent, sea=False)
	elif style == "ocean":
		draw_stars(canvas, colors, top, max(1, height // 2), width, density=44, seed=4)
		_draw_peaks(canvas, top, bottom, colors, accent, sea=True)
	elif style == "forest":
		draw_stars(canvas, colors, top, max(1, height // 2), width, density=38, seed=6)
		_draw_forest(canvas, top, bottom, colors, accent)
	_draw_watermark(canvas, top, bottom, colors, version, accent)


def draw_boot_screen(canvas, progress, version, accent=None):
	accent = accent or ACCENT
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
				canvas.fill(lx, ly + row, logo_w, 1, " ", fg=accent, bg=base)
	draw_big_text(canvas, lx, ly, logo, fg=accent, bold=True, gap=1)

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
				canvas.put(bar_x + i, bar_y, "█", fg=accent, bg=PANEL_HI, bold=True)
			else:
				canvas.put(bar_x + i, bar_y, "░", fg=MUTED, bg=PANEL)
		canvas.text(bar_x + bar_w, bar_y, "]", fg=MUTED, bg=bar_bg)
	if 0 <= bar_y + 2 < height:
		label = "Starting BoomerOS..." if progress < 1.0 else "Welcome!"
		label_bg = colors.get(bar_y + 2, DARK)
		canvas.fill(0, bar_y + 2, width, 1, " ", fg=MUTED, bg=label_bg)
		canvas.text(max(0, (width - len(label)) // 2), bar_y + 2, label, fg=MUTED, bg=label_bg)


def draw_lock_screen(canvas, version, accent=None, username="guest", clock24=True, wallpaper="aurora"):
	accent = accent or ACCENT
	width, height = canvas.w, canvas.h
	style = wallpaper if wallpaper in STYLE_STOPS else "aurora"
	colors = draw_gradient(canvas, 0, height - 1, width, STYLE_STOPS[style])
	if style in ("aurora", "stars"):
		draw_stars(canvas, colors, 0, height, width)

	now = time.localtime()
	title = "LOCKED"
	tx = max(0, (width - len(title)) // 2)
	ty = max(1, height // 2 - 9)
	title_bg = colors.get(ty, DARK)
	canvas.fill(max(0, tx - 4), ty, len(title) + 8, 1, " ", fg=accent, bg=title_bg)
	canvas.text(tx, ty, title, fg=accent, bg=title_bg, bold=True)
	for x in range(max(0, tx - 4), min(width, tx + len(title) + 4)):
		if x < tx or x >= tx + len(title):
			canvas.put(x, ty, "─", fg=mix(title_bg, accent, 0.5), bg=title_bg)

	clock = time.strftime("%H:%M" if clock24 else "%I:%M", now)
	clock_w = art_width(clock)
	cx = max(0, (width - clock_w) // 2)
	cy = ty + 2
	for row in range(5):
		if 0 <= cy + row < height:
			base = colors.get(cy + row)
			if base is not None:
				canvas.fill(cx, cy + row, clock_w, 1, " ", fg=WHITE, bg=base)
	draw_big_text(canvas, cx, cy, clock, fg=WHITE, bold=True, gap=1)

	date = time.strftime("%A, %B %d" if clock24 else "%A, %B %d  -  %p", now)
	date_y = cy + 7
	if 0 <= date_y < height:
		date_bg = colors.get(date_y, DARK)
		canvas.fill(0, date_y, width, 1, " ", fg=TEXT, bg=date_bg)
		canvas.text(max(0, (width - len(date)) // 2), date_y, date, fg=mix(date_bg, WHITE, 0.85), bg=date_bg, bold=False)

	user = f"{username or 'guest'}  ·  BoomerOS {version}"
	uy = cy + 9
	if uy < height - 2:
		user_bg = colors.get(uy, DARK)
		canvas.fill(0, uy, width, 1, " ", fg=TEXT, bg=user_bg)
		canvas.text(max(0, (width - len(user)) // 2), uy, user, fg=muted_on(user_bg), bg=user_bg)

	msg = " Press Enter to unlock  (or click) "
	my = min(height - 2, cy + 12)
	if my >= 0 and height >= 10:
		mx = max(0, (width - len(msg)) // 2)
		canvas.fill(mx, my, len(msg), 1, " ", fg=BLACK, bg=accent, bold=True)
		canvas.text(mx, my, msg, fg=BLACK, bg=accent, bold=True)


def muted_on(bg):
	return mix(bg, WHITE, 0.65)
