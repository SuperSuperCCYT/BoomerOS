"""Browser: a small, real web browser for BoomerOS.

It can open real http(s) pages with a background fetch, renders readable text
and clickable links, keeps history and an offline cache, and ships with a few
built-in ``boomer://`` pages that work without a network connection.
"""

import posixpath
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from ..terminal import (
	ACCENT, BLACK, BLUE, DARK, DIM, GREEN, MUTED, PANEL, PANEL_HI, RED, TEXT,
	WHITE, YELLOW, mix,
)
from . import fit, wrap_text, draw_scrollbar
from .async_base import AsyncApp
from ..webdom import BrowserSession, extract_script_sources, page_has_scripts

USER_AGENT = "BoomerOS/2.0.0"
MAX_BYTES = 500_000
MAX_BLOCKS = 400
MAX_SCRIPT_FILES = 12
MAX_SCRIPT_BYTES = 250_000
REQUEST_TIMEOUT = 8
_CONTROL_KINDS = {"input", "textarea", "select", "checkbox", "radio", "button"}
HOME_URL = "boomer://home"
NAV_BACK = (1, 4)
NAV_FORWARD = (5, 8)
NAV_RELOAD = (9, 12)
NAV_HOME = (13, 16)
ADDRESS_X = 17


def _collapse(text):
	return " ".join(str(text).split())


class PageParser(HTMLParser):
	"""Turn HTML into a flat list of readable blocks and links."""

	SKIP = {
		"script", "style", "noscript", "svg", "template", "iframe", "canvas",
		"object", "embed", "audio", "video",
	}
	BLOCKS = {
		"p", "div", "section", "article", "header", "footer", "main", "aside",
		"nav", "blockquote", "pre", "table", "tr", "ul", "ol", "dl", "dt", "dd",
		"figure", "figcaption", "form", "fieldset",
	}
	HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}

	def __init__(self, base_url):
		super().__init__(convert_charrefs=True)
		self.base_url = base_url
		self.title = ""
		self.blocks = []
		self.links = []
		self._skip = 0
		self._in_title = False
		self._title_parts = []
		self._buf = []
		self._kind = "p"
		self._href = None
		self._link_parts = []

	def _flush(self):
		text = _collapse("".join(self._buf))
		self._buf = []
		if text:
			self.blocks.append((self._kind, text, None))

	def _flush_link(self):
		href = self._href
		text = _collapse("".join(self._link_parts))
		self._href = None
		self._link_parts = []
		if href and text:
			self.blocks.append(("link", text, href))
			self.links.append((text, href))

	def handle_starttag(self, tag, attrs):
		tag = tag.lower()
		if tag in self.SKIP:
			self._skip += 1
			return
		if self._skip or self._in_title:
			return
		if tag == "title":
			self._in_title = True
			self._title_parts = []
			return
		if tag == "a":
			attrs = dict(attrs)
			href = (attrs.get("href") or "").strip()
			if href and not href.lower().startswith(("javascript:", "#", "mailto:")):
				self._flush()
				self._href = urllib.parse.urljoin(self.base_url, href)
				self._link_parts = []
			return
		if tag == "li":
			self._flush()
			self._kind = "li"
			return
		if tag in self.HEADINGS:
			self._flush()
			self._kind = "h" if tag in ("h1", "h2", "h3") else "p"
			return
		if tag in self.BLOCKS:
			self._flush()
			self._kind = "p"
			return
		if tag == "br":
			self._flush()

	def handle_endtag(self, tag):
		tag = tag.lower()
		if tag in self.SKIP:
			self._skip = max(0, self._skip - 1)
			return
		if self._skip:
			return
		if tag == "title":
			if self._in_title:
				self._in_title = False
				self.title = _collapse("".join(self._title_parts))
			return
		if self._in_title:
			return
		if tag == "a":
			if self._href is not None:
				self._flush_link()
			return
		if tag in self.BLOCKS or tag in self.HEADINGS or tag == "li":
			self._flush()
			if tag != "li":
				self._kind = "p"

	def handle_data(self, data):
		if self._skip:
			return
		if self._in_title:
			self._title_parts.append(data)
			return
		if self._href is not None:
			self._link_parts.append(data)
			return
		self._buf.append(data)

	def finish(self):
		try:
			self.close()
		except Exception:
			pass
		if self._in_title:
			self._in_title = False
			self.title = _collapse("".join(self._title_parts))
		if self._href is not None:
			self._flush_link()
		self._flush()
		if len(self.blocks) > MAX_BLOCKS:
			self.blocks = self.blocks[:MAX_BLOCKS]
		return self


def parse_html(html_text, base_url):
	parser = PageParser(base_url)
	try:
		parser.feed(str(html_text or ""))
	except Exception:
		pass
	parser.finish()
	blocks = list(parser.blocks)
	links = []
	for kind, text, href in blocks:
		if kind == "link" and href:
			links.append((text, href))
	title = parser.title or base_url
	if not blocks:
		blocks = [("p", "(This page has no readable text.)", None)]
	return {"url": base_url, "title": title, "blocks": blocks, "links": links}


def friendly_error(error):
	"""Map networking exceptions to short, friendly sentences."""
	cert_error = getattr(ssl, "SSLCertVerificationError", None)
	if isinstance(error, urllib.error.HTTPError):
		reason = (" " + str(error.reason)) if error.reason else ""
		return "The server answered with HTTP %s%s." % (error.code, reason)
	if isinstance(error, urllib.error.URLError):
		reason = error.reason
		if cert_error is not None and isinstance(reason, cert_error):
			return "Secure connection failed - the certificate could not be verified."
		if isinstance(reason, (socket.timeout, TimeoutError)):
			return "The site took too long to respond."
		if isinstance(reason, socket.gaierror):
			return "Could not find that site. Check the address."
		return "Network error: %s" % (reason,)
	if cert_error is not None and isinstance(error, cert_error):
		return "Secure connection failed - the certificate could not be verified."
	if isinstance(error, ssl.SSLError):
		return "Secure connection failed: %s" % (error,)
	if isinstance(error, (socket.timeout, TimeoutError)):
		return "The site took too long to respond."
	if isinstance(error, socket.gaierror):
		return "Could not find that site. Check the address."
	if isinstance(error, ValueError):
		return str(error)
	if isinstance(error, OSError):
		return "Network error: %s" % (error,)
	return str(error) or error.__class__.__name__


def _make_page(url, title, blocks):
	links = [(text, href) for kind, text, href in blocks if kind == "link" and href]
	return {"url": url, "title": title, "blocks": blocks, "links": links}


class BrowserApp(AsyncApp):
	app_id = "browser"
	title = "Browser"
	description = "Browse boomer:// pages and the web"
	default_size = (76, 22)
	min_size = (40, 12)
	icon = ["╭──", "│◉ ", "╰──"]
	color = BLUE

	def __init__(self, desktop):
		super().__init__(desktop)
		self.fetcher = None
		self.cache = {}
		self.history = []
		self.index = -1
		self.url = HOME_URL
		self.page = _make_page(HOME_URL, "New Tab", [])
		self.title = "New Tab"
		self.blocks = []
		self.links = []
		self.scroll = 0
		self.loading = False
		self.error = ""
		self.status = ""
		self.offline = False
		self.address_mode = False
		self.address_text = ""
		self.selected_link = None
		self._request_seq = 0
		self._load_url = None
		self._last_w = 60
		self._last_view_h = 10
		self._last_lines = []
		self._lines_stale = True
		self._hits = []
		self._ox = 0
		self._oy = 0
		self._session = None
		self._js_request_seq = 0
		self._storage = {}
		self.console_entries = []
		self.js_errors = []
		self.js_dialogs = []
		self.controls = []
		self.block_owners = []
		self._line_owners = []
		self._line_controls = []
		self._navigate(HOME_URL)

	@property
	def vfs(self):
		return self.desktop.vfs

	def window_title(self):
		name = self.title or (self.url or "New Tab")
		return "Browser - " + name

	def on_close(self):
		self._close_session()
		self._request_seq += 1
		self.loading = False
		super().on_close()

	# ---------- page scripts and DOM sessions ----------

	def _close_session(self):
		session = getattr(self, "_session", None)
		if session is not None:
			try:
				session.close()
			except Exception:
				pass
		self._session = None
		self._line_owners = []
		self._line_controls = []
		self._lines_stale = True

	def _sync_session(self):
		session = getattr(self, "_session", None)
		if session is not None and not session.closed and session.dirty:
			try:
				session.sync_to_browser()
			except Exception:
				pass
			return True
		return False

	def _next_js_request_id(self):
		self._js_request_seq += 1
		return self._js_request_seq

	def _storage_for(self, kind, origin):
		key = (str(kind), str(origin))
		store = self._storage.get(key)
		if store is None:
			store = {}
			self._storage[key] = store
		return store

	def _js_navigate(self, url, replace=False):
		if self._closed:
			return False
		normalized = self._normalize_url(url)
		if not normalized:
			self.status = "That doesn't look like a web address."
			return False
		if replace and 0 <= self.index < len(self.history):
			self.history[self.index] = normalized
			return self._navigate(normalized, push=False)
		return self._navigate(normalized, push=True)

	def _go_to_index(self, target):
		if target < 0 or target >= len(self.history):
			return False
		session = getattr(self, "_session", None)
		if session is not None and not session.closed and target in session.history_entries:
			if target == self.index:
				return True
			try:
				session.traverse_to(target)
			except Exception:
				return False
			self._sync_session()
			self._lines_stale = True
			return True
		self.index = target
		return self._navigate(self.history[target], push=False)

	# ---------- pages ----------

	def _prefs_username(self):
		prefs = getattr(self.desktop, "prefs", None)
		try:
			return prefs.username if prefs is not None else "guest"
		except Exception:
			return "guest"

	def _boomer_page(self, url):
		name = url[len("boomer://"):].strip("/").lower() or "home"
		if name == "home":
			user = self._prefs_username()
			blocks = [
				("h", "Welcome to BoomerOS Browser", None),
				("p", "Hello, %s! This browser opens real web pages and draws them as clean text you can read and click." % user, None),
				("h", "BoomerOS pages", None),
				("link", "About BoomerOS", "boomer://about"),
				("link", "Browser help", "boomer://help"),
				("link", "Bookmarks", "boomer://bookmarks"),
				("h", "Try the web", None),
				("p", "These links leave BoomerOS and fetch live pages with a background request.", None),
				("link", "Example.com", "https://example.com"),
				("link", "Python.org", "https://www.python.org"),
				("link", "Wikipedia - Operating system", "https://en.wikipedia.org/wiki/Operating_system"),
				("p", "Type any address with Ctrl+L, or press Ctrl+R to reload. Pages you visit are cached so you can still read them offline.", None),
			]
			return _make_page(url, "BoomerOS Browser", blocks)
		if name == "about":
			version = getattr(getattr(self.desktop, "settings", None), "version", "2.0")
			blocks = [
				("h", "About BoomerOS", None),
				("p", "BoomerOS %s is a complete little desktop operating system that lives inside your terminal. Everything is drawn with text and 256 colours." % version, None),
				("p", "It includes a file system, a text editor, Paint, a shell, a task manager and even an App Store where you can publish your own apps.", None),
				("link", "Back to home", "boomer://home"),
			]
			return _make_page(url, "About BoomerOS", blocks)
		if name == "help":
			blocks = [
				("h", "Browser help", None),
				("p", "Ctrl+L opens the address bar. Type a web address such as example.com and press Enter to go there.", None),
				("p", "B or Ctrl+Left goes back, F goes forward, R or Ctrl+R reloads the page and H jumps home. Tab cycles through links and Enter opens the selected link.", None),
				("p", "Use the mouse wheel, PgUp or PgDn to scroll. Click any link in the page to follow it. Esc stops a slow load.", None),
				("p", "Pages with JavaScript run in a built-in engine: click page controls or Tab/Enter to them, type in text fields (Enter submits a form), toggle checkboxes and change selects. Scripts can update the page, use timers, fetch/XHR, cookies and localStorage, and push same-page history entries that B and F traverse.", None),
				("p", "boomer://home, boomer://about, boomer://help and boomer://bookmarks are built in and always work offline.", None),
				("link", "BoomerOS home", "boomer://home"),
			]
			return _make_page(url, "Browser help", blocks)
		if name == "bookmarks":
			blocks = [
				("h", "Bookmarks", None),
				("p", "Saved places to start browsing.", None),
				("link", "BoomerOS home", "boomer://home"),
				("link", "About BoomerOS", "boomer://about"),
				("link", "Browser help", "boomer://help"),
				("link", "Example.com", "https://example.com"),
				("link", "Python.org", "https://www.python.org"),
				("link", "Wikipedia - Operating system", "https://en.wikipedia.org/wiki/Operating_system"),
			]
			return _make_page(url, "Bookmarks", blocks)
		blocks = [
			("h", "Page not found", None),
			("p", "There is no built-in BoomerOS page called %s." % posixpath.basename(name), None),
			("p", "Try boomer://home to see the pages that are installed.", None),
			("link", "Go to BoomerOS home", "boomer://home"),
		]
		return _make_page(url, "Page not found", blocks)

	def _error_page(self, url, error):
		blocks = [
			("h", "This page could not be loaded", None),
			("p", error, None),
			("p", "Check the address and your connection, then press R to try again.", None),
			("link", "Go to BoomerOS home", "boomer://home"),
		]
		return _make_page(url, "Cannot reach site", blocks)

	def _normalize_url(self, raw):
		text = str(raw or "").strip()
		if not text:
			return ""
		low = text.lower()
		if low.startswith("boomer://"):
			return "boomer://" + low[len("boomer://"):].strip("/")
		if low.startswith("boomer:"):
			return "boomer://" + low[len("boomer:"):].strip("/")
		if any(ch.isspace() for ch in text):
			return ""
		if low.startswith(("http://", "https://")):
			candidate = text
		elif low in ("home", "about", "help", "bookmarks"):
			return "boomer://" + low
		elif "." not in text:
			return ""
		else:
			candidate = "https://" + text
		parts = urllib.parse.urlsplit(candidate)
		if not parts.netloc:
			return ""
		return urllib.parse.urlunsplit((
			parts.scheme.lower(), parts.netloc.lower(), parts.path or "/",
			parts.query, parts.fragment,
		))

	def _apply_page(self, page):
		self._close_session()
		self.page = page
		self.title = page.get("title") or self.url
		self.blocks = list(page.get("blocks") or [])
		self.links = list(page.get("links") or [])
		self.controls = list(page.get("controls") or [])
		self.block_owners = list(page.get("block_owners") or [])
		self.selected_link = None
		self.scroll = 0
		self.offline = False
		self._lines_stale = True
		html_text = page.get("html")
		if html_text is not None:
			scripts = page.get("scripts") or {}
			base_url = page.get("final_url") or page.get("url") or self.url
			try:
				session = BrowserSession(self, html_text, base_url, scripts)
			except Exception as error:
				self.js_error("Could not start page scripts: %s" % error)
				return
			self._session = session
			try:
				session.start()
			except Exception as error:
				self.js_error("Page script failed: %s" % error)
			if self._session is session and not session.closed:
				try:
					session.sync_to_browser()
				except Exception:
					pass
				self._lines_stale = True

	def js_error(self, text):
		text = str(text)
		self.js_errors.append(text)
		if len(self.js_errors) > 50:
			del self.js_errors[:-50]
		self.status = "JS: " + text[:180]

	def _navigate(self, raw_url, push=True, reload=False):
		url = self._normalize_url(raw_url)
		if not url:
			self.status = "That doesn't look like a web address."
			return False
		if push:
			if self.index < 0 or self.index >= len(self.history) or self.history[self.index] != url:
				self.history = self.history[: self.index + 1]
				self.history.append(url)
				self.index = len(self.history) - 1
		self._close_session()
		self.url = url
		self.selected_link = None
		self.scroll = 0
		self.error = ""
		self.status = ""
		self.offline = False
		if url.startswith("boomer://"):
			self._request_seq += 1
			self.loading = False
			self._load_url = None
			self._apply_page(self._boomer_page(url))
			return True
		if not reload and url in self.cache:
			self._request_seq += 1
			self.loading = False
			self._load_url = None
			self._apply_page(self.cache[url])
			return True
		self._request_seq += 1
		seq = self._request_seq
		self.loading = True
		self._load_url = url
		self._spawn(self._worker_fetch, seq, url)
		return True

	def _go_back(self):
		if self.index <= 0:
			self.status = "No earlier page in history."
			return False
		target = self.index - 1
		session = getattr(self, "_session", None)
		if session is not None and not session.closed and target in session.history_entries:
			try:
				if session.traverse_to(target):
					self._sync_session()
					self.selected_link = None
					self._lines_stale = True
					return True
			except Exception:
				pass
		self.index = target
		return self._navigate(self.history[target], push=False)

	def _go_forward(self):
		if self.index + 1 >= len(self.history):
			self.status = "No newer page in history."
			return False
		target = self.index + 1
		session = getattr(self, "_session", None)
		if session is not None and not session.closed and target in session.history_entries:
			try:
				if session.traverse_to(target):
					self._sync_session()
					self.selected_link = None
					self._lines_stale = True
					return True
			except Exception:
				pass
		self.index = target
		return self._navigate(self.history[target], push=False)

	def _reload(self):
		if not self.url:
			return False
		if self.url.startswith("boomer://"):
			return self._navigate(self.url, push=False, reload=True)
		return self._navigate(self.url, push=False, reload=True)

	def _home(self):
		return self._navigate(HOME_URL)

	def _stop_loading(self):
		if not self.loading:
			return False
		self._request_seq += 1
		self.loading = False
		self._load_url = None
		self.status = "Loading stopped."
		return True

	# ---------- worker ----------

	def _fetch(self, url):
		if callable(self.fetcher):
			return self.fetcher(url)
		return self._http_get(url)

	def _http_get(self, url):
		safe_url = urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%~")
		request = urllib.request.Request(safe_url, headers={
			"User-Agent": USER_AGENT,
			"Accept": "text/html,application/xhtml+xml,text/plain;q=0.8,*/*;q=0.5",
		})
		with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
			headers = getattr(response, "headers", None)
			content_type = headers.get_content_type() if headers is not None else ""
			if content_type and not (content_type.startswith("text/") or content_type in ("application/xhtml+xml", "application/xml")):
				raise ValueError("This address is not a web page (%s)." % content_type)
			raw = response.read(MAX_BYTES + 1)
			if len(raw) > MAX_BYTES:
				raw = raw[:MAX_BYTES]
			charset = (headers.get_content_charset() if headers is not None else None) or "utf-8"
			try:
				text = raw.decode(charset, "replace")
			except LookupError:
				text = raw.decode("utf-8", "replace")
			final_url = response.geturl() or url
			return text, final_url

	def _worker_fetch(self, seq, url):
		try:
			result = self._fetch(url)
			if isinstance(result, tuple) and len(result) == 2:
				html_text, final_url = result
			else:
				html_text, final_url = result, url
			page = parse_html(html_text, final_url or url)
			page["url"] = url
			page["final_url"] = final_url or url
			if page_has_scripts(html_text):
				page["html"] = str(html_text or "")
				try:
					page["scripts"] = self._prefetch_scripts(html_text, final_url or url)
				except Exception:
					page["scripts"] = {}
			self._post("fetched", seq, url, page, "")
		except Exception as error:
			self._post("fetched", seq, url, None, friendly_error(error))

	def _http_get_resource(self, url):
		safe_url = urllib.parse.quote(url, safe=":/?#[]@!$&'()*+,;=%~")
		request = urllib.request.Request(safe_url, headers={
			"User-Agent": USER_AGENT,
			"Accept": "*/*",
		})
		with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
			headers = getattr(response, "headers", None)
			raw = response.read(MAX_SCRIPT_BYTES + 1)
			if len(raw) > MAX_SCRIPT_BYTES:
				raw = raw[:MAX_SCRIPT_BYTES]
			charset = (headers.get_content_charset() if headers is not None else None) or "utf-8"
			try:
				text = raw.decode(charset, "replace")
			except LookupError:
				text = raw.decode("utf-8", "replace")
			return text, response.geturl() or url

	def _prefetch_scripts(self, html_text, base_url):
		scripts = {}
		try:
			sources = extract_script_sources(html_text, base_url)
		except Exception:
			sources = []
		total = 0
		for source in sources:
			if len(scripts) >= MAX_SCRIPT_FILES:
				break
			try:
				text, _final_url = self._http_get_resource(source)
			except Exception:
				continue
			text = str(text or "")
			if len(text) > MAX_SCRIPT_BYTES:
				text = text[:MAX_SCRIPT_BYTES]
			if total + len(text) > MAX_SCRIPT_BYTES * 2:
				break
			scripts[source] = text
			total += len(text)
		return scripts

	def _http_fetch_result(self, url, method="GET", headers=None, body=None):
		safe_url = urllib.parse.quote(str(url), safe=":/?#[]@!$&'()*+,;=%~")
		method = str(method or "GET").upper()
		req_headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
		if isinstance(headers, dict):
			for key, value in headers.items():
				if key is None:
					continue
				name = str(key)
				if name.lower() in ("connection", "content-length", "host"):
					continue
				req_headers[name] = str(value)
		data = None
		if body is not None and method not in ("GET", "HEAD"):
			if isinstance(body, bytes):
				data = body
			else:
				data = str(body).encode("utf-8", "replace")
		if data is not None and not any(key.lower() == "content-type" for key in req_headers):
			req_headers["Content-Type"] = "text/plain;charset=UTF-8"
		request = urllib.request.Request(safe_url, data=data, headers=req_headers, method=method)
		try:
			response = urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT)
		except urllib.error.HTTPError as error:
			response = error
		try:
			status = int(getattr(response, "status", None) or getattr(response, "code", 200) or 200)
			reason = getattr(response, "reason", "") or ""
			resp_headers = getattr(response, "headers", None)
			header_map = {}
			charset = None
			if resp_headers is not None:
				try:
					charset = resp_headers.get_content_charset()
				except Exception:
					charset = None
				try:
					items = resp_headers.items()
				except Exception:
					items = []
				for key, value in items:
					name = str(key).lower()
					value = str(value)
					header_map[name] = (header_map[name] + ", " + value) if name in header_map else value
			raw = response.read(MAX_BYTES + 1)
			if len(raw) > MAX_BYTES:
				raw = raw[:MAX_BYTES]
			if not charset:
				match = re.search(r"charset=([^\s;]+)", header_map.get("content-type", ""), re.I)
				if match:
					charset = match.group(1).strip("\"'")
			try:
				text = raw.decode(charset or "utf-8", "replace")
			except LookupError:
				text = raw.decode("utf-8", "replace")
			final_url = None
			try:
				if hasattr(response, "geturl"):
					final_url = response.geturl()
			except Exception:
				final_url = None
			if not final_url:
				final_url = getattr(response, "url", None) or url
			return {
				"status": status,
				"status_text": str(reason),
				"headers": header_map,
				"body": text,
				"url": final_url,
			}
		finally:
			try:
				response.close()
			except Exception:
				pass

	def _perform_fetch_request(self, url, method="GET", headers=None, body=None):
		"""Synchronous transport hook used by synchronous XMLHttpRequest."""
		if str(url or "").lower().startswith("boomer://"):
			session = getattr(self, "_session", None)
			if session is not None and not session.closed:
				try:
					result = session._boomer_fetch_result(url)
				except Exception:
					result = None
				if result is not None:
					return result
		return self._http_fetch_result(url, method, headers, body)

	def _worker_js_fetch(self, req_id, url, method="GET", headers=None, body=None):
		try:
			result = self._http_fetch_result(url, method, headers, body)
			self._post("js_fetch_done", req_id, result, "")
		except Exception as error:
			self._post("js_fetch_done", req_id, None, friendly_error(error))

	def _worker_js_script(self, req_id, url):
		try:
			text, _final_url = self._http_get_resource(url)
			self._post("js_script_done", req_id, text, "")
		except Exception as error:
			self._post("js_script_done", req_id, "", friendly_error(error))

	def _handle_message(self, kind, args):
		if kind == "fetched":
			seq, url, page, error = args[0], args[1], args[2], args[3]
			if seq != self._request_seq:
				return
			self.loading = False
			self._load_url = None
			if error:
				self.error = error
				self.status = ""
				cached = self.cache.get(url)
				if cached is not None:
					self._apply_page(cached)
					self.offline = True
				else:
					self._apply_page(self._error_page(url, error))
					self.offline = False
				return
			if page is None:
				return
			self.error = ""
			self.status = ""
			self.cache[url] = page
			final_url = page.get("final_url")
			if final_url and final_url != url:
				canonical = dict(page)
				canonical["url"] = final_url
				canonical["final_url"] = final_url
				self.cache[final_url] = canonical
			self._apply_page(page)
		elif kind == "js_fetch_done":
			if len(args) >= 3:
				req_id, result, error = args[0], args[1], args[2]
			else:
				req_id, result, error = (args + (None, None, ""))[:3]
			session = getattr(self, "_session", None)
			if session is not None and not session.closed:
				info = session.pending_requests.get(req_id)
				if info is not None:
					if info.get("kind") == "xhr":
						session.complete_xhr(req_id, result, error)
					elif info.get("kind") == "fetch":
						session.complete_fetch(req_id, result, error)
				if self._session is session and not session.closed:
					self._sync_session()
		elif kind == "js_script_done":
			if len(args) >= 3:
				req_id, text, error = args[0], args[1], args[2]
			else:
				req_id, text, error = (args + (None, "", ""))[:3]
			session = getattr(self, "_session", None)
			if session is not None and not session.closed:
				session.complete_script(req_id, text, error)
				if self._session is session and not session.closed:
					self._sync_session()
		elif kind == "worker_error":
			self.loading = False
			self._load_url = None
			self.error = friendly_error(args[0] if args else RuntimeError("Worker failed."))

	def tick(self):
		changed = self._drain()
		session = getattr(self, "_session", None)
		if session is not None and not session.closed:
			try:
				if session.pump():
					changed = True
			except Exception:
				pass
			if self._session is session and not session.closed and session.dirty:
				try:
					if session.sync_to_browser():
						changed = True
				except Exception:
					pass
		return bool(changed) or self.loading

	def tick_interval(self):
		interval = super().tick_interval()
		if interval is not None:
			return interval
		if self.loading:
			return 0.05
		session = getattr(self, "_session", None)
		if session is not None and not session.closed:
			try:
				if session.has_pending_work():
					delay = session.next_timer_delay()
					if delay is None or delay > 0.05 or delay <= 0:
						return 0.05
					return max(0.01, min(0.05, delay))
			except Exception:
				pass
		return None

	# ---------- address bar ----------

	def _begin_address(self):
		self.address_mode = True
		self.address_text = ""
		self.status = ""

	def _cancel_address(self):
		self.address_mode = False
		self.address_text = ""

	def _submit_address(self):
		text = self.address_text.strip()
		self.address_mode = False
		self.address_text = ""
		if not text:
			return False
		return self._navigate(text)

	# ---------- scrolling and links ----------

	def _refresh_lines(self, w=None, view_h=None):
		if w is not None:
			self._last_w = max(12, w)
		if view_h is not None:
			self._last_view_h = max(1, view_h)
		self._sync_session()
		content_w = max(8, self._last_w - 3)
		lines = []
		line_owners = []
		line_controls = []
		link_index = 0
		blocks = self.blocks
		owners = self.block_owners if len(self.block_owners) == len(blocks) else []
		session = getattr(self, "_session", None)
		if session is not None and session.closed:
			session = None
		for block_index, (kind, text, href) in enumerate(blocks):
			owner = owners[block_index] if owners else None
			if kind in _CONTROL_KINDS:
				control_index = href if isinstance(href, int) else None
				display = text
				if session is not None and control_index is not None and 0 <= control_index < len(session.controls):
					try:
						display = session.control_line_text(session.controls[control_index])
					except Exception:
						display = text
				parts = wrap_text(display, max(4, content_w - 2)) or [""]
				for part in parts:
					lines.append((part, "control", None))
					line_owners.append(owner)
					line_controls.append(control_index)
				lines.append(("", "gap", None))
				line_owners.append(None)
				line_controls.append(None)
			elif kind == "link" and href:
				for i, part in enumerate(wrap_text(text, max(4, content_w - 2))):
					prefix = "→ " if i == 0 else "  "
					lines.append((prefix + part, "link", link_index))
					line_owners.append(owner)
					line_controls.append(None)
				link_index += 1
			elif kind == "h":
				for i, part in enumerate(wrap_text(text, max(4, content_w - 2))):
					prefix = "▌ " if i == 0 else "  "
					lines.append((prefix + part, "h", None))
					line_owners.append(owner)
					line_controls.append(None)
				lines.append(("", "gap", None))
				line_owners.append(None)
				line_controls.append(None)
			elif kind == "li":
				for i, part in enumerate(wrap_text(text, max(4, content_w - 4))):
					prefix = "  • " if i == 0 else "    "
					lines.append((prefix + part, "li", None))
					line_owners.append(owner)
					line_controls.append(None)
			else:
				for part in wrap_text(text, content_w):
					lines.append((part, "p", None))
					line_owners.append(owner)
					line_controls.append(None)
				lines.append(("", "gap", None))
				line_owners.append(None)
				line_controls.append(None)
		while lines and lines[-1][1] == "gap":
			lines.pop()
			line_owners.pop()
			line_controls.pop()
		self._last_lines = lines
		self._line_owners = line_owners
		self._line_controls = line_controls
		self._lines_stale = False
		self._clamp_scroll()
		return lines

	def _ensure_lines(self):
		if self._lines_stale or not self._last_lines:
			self._refresh_lines(self._last_w, self._last_view_h)
		return self._last_lines

	def _max_scroll(self):
		return max(0, len(self._last_lines) - self._last_view_h)

	def _clamp_scroll(self):
		self.scroll = max(0, min(self.scroll, self._max_scroll()))

	def _scroll_by(self, delta):
		self._ensure_lines()
		before = self.scroll
		self.scroll += delta
		self._clamp_scroll()
		return self.scroll != before

	def _cycle_link(self):
		if not self.links:
			self.status = "No links on this page."
			return False
		if self.selected_link is None:
			self.selected_link = 0
		else:
			self.selected_link = (self.selected_link + 1) % len(self.links)
		text = self.links[self.selected_link][0]
		self.status = "Link: %s  (Enter opens it)" % text
		self._ensure_lines()
		target = None
		for number, (_line, style, link_idx) in enumerate(self._last_lines):
			if style == "link" and link_idx == self.selected_link:
				target = number
				break
		if target is not None:
			if target < self.scroll:
				self.scroll = target
			elif target >= self.scroll + self._last_view_h:
				self.scroll = target - self._last_view_h + 1
			self._clamp_scroll()
		return True

	def _open_selected_link(self):
		if self.selected_link is None or not (0 <= self.selected_link < len(self.links)):
			self.status = "Press Tab to pick a link first."
			return False
		return self._navigate(self.links[self.selected_link][1])

	def _click_line(self, line_number):
		lines = self._ensure_lines()
		if not (0 <= line_number < len(lines)):
			return False
		text, style, link_idx = lines[line_number]
		if style == "link" and link_idx is not None and 0 <= link_idx < len(self.links):
			self.selected_link = link_idx
			return self._navigate(self.links[link_idx][1])
		return False

	# ---------- input ----------

	def handle_key(self, key):
		self._drain()
		name = key.name
		if self.address_mode:
			if name == "char":
				if len(self.address_text) < 240 and key.char.isprintable():
					self.address_text += key.char
			elif name == "backspace":
				self.address_text = self.address_text[:-1]
			elif name == "ctrl+u":
				self.address_text = ""
			elif name == "enter":
				self._submit_address()
			elif name == "esc":
				self._cancel_address()
			return None
		if name == "ctrl+l":
			self._begin_address()
			return None
		if name in ("ctrl+r", "f5"):
			self._reload()
			return None
		session = getattr(self, "_session", None)
		if session is not None and not session.closed:
			try:
				handled = session.handle_key(key)
			except Exception:
				handled = False
			navigated = getattr(self, "_session", None) is not session
			if not navigated and not session.closed:
				if session.dirty:
					self._sync_session()
				self._lines_stale = True
			if handled or navigated:
				return None
		if name == "esc":
			if not self._stop_loading():
				if self.error:
					self.error = ""
				elif self.status:
					self.status = ""
		elif name == "char":
			ch = key.char.lower()
			if ch == "b":
				self._go_back()
			elif ch == "f":
				self._go_forward()
			elif ch == "r":
				self._reload()
			elif ch == "h":
				self._home()
		elif name == "tab":
			self._cycle_link()
		elif name == "enter":
			self._open_selected_link()
		elif name in ("up", "down", "pgup", "pgdn", "home", "end"):
			page = max(1, self._last_view_h - 2)
			if name == "up":
				self._scroll_by(-1)
			elif name == "down":
				self._scroll_by(1)
			elif name == "pgup":
				self._scroll_by(-page)
			elif name == "pgdn":
				self._scroll_by(page)
			elif name == "home":
				self._ensure_lines()
				self.scroll = 0
			elif name == "end":
				self._ensure_lines()
				self.scroll = self._max_scroll()
		return None

	def _content_line_at(self, y):
		view_h = max(1, self._last_h - 3) if hasattr(self, "_last_h") else self._last_view_h
		if 2 <= y < 2 + view_h:
			return self.scroll + (y - 2)
		return None

	def _click_target_at(self, y):
		line_no = self._content_line_at(y)
		if line_no is None:
			return None
		self._ensure_lines()
		owners = getattr(self, "_line_owners", [])
		controls = getattr(self, "_line_controls", [])
		owner = owners[line_no] if 0 <= line_no < len(owners) else None
		control_index = controls[line_no] if 0 <= line_no < len(controls) else None
		session = getattr(self, "_session", None)
		if session is not None and not session.closed and control_index is not None:
			if 0 <= control_index < len(session.controls):
				element = session.controls[control_index].get("element")
				if element is not None:
					return element
		return owner

	def _dispatch_wheel(self, session, mouse, x, y):
		target = self._click_target_at(y)
		if target is None:
			target = session.document.get_body() or session.document
		event = session.create_event("wheelevent", "wheel")
		delta = 0
		if mouse.button == "up":
			delta = -120
		elif mouse.button == "down":
			delta = 120
		event.props.update({
			"bubbles": True, "cancelable": True, "composed": True,
			"deltaX": 0, "deltaY": delta, "deltaZ": 0, "deltaMode": 0,
			"clientX": int(x) * 8, "clientY": max(0, int(y)) * 16,
			"screenX": int(x) * 8, "screenY": max(0, int(y)) * 16,
			"button": 0, "buttons": 0, "ctrlKey": False, "shiftKey": False,
			"altKey": False, "metaKey": False, "view": session.rt.global_object,
		})
		session.dispatch_event(target, event, trusted=True)
		if getattr(self, "_session", None) is session and not session.closed:
			if session.dirty:
				self._sync_session()
			self._lines_stale = True
		return bool(event.props.get("defaultPrevented"))

	def handle_mouse(self, mouse, x, y, w, h):
		self._drain()
		if mouse.kind == "wheel":
			session = getattr(self, "_session", None)
			if session is not None and not session.closed:
				try:
					if self._dispatch_wheel(session, mouse, x, y):
						return True
				except Exception:
					pass
			if mouse.button == "up":
				return self._scroll_by(-3)
			if mouse.button == "down":
				return self._scroll_by(3)
			return False
		if mouse.kind != "press" or mouse.button != "left":
			return False
		if y == 0:
			if NAV_BACK[0] <= x < NAV_BACK[1]:
				self._go_back()
				return True
			if NAV_FORWARD[0] <= x < NAV_FORWARD[1]:
				self._go_forward()
				return True
			if NAV_RELOAD[0] <= x < NAV_RELOAD[1]:
				self._reload()
				return True
			if NAV_HOME[0] <= x < NAV_HOME[1]:
				self._home()
				return True
			if x >= ADDRESS_X:
				self._begin_address()
				return True
			return False
		line_no = self._content_line_at(y)
		if line_no is not None:
			session = getattr(self, "_session", None)
			if session is not None and not session.closed:
				target = self._click_target_at(y)
				if target is None:
					target = session.document.get_body() or session.document
				session.mouse_activate(target, x, y)
				if getattr(self, "_session", None) is session and not session.closed:
					if session.dirty:
						self._sync_session()
					self._lines_stale = True
				return True
			self._ensure_lines()
			return self._click_line(line_no)
		return False

	# ---------- rendering ----------

	def render(self, canvas, x, y, w, h, active):
		self._drain()
		self._ox, self._oy = x, y
		self._last_w = max(12, w)
		self._last_h = h
		canvas.fill(x, y, w, h, " ", fg=TEXT, bg=DARK)
		if w < 24 or h < 6:
			return
		accent = BLUE if active else MUTED
		# Row 0: navigation buttons and address bar.
		bar_y = y
		canvas.fill(x, bar_y, w, 1, " ", bg=PANEL_HI)
		can_back = self.index > 0
		can_forward = self.index + 1 < len(self.history)
		buttons = (
			("[<]", NAV_BACK, TEXT if can_back else DIM),
			("[>]", NAV_FORWARD, TEXT if can_forward else DIM),
			("[R]", NAV_RELOAD, accent),
			("[H]", NAV_HOME, TEXT),
		)
		for label, (bx0, _bx1), fg in buttons:
			canvas.text(x + bx0, bar_y, label, fg=fg, bg=PANEL_HI, bold=True)
		addr_x = x + ADDRESS_X
		addr_room = max(1, x + w - 1 - addr_x)
		if addr_room > 2:
			if self.address_mode:
				canvas.fill(addr_x, bar_y, x + w - 1 - addr_x, 1, " ", bg=DARK)
				prefix = "Address: " if addr_room > 18 else ""
				shown = self.address_text
				room = max(1, addr_room - len(prefix) - 1)
				if len(shown) > room:
					shown = shown[-room:]
				canvas.text(addr_x, bar_y, prefix, fg=ACCENT, bg=DARK, bold=True)
				canvas.text(addr_x + len(prefix), bar_y, shown + "█", fg=WHITE, bg=DARK, bold=True)
			else:
				prefix = "Address: " if addr_room > 18 else ""
				url_text = self.url or ""
				room = max(1, addr_room - len(prefix))
				if len(url_text) > room:
					url_text = url_text[: max(1, room - 1)] + "…"
				canvas.text(addr_x, bar_y, prefix, fg=MUTED, bg=PANEL_HI)
				canvas.text(addr_x + len(prefix), bar_y, url_text, fg=TEXT, bg=PANEL_HI)

		# Row 1: page title or loading indicator.
		title_y = y + 1
		canvas.fill(x, title_y, w, 1, " ", bg=PANEL)
		if self.loading:
			loading_text = "Loading %s..." % (self._load_url or self.url)
			canvas.text(x + 1, title_y, fit("%s %s" % (self.spinner(), loading_text), w - 2),
				fg=YELLOW, bg=PANEL, bold=True)
		else:
			marker = "◆ " if not self.offline else "◇ "
			title_text = self.title or self.url
			if self.offline:
				title_text = "Offline copy - " + title_text
			canvas.text(x + 1, title_y, fit(marker + title_text, w - 2),
				fg=accent if not self.offline else YELLOW, bg=PANEL, bold=True)

		# Content area.
		top = y + 2
		footer_y = y + h - 1
		view_h = max(1, footer_y - top)
		lines = self._refresh_lines(w, view_h)
		for row in range(view_h):
			number = self.scroll + row
			if number >= len(lines):
				break
			text, style, link_idx = lines[number]
			ty = top + row
			if style == "gap":
				continue
			if style == "link":
				selected = link_idx is not None and link_idx == self.selected_link
				bg = BLUE if selected else DARK
				fg = BLACK if selected else (BLUE if active else mix(DARK, BLUE, 0.7))
				canvas.fill(x + 1, ty, max(0, w - 2), 1, " ", bg=bg)
				canvas.text(x + 1, ty, fit(text, w - 3), fg=fg, bg=bg, bold=True)
			elif style == "h":
				canvas.text(x + 1, ty, fit(text, w - 3), fg=WHITE, bg=DARK, bold=True)
			elif style == "li":
				canvas.text(x + 1, ty, fit(text, w - 3), fg=TEXT, bg=DARK)
			elif style == "control":
				focused = False
				session = getattr(self, "_session", None)
				control_idx = self._line_controls[number] if number < len(self._line_controls) else None
				if session is not None and not session.closed and control_idx is not None:
					if 0 <= control_idx < len(session.controls):
						element = session.controls[control_idx].get("element")
						focused = element is not None and element is session.active_element
				bg = PANEL_HI if focused else DARK
				fg = WHITE if focused else TEXT
				if focused:
					canvas.fill(x + 1, ty, max(0, w - 2), 1, " ", bg=bg)
				canvas.text(x + 1, ty, fit(text, w - 3), fg=fg, bg=bg, bold=focused)
			else:
				canvas.text(x + 1, ty, fit(text, w - 3), fg=TEXT, bg=DARK)
		if len(lines) > view_h:
			draw_scrollbar(canvas, x + w - 1, top, view_h, len(lines), view_h, self.scroll,
				mix(DARK, accent, 0.6), DARK)

		# Footer: prompts, errors, status or shortcut hint.
		canvas.fill(x, footer_y, w, 1, " ", bg=PANEL)
		if self.address_mode:
			hint = "Type an address and press Enter   Esc Cancel"
			canvas.text(x + 1, footer_y, fit(hint, w - 2), fg=MUTED, bg=PANEL)
		elif self.error:
			canvas.text(x + 1, footer_y, fit("! " + self.error, w - 2), fg=RED, bg=PANEL)
		elif self.status:
			canvas.text(x + 1, footer_y, fit(self.status, w - 2), fg=GREEN, bg=PANEL)
		else:
			hint = "Ctrl+L Address  B Back  F Forward  R Reload  H Home  Tab Links"
			canvas.text(x + 1, footer_y, fit(hint, w - 2), fg=DIM, bg=PANEL)
