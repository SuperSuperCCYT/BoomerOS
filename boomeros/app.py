import time

from .config import load_settings
from .runtime import restart, shutdown
from .ui import clear, prompt, show_about, show_help, submenu
from .updater import Updater


def show_main_menu(version):
	clear()
	print(f"BoomerOS V{version} (BETA)")
	print("This project is so small, it could fit into a floppy disk!")
	print("Type 'help' for a list of commands")


def main():
	settings = load_settings()
	updater = Updater(settings)

	show_main_menu(settings.version)

	while True:
		cmd = prompt("BoomerOS> ")

		if cmd == "":
			continue

		elif cmd == "help":
			submenu("Help", show_help, shutdown, lambda: show_main_menu(settings.version))

		elif cmd == "about":
			submenu("About", lambda: show_about(settings.version), shutdown, lambda: show_main_menu(settings.version))

		elif cmd == "update":
			updater.run()

		elif cmd == "end":
			shutdown()

		elif cmd == "home":
			print("Restarting...")
			time.sleep(0.5)
			restart()

		elif cmd == "clear":
			clear()

		else:
			print("Didn't understand that command.")
