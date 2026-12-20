"""App Store core: shared data operations, backends and local client state."""

import base64
import copy
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_STORE_BRANCH = "appstore-data"
STORE_FILE = "store.json"
MAX_NAME = 40
MAX_AUTHOR = 30
MAX_DESCRIPTION = 160
MAX_CODE = 50_000
OWNERSHIP_ERROR = "You can only edit apps you made yourself."

LANGUAGES = [
	{
		"id": "python",
		"label": "Python",
		"extension": "py",
		"runtime": "python",
		"hint": "Python 3 (built in)",
		"template": "\n".join([
			"# My BoomerOS app",
			'print("Hello from BoomerOS!")',
			'name = input("What\'s your name? ")',
			'print("Hi " + name + "! Welcome to my app.")',
		]),
	},
	{
		"id": "boomerscript",
		"label": "BoomerScript",
		"extension": "bscript",
		"runtime": "builtin",
		"hint": "BoomerScript (built in)",
		"template": "\n".join([
			"# BoomerScript runs inside BoomerOS - no install needed!",
			'print "Hello from BoomerOS!"',
			'name = input("What\'s your name? ")',
			'print "Hi " + name + "! Welcome to my app."',
			"count = 0",
			"while count < 3:",
			"    count = count + 1",
			'    print "Count: " + count',
		]),
	},
	{
		"id": "javascript",
		"label": "JavaScript",
		"extension": "js",
		"runtime": "node",
		"hint": "JavaScript (needs Node.js)",
		"template": "\n".join([
			"// My BoomerOS app (needs Node.js)",
			'const readline = require("readline");',
			'console.log("Hello from BoomerOS!");',
			"const rl = readline.createInterface({ input: process.stdin, output: process.stdout });",
			'rl.question("What\'s your name? ", (name) => {',
			'  console.log("Hi " + name + "! Welcome to my app.");',
			"  rl.close();",
			"});",
		]),
	},
	{
		"id": "lua",
		"label": "Lua",
		"extension": "lua",
		"runtime": "lua",
		"hint": "Lua (needs Lua interpreter)",
		"template": "\n".join([
			"-- My BoomerOS app (needs Lua)",
			'print("Hello from BoomerOS!")',
			'io.write("What\'s your name? ")',
			"io.flush()",
			"local name = io.read()",
			'print("Hi " .. name .. "! Welcome to my app.")',
		]),
	},
	{
		"id": "ruby",
		"label": "Ruby",
		"extension": "rb",
		"runtime": "ruby",
		"hint": "Ruby (needs Ruby)",
		"template": "\n".join([
			"# My BoomerOS app (needs Ruby)",
			'puts "Hello from BoomerOS!"',
			'print "What\'s your name? "',
			"$stdout.flush",
			"name = gets.chomp",
			'puts "Hi #{name}! Welcome to my app."',
		]),
	},
]

LANGUAGE_IDS = [item["id"] for item in LANGUAGES]
LANGUAGES_BY_ID = {item["id"]: item for item in LANGUAGES}


class StoreError(Exception):
	def __init__(self, message, status=0):
		super().__init__(message)
		self.status = status


def get_language(language_id):
	return LANGUAGES_BY_ID.get(str(language_id or "").lower())


def language_label(language_id):
	item = get_language(language_id)
	return item["label"] if item else str(language_id or "Unknown")


def language_template(language_id):
	item = get_language(language_id)
	return item["template"] if item else ""


def owner_hash(owner_key):
	return hashlib.sha256(str(owner_key).encode("utf-8")).hexdigest()


def _now_iso(now=None):
	if now is None:
		return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
	if isinstance(now, str):
		return now
	return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))


def empty_store():
	return {"schema": 1, "apps": {}, "ratings": {}}


def _clean_line(value, limit, field_label, default=""):
	if value is None:
		value = ""
	if not isinstance(value, str):
		value = str(value)
	value = " ".join(value.replace("\r", " ").replace("\n", " ").replace("\t", " ").split())
	if not value:
		value = default
	if len(value) > limit:
		raise StoreError(f"{field_label} must be {limit} characters or fewer.")
	return value


def validate_app_fields(fields):
	if not isinstance(fields, dict):
		raise StoreError("Invalid app data.")
	name = _clean_line(fields.get("name"), MAX_NAME, "App name")
	if not name:
		raise StoreError("Enter an app name.")
	author = _clean_line(fields.get("author"), MAX_AUTHOR, "Author name", default="BoomerOS user")
	description = _clean_line(fields.get("description"), MAX_DESCRIPTION, "Description")
	language = str(fields.get("language") or "").strip().lower()
	if language not in LANGUAGES_BY_ID:
		raise StoreError("Choose a language: " + ", ".join(item["label"] for item in LANGUAGES) + ".")
	code = fields.get("code")
	if code is None:
		code = ""
	if not isinstance(code, str):
		code = str(code)
	code = code.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
	if not code.strip():
		raise StoreError("Write some code before publishing.")
	if len(code) > MAX_CODE:
		raise StoreError(f"Code is too long (maximum {MAX_CODE:,} characters).")
	return {
		"name": name,
		"description": description,
		"language": language,
		"code": code,
		"author": author,
	}


def normalize_store(data):
	store = empty_store()
	if not isinstance(data, dict):
		return store
	apps = data.get("apps")
	ratings = data.get("ratings")
	ratings = copy.deepcopy(ratings) if isinstance(ratings, dict) else {}
	if isinstance(apps, dict):
		for key, raw in apps.items():
			if not isinstance(raw, dict):
				continue
			app_id = str(raw.get("id") or key)
			if not app_id:
				continue
			try:
				version = max(1, int(raw.get("version", 1)))
			except (TypeError, ValueError):
				version = 1
			try:
				downloads = max(0, int(raw.get("downloads", 0)))
			except (TypeError, ValueError):
				downloads = 0
			app_ratings = ratings.get(app_id)
			clean_ratings = {}
			if isinstance(app_ratings, dict):
				for rater, stars in app_ratings.items():
					try:
						stars = int(stars)
					except (TypeError, ValueError):
						continue
					if 1 <= stars <= 5 and isinstance(rater, str) and rater:
						clean_ratings[rater] = stars
			if clean_ratings:
				ratings[app_id] = clean_ratings
			else:
				ratings.pop(app_id, None)
			now = _now_iso()
			store["apps"][app_id] = {
				"id": app_id,
				"name": str(raw.get("name") or "Untitled app")[:MAX_NAME],
				"description": str(raw.get("description") or "")[:MAX_DESCRIPTION],
				"language": str(raw.get("language") or "python").lower(),
				"code": str(raw.get("code") or ""),
				"author": str(raw.get("author") or "BoomerOS user")[:MAX_AUTHOR],
				"owner_hash": str(raw.get("owner_hash") or ""),
				"version": version,
				"created_at": str(raw.get("created_at") or now),
				"updated_at": str(raw.get("updated_at") or raw.get("created_at") or now),
				"downloads": downloads,
				"rating_sum": sum(clean_ratings.values()),
				"rating_count": len(clean_ratings),
			}
	store["ratings"] = {
		app_id: mapping for app_id, mapping in ratings.items()
		if app_id in store["apps"] and isinstance(mapping, dict) and mapping
	}
	return store


def list_apps(store):
	apps = [copy.deepcopy(entry) for entry in (store.get("apps") or {}).values() if isinstance(entry, dict)]
	apps.sort(key=lambda entry: (str(entry.get("updated_at") or ""), str(entry.get("name") or "").lower()), reverse=True)
	return apps


def get_app(store, app_id):
	entry = (store.get("apps") or {}).get(app_id)
	if not isinstance(entry, dict):
		raise StoreError("App not found.", 404)
	return copy.deepcopy(entry)


def publish_app(store, owner, fields, now=None):
	if not owner:
		raise StoreError("Missing owner key.", 401)
	clean = validate_app_fields(fields)
	work = normalize_store(store)
	timestamp = _now_iso(now)
	app_id = ""
	while not app_id or app_id in work["apps"]:
		app_id = "app-" + secrets.token_hex(4)
	entry = {
		"id": app_id,
		"name": clean["name"],
		"description": clean["description"],
		"language": clean["language"],
		"code": clean["code"],
		"author": clean["author"],
		"owner_hash": owner,
		"version": 1,
		"created_at": timestamp,
		"updated_at": timestamp,
		"downloads": 0,
		"rating_sum": 0,
		"rating_count": 0,
	}
	work["apps"][app_id] = entry
	return work, copy.deepcopy(entry)


def update_app(store, app_id, owner, fields, now=None):
	work = normalize_store(store)
	entry = work["apps"].get(app_id)
	if entry is None:
		raise StoreError("App not found.", 404)
	if not owner or entry.get("owner_hash") != owner:
		raise StoreError(OWNERSHIP_ERROR, 403)
	clean = validate_app_fields(fields)
	entry.update(clean)
	entry["version"] = int(entry.get("version", 1)) + 1
	entry["updated_at"] = _now_iso(now)
	return work, copy.deepcopy(entry)


def record_download(store, app_id):
	work = normalize_store(store)
	entry = work["apps"].get(app_id)
	if entry is None:
		raise StoreError("App not found.", 404)
	entry["downloads"] = int(entry.get("downloads", 0)) + 1
	return work, copy.deepcopy(entry)


def rate_app(store, app_id, rater, stars):
	work = normalize_store(store)
	entry = work["apps"].get(app_id)
	if entry is None:
		raise StoreError("App not found.", 404)
	if not rater:
		raise StoreError("Missing owner key.", 401)
	if isinstance(stars, bool):
		raise StoreError("Rating must be between 1 and 5 stars.")
	if isinstance(stars, str) and stars.strip().isdigit():
		stars = int(stars.strip())
	if not isinstance(stars, int) or not 1 <= stars <= 5:
		raise StoreError("Rating must be between 1 and 5 stars.")
	mapping = work["ratings"].setdefault(app_id, {})
	mapping[rater] = stars
	entry["rating_sum"] = sum(mapping.values())
	entry["rating_count"] = len(mapping)
	return work, copy.deepcopy(entry)


def rating_average(entry):
	try:
		count = int(entry.get("rating_count", 0))
		total = int(entry.get("rating_sum", 0))
	except (TypeError, ValueError, AttributeError):
		return 0.0
	return max(0.0, min(5.0, total / count)) if count > 0 else 0.0


def stars_text(average):
	filled = max(0, min(5, int(round(float(average)))))
	return "★" * filled + "☆" * (5 - filled)


def rating_summary(entry):
	average = rating_average(entry)
	count = int(entry.get("rating_count", 0) or 0)
	if count <= 0:
		return f"0/5 {stars_text(0)} (no ratings yet)"
	word = "rating" if count == 1 else "ratings"
	return f"{average:.1f}/5 {stars_text(average)} ({count} {word})"


def _message_from_payload(payload, status=0):
	if isinstance(payload, dict):
		for key in ("error", "message", "detail"):
			value = payload.get(key)
			if isinstance(value, str) and value.strip():
				return value.strip()
	elif isinstance(payload, str) and payload.strip():
		return payload.strip()
	return f"Request failed (HTTP {status})" if status else "Request failed"


def _decode_json(raw):
	if not raw:
		return None
	try:
		if isinstance(raw, bytes):
			raw = raw.decode("utf-8", "replace")
		return json.loads(raw)
	except (ValueError, TypeError):
		return None


class _RetryConflict(Exception):
	pass


class _GitHubError(Exception):
	def __init__(self, status, message):
		super().__init__(message)
		self.status = status
		self.message = message


class GitHubStoreBackend:
	"""Stores store.json in a GitHub repository branch via the contents API."""

	def __init__(self, owner, repo, branch=DEFAULT_STORE_BRANCH, token="", user_agent="BoomerOS/2.0.0", base_api="https://api.github.com"):
		self.owner = str(owner or "")
		self.repo = str(repo or "")
		self.branch = str(branch or DEFAULT_STORE_BRANCH)
		self.token = str(token or "")
		self.user_agent = user_agent
		self.base_api = base_api.rstrip("/")

	def _request(self, method, path, payload=None, timeout=20):
		url = self.base_api + path
		headers = {
			"Accept": "application/vnd.github+json",
			"User-Agent": self.user_agent,
			"X-GitHub-Api-Version": "2022-11-28",
		}
		if self.token:
			headers["Authorization"] = "Bearer " + self.token
		data = None
		if payload is not None:
			data = json.dumps(payload).encode("utf-8")
			headers["Content-Type"] = "application/json"
		request = urllib.request.Request(url, data=data, headers=headers, method=method)
		try:
			with urllib.request.urlopen(request, timeout=timeout) as response:
				raw = response.read()
				return response.status, _decode_json(raw)
		except urllib.error.HTTPError as error:
			try:
				raw = error.read()
			except Exception:
				raw = b""
			status = error.code
			error.close()
			parsed = _decode_json(raw)
			message = _message_from_payload(parsed, status)
			if isinstance(parsed, dict) and isinstance(parsed.get("message"), str) and parsed["message"].strip():
				message = parsed["message"].strip()
			raise _GitHubError(status, message)
		except (urllib.error.URLError, OSError, TimeoutError, ValueError) as error:
			reason = getattr(error, "reason", None) or error
			raise StoreError(f"Network error: {reason}")

	@staticmethod
	def _friendly(error):
		text = (error.message or "").lower()
		if error.status == 401:
			return StoreError("GitHub rejected the App Store credentials. Check GITHUB_TOKEN in .env.", 401)
		if error.status == 403:
			if "rate limit" in text:
				return StoreError("GitHub API rate limit reached. Try again later or set GITHUB_TOKEN in .env.", 403)
			return StoreError("GitHub refused the request. Check that GITHUB_TOKEN has repo access.", 403)
		if error.status == 404:
			return StoreError("App Store repository or branch not found. Check APP_STORE_OWNER, APP_STORE_REPO and APP_STORE_BRANCH.", 404)
		return StoreError("GitHub error: " + (error.message or f"HTTP {error.status}"), error.status)

	def _repo_path(self):
		return f"/repos/{urllib.parse.quote(self.owner)}/{urllib.parse.quote(self.repo)}"

	def _contents_path(self):
		return self._repo_path() + f"/contents/{STORE_FILE}"

	def _fetch(self):
		path = self._contents_path() + "?ref=" + urllib.parse.quote(self.branch, safe="")
		try:
			status, data = self._request("GET", path)
		except _GitHubError as error:
			if error.status == 404:
				return empty_store(), None
			raise self._friendly(error)
		if status == 404:
			return empty_store(), None
		if not isinstance(data, dict) or not isinstance(data.get("content"), str):
			raise StoreError("The App Store data is invalid.")
		try:
			raw = base64.b64decode(data["content"]).decode("utf-8")
			parsed = json.loads(raw) if raw.strip() else {}
		except (ValueError, OSError):
			raise StoreError("The App Store data is corrupted.")
		return normalize_store(parsed), data.get("sha")

	def _ensure_branch(self):
		branch_path = urllib.parse.quote(self.branch, safe="/")
		try:
			self._request("GET", self._repo_path() + "/git/ref/heads/" + branch_path)
			return
		except _GitHubError as error:
			if error.status != 404:
				raise self._friendly(error)
		try:
			_, repo = self._request("GET", self._repo_path())
		except _GitHubError as error:
			raise self._friendly(error)
		default_branch = (repo or {}).get("default_branch") or "main"
		try:
			_, ref = self._request("GET", self._repo_path() + "/git/ref/heads/" + urllib.parse.quote(default_branch, safe="/"))
		except _GitHubError as error:
			if error.status == 404:
				raise StoreError(f"Could not find the {default_branch} branch to create the App Store branch.", 404)
			raise self._friendly(error)
		sha = None
		if isinstance(ref, dict):
			sha = (ref.get("object") or {}).get("sha")
		if not sha:
			raise StoreError("Could not create the App Store branch.")
		try:
			self._request("POST", self._repo_path() + "/git/refs", {"ref": "refs/heads/" + self.branch, "sha": sha})
		except _GitHubError as error:
			if error.status == 422:
				return
			raise self._friendly(error)

	def _commit(self, store, message, sha):
		if not self.token:
			raise StoreError(
				"Publishing to the App Store needs GITHUB_TOKEN (with repo write access) in .env, "
				"or set APP_STORE_URL to a BoomerOS store server.",
				401,
			)
		text = json.dumps(store, indent=2, sort_keys=True, ensure_ascii=False)
		if len(text.encode("utf-8")) > 1_000_000:
			raise StoreError("The App Store data is too large to save.", 413)
		body = {
			"message": message,
			"content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
			"branch": self.branch,
		}
		if sha:
			body["sha"] = sha
		try:
			self._request("PUT", self._contents_path(), body, timeout=25)
		except _GitHubError as error:
			if error.status in (404, 409, 422):
				low = (error.message or "").lower()
				if error.status == 404 or "branch" in low:
					self._ensure_branch()
				raise _RetryConflict()
			raise self._friendly(error)

	def _mutate(self, apply, message):
		for attempt in range(4):
			store, sha = self._fetch()
			new_store, result = apply(store)
			try:
				self._commit(new_store, message, sha)
				return result
			except _RetryConflict:
				if attempt < 3:
					time.sleep(0.05)
		raise StoreError("The App Store changed at the same time. Please try again.")

	def list_apps(self):
		store, _ = self._fetch()
		return list_apps(store)

	def publish(self, fields, owner_key):
		owner = owner_hash(owner_key)
		return self._mutate(lambda store: publish_app(store, owner, fields), "Publish a new app to the BoomerOS App Store")

	def update(self, app_id, fields, owner_key):
		owner = owner_hash(owner_key)
		return self._mutate(lambda store: update_app(store, app_id, owner, fields), f"Update app {app_id} in the BoomerOS App Store")

	def download(self, app_id):
		return self._mutate(lambda store: record_download(store, app_id), f"Record a download for {app_id}")

	def rate(self, app_id, owner_key, stars):
		rater = owner_hash(owner_key)
		return self._mutate(lambda store: rate_app(store, app_id, rater, stars), f"Rate app {app_id} in the BoomerOS App Store")


class HttpStoreBackend:
	"""Talks to a BoomerOS store server (boomeros.store_server)."""

	def __init__(self, base_url, user_agent="BoomerOS/2.0.0"):
		self.base_url = str(base_url or "").rstrip("/")
		self.user_agent = user_agent

	def _request(self, method, path, payload=None, timeout=20):
		url = self.base_url + path
		headers = {"Accept": "application/json", "User-Agent": self.user_agent}
		data = None
		if payload is not None:
			data = json.dumps(payload).encode("utf-8")
			headers["Content-Type"] = "application/json"
		request = urllib.request.Request(url, data=data, headers=headers, method=method)
		try:
			with urllib.request.urlopen(request, timeout=timeout) as response:
				raw = response.read()
		except urllib.error.HTTPError as error:
			try:
				raw = error.read()
			except Exception:
				raw = b""
			status = error.code
			error.close()
			parsed = _decode_json(raw)
			raise StoreError(_message_from_payload(parsed, status), status)
		except (urllib.error.URLError, OSError, TimeoutError, ValueError) as error:
			reason = getattr(error, "reason", None) or error
			raise StoreError(f"Network error: {reason}")
		parsed = _decode_json(raw)
		return parsed if isinstance(parsed, dict) else {}

	@staticmethod
	def _app_from(data):
		app = data.get("app") if isinstance(data, dict) else None
		if not isinstance(app, dict):
			raise StoreError("App Store returned an invalid response.")
		return app

	def list_apps(self):
		data = self._request("GET", "/api/apps")
		apps = data.get("apps")
		if not isinstance(apps, list):
			raise StoreError("App Store returned an invalid app list.")
		return [entry for entry in apps if isinstance(entry, dict)]

	def publish(self, fields, owner_key):
		data = self._request("POST", "/api/apps", {"owner_key": owner_key, "app": fields}, timeout=25)
		return self._app_from(data)

	def update(self, app_id, fields, owner_key):
		path = "/api/apps/" + urllib.parse.quote(str(app_id), safe="")
		data = self._request("PUT", path, {"owner_key": owner_key, "app": fields}, timeout=25)
		return self._app_from(data)

	def download(self, app_id):
		path = "/api/apps/" + urllib.parse.quote(str(app_id), safe="") + "/download"
		data = self._request("POST", path, {}, timeout=25)
		return self._app_from(data)

	def rate(self, app_id, owner_key, stars):
		path = "/api/apps/" + urllib.parse.quote(str(app_id), safe="") + "/rating"
		data = self._request("POST", path, {"owner_key": owner_key, "stars": stars}, timeout=25)
		return self._app_from(data)


def default_state_path():
	override = os.environ.get("BOOMEROS_STORE_STATE")
	if override:
		return Path(override)
	return Path.home() / ".boomeros" / "appstore.json"


class StoreClient:
	"""Local App Store identity, installed apps, drafts and remote operations."""

	def __init__(self, settings=None, state_path=None, backend=None, user_agent=None):
		self.settings = settings
		self.state_path = Path(state_path) if state_path is not None else default_state_path()
		self._backend = backend
		self._lock = threading.RLock()
		version = getattr(settings, "version", "") if settings is not None else ""
		self.user_agent = user_agent or f"BoomerOS/{version or '2.0.0'}"
		self._state = self._load_state()

	def _fresh_state(self):
		return {
			"user_id": secrets.token_hex(6),
			"owner_key": secrets.token_urlsafe(24),
			"author": "",
			"published_any": False,
			"my_app_ids": [],
			"installed": {},
			"drafts": {},
			"ratings": {},
		}

	def _load_state(self):
		state = self._fresh_state()
		try:
			if not self.state_path.is_file():
				return state
			raw = json.loads(self.state_path.read_text(encoding="utf-8"))
		except (OSError, ValueError):
			return state
		if not isinstance(raw, dict):
			return state
		owner_key = raw.get("owner_key")
		if isinstance(owner_key, str) and len(owner_key) >= 12:
			state["owner_key"] = owner_key
		user_id = raw.get("user_id")
		if isinstance(user_id, str) and user_id:
			state["user_id"] = user_id
		if isinstance(raw.get("author"), str):
			state["author"] = raw["author"].strip()[:MAX_AUTHOR]
		ids = raw.get("my_app_ids")
		if isinstance(ids, list):
			for app_id in ids:
				if isinstance(app_id, str) and app_id and app_id not in state["my_app_ids"]:
					state["my_app_ids"].append(app_id)
		state["published_any"] = bool(raw.get("published_any")) or bool(state["my_app_ids"])
		installed = raw.get("installed")
		if isinstance(installed, dict):
			for key, entry in installed.items():
				if not isinstance(entry, dict):
					continue
				app_id = str(entry.get("id") or key)
				if not app_id:
					continue
				clean = copy.deepcopy(entry)
				clean["id"] = app_id
				clean["name"] = str(clean.get("name") or app_id)
				clean["description"] = str(clean.get("description") or "")
				clean["language"] = str(clean.get("language") or "python").lower()
				clean["code"] = str(clean.get("code") or "")
				clean["author"] = str(clean.get("author") or "BoomerOS user")
				try:
					clean["version"] = max(1, int(clean.get("version", 1)))
				except (TypeError, ValueError):
					clean["version"] = 1
				state["installed"][app_id] = clean
		drafts = raw.get("drafts")
		if isinstance(drafts, dict):
			for app_id, draft in drafts.items():
				if isinstance(app_id, str) and isinstance(draft, dict):
					state["drafts"][app_id] = {
						key: str(draft.get(key) or "")
						for key in ("name", "description", "author", "code")
					}
		ratings = raw.get("ratings")
		if isinstance(ratings, dict):
			for app_id, stars in ratings.items():
				if isinstance(app_id, str):
					try:
						stars = int(stars)
					except (TypeError, ValueError):
						continue
					if 1 <= stars <= 5:
						state["ratings"][app_id] = stars
		return state

	def _save_state_locked(self):
		try:
			self.state_path.parent.mkdir(parents=True, exist_ok=True)
			payload = json.dumps(self._state, indent=2, sort_keys=True)
			temp = self.state_path.with_name(self.state_path.name + ".tmp")
			temp.write_text(payload, encoding="utf-8")
			os.replace(temp, self.state_path)
			try:
				self.state_path.chmod(0o600)
			except OSError:
				pass
		except OSError:
			pass

	# ----- identity and local state -----

	@property
	def owner_key(self):
		with self._lock:
			return self._state["owner_key"]

	@property
	def owner_hash(self):
		return owner_hash(self.owner_key)

	@property
	def author(self):
		with self._lock:
			return self._state["author"]

	@property
	def has_published(self):
		with self._lock:
			return bool(self._state["published_any"] or self._state["my_app_ids"])

	@property
	def my_app_ids(self):
		with self._lock:
			return list(self._state["my_app_ids"])

	@property
	def ratings(self):
		with self._lock:
			return dict(self._state["ratings"])

	def is_mine_entry(self, entry):
		if not isinstance(entry, dict):
			return False
		with self._lock:
			app_id = entry.get("id")
			if app_id in self._state["my_app_ids"]:
				return True
			owner = entry.get("owner_hash")
			return bool(owner) and owner == owner_hash(self._state["owner_key"])

	def get_rating(self, app_id):
		with self._lock:
			return self._state["ratings"].get(app_id)

	def set_author(self, name):
		with self._lock:
			self._state["author"] = str(name or "").strip()[:MAX_AUTHOR]
			self._save_state_locked()

	def installed_entries(self):
		with self._lock:
			return [copy.deepcopy(entry) for entry in self._state["installed"].values()]

	def installed_entry(self, app_id):
		with self._lock:
			entry = self._state["installed"].get(app_id)
			return copy.deepcopy(entry) if isinstance(entry, dict) else None

	def local_own_apps(self):
		with self._lock:
			own_hash = owner_hash(self._state["owner_key"])
			return [
				copy.deepcopy(entry)
				for entry in self._state["installed"].values()
				if entry.get("id") in self._state["my_app_ids"] or entry.get("owner_hash") == own_hash
			]

	def is_installed(self, app_id):
		with self._lock:
			return app_id in self._state["installed"]

	def uninstall(self, app_id):
		with self._lock:
			if app_id in self._state["installed"]:
				del self._state["installed"][app_id]
				self._save_state_locked()
				return True
			return False

	def get_draft(self, app_id):
		with self._lock:
			draft = self._state["drafts"].get(app_id)
			return copy.deepcopy(draft) if isinstance(draft, dict) else None

	def save_draft(self, app_id, fields):
		if not isinstance(fields, dict):
			return
		draft = {
			key: str(fields.get(key) or "")
			for key in ("name", "description", "author", "code")
		}
		with self._lock:
			self._state["drafts"][app_id] = draft
			self._save_state_locked()

	def clear_draft(self, app_id):
		with self._lock:
			if app_id in self._state["drafts"]:
				del self._state["drafts"][app_id]
				self._save_state_locked()

	# ----- backend -----

	def _make_backend(self):
		settings = self.settings
		url = str(getattr(settings, "app_store_url", "") or "").strip()
		if url:
			return HttpStoreBackend(url, user_agent=self.user_agent)
		owner = (
			getattr(settings, "app_store_owner", "")
			or getattr(settings, "github_owner", "")
			or "SuperSuperCCYT"
		)
		repo = (
			getattr(settings, "app_store_repo", "")
			or getattr(settings, "github_repo", "")
			or "BoomerOS"
		)
		branch = getattr(settings, "app_store_branch", "") or DEFAULT_STORE_BRANCH
		token = getattr(settings, "github_token", "") or ""
		return GitHubStoreBackend(owner, repo, branch=branch, token=token, user_agent=self.user_agent)

	def get_backend(self):
		with self._lock:
			if self._backend is None:
				self._backend = self._make_backend()
			return self._backend

	def set_backend(self, backend):
		with self._lock:
			self._backend = backend

	@staticmethod
	def _valid_entry(entry):
		if not isinstance(entry, dict) or not entry.get("id"):
			raise StoreError("App Store returned an invalid app.")
		clean = copy.deepcopy(entry)
		clean["id"] = str(clean["id"])
		clean["name"] = str(clean.get("name") or clean["id"])
		clean["description"] = str(clean.get("description") or "")
		clean["language"] = str(clean.get("language") or "python").lower()
		clean["code"] = str(clean.get("code") or "")
		clean["author"] = str(clean.get("author") or "BoomerOS user")
		try:
			clean["version"] = max(1, int(clean.get("version", 1)))
		except (TypeError, ValueError):
			clean["version"] = 1
		for key in ("downloads", "rating_sum", "rating_count"):
			try:
				clean[key] = max(0, int(clean.get(key, 0)))
			except (TypeError, ValueError):
				clean[key] = 0
		return clean

	def _merge_local_own(self, remote):
		"""Keep locally known own apps visible even if remote reads lag behind."""
		merged = {}
		for entry in remote or []:
			if isinstance(entry, dict) and entry.get("id"):
				merged[str(entry["id"])] = copy.deepcopy(entry)
		for local in self.local_own_apps():
			app_id = str(local.get("id") or "")
			if not app_id:
				continue
			current = merged.get(app_id)
			if current is None:
				merged[app_id] = copy.deepcopy(local)
				continue
			try:
				current_version = int(current.get("version", 1) or 1)
			except (TypeError, ValueError):
				current_version = 1
			try:
				local_version = int(local.get("version", 1) or 1)
			except (TypeError, ValueError):
				local_version = 1
			if local_version > current_version:
				merged[app_id] = copy.deepcopy(local)
		entries = list(merged.values())
		entries.sort(key=lambda entry: (str(entry.get("updated_at") or ""), str(entry.get("name") or "").lower()), reverse=True)
		return entries

	def list_apps(self):
		return self._merge_local_own(self.get_backend().list_apps())

	def publish(self, fields):
		key = self.owner_key
		entry = self._valid_entry(self.get_backend().publish(fields, key))
		app_id = entry["id"]
		with self._lock:
			state = self._state
			if app_id not in state["my_app_ids"]:
				state["my_app_ids"].append(app_id)
			state["published_any"] = True
			author = str(entry.get("author") or "").strip()
			if author:
				state["author"] = author[:MAX_AUTHOR]
			state["installed"][app_id] = copy.deepcopy(entry)
			state["drafts"].pop(app_id, None)
			self._save_state_locked()
		return copy.deepcopy(entry)

	def update_app(self, app_id, fields):
		key = self.owner_key
		entry = self._valid_entry(self.get_backend().update(app_id, fields, key))
		with self._lock:
			state = self._state
			if app_id not in state["my_app_ids"]:
				state["my_app_ids"].append(app_id)
			state["published_any"] = True
			state["installed"][app_id] = copy.deepcopy(entry)
			state["drafts"].pop(app_id, None)
			self._save_state_locked()
		return copy.deepcopy(entry)

	def download(self, app_id):
		entry = self._valid_entry(self.get_backend().download(app_id))
		with self._lock:
			self._state["installed"][entry["id"]] = copy.deepcopy(entry)
			self._save_state_locked()
		return copy.deepcopy(entry)

	def rate(self, app_id, stars):
		key = self.owner_key
		entry = self._valid_entry(self.get_backend().rate(app_id, key, stars))
		with self._lock:
			self._state["ratings"][app_id] = int(stars)
			self._save_state_locked()
		return copy.deepcopy(entry)
