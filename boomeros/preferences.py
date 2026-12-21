"""User preferences for BoomerOS (wallpaper, accent, account, clock)."""

import json
from pathlib import Path

from .terminal import ACCENT, rgb

WALLPAPERS = [
	("aurora", "Aurora"),
	("grid", "Midnight Grid"),
	("sunset", "Sunset Peaks"),
	("ocean", "Deep Ocean"),
	("forest", "Forest Night"),
	("stars", "Starfield"),
]

ACCENTS = [
	("teal", "Teal", (94, 234, 212)),
	("sky", "Sky", (96, 165, 250)),
	("violet", "Violet", (167, 139, 250)),
	("lime", "Lime", (163, 230, 53)),
	("amber", "Amber", (251, 191, 36)),
	("rose", "Rose", (251, 113, 133)),
]

DEFAULTS = {
	"username": "guest",
	"hostname": "boomeros",
	"wallpaper": "aurora",
	"accent": "teal",
	"clock24": True,
	"show_desktop_hint": True,
}


def default_preferences_path():
	return Path.home() / ".boomeros" / "settings.json"


def accent_color(name):
	for key, _label, value in ACCENTS:
		if key == name:
			return rgb(*value)
	return ACCENT


def accent_label(name):
	for key, label, _value in ACCENTS:
		if key == name:
			return label
	return "Teal"


def wallpaper_label(name):
	for key, label in WALLPAPERS:
		if key == name:
			return label
	return "Aurora"


class Preferences:
	"""Mutable, validated user preferences. Saving is explicit."""

	def __init__(self, path=None, load=True):
		self.path = Path(path) if path else None
		self.values = dict(DEFAULTS)
		if load and self.path is not None:
			self._load()

	def _load(self):
		try:
			if not self.path.is_file():
				return
			data = json.loads(self.path.read_text(encoding="utf-8"))
		except (OSError, ValueError):
			return
		if not isinstance(data, dict):
			return
		for key, default in DEFAULTS.items():
			value = data.get(key, default)
			if isinstance(default, bool):
				if isinstance(value, bool):
					self.values[key] = value
			elif isinstance(default, str) and isinstance(value, str):
				self.values[key] = value.strip()[:40] or default
		if self.values.get("accent") not in {key for key, _l, _v in ACCENTS}:
			self.values["accent"] = DEFAULTS["accent"]
		if self.values.get("wallpaper") not in {key for key, _l in WALLPAPERS}:
			self.values["wallpaper"] = DEFAULTS["wallpaper"]
		if not self.values.get("username"):
			self.values["username"] = DEFAULTS["username"]

	def save(self):
		if self.path is None:
			return
		try:
			self.path.parent.mkdir(parents=True, exist_ok=True)
			self.path.write_text(json.dumps(self.values, indent=2), encoding="utf-8")
		except OSError:
			pass

	def get(self, key, default=None):
		return self.values.get(key, DEFAULTS.get(key, default))

	def set(self, key, value, save=True):
		if key not in DEFAULTS:
			return
		default = DEFAULTS[key]
		if isinstance(default, bool):
			value = bool(value)
		else:
			value = str(value).strip()[:40] or default
		if key == "accent" and value not in {k for k, _l, _v in ACCENTS}:
			return
		if key == "wallpaper" and value not in {k for k, _l in WALLPAPERS}:
			return
		self.values[key] = value
		if save:
			self.save()

	@property
	def username(self):
		return self.values.get("username", "guest")

	@property
	def hostname(self):
		return self.values.get("hostname", "boomeros") or "boomeros"

	@property
	def accent_name(self):
		return self.values.get("accent", "teal")

	@property
	def accent(self):
		return accent_color(self.accent_name)

	@property
	def wallpaper(self):
		return self.values.get("wallpaper", "aurora")

	@property
	def clock24(self):
		return bool(self.values.get("clock24", True))

	@property
	def show_desktop_hint(self):
		return bool(self.values.get("show_desktop_hint", True))

	def cycle_wallpaper(self, step=1):
		keys = [key for key, _label in WALLPAPERS]
		index = keys.index(self.wallpaper) if self.wallpaper in keys else 0
		self.set("wallpaper", keys[(index + step) % len(keys)])
		return self.wallpaper

	def cycle_accent(self, step=1):
		keys = [key for key, _label, _v in ACCENTS]
		index = keys.index(self.accent_name) if self.accent_name in keys else 0
		self.set("accent", keys[(index + step) % len(keys)])
		return self.accent_name
