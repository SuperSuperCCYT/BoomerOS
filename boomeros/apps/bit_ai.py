"""Bit AI: chat with bit-ai.bitai.workers.dev from inside BoomerOS."""

import http.cookiejar
import json
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from ..terminal import (
	ACCENT, BLACK, BLUE, DARK, DIM, MUTED, PANEL, PANEL_HI, RED,
	TEXT, VIOLET, WHITE, YELLOW, mix,
)
from . import App, draw_scrollbar, fit, wrap_text

DEFAULT_BASE_URL = "https://bit-ai.bitai.workers.dev"
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
_OWNER_NAME_SEPARATORS = re.compile(r"[\s._-]+")
OWNER_USERNAME = "fishfeelstudios"
# Field slots shared with the auth form. The owner secret is kept separate so
# older code/tests that assign a three-item ``fields`` list keep working.
FIELD_USERNAME = 0
FIELD_PASSWORD = 1
FIELD_DISPLAY = 2
FIELD_OWNER = 3
STAGE_LABELS = {
	"received": "Request received",
	"preparing": "Preparing request",
	"context": "Reading conversation",
	"waiting": "Waiting for Bit AI",
	"processing": "Writing a response",
	"finalizing": "Finishing up",
}


class BitAiError(Exception):
	def __init__(self, message, status=0, data=None):
		super().__init__(message)
		self.status = status
		self.data = data


class BitAiCancelled(Exception):
	pass


def is_owner_name(value):
	"""Mirror the Bit website's owner-name check (FishFeel Studios variants)."""
	if value is None:
		return False
	return _OWNER_NAME_SEPARATORS.sub("", str(value).lower()) == OWNER_USERNAME


def _needs_owner_secret(payload):
	"""True when the API error asks the client to reveal the owner secret field."""
	if not isinstance(payload, dict):
		return False
	if payload.get("need_owner_secret"):
		return True
	nested = payload.get("data")
	return isinstance(nested, dict) and bool(nested.get("need_owner_secret"))


def _message_of(payload):
	if isinstance(payload, dict):
		for key in ("error", "message", "detail"):
			value = payload.get(key)
			if isinstance(value, str) and value.strip():
				return value.strip()
			if isinstance(value, dict):
				inner = _message_of(value)
				if inner:
					return inner
	elif isinstance(payload, str) and payload.strip():
		return payload.strip()
	return ""


def _error_text(payload, status=0):
	"""Pull a readable message out of an API error payload."""
	message = _message_of(payload)
	if message:
		return message
	return f"Request failed (HTTP {status})" if status else "Request failed"


def _decode_json(raw):
	if not raw:
		return None
	try:
		if isinstance(raw, bytes):
			raw = raw.decode("utf-8", "replace")
		return json.loads(raw)
	except ValueError:
		return None


def extract_delta(data):
	"""Text delta from any of the streaming event shapes Bit AI uses."""
	if isinstance(data, str):
		return data
	if not isinstance(data, dict):
		return ""
	value = data.get("response")
	if isinstance(value, str):
		return value
	value = data.get("delta")
	if isinstance(value, str):
		return value
	choices = data.get("choices")
	if isinstance(choices, list) and choices:
		first = choices[0]
		if isinstance(first, dict):
			delta = first.get("delta")
			if isinstance(delta, dict) and isinstance(delta.get("content"), str):
				return delta["content"]
			message = first.get("message")
			if isinstance(message, dict) and isinstance(message.get("content"), str):
				return message["content"]
			if isinstance(first.get("text"), str):
				return first["text"]
	if isinstance(data.get("content"), str) and "choices" not in data:
		return data["content"]
	return ""


def extract_sources(data):
	items = data
	if isinstance(data, dict):
		items = data.get("sources")
		if items is None:
			items = data.get("items")
	if not isinstance(items, list):
		return []
	out = []
	for item in items:
		if isinstance(item, str) and item.strip():
			out.append({"title": item.strip(), "url": item.strip() if item.startswith("http") else ""})
		elif isinstance(item, dict):
			url = item.get("url") or item.get("link") or item.get("href") or ""
			title = item.get("title") or item.get("name") or url or "Source"
			out.append({"title": str(title), "url": str(url)})
	return out


class BitAiClient:
	"""Cookie-aware client for the Bit AI worker API."""

	def __init__(self, base_url=DEFAULT_BASE_URL, user_agent="BoomerOS", cookie_path=None):
		self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
		self.user_agent = user_agent
		if cookie_path is None:
			cookie_path = Path.home() / ".boomeros" / "bit_cookies.txt"
		self.cookie_path = Path(cookie_path) if cookie_path is not None else None
		self.jar = http.cookiejar.MozillaCookieJar(
			str(self.cookie_path) if self.cookie_path is not None else None
		)
		if self.cookie_path is not None:
			try:
				if self.cookie_path.is_file():
					self.jar.load(ignore_discard=True, ignore_expires=True)
			except (OSError, http.cookiejar.LoadError):
				pass
		self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
		self._active_lock = threading.Lock()
		self._active_response = None

	def _save_cookies(self):
		if self.cookie_path is None:
			return
		try:
			self.cookie_path.parent.mkdir(parents=True, exist_ok=True)
			self.jar.save(ignore_discard=True, ignore_expires=True)
			try:
				self.cookie_path.chmod(0o600)
			except OSError:
				pass
		except OSError:
			pass

	def _forget_cookies(self):
		try:
			self.jar.clear()
		except Exception:
			pass
		if self.cookie_path is not None:
			try:
				self.cookie_path.unlink()
			except OSError:
				pass

	def _request(self, method, path, payload=None, timeout=25):
		url = self.base_url + path
		headers = {"Accept": "application/json", "User-Agent": self.user_agent}
		data = None
		if payload is not None:
			data = json.dumps(payload).encode("utf-8")
			headers["Content-Type"] = "application/json"
		request = urllib.request.Request(url, data=data, headers=headers, method=method)
		try:
			with self.opener.open(request, timeout=timeout) as response:
				raw = response.read()
		except urllib.error.HTTPError as error:
			try:
				raw = error.read()
			except Exception:
				raw = b""
			status = error.code
			error.close()
			payload = _decode_json(raw)
			raise BitAiError(
				_error_text(payload, status),
				status,
				payload if isinstance(payload, dict) else None,
			)
		except (urllib.error.URLError, OSError, TimeoutError, ValueError) as error:
			reason = getattr(error, "reason", None) or error
			raise BitAiError(f"Network error: {reason}")
		parsed = _decode_json(raw)
		return parsed if isinstance(parsed, dict) else {}

	def cancel_stream(self):
		with self._active_lock:
			response = self._active_response
		if response is not None:
			try:
				response.close()
			except Exception:
				pass

	# ----- auth -----

	def me(self):
		try:
			data = self._request("GET", "/api/auth/me", timeout=15)
		except BitAiError as error:
			if error.status in (401, 403):
				return None
			raise
		user = data.get("user")
		return user if isinstance(user, dict) else None

	def login(self, username, password, owner_secret=None):
		payload = {"username": username, "password": password}
		if owner_secret is not None or is_owner_name(username):
			payload["owner_secret"] = owner_secret or ""
		data = self._request("POST", "/api/auth/login", payload)
		self._save_cookies()
		user = data.get("user") if isinstance(data.get("user"), dict) else None
		return user

	def signup(self, username, password, display_name=None, owner_secret=None):
		payload = {"username": username, "password": password}
		if display_name:
			payload["display_name"] = display_name
		if owner_secret is not None or is_owner_name(username):
			payload["owner_secret"] = owner_secret or ""
		data = self._request("POST", "/api/auth/signup", payload)
		self._save_cookies()
		user = data.get("user") if isinstance(data.get("user"), dict) else None
		return user

	def logout(self):
		try:
			self._request("POST", "/api/auth/logout", {}, timeout=10)
		except BitAiError:
			pass
		finally:
			self._forget_cookies()

	# ----- conversations -----

	def list_conversations(self):
		data = self._request("GET", "/api/conversations", timeout=20)
		items = data.get("conversations")
		return items if isinstance(items, list) else []

	def get_conversation(self, conversation_id):
		return self._request("GET", f"/api/conversations/{conversation_id}", timeout=25)

	def stream_chat(self, conversation_id, content, on_event, cancel_event=None):
		"""POST /api/chat and feed decoded SSE events to on_event(name, data)."""
		url = self.base_url + "/api/chat"
		body = json.dumps({"conversation_id": conversation_id, "content": content}).encode("utf-8")
		request = urllib.request.Request(
			url,
			data=body,
			headers={
				"Accept": "text/event-stream",
				"Content-Type": "application/json",
				"User-Agent": self.user_agent,
			},
			method="POST",
		)
		try:
			response = self.opener.open(request, timeout=120)
		except urllib.error.HTTPError as error:
			try:
				raw = error.read()
			except Exception:
				raw = b""
			status = error.code
			error.close()
			payload = _decode_json(raw)
			raise BitAiError(
				_error_text(payload, status),
				status,
				payload if isinstance(payload, dict) else None,
			)
		except (urllib.error.URLError, OSError, TimeoutError, ValueError) as error:
			reason = getattr(error, "reason", None) or error
			raise BitAiError(f"Network error: {reason}")
		with self._active_lock:
			self._active_response = response
		event_name = "message"
		data_lines = []
		try:
			while True:
				if cancel_event is not None and cancel_event.is_set():
					raise BitAiCancelled()
				try:
					raw_line = response.readline()
				except Exception:
					if cancel_event is not None and cancel_event.is_set():
						raise BitAiCancelled()
					break
				if cancel_event is not None and cancel_event.is_set():
					raise BitAiCancelled()
				if not raw_line:
					break
				line = raw_line.decode("utf-8", "replace").rstrip("\r\n")
				if line == "":
					if data_lines:
						text = "\n".join(data_lines)
						payload = text if text == "[DONE]" else _decode_json(text)
						if payload is None and text != "[DONE]":
							payload = text
						if text != "[DONE]":
							on_event(event_name, payload)
					event_name = "message"
					data_lines = []
					continue
				if line.startswith(":"):
					continue
				field, _, value = line.partition(":")
				if value.startswith(" "):
					value = value[1:]
				if field == "event":
					event_name = value.strip() or "message"
				elif field == "data":
					data_lines.append(value)
			if data_lines:
				text = "\n".join(data_lines)
				payload = text if text == "[DONE]" else _decode_json(text)
				if payload is None and text != "[DONE]":
					payload = text
				if text != "[DONE]":
					on_event(event_name, payload)
		finally:
			with self._active_lock:
				if self._active_response is response:
					self._active_response = None
			try:
				response.close()
			except Exception:
				pass


class BitAiApp(App):
	app_id = "bit_ai"
	title = "Bit AI"
	description = "Chat with Bit AI in the cloud"
	default_size = (72, 24)
	min_size = (40, 12)
	icon = ["###", "## ", "###"]
	color = VIOLET

	def __init__(self, desktop):
		super().__init__(desktop)
		settings = getattr(desktop, "settings", None)
		base_url = getattr(settings, "bit_ai_url", None) or DEFAULT_BASE_URL
		version = getattr(settings, "version", "")
		cookie_path = getattr(desktop, "bit_ai_cookie_path", None)
		if cookie_path is None:
			cookie_path = Path.home() / ".boomeros" / "bit_cookies.txt"
		self.client = BitAiClient(base_url, user_agent=f"BoomerOS/{version}", cookie_path=cookie_path)
		self._lock = threading.Lock()
		self._inbox = []
		self._workers = 0
		self._closed = False
		self._cancel_event = None
		self.mode = "checking"
		self.notice = ""
		self.user = None
		self.auth_mode = "login"
		self.fields = ["", "", ""]
		self.owner_secret = ""
		self.owner_revealed = False
		self.focus = 0
		self.auth_error = ""
		self.auth_busy = False
		self.messages = []
		self.conversation_id = None
		self.conversation_title = ""
		self.input = ""
		self.input_history = []
		self.history_pos = 0
		self.scroll = 0
		self.streaming = False
		self.stream_stage = ""
		self.stream_status = ""
		self.stream_error = ""
		self.chats_open = False
		self.chats_loading = False
		self.chats = []
		self.chats_index = 0
		self.chats_error = ""
		self._stream_target = None
		self._stream_seq = 0
		self._stream_id = None
		self._conversation_seq = 0
		self._chats_seq = 0
		self._tick_time = time.monotonic()
		self._header_hits = {}
		self._auth_hits = {}
		self._chat_hits = []
		self._send_check()

	# ----- background plumbing -----

	def _post(self, kind, *args):
		with self._lock:
			self._inbox.append((kind, args))

	def _spawn(self, target, *args):
		with self._lock:
			if self._closed:
				return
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

	def tick_interval(self):
		with self._lock:
			if self._inbox or self._workers > 0:
				return 0.04
		if self.streaming:
			return 0.05
		return None

	def on_close(self):
		with self._lock:
			self._closed = True
		self._stream_id = None
		self._stream_target = None
		self.streaming = False
		self.stream_stage = ""
		self.stream_status = ""
		self._conversation_seq += 1
		self._chats_seq += 1
		cancel = self._cancel_event
		if cancel is not None:
			cancel.set()
		try:
			self.client.cancel_stream()
		except Exception:
			pass

	# ----- worker entry points -----

	def _send_check(self):
		self.mode = "checking"
		self.notice = "Connecting to Bit AI..."
		self._spawn(self._worker_check)

	def _worker_check(self):
		user = None
		error = None
		try:
			user = self.client.me()
		except BitAiError as err:
			error = str(err)
		except Exception as err:
			error = str(err) or err.__class__.__name__
		self._post("session", user, error)

	# ----- auth fields (mirrors the Bit website) -----

	def _ensure_fields(self):
		if not isinstance(self.fields, list):
			self.fields = ["", "", ""]
		while len(self.fields) < 3:
			self.fields.append("")

	def _field_value(self, idx):
		if idx == FIELD_OWNER:
			return self.owner_secret
		self._ensure_fields()
		value = self.fields[idx]
		return value if isinstance(value, str) else ""

	def _set_field_value(self, idx, value):
		if idx == FIELD_OWNER:
			self.owner_secret = value
			return
		self._ensure_fields()
		self.fields[idx] = value

	def _owner_field_visible(self):
		return self.owner_revealed or is_owner_name(self._field_value(FIELD_USERNAME))

	def _auth_field_indices(self):
		indices = [FIELD_USERNAME, FIELD_PASSWORD]
		if self.auth_mode == "signup":
			indices.append(FIELD_DISPLAY)
		if self._owner_field_visible():
			indices.append(FIELD_OWNER)
		return indices

	def _clamp_focus(self, indices=None):
		if indices is None:
			indices = self._auth_field_indices()
		if self.focus in indices:
			return
		lower = [idx for idx in indices if idx < self.focus]
		self.focus = lower[-1] if lower else indices[0]

	def _set_auth_mode(self, mode):
		self.auth_mode = "signup" if mode == "signup" else "login"
		# The website recomputes owner visibility from the username on mode switch.
		self.owner_revealed = False
		self._clamp_focus()
		self.auth_error = ""

	def _username_changed(self):
		# Typing a non-owner name hides a field that was only revealed by an error.
		if not is_owner_name(self._field_value(FIELD_USERNAME)):
			self.owner_revealed = False
		self._clamp_focus()

	def _reset_auth_fields(self):
		self.fields = ["", "", ""]
		self.owner_secret = ""
		self.owner_revealed = False
		self.focus = 0

	def _submit_auth(self):
		if self.auth_busy:
			return
		username = self._field_value(FIELD_USERNAME).strip()
		password = self._field_value(FIELD_PASSWORD)
		display_name = self._field_value(FIELD_DISPLAY).strip()
		owner_secret = self._field_value(FIELD_OWNER) if self._owner_field_visible() else None
		mode = self.auth_mode
		if not username:
			self.auth_error = "Enter a username."
			return
		if not password:
			self.auth_error = "Enter a password."
			return
		self.auth_error = ""
		self.auth_busy = True
		self._spawn(self._worker_auth, mode, username, password, display_name, owner_secret)

	def _worker_auth(self, mode, username, password, display_name, owner_secret=None):
		try:
			if mode == "signup":
				user = self.client.signup(username, password, display_name or None, owner_secret=owner_secret)
			else:
				user = self.client.login(username, password, owner_secret=owner_secret)
			if user is None:
				try:
					user = self.client.me()
				except BitAiError:
					user = None
			self._post("auth_ok", user)
		except BitAiError as err:
			self._post("auth_err", str(err), getattr(err, "data", None))
		except Exception as err:
			self._post("auth_err", str(err) or err.__class__.__name__)

	def _worker_logout(self):
		try:
			self.client.logout()
		except Exception:
			pass
		self._post("logged_out")

	def _worker_chats(self, request_id):
		try:
			items = self.client.list_conversations()
			self._post("chats", request_id, items, None)
		except BitAiError as err:
			self._post("chats", request_id, [], str(err))
		except Exception as err:
			self._post("chats", request_id, [], str(err) or err.__class__.__name__)

	def _worker_conversation(self, conversation_id, request_id):
		try:
			data = self.client.get_conversation(conversation_id)
			self._post("conversation", request_id, data, None)
		except BitAiError as err:
			self._post("conversation", request_id, None, str(err))
		except Exception as err:
			self._post("conversation", request_id, None, str(err) or err.__class__.__name__)

	def _worker_chat(self, stream_id, text, conversation_id, cancel_event):
		def on_event(name, data):
			if cancel_event.is_set():
				raise BitAiCancelled()
			self._post("stream", stream_id, name, data)

		try:
			self.client.stream_chat(conversation_id, text, on_event, cancel_event)
			if cancel_event.is_set():
				self._post("stream_done", stream_id, True, "")
			else:
				self._post("stream_done", stream_id, False, "")
		except BitAiCancelled:
			self._post("stream_done", stream_id, True, "")
		except BitAiError as err:
			self._post("stream_done", stream_id, cancel_event.is_set(), "" if cancel_event.is_set() else str(err))
		except Exception as err:
			if cancel_event.is_set():
				self._post("stream_done", stream_id, True, "")
			else:
				self._post("stream_done", stream_id, False, str(err) or err.__class__.__name__)

	# ----- state updates (UI thread) -----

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
		if kind == "session":
			user, error = args
			if user:
				self._enter_chat(user)
			else:
				self.mode = "auth"
				self.notice = error or "Sign in to Bit AI to start chatting."
		elif kind == "auth_ok":
			user = args[0] if args else None
			username = self._field_value(FIELD_USERNAME).strip()
			self.auth_busy = False
			self.auth_error = ""
			self._reset_auth_fields()
			self._enter_chat(user or {"username": username})
		elif kind == "auth_err":
			self.auth_busy = False
			self.auth_error = str(args[0]) if args else "Something went wrong."
			data = args[1] if len(args) > 1 else None
			if _needs_owner_secret(data):
				self.owner_revealed = True
				self.focus = FIELD_OWNER
		elif kind == "logged_out":
			self.auth_busy = False
			self.user = None
			self.mode = "auth"
			self.auth_mode = "login"
			self._reset_auth_fields()
			self.auth_error = ""
			self.notice = "Signed out."
			self._reset_chat()
		elif kind == "stream":
			if len(args) >= 3:
				stream_id, name, data = args[0], args[1], args[2]
				if stream_id == self._stream_id:
					self._on_stream_event(name, data)
		elif kind == "stream_done":
			stream_id = args[0] if args else None
			cancelled = bool(args[1]) if len(args) > 1 else False
			error = args[2] if len(args) > 2 else ""
			if stream_id == self._stream_id:
				self._finish_stream(cancelled, error)
		elif kind == "chats":
			request_id = args[0] if args else None
			items = args[1] if len(args) > 1 else []
			error = args[2] if len(args) > 2 else ""
			if request_id != self._chats_seq:
				return
			self.chats_loading = False
			self.chats = items if isinstance(items, list) else []
			self.chats_index = 0
			self.chats_error = error or ("No conversations yet." if not self.chats else "")
		elif kind == "conversation":
			request_id = args[0] if args else None
			data = args[1] if len(args) > 1 else None
			error = args[2] if len(args) > 2 else ""
			if request_id != self._conversation_seq:
				return
			self.chats_loading = False
			if error:
				self.chats_error = error
				self.chats_open = True
				return
			if data is None:
				self.chats_error = "Could not load conversation."
				self.chats_open = True
				return
			self._load_conversation_data(data)
		elif kind == "worker_error":
			if self.streaming:
				self._finish_stream(False, str(args[0]) if args else "Worker failed.")
			elif self.auth_busy:
				self.auth_busy = False
				self.auth_error = str(args[0]) if args else "Worker failed."
			else:
				self.notice = str(args[0]) if args else "Worker failed."

	def _enter_chat(self, user):
		self.user = user
		self.mode = "chat"
		self.auth_busy = False
		self.auth_error = ""
		self.notice = ""
		self._stream_id = None
		self._cancel_event = None
		self.streaming = False
		self.chats_open = False
		self.input = ""
		self.scroll = 0
		if not self.messages:
			self.messages = [self._welcome_message(user)]

	def _welcome_message(self, user):
		name = ""
		if isinstance(user, dict):
			name = user.get("display_name") or user.get("username") or ""
		greeting = f"Hi {name}! " if name else "Hi! "
		return {
			"role": "assistant",
			"content": greeting + "I'm Bit AI. Ask me anything below.",
			"sources": [],
			"error": "",
			"welcome": True,
		}

	def _reset_chat(self):
		self._stream_id = None
		self._conversation_seq += 1
		self._chats_seq += 1
		self.messages = []
		self.conversation_id = None
		self.conversation_title = ""
		self.input = ""
		self.scroll = 0
		self.streaming = False
		self.stream_stage = ""
		self.stream_status = ""
		self.stream_error = ""
		self._stream_target = None
		self._cancel_event = None
		self.chats_open = False
		self.chats = []
		self.chats_loading = False
		self.chats_error = ""
		self.chats_index = 0

	def _spinner(self):
		frame = int((time.monotonic() - self._tick_time) * 10) % len(SPINNER)
		return SPINNER[frame]

	def _send_message(self):
		if self.mode != "chat":
			return
		if self.streaming:
			self.stream_status = "Still answering - press Esc to stop."
			return
		text = self.input.strip()
		if not text:
			return
		self.input = ""
		if not self.input_history or self.input_history[-1] != text:
			self.input_history.append(text)
		self.input_history = self.input_history[-50:]
		self.history_pos = len(self.input_history)
		placeholder = {
			"role": "assistant",
			"content": "",
			"sources": [],
			"error": "",
		}
		self.messages.append({"role": "user", "content": text, "sources": [], "error": ""})
		self.messages.append(placeholder)
		self._stream_target = placeholder
		self.streaming = True
		self.stream_stage = "received"
		self.stream_status = ""
		self.stream_error = ""
		self.scroll = 0
		self.chats_open = False
		self._stream_seq += 1
		stream_id = self._stream_seq
		self._stream_id = stream_id
		cancel_event = threading.Event()
		self._cancel_event = cancel_event
		self._spawn(self._worker_chat, stream_id, text, self.conversation_id, cancel_event)

	def _stop_stream(self):
		if not self.streaming:
			return
		cancel = self._cancel_event
		if cancel is not None:
			cancel.set()
		self.stream_status = "Stopping..."
		try:
			self.client.cancel_stream()
		except Exception:
			pass

	def _on_stream_event(self, name, data):
		if not self.streaming:
			return
		target = self._stream_target
		if target is None:
			return
		if name == "init":
			if isinstance(data, dict):
				conversation = data.get("conversation")
				if isinstance(conversation, dict):
					cid = conversation.get("id")
					if cid is not None:
						self.conversation_id = cid
					title = conversation.get("title")
					if isinstance(title, str):
						self.conversation_title = title
			return
		if name == "stage":
			stage = data.get("stage") if isinstance(data, dict) else data
			if stage:
				self.stream_stage = str(stage)
			return
		if name == "status":
			if isinstance(data, dict):
				text = data.get("status") or data.get("message") or data.get("text") or ""
			else:
				text = data
			if text:
				self.stream_status = str(text)
			return
		if name in ("eta", "query", "video_job"):
			return
		if name == "sources":
			for source in extract_sources(data):
				if source not in target["sources"]:
					target["sources"].append(source)
			return
		if name == "image":
			return
		if name == "error":
			message = _error_text(data) if not isinstance(data, str) else data
			if message:
				target["error"] = message
				self.stream_error = message
			return
		if name == "done":
			self.stream_status = ""
			return
		# The server streams incremental deltas: append every piece as-is.
		piece = extract_delta(data)
		if isinstance(data, dict) and isinstance(data.get("sources"), list):
			for source in extract_sources(data):
				if source not in target["sources"]:
					target["sources"].append(source)
		if piece:
			target["content"] = target["content"] + piece

	def _finish_stream(self, cancelled, error):
		target = self._stream_target
		self.streaming = False
		self._stream_id = None
		self._cancel_event = None
		self.stream_stage = ""
		self.stream_status = ""
		if target is not None:
			if cancelled and not target["content"]:
				if not target["error"]:
					target["error"] = "Stopped."
			elif error and not target["error"]:
				target["error"] = error
			if target["error"]:
				self.stream_error = target["error"]
		self._stream_target = None

	def _toggle_chats(self):
		if self.mode != "chat":
			return
		if self.chats_open:
			self.chats_open = False
			self.chats_loading = False
			self._chats_seq += 1
			return
		self.chats_open = True
		self.chats_loading = True
		self.chats_error = ""
		self._chats_seq += 1
		self._spawn(self._worker_chats, self._chats_seq)

	def _load_conversation_data(self, data):
		if not isinstance(data, dict):
			return
		conversation = data.get("conversation") if isinstance(data.get("conversation"), dict) else {}
		raw_messages = data.get("messages") if isinstance(data.get("messages"), list) else []
		messages = []
		for item in raw_messages:
			if not isinstance(item, dict):
				continue
			role = item.get("role") or "assistant"
			content = item.get("content") or ""
			if not isinstance(content, str):
				content = str(content)
			meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
			if role == "assistant" and meta.get("greeting"):
				continue
			error = ""
			if role == "assistant" and not content and item.get("error"):
				error = str(item.get("error"))
			messages.append({"role": role, "content": content, "sources": [], "error": error})
		self.conversation_id = conversation.get("id", conversation.get("conversation_id"))
		self.conversation_title = str(conversation.get("title") or "")
		self.messages = messages or [self._welcome_message(self.user)]
		self.scroll = 0
		self.chats_open = False
		self.stream_error = ""

	# ----- rendering -----

	def render(self, canvas, x, y, w, h, active):
		self._drain()
		canvas.fill(x, y, w, h, " ", fg=TEXT, bg=DARK)
		if self.mode == "checking":
			self._render_checking(canvas, x, y, w, h)
		elif self.mode == "auth":
			self._render_auth(canvas, x, y, w, h)
		else:
			self._render_chat(canvas, x, y, w, h)

	def _render_checking(self, canvas, x, y, w, h):
		self._header_hits = {}
		self._auth_hits = {}
		self._chat_hits = []
		cy = y + max(0, (h - 5) // 2)
		brand = "✦ Bit AI"
		canvas.text(x + max(0, (w - len(brand)) // 2), cy, brand, fg=VIOLET, bg=DARK, bold=True)
		line = fit(f"{self._spinner()} {self.notice or 'Connecting...'}", max(1, w - 2))
		canvas.text(x + max(0, (w - len(line)) // 2), cy + 2, line, fg=MUTED, bg=DARK)

	def _render_auth(self, canvas, x, y, w, h):
		self._header_hits = {}
		self._auth_hits = {}
		self._chat_hits = []
		signup = self.auth_mode == "signup"
		compact = h < 22
		gap = 0 if compact else 1
		field_indices = self._auth_field_indices()
		nf = len(field_indices)
		if compact:
			# one row each for tabs, inline fields, submit and message
			content_rows = 1 + nf + 1 + 1
		else:
			content_rows = 2 + 1 + nf * (2 + gap) + 1 + 1 + 2
		card_w = max(24, min(w - 4, 54))
		card_w = min(card_w, max(12, w - 2))
		card_h = min(max(5, h - 2), content_rows + 2)
		cx = x + max(0, (w - card_w) // 2)
		cy = y + max(0, (h - card_h) // 2)
		# shadow, body and frame
		canvas.fill(cx + 1, cy + 1, card_w, card_h, " ", fg=TEXT, bg=BLACK)
		canvas.fill(cx, cy, card_w, card_h, " ", fg=TEXT, bg=PANEL)
		border = mix(PANEL, VIOLET, 0.6)
		canvas.text(cx + 1, cy, "─" * (card_w - 2), fg=border, bg=PANEL)
		canvas.text(cx + 1, cy + card_h - 1, "─" * (card_w - 2), fg=border, bg=PANEL)
		canvas.put(cx, cy, "╭", fg=border, bg=PANEL)
		canvas.put(cx + card_w - 1, cy, "╮", fg=border, bg=PANEL)
		canvas.put(cx, cy + card_h - 1, "╰", fg=border, bg=PANEL)
		canvas.put(cx + card_w - 1, cy + card_h - 1, "╯", fg=border, bg=PANEL)
		for ry in range(cy + 1, cy + card_h - 1):
			canvas.put(cx, ry, "│", fg=border, bg=PANEL)
			canvas.put(cx + card_w - 1, ry, "│", fg=border, bg=PANEL)
		row = cy + 1
		bottom = cy + card_h - 1

		labels = {
			FIELD_USERNAME: "Username",
			FIELD_PASSWORD: "Password",
			FIELD_DISPLAY: "Display name",
			FIELD_OWNER: "Owner secret",
		}
		placeholders = {
			FIELD_USERNAME: "username",
			FIELD_PASSWORD: "password",
			FIELD_DISPLAY: "display name (optional)",
			FIELD_OWNER: "owner secret",
		}

		def draw_box(idx, box_x, row, box_w):
			focused = self.focus == idx
			canvas.fill(box_x, row, box_w, 1, " ", bg=PANEL_HI)
			value = self._field_value(idx)
			shown = "*" * len(value) if idx in (FIELD_PASSWORD, FIELD_OWNER) else value
			room = max(1, box_w - 2)
			if len(shown) > room:
				shown = shown[-room:]
			if shown:
				canvas.text(box_x + 1, row, shown, fg=WHITE, bg=PANEL_HI, max_width=room)
			elif not focused:
				canvas.text(box_x + 1, row, fit(placeholders[idx], room), fg=DIM, bg=PANEL_HI)
			if focused and len(shown) < room:
				canvas.put(box_x + 1 + len(shown), row, " ", fg=BLACK, bg=VIOLET)
			self._auth_hits[f"field:{idx}"] = (box_x - x, row - y, box_w, 1)

		if not compact:
			title = "Create your Bit AI account" if signup else "Welcome back to Bit AI"
			canvas.text(cx + 2, row, fit(title, card_w - 4), fg=WHITE, bg=PANEL, bold=True)
			row += 2

		if row < bottom:
			for mode_name, label in (("login", " Log in "), ("signup", " Sign up ")):
				active_tab = self.auth_mode == mode_name
				bg = VIOLET if active_tab else PANEL_HI
				fg = BLACK if active_tab else MUTED
				tx = cx + 2 if mode_name == "login" else cx + 2 + len(" Log in ") + 1
				canvas.text(tx, row, label, fg=fg, bg=bg, bold=active_tab)
				self._auth_hits[f"tab:{mode_name}"] = (tx - x, row - y, len(label), 1)
			row += 1

		if compact:
			label_w = min(max(len(labels[idx]) for idx in field_indices), max(1, (card_w - 10) // 2))
			for idx in field_indices:
				if row >= bottom:
					break
				focused = self.focus == idx
				canvas.text(
					cx + 2, row, fit(labels[idx], label_w),
					fg=ACCENT if focused else MUTED, bg=PANEL, bold=focused,
				)
				box_x = cx + 3 + label_w
				box_w = max(4, cx + card_w - 2 - box_x)
				draw_box(idx, box_x, row, box_w)
				row += 1
		else:
			for idx in field_indices:
				if row >= bottom:
					break
				focused = self.focus == idx
				canvas.text(
					cx + 2, row, fit(labels[idx], card_w - 4),
					fg=ACCENT if focused else MUTED, bg=PANEL, bold=focused,
				)
				row += 1
				if row >= bottom:
					break
				box_x = cx + 2
				box_w = max(4, card_w - 4)
				draw_box(idx, box_x, row, box_w)
				row += 1 + gap

		if row < bottom:
			label = "Create account" if signup else "Log in"
			if self.auth_busy:
				label = f"{self._spinner()} {label}..."
			btn_w = min(card_w - 6, max(16, len(label) + 6))
			btn_w = max(4, btn_w)
			btn_x = cx + (card_w - btn_w) // 2
			bg = PANEL_HI if self.auth_busy else VIOLET
			fg = MUTED if self.auth_busy else BLACK
			canvas.fill(btn_x, row, btn_w, 1, " ", bg=bg)
			text = fit(label, btn_w - 2)
			canvas.text(btn_x + max(1, (btn_w - len(text)) // 2), row, text, fg=fg, bg=bg, bold=True)
			if not self.auth_busy:
				self._auth_hits["submit"] = (btn_x - x, row - y, btn_w, 1)
			row += 1

		if row < bottom:
			msg = self.auth_error or self.notice
			if msg:
				fg = RED if self.auth_error else MUTED
				text = fit(msg, card_w - 4)
				canvas.text(cx + max(2, (card_w - len(text)) // 2), row, text, fg=fg, bg=PANEL)
			row += 1

		if not compact:
			row += 1
			if row < bottom:
				hint = fit("Tab Next  ·  Enter Submit  ·  Ctrl+T Switch", card_w - 4)
				canvas.text(cx + max(2, (card_w - len(hint)) // 2), row, hint, fg=DIM, bg=PANEL)

	def _render_chat(self, canvas, x, y, w, h):
		self._auth_hits = {}
		self._header_hits = {}
		self._chat_hits = []
		# header
		canvas.fill(x, y, w, 1, " ", bg=PANEL_HI)
		brand = "✦ Bit AI"
		canvas.text(x + 1, y, brand, fg=VIOLET, bg=PANEL_HI, bold=True)
		bx = x + w - 1
		for key, label in (("logout", "Logout"), ("new", "New"), ("chats", "Chats")):
			chip = " " + label + " "
			chip_w = len(chip)
			bx -= chip_w
			if bx < x + 1 + len(brand) + 1:
				bx += chip_w
				break
			if key == "chats" and self.chats_open:
				bg, fg, bold = VIOLET, BLACK, True
			else:
				bg, fg, bold = PANEL, TEXT, False
			canvas.text(bx, y, chip, fg=fg, bg=bg, bold=bold)
			self._header_hits[key] = (bx - x, 0, chip_w, 1)
			bx -= 1
		mid_x = x + 1 + len(brand) + 2
		mid_w = bx + 1 - mid_x if bx >= mid_x else 0
		if mid_w > 3:
			if self.chats_open:
				mid, fg = "Conversations", VIOLET
			elif self.conversation_title:
				mid, fg = self.conversation_title, MUTED
			else:
				name = ""
				if isinstance(self.user, dict):
					name = self.user.get("username") or self.user.get("display_name") or ""
				mid = (f"@{name}" if name and not str(name).startswith("@") else str(name))
				fg = MUTED
			if mid:
				canvas.text(mid_x, y, fit(mid, mid_w), fg=fg, bg=PANEL_HI)
		# separator
		sep_fg = mix(DARK, WHITE, 0.18)
		canvas.text(x, y + 1, "─" * w, fg=sep_fg, bg=DARK)

		my = y + 2
		mh = max(1, h - 4)
		self._last_mh = mh
		self._last_w = w
		input_y = y + h - 2
		status_y = y + h - 1
		if self.chats_open:
			self._render_chats(canvas, x, y, my, w, mh)
		else:
			self._render_messages(canvas, x, my, w, mh)

		# input line
		canvas.fill(x, input_y, w, 1, " ", bg=PANEL)
		canvas.text(x + 1, input_y, "›", fg=VIOLET, bg=PANEL, bold=True)
		room = max(0, w - 4)
		if self.chats_open:
			if room:
				canvas.text(x + 2, input_y, fit("Select a conversation or press Esc", room), fg=DIM, bg=PANEL)
		else:
			shown = self.input[-room:] if room and len(self.input) > room else self.input
			if shown and room:
				canvas.text(x + 2, input_y, shown, fg=WHITE, bg=PANEL)
			if room and len(shown) < room:
				canvas.put(x + 2 + len(shown), input_y, " ", fg=BLACK, bg=VIOLET)

		# status line
		if self.streaming:
			status = self.stream_status or STAGE_LABELS.get(self.stream_stage, "Thinking")
			line = f"{self._spinner()} {status}  ·  Esc stop"
			fg = YELLOW
		elif self.chats_open:
			line = "Up/Down Select  ·  Enter Open  ·  Esc Close"
			fg = MUTED
		else:
			line = "Enter Send  ·  Ctrl+N New  ·  Ctrl+O Chats  ·  PgUp/PgDn Scroll"
			fg = DIM
		if w > 2:
			canvas.text(x + 1, status_y, fit(line, w - 2), fg=fg, bg=DARK)

	def _render_messages(self, canvas, x, my, w, mh):
		wrap_w = max(8, w - 4)
		visual = []
		target = self._stream_target if self.streaming else None
		for idx, msg in enumerate(self.messages):
			if idx > 0:
				visual.append(("", TEXT, False))
			role = msg.get("role")
			if role == "user":
				visual.append(("You", ACCENT, True))
				color = WHITE
			else:
				if msg is target:
					stage = self.stream_status or STAGE_LABELS.get(self.stream_stage, "Thinking")
					visual.append((fit(f"Bit AI  {self._spinner()} {stage}", wrap_w), VIOLET, True))
				else:
					visual.append(("Bit AI", VIOLET, True))
				color = TEXT
			content = msg.get("content") or ""
			lines = wrap_text(content, wrap_w) if content else []
			for li, line in enumerate(lines):
				text = line
				if msg is target and li == len(lines) - 1 and len(text) < wrap_w:
					text += "▌"
				visual.append((text, color, False))
			for source in msg.get("sources") or []:
				title = str(source.get("title") or "").strip()
				url = str(source.get("url") or "").strip()
				label = title or url
				if title and url and url != title:
					label = f"{title} — {url}"
				for part in wrap_text("↳ " + label, wrap_w):
					visual.append((part, BLUE, False))
			error = msg.get("error") or ""
			if error:
				for part in wrap_text("! " + error, wrap_w):
					visual.append((part, RED, False))
		total = len(visual)
		max_scroll = max(0, total - mh)
		self.scroll = max(0, min(self.scroll, max_scroll))
		end = total - self.scroll
		start = max(0, end - mh)
		shown = visual[start:end]
		for i, (text, fg, bold) in enumerate(shown):
			if i >= mh:
				break
			canvas.text(x + 1, my + i, text[: max(0, w - 2)], fg=fg, bg=DARK, bold=bold)
		if total > mh:
			draw_scrollbar(canvas, x + w - 1, my, mh, total, mh, start, mix(DARK, VIOLET, 0.55), DARK)

	def _render_chats(self, canvas, x, top, my, w, mh):
		canvas.fill(x, my, w, mh, " ", bg=DARK)
		canvas.text(x + 1, my, "Conversations", fg=VIOLET, bg=DARK, bold=True)
		if self.chats_loading:
			canvas.text(x + 1, my + 2, f"{self._spinner()} Loading conversations...", fg=MUTED, bg=DARK)
			return
		if self.chats_error or not self.chats:
			msg = self.chats_error or "No conversations yet."
			canvas.text(x + 1, my + 2, fit(msg, max(1, w - 2)), fg=MUTED, bg=DARK)
			return
		items = self.chats
		self.chats_index = max(0, min(self.chats_index, len(items) - 1))
		for i, item in enumerate(items):
			row = my + 2 + i
			if row >= my + mh:
				break
			if not isinstance(item, dict):
				continue
			selected = i == self.chats_index
			bg = VIOLET if selected else PANEL
			fg = BLACK if selected else TEXT
			canvas.fill(x + 1, row, max(1, w - 3), 1, " ", bg=bg)
			title = fit(str(item.get("title") or "Untitled chat"), max(1, w - 8))
			canvas.text(x + 2, row, title, fg=fg, bg=bg, bold=selected)
			self._chat_hits.append((i, (1, row - top, max(1, w - 3), 1), item.get("id")))

	# ----- input -----

	def handle_key(self, key):
		self._drain()
		if self.mode == "auth":
			self._auth_key(key)
		elif self.mode == "chat":
			self._chat_key(key)
		return None

	def _auth_key(self, key):
		name = key.name
		indices = self._auth_field_indices()
		self._clamp_focus(indices)
		if name == "ctrl+t":
			self._set_auth_mode("login" if self.auth_mode == "signup" else "signup")
			return
		if name in ("tab", "down", "right"):
			pos = indices.index(self.focus)
			self.focus = indices[(pos + 1) % len(indices)]
			return
		if name in ("up", "left"):
			pos = indices.index(self.focus)
			self.focus = indices[(pos - 1) % len(indices)]
			return
		if name == "enter":
			self._submit_auth()
			return
		if name == "backspace":
			value = self._field_value(self.focus)
			self._set_field_value(self.focus, value[:-1])
			if self.focus == FIELD_USERNAME:
				self._username_changed()
			return
		if name == "ctrl+u":
			self._set_field_value(self.focus, "")
			if self.focus == FIELD_USERNAME:
				self._username_changed()
			return
		if name == "esc":
			self.auth_error = ""
			return
		if name == "char":
			value = self._field_value(self.focus)
			if len(value) < 200:
				self._set_field_value(self.focus, value + key.char)
				if self.focus == FIELD_USERNAME:
					self._username_changed()
			self.auth_error = ""

	def _chat_key(self, key):
		name = key.name
		if self.chats_open:
			if name in ("esc", "ctrl+o"):
				self._toggle_chats()
			elif name == "up" and self.chats:
				self.chats_index = max(0, self.chats_index - 1)
			elif name == "down" and self.chats:
				self.chats_index = min(len(self.chats) - 1, self.chats_index + 1)
			elif name == "enter" and self.chats and 0 <= self.chats_index < len(self.chats):
				self._open_chat(self.chats[self.chats_index])
			return
		if name == "esc":
			if self.streaming:
				self._stop_stream()
			elif self.input:
				self.input = ""
			return
		if name == "ctrl+n":
			self._new_chat()
			return
		if name == "ctrl+o":
			self._toggle_chats()
			return
		if name == "pgup":
			self.scroll += max(1, getattr(self, "_last_mh", 10) - 2)
			return
		if name == "pgdn":
			self.scroll = max(0, self.scroll - max(1, getattr(self, "_last_mh", 10) - 2))
			return
		if name == "up":
			if self.input_history:
				self.history_pos = max(0, self.history_pos - 1)
				self.input = self.input_history[self.history_pos]
			return
		if name == "down":
			if self.input_history and self.history_pos < len(self.input_history):
				self.history_pos += 1
				if self.history_pos < len(self.input_history):
					self.input = self.input_history[self.history_pos]
				else:
					self.input = ""
			return
		if name == "enter":
			self._send_message()
			return
		if name == "backspace":
			self.input = self.input[:-1]
			return
		if name == "ctrl+u":
			self.input = ""
			return
		if name == "char":
			if len(self.input) < 4000:
				self.input += key.char

	def _invalidate_stream(self):
		cancel = self._cancel_event
		if cancel is not None:
			cancel.set()
		self._cancel_event = None
		self._stream_id = None
		self._stream_target = None
		self.streaming = False
		self.stream_stage = ""
		self.stream_status = ""
		self.stream_error = ""
		try:
			self.client.cancel_stream()
		except Exception:
			pass

	def _new_chat(self):
		self._invalidate_stream()
		self._reset_chat()
		if self.user:
			self.messages = [self._welcome_message(self.user)]
		self.history_pos = len(self.input_history)

	def _logout(self):
		self._invalidate_stream()
		self._reset_chat()
		self.mode = "checking"
		self.notice = "Signing out..."
		self._spawn(self._worker_logout)

	def _open_chat(self, item):
		if not isinstance(item, dict):
			return
		cid = item.get("id")
		if cid is None:
			return
		self._invalidate_stream()
		self._conversation_seq += 1
		request_id = self._conversation_seq
		self.chats_error = ""
		self.chats_loading = True
		self._spawn(self._worker_conversation, cid, request_id)

	def handle_mouse(self, mouse, x, y, w, h):
		self._drain()
		if mouse.kind == "wheel":
			if self.mode != "chat" or self.chats_open:
				return False
			delta = 3 if mouse.button == "up" else (-3 if mouse.button == "down" else 0)
			if not delta:
				return False
			before = self.scroll
			self.scroll = max(0, self.scroll + delta)
			return self.scroll != before
		if mouse.kind != "press" or mouse.button != "left":
			return False
		if self.mode == "auth":
			return self._auth_mouse(x, y)
		if self.mode == "chat":
			return self._chat_mouse(x, y)
		return False

	def _auth_mouse(self, x, y):
		for key, rect in self._auth_hits.items():
			if not _hit(rect, x, y):
				continue
			if key.startswith("field:"):
				try:
					idx = int(key.split(":", 1)[1])
				except ValueError:
					return False
				if idx not in self._auth_field_indices():
					return False
				self.focus = idx
				self.auth_error = ""
				return True
			if key.startswith("tab:"):
				self._set_auth_mode(key.split(":", 1)[1])
				return True
			if key == "submit":
				self._submit_auth()
				return True
		return False

	def _chat_mouse(self, x, y):
		for key, rect in self._header_hits.items():
			if not _hit(rect, x, y):
				continue
			if key == "chats":
				self._toggle_chats()
			elif key == "new":
				self._new_chat()
			elif key == "logout":
				self._logout()
			return True
		if self.chats_open:
			for index, rect, _cid in self._chat_hits:
				if _hit(rect, x, y):
					self.chats_index = index
					if 0 <= index < len(self.chats):
						self._open_chat(self.chats[index])
					return True
		return False


def _hit(rect, x, y):
	rx, ry, rw, rh = rect
	return rx <= x < rx + rw and ry <= y < ry + rh
