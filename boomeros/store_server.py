"""Small JSON HTTP server that hosts the BoomerOS App Store.

Run it with::

    python -m boomeros.store_server --host 0.0.0.0 --port 8765 --data store.json

Then point BoomerOS at it with ``APP_STORE_URL=http://host:8765`` in ``.env``.
"""

import argparse
import json
import os
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .appstore import (
	StoreError, empty_store, get_app, list_apps, normalize_store, owner_hash,
	publish_app, rate_app, record_download, update_app,
)

MAX_BODY = 1_500_000


class StoreData:
	"""Thread-safe JSON file storage for the App Store."""

	def __init__(self, path=None):
		self.path = Path(path) if path is not None else None
		self.lock = threading.RLock()
		self._memory = empty_store()

	def _read(self):
		if self.path is None:
			return normalize_store(self._memory)
		try:
			if self.path.is_file():
				return normalize_store(json.loads(self.path.read_text(encoding="utf-8")))
		except (OSError, ValueError):
			pass
		return empty_store()

	def _write(self, store):
		if self.path is None:
			self._memory = store
			return
		self.path.parent.mkdir(parents=True, exist_ok=True)
		text = json.dumps(store, indent=2, sort_keys=True, ensure_ascii=False)
		temp = self.path.with_name(self.path.name + ".tmp")
		temp.write_text(text, encoding="utf-8")
		os.replace(temp, self.path)

	def _mutate(self, operation):
		with self.lock:
			store = self._read()
			new_store, result = operation(store)
			self._write(new_store)
			return result

	def list_apps(self):
		with self.lock:
			return list_apps(self._read())

	def get_app(self, app_id):
		with self.lock:
			return get_app(self._read(), app_id)

	def publish(self, owner_key, fields):
		if not isinstance(owner_key, str) or not owner_key:
			raise StoreError("Missing owner key.", 401)
		owner = owner_hash(owner_key)
		return self._mutate(lambda store: publish_app(store, owner, fields))

	def update(self, app_id, owner_key, fields):
		if not isinstance(owner_key, str) or not owner_key:
			raise StoreError("Missing owner key.", 401)
		owner = owner_hash(owner_key)
		return self._mutate(lambda store: update_app(store, app_id, owner, fields))

	def download(self, app_id):
		return self._mutate(lambda store: record_download(store, app_id))

	def rate(self, app_id, owner_key, stars):
		if not isinstance(owner_key, str) or not owner_key:
			raise StoreError("Missing owner key.", 401)
		rater = owner_hash(owner_key)
		return self._mutate(lambda store: rate_app(store, app_id, rater, stars))


class StoreHandler(BaseHTTPRequestHandler):
	server_version = "BoomerOSStore/1.0"
	protocol_version = "HTTP/1.1"

	def log_message(self, format, *args):
		if not getattr(self.server, "quiet", True):
			super().log_message(format, *args)

	def _send_json(self, status, payload):
		raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
		self.send_response(status)
		self.send_header("Content-Type", "application/json; charset=utf-8")
		self.send_header("Content-Length", str(len(raw)))
		self.send_header("Cache-Control", "no-store")
		self.end_headers()
		try:
			self.wfile.write(raw)
		except OSError:
			pass

	def _read_json(self):
		try:
			length = int(self.headers.get("Content-Length") or 0)
		except ValueError:
			raise StoreError("Invalid Content-Length.", 400)
		if length < 0 or length > MAX_BODY:
			raise StoreError("Request body is too large.", 413)
		if length == 0:
			return {}
		raw = self.rfile.read(length)
		try:
			data = json.loads(raw.decode("utf-8"))
		except (ValueError, UnicodeDecodeError):
			raise StoreError("Invalid JSON body.", 400)
		if not isinstance(data, dict):
			raise StoreError("JSON body must be an object.", 400)
		return data

	def _dispatch(self, method):
		data = self.server.store_data
		path = urllib.parse.urlsplit(self.path).path
		segments = [urllib.parse.unquote(part) for part in path.split("/") if part]
		try:
			if segments == [] and method == "GET":
				self._send_json(200, {"ok": True, "name": "BoomerOS App Store"})
				return
			if segments == ["api", "health"] and method == "GET":
				self._send_json(200, {"ok": True, "name": "BoomerOS App Store"})
				return
			if segments == ["api", "apps"]:
				if method == "GET":
					self._send_json(200, {"apps": data.list_apps()})
					return
				if method == "POST":
					body = self._read_json()
					fields = body.get("app")
					if not isinstance(fields, dict):
						raise StoreError("Missing app data.", 400)
					entry = data.publish(body.get("owner_key"), fields)
					self._send_json(201, {"app": entry})
					return
			if len(segments) == 3 and segments[:2] == ["api", "apps"]:
				app_id = segments[2]
				if method == "GET":
					self._send_json(200, {"app": data.get_app(app_id)})
					return
				if method == "PUT":
					body = self._read_json()
					fields = body.get("app")
					if not isinstance(fields, dict):
						raise StoreError("Missing app data.", 400)
					entry = data.update(app_id, body.get("owner_key"), fields)
					self._send_json(200, {"app": entry})
					return
			if len(segments) == 4 and segments[:2] == ["api", "apps"] and method == "POST":
				app_id = segments[2]
				if segments[3] == "download":
					self._read_json()
					entry = data.download(app_id)
					self._send_json(200, {"app": entry})
					return
				if segments[3] == "rating":
					body = self._read_json()
					entry = data.rate(app_id, body.get("owner_key"), body.get("stars"))
					self._send_json(200, {"app": entry})
					return
			self._send_json(404, {"error": "Not found."})
		except StoreError as error:
			self._send_json(error.status or 400, {"error": str(error)})
		except Exception as error:  # pragma: no cover - defensive
			self._send_json(500, {"error": "Server error: " + (str(error) or error.__class__.__name__)})

	def do_GET(self):
		self._dispatch("GET")

	def do_POST(self):
		self._dispatch("POST")

	def do_PUT(self):
		self._dispatch("PUT")

	def do_DELETE(self):
		self._dispatch("DELETE")


def create_server(host="127.0.0.1", port=8765, data_path=None, quiet=True):
	server = ThreadingHTTPServer((host, port), StoreHandler)
	server.daemon_threads = True
	server.store_data = StoreData(data_path)
	server.quiet = quiet
	return server


def main(argv=None):
	parser = argparse.ArgumentParser(description="BoomerOS App Store server")
	parser.add_argument("--host", default="127.0.0.1")
	parser.add_argument("--port", type=int, default=8765)
	parser.add_argument(
		"--data",
		default=os.environ.get("APP_STORE_DATA") or str(Path.home() / ".boomeros" / "store_server.json"),
	)
	args = parser.parse_args(argv)
	server = create_server(args.host, args.port, args.data, quiet=False)
	host, port = server.server_address[:2]
	print(f"BoomerOS App Store server listening on http://{host}:{port}")
	print(f"Data file: {args.data}")
	try:
		server.serve_forever()
	except KeyboardInterrupt:
		print("\nStopping App Store server...")
	finally:
		server.server_close()
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
