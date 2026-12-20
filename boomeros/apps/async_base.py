"""Shared background-worker plumbing for apps that talk to the network."""

import threading
import time

from . import App

SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


class AsyncApp(App):
	"""An App with a tiny thread-safe inbox driven by daemon worker threads."""

	def __init__(self, desktop):
		super().__init__(desktop)
		self._lock = threading.Lock()
		self._inbox = []
		self._workers = 0
		self._closed = False
		self._tick_time = time.monotonic()

	def _post(self, kind, *args):
		with self._lock:
			self._inbox.append((kind, args))

	def _spawn(self, target, *args):
		with self._lock:
			if self._closed:
				return False
			self._workers += 1

		def runner():
			try:
				if not self._closed:
					target(*args)
			except Exception as error:
				self._post("worker_error", str(error) or error.__class__.__name__)
			finally:
				with self._lock:
					self._workers = max(0, self._workers - 1)

		threading.Thread(target=runner, daemon=True).start()
		return True

	def tick_interval(self):
		with self._lock:
			if self._inbox or self._workers > 0:
				return 0.04
		return None

	def on_close(self):
		with self._lock:
			self._closed = True

	def _drain(self):
		while True:
			with self._lock:
				if not self._inbox:
					return
				items = self._inbox
				self._inbox = []
			for kind, args in items:
				self._handle_message(kind, args)

	def _handle_message(self, kind, args):
		pass

	def spinner(self):
		frame = int((time.monotonic() - self._tick_time) * 10) % len(SPINNER)
		return SPINNER[frame]
