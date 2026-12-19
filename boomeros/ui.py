import sys


def clear():
	if sys.stdout.isatty():
		sys.stdout.write("\x1b[2J\x1b[H")
		sys.stdout.flush()
