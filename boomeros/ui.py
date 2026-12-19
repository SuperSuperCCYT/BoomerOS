import sys


def clear():
	if sys.stdout.isatty():
		sys.stdout.write("\x1b[2J\x1b[H")
		sys.stdout.flush()


def prompt(text):
	try:
		return input(text).strip().lower()
	except (EOFError, KeyboardInterrupt):
		print()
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


def show_about(version):
	clear()
	print("=== About BoomerOS ===")
	print(f"Version: {version} (BETA) ")
	print("Creator: FishFeel Studios/SuperSuperCCYT")
	print("Type 'back' to return")


def submenu(label, screen, on_end, on_back=None):
	screen()

	while True:
		cmd = prompt(f"{label}> ")

		if cmd == "back":
			if on_back:
				on_back()
			else:
				clear()
			return

		elif cmd == "help":
			screen()

		elif cmd == "end":
			on_end()

		elif cmd == "":
			continue

		else:
			print("Unknown command. Type 'back'.")
