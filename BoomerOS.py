# BoomerOS
# Original creator: FishFeel Studios/SuperSuperCCYT
# Copyright (c) 2026 FishFeel Studios/SupperSuperCCYT
# Licensed under the zlib License.
# See LICENSE for details.

import http.client
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

VERSION = "1.0.3"
GITHUB_OWNER = "SuperSuperCCYT"
GITHUB_REPO = "BoomerOS"
GITHUB_BRANCH = "main"
UPDATE_URL = f"https://raw.githubusercontent.com/{GITHUB_OWNER}/{GITHUB_REPO}/{GITHUB_BRANCH}/BoomerOS.py"
MAX_UPDATE_SIZE = 1_000_000


def clear():
	if sys.stdout.isatty():
		sys.stdout.write("\x1b[2J\x1b[H")
		sys.stdout.flush()


def restart():
	sys.stdout.flush()
	sys.stderr.flush()

	if getattr(sys, "frozen", False):
		command = [sys.executable] + sys.argv[1:]
	else:
		orig_argv = getattr(sys, "orig_argv", None)
		if orig_argv:
			command = list(orig_argv) + sys.argv[1:]
		else:
			command = [sys.executable, str(Path(__file__).resolve())] + sys.argv[1:]

	try:
		if os.name == "nt":
			sys.exit(subprocess.call(command))
		else:
			os.execv(command[0], command)
	except OSError as error:
		print("Restart failed:", error)
		return False

	return True


def prompt(text):
	try:
		return input(text).strip().lower()
	except (EOFError, KeyboardInterrupt):
		print()
		print("BoomerOS stopped")
		sys.exit(0)


def end():
	print("Ending...")
	time.sleep(2)
	clear()
	print("BoomerOS stopped")
	sys.exit(0)


def show_help():
	clear()
	print("Here are some commands you can run:")
	print("help: Shows this help menu")
	print("end: Ends BoomerOS")
	print("update: Checks for updates")
	print("home: Restarts BoomerOS")
	print("clear: Clears the terminal")
	print("about: Opens the About menu")
	print("Type 'back' to return")


def show_about():
	clear()
	print("=== About BoomerOS ===")
	print(f"Version: {VERSION} (BETA)")
	print("Creator: FishFeel Studios/SuperSuperCCYT")
	print("Type 'back' to return")


def submenu(label, screen):
	screen()

	while True:
		cmd = prompt(f"{label}> ")

		if cmd == "back":
			clear()
			return

		elif cmd == "help":
			screen()

		elif cmd == "end":
			end()

		elif cmd == "":
			continue

		else:
			print("Unknown command. Type 'back'.")


def normalize_source(data):
	if data.startswith(b"\xef\xbb\xbf"):
		data = data[3:]
	return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n").rstrip(b"\n")


def update():
	clear()
	print("Checking for updates...")

	if getattr(sys, "frozen", False):
		print("Updates are not supported in this build.")
		time.sleep(3)
		return

	token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
	if not token:
		print("Update failed: GITHUB_TOKEN is not set.")
		time.sleep(3)
		return

	restart_needed = False
	temp = None

	try:
		request = urllib.request.Request(
			UPDATE_URL,
			headers={
				"User-Agent": "BoomerOS-Updater/1.0",
				"Authorization": f"Bearer {token}",
				"Accept": "application/vnd.github.raw+json",
			}
		)

		with urllib.request.urlopen(request, timeout=15) as response:
			content_length = response.headers.get("Content-Length")
			if content_length and content_length.isdigit() and int(content_length) > MAX_UPDATE_SIZE:
				raise ValueError("Downloaded file is too large.")

			newest = response.read(MAX_UPDATE_SIZE + 1)

		if len(newest) > MAX_UPDATE_SIZE:
			raise ValueError("Downloaded file is too large.")

		if not newest.strip():
			raise ValueError("Downloaded file is empty.")

		file = Path(__file__).resolve()

		compile(newest, str(file), "exec")

		current = file.read_bytes()

		if normalize_source(current) == normalize_source(newest):
			print("No updates available.")
			time.sleet(3)
			return

		fd, temp_name = tempfile.mkstemp(
			dir=str(file.parent),
			prefix=file.name + ".",
			suffix=".tmp"
		)
		temp = Path(temp_name)

		with os.fdopen(fd, "wb") as handle:
			handle.write(newest)
			handle.flush()
			os.fsync(handle.fileno())

		shutil.copymode(file, temp)

		backup = file.with_name(file.name + ".bak")
		if backup.exists():
			try:
				backup.chmod(stat.S_IWRITE | stat.S_IREAD)
			except OSError:
				pass

		shutil.copy2(file, backup)
		os.replace(temp, file)
		temp = None

		restart_needed = True

	except urllib.error.HTTPError as error:
		print("GitHub download failed:", error.code, error.reason)
		time.sleep(3)

	except (OSError, http.client.HTTPEXception, SyntaxError, ValueError) as error:
		print("Update failed:", error)
		time.sleep(3)

	finally:
		if temp is not None:
			try:
				temp.unlink()
			except OSError:
				pass

	if restart_needed:
		print("Update installed! Restarting...")
		time.sleep(3)
		restart()


def main():
	clear()

	print(f"BoomerOS V{VERSION} (BETA)")
	print("This project is so small, it could fit into a floppy disk!")
	print("Type 'help' for a list of commands")

	while True:
		cmd = prompt("BoomerOS> ")

		if cmd == "":
			continue

		elif cmd == "help":
			submenu("Help", show_help)

		elif cmd == "about":
			submenu("About", show_about)

		elif cmd == "update":
			update()

		elif cmd == "end":
			end()

		elif cmd == "home":
			print("Restarting...")
			time.sleep(0.5)
			restart()

		elif cmd == "clear":
			clear()

		else:
			print("Didn't understand that command.")


if __name__ == "__main__":
	try:
		main()
	except KeyboardInterrupt:
		print()
		print("BoomerOS stopped")
		sys.exit(0)
