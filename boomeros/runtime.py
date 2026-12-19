import os
import subprocess
import sys
from pathlib import Path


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
			command = [sys.executable, str(Path(__file__).resolve().parent.parent / "BoomerOS.py")] + sys.argv[1:]

	try:
		if os.name == "nt":
			sys.exit(subprocess.call(command))
		else:
			os.execv(command[0], command)
	except OSError as error:
		print("Restart failed:", error)
		return False

	return True
