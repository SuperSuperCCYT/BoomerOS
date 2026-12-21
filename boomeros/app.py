import time

from .config import load_settings
from .desktop import Desktop
from .preferences import default_preferences_path
from .runtime import restart


def main():
	settings = load_settings()
	desktop = Desktop(settings, prefs_path=default_preferences_path())

	try:
		action = desktop.run()
	except RuntimeError as error:
		print(error)
		return
	except KeyboardInterrupt:
		print()
		print("BoomerOS stopped")
		return

	if action == "restart":
		print("Restarting...")
		time.sleep(0.5)
		restart()
