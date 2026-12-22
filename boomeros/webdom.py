"""Self-contained DOM, events, forms and browser APIs for the BoomerOS Browser.

The module builds a small HTML DOM, implements CSS selectors, events, form
controls, storage, history/location, fetch/XHR and rendering hooks on top of
:mod:`boomeros.jsengine`.  Everything here is pure Python's standard library so
the browser can run page scripts without external runtimes.
"""

import json
import math
import re
import time
import urllib.error
import urllib.parse
from html.parser import HTMLParser

from .jsengine import (
	HOLE, JSArray, JSBudgetError, JSErrorObject, JSFunction, JSNative, JSObject,
	JSPromise, Runtime, ThrowSignal, UNDEFINED, _native, is_callable, is_number,
	is_object, js_number_to_string, strict_equal, to_boolean, to_key, to_number,
	to_string,
)

_UNSET = object()
_VOID_TAGS = {
	"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
	"param", "source", "track", "wbr",
}
_BLOCK_TAGS = {
	"address", "article", "aside", "blockquote", "body", "details", "dialog",
	"dd", "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer",
	"form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hgroup", "hr",
	"html", "legend", "li", "main", "menu", "nav", "ol", "p", "pre", "section",
	"summary", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
}
_SKIP_TAGS = {
	"script", "style", "head", "noscript", "template", "svg", "canvas",
	"iframe", "object", "embed", "audio", "video", "meta", "link", "base",
	"title",
}
_HEAD_TAGS = {"title", "meta", "link", "style", "base"}
_FORM_CONTROL_TAGS = {"button", "input", "select", "textarea", "option", "optgroup", "fieldset", "output"}
_FOCUSABLE_TAGS = {"a", "button", "input", "select", "textarea", "summary", "area"}
_TEXT_INPUT_TYPES = {
	"", "text", "password", "email", "number", "search", "tel", "url", "date",
	"time", "datetime-local", "month", "week", "color", "range",
}


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------

def _arg(args, index, default=UNDEFINED):
	return args[index] if index < len(args) else default


def _collapse(text):
	return " ".join(str(text or "").split())


def _js_str(ctx, value, default=""):
	if value is UNDEFINED:
		return default
	return to_string(ctx, value)


def _resolve_url(base, href):
	try:
		return urllib.parse.urljoin(str(base or ""), str(href or ""))
	except Exception:
		return str(href or "")


def _url_parts(url):
	try:
		return urllib.parse.urlsplit(str(url or ""))
	except Exception:
		return urllib.parse.urlsplit("")


def _url_origin(url):
	parts = _url_parts(url)
	if parts.scheme and parts.netloc:
		return "%s://%s" % (parts.scheme, parts.netloc)
	return parts.scheme + ":" if parts.scheme else ""


def _html_escape(text):
	return (str(text).replace("&", "&amp;").replace("<", "&lt;")
		.replace(">", "&gt;").replace('"', "&quot;"))


def _kw_to_css(name):
	return re.sub(r"([A-Z])", lambda m: "-" + m.group(1).lower(), str(name))


def _css_to_kw(name):
	return re.sub(r"-([a-z])", lambda m: m.group(1).upper(), str(name).lower())


def _is_element(node):
	return isinstance(node, DOMElement)


def _prev_element(node):
	parent = getattr(node, "parent", None)
	if parent is None:
		return None
	try:
		index = parent.children.index(node)
	except ValueError:
		return None
	for item in reversed(parent.children[:index]):
		if isinstance(item, DOMElement):
			return item
	return None


def _next_element(node):
	parent = getattr(node, "parent", None)
	if parent is None:
		return None
	try:
		index = parent.children.index(node)
	except ValueError:
		return None
	for item in parent.children[index + 1:]:
		if isinstance(item, DOMElement):
			return item
	return None


def _element_children(node):
	return [item for item in getattr(node, "children", []) if isinstance(item, DOMElement)]


def _iter_elements(root):
	if isinstance(root, DOMDocument):
		stack = list(reversed(root.children))
	elif isinstance(root, DOMElement):
		stack = [root]
	else:
		stack = list(reversed(getattr(root, "children", [])))
	while stack:
		node = stack.pop()
		if isinstance(node, DOMElement):
			yield node
			stack.extend(reversed(node.children))
		elif isinstance(node, DOMDocumentFragment):
			stack.extend(reversed(node.children))


def _iter_descendant_elements(root):
	if isinstance(root, DOMElement):
		base = list(root.children)
	elif isinstance(root, (DOMDocument, DOMDocumentFragment)):
		base = list(root.children)
	else:
		base = []
	stack = list(reversed(base))
	while stack:
		node = stack.pop()
		if isinstance(node, DOMElement):
			yield node
			stack.extend(reversed(node.children))
		elif isinstance(node, DOMDocumentFragment):
			stack.extend(reversed(node.children))


def _serialize_node(node):
	if isinstance(node, DOMText):
		if isinstance(node.parent, DOMElement) and node.parent.tag in ("script", "style"):
			return node.data
		return _html_escape(node.data)
	if isinstance(node, DOMComment):
		return "<!--" + node.data + "-->"
	if isinstance(node, DOMElement):
		parts = ["<", node.tag]
		for name, value in node.attrs.items():
			if value == "":
				parts.append(" %s=\"\"" % name)
			else:
				parts.append(' %s="%s"' % (name, _html_escape(value)))
		parts.append(">")
		if node.tag in _VOID_TAGS:
			return "".join(parts)
		for child in node.children:
			parts.append(_serialize_node(child))
		parts.append("</%s>" % node.tag)
		return "".join(parts)
	if isinstance(node, (DOMDocument, DOMDocumentFragment)):
		return "".join(_serialize_node(child) for child in node.children)
	return ""


# ---------------------------------------------------------------------------
# CSS selectors
# ---------------------------------------------------------------------------

class SelectorError(Exception):
	pass


def _split_top(text, sep=","):
	parts = []
	depth = 0
	quote = None
	start = 0
	i = 0
	while i < len(text):
		ch = text[i]
		if quote:
			if ch == "\\":
				i += 2
				continue
			if ch == quote:
				quote = None
		elif ch in "\"'":
			quote = ch
		elif ch in "[(":
			depth += 1
		elif ch in "])":
			depth = max(0, depth - 1)
		elif ch == sep and depth == 0:
			parts.append(text[start:i])
			start = i + 1
		i += 1
	parts.append(text[start:])
	return [part.strip() for part in parts if part.strip()]


def _css_unescape(text):
	return re.sub(r"\\(.)", r"\1", str(text or ""))


def _read_ident(text, i, extra=""):
	start = i
	while i < len(text):
		ch = text[i]
		if ch == "\\" and i + 1 < len(text):
			i += 2
			continue
		if ch.isalnum() or ch in "_-" or ch in extra or ord(ch) > 127:
			i += 1
			continue
		break
	if i == start:
		raise SelectorError("Expected identifier in selector")
	return _css_unescape(text[start:i]), i


def _bracket_end(text, i, open_ch, close_ch):
	depth = 0
	quote = None
	start = i
	while i < len(text):
		ch = text[i]
		if quote:
			if ch == "\\":
				i += 2
				continue
			if ch == quote:
				quote = None
		elif ch in "\"'":
			quote = ch
		elif ch == open_ch:
			depth += 1
		elif ch == close_ch:
			depth -= 1
			if depth == 0:
				return text[start + 1:i], i + 1
		i += 1
	raise SelectorError("Unclosed bracket in selector")


_ATTR_RE = re.compile(
	r"""^\s*([^\s~|^$*=\]]+)\s*(?:(~=|\|=|\^=|\$=|\*=|=)\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)'|([^\s\]]+))\s*([iIsS])?)?\s*$""",
	re.S,
)


def _parse_compound(text):
	comp = {
		"tag": None, "ids": [], "classes": [], "attrs": [], "pseudos": [],
		"never": False,
	}
	i = 0
	length = len(text)
	if not text:
		raise SelectorError("Empty selector")
	while i < length:
		ch = text[i]
		if ch == "*":
			comp["tag"] = "*"
			i += 1
		elif ch == "#":
			name, i = _read_ident(text, i + 1)
			comp["ids"].append(name)
		elif ch == ".":
			name, i = _read_ident(text, i + 1)
			comp["classes"].append(name)
		elif ch == "[":
			inner, i = _bracket_end(text, i, "[", "]")
			match = _ATTR_RE.match(inner)
			if not match:
				raise SelectorError("Invalid attribute selector")
			name = match.group(1).lower()
			op = match.group(2)
			if match.group(3) is not None:
				value = _css_unescape(match.group(3))
			elif match.group(4) is not None:
				value = _css_unescape(match.group(4))
			elif match.group(5) is not None:
				value = _css_unescape(match.group(5))
			else:
				value = None
			flag = (match.group(6) or "").lower()
			comp["attrs"].append((name, op, value, flag))
		elif ch == ":":
			i += 1
			if i < length and text[i] == ":":
				comp["never"] = True
				i += 1
			name, i = _read_ident(text, i)
			name = name.lower()
			arg = None
			if i < length and text[i] == "(":
				arg, i = _bracket_end(text, i, "(", ")")
			entry = {"name": name, "arg": arg}
			if name in ("not", "is", "where", "matches"):
				if arg is None:
					raise SelectorError("Missing pseudo argument")
				entry["selectors"] = parse_selector_list(arg)
			elif name in ("nth-child", "nth-last-child", "nth-of-type", "nth-last-of-type"):
				if arg is None:
					raise SelectorError("Missing nth argument")
				entry["nth"] = _parse_nth(arg)
			comp["pseudos"].append(entry)
		elif ch.isalnum() or ch in "_-\\" or ord(ch) > 127:
			name, i = _read_ident(text, i)
			comp["tag"] = name.lower()
		else:
			raise SelectorError("Unexpected character in selector: %r" % ch)
	return comp


def parse_selector_list(text):
	text = str(text or "").strip()
	if not text:
		raise SelectorError("Empty selector")
	return [_parse_complex(part) for part in _split_top(text, ",")]


def _parse_complex(text):
	length = len(text)
	i = 0
	steps = []
	pending_ws = False
	first = True
	while i < length:
		had_ws = False
		while i < length and text[i].isspace():
			had_ws = True
			i += 1
		if i >= length:
			break
		combinator = None
		if not first:
			if had_ws:
				combinator = " "
			if text[i] in ">+~":
				combinator = text[i]
				i += 1
				while i < length and text[i].isspace():
					i += 1
			if combinator is None:
				raise SelectorError("Missing combinator in selector")
		else:
			if text[i] in ">+~":
				raise SelectorError("Selector cannot start with a combinator")
		start = i
		quote = None
		depth_sq = 0
		depth_pa = 0
		while i < length:
			ch = text[i]
			if quote:
				if ch == "\\":
					i += 2
					continue
				if ch == quote:
					quote = None
				i += 1
				continue
			if ch in "\"'":
				quote = ch
			elif ch == "[":
				depth_sq += 1
			elif ch == "]":
				depth_sq = max(0, depth_sq - 1)
			elif ch == "(":
				depth_pa += 1
			elif ch == ")":
				depth_pa = max(0, depth_pa - 1)
			elif depth_sq == 0 and depth_pa == 0 and (ch.isspace() or ch in ">+~"):
				break
			i += 1
		compound_text = text[start:i]
		if not compound_text:
			raise SelectorError("Expected selector")
		steps.append((combinator, _parse_compound(compound_text)))
		first = False
	if not steps:
		raise SelectorError("Empty selector")
	return steps


def _parse_nth(expr):
	text = re.sub(r"\s+", "", str(expr or "").lower())
	if text == "odd":
		return (2, 1)
	if text == "even":
		return (2, 0)
	if re.fullmatch(r"[+-]?\d+", text):
		return (0, int(text))
	match = re.fullmatch(r"([+-]?\d*)n([+-]\d+)?", text)
	if not match:
		raise SelectorError("Invalid nth expression")
	raw_a = match.group(1)
	if raw_a in ("", "+"):
		a = 1
	elif raw_a == "-":
		a = -1
	else:
		a = int(raw_a)
	b = int(match.group(2) or 0)
	return (a, b)


def _nth_matches(nth, index):
	a, b = nth
	if a == 0:
		return index == b
	diff = index - b
	if a > 0:
		return diff >= 0 and diff % a == 0
	return diff <= 0 and (-diff) % (-a) == 0


def _element_attr(el, name):
	return el.attrs.get(name)


def _match_attr(el, name, op, value, flag):
	has = name in el.attrs
	if op is None:
		return has
	if not has:
		return False
	actual = str(el.attrs.get(name, ""))
	expected = "" if value is None else str(value)
	if flag == "i":
		actual = actual.lower()
		expected = expected.lower()
	if op == "=":
		return actual == expected
	if op == "~=":
		return expected != "" and expected in actual.split()
	if op == "|=":
		return actual == expected or actual.startswith(expected + "-")
	if op == "^=":
		return expected != "" and actual.startswith(expected)
	if op == "$=":
		return expected != "" and actual.endswith(expected)
	if op == "*=":
		return expected != "" and expected in actual
	return False


def _pseudo_match(el, entry):
	name = entry["name"]
	arg = entry.get("arg")
	if name == "not":
		return not any(match_complex(el, sel) for sel in entry["selectors"])
	if name in ("is", "where", "matches"):
		return any(match_complex(el, sel) for sel in entry["selectors"])
	if name in ("first-child", "last-child", "only-child", "nth-child", "nth-last-child"):
		parent = el.parent
		if parent is None or not isinstance(parent, (DOMElement, DOMDocument, DOMDocumentFragment)):
			return False
		siblings = _element_children(parent)
		if el not in siblings:
			return False
		idx = siblings.index(el) + 1
		total = len(siblings)
		if name == "first-child":
			return idx == 1
		if name == "last-child":
			return idx == total
		if name == "only-child":
			return total == 1
		if name == "nth-child":
			return _nth_matches(entry["nth"], idx)
		return _nth_matches(entry["nth"], total - idx + 1)
	if name in ("first-of-type", "last-of-type", "only-of-type", "nth-of-type", "nth-last-of-type"):
		parent = el.parent
		if parent is None:
			return False
		siblings = [item for item in _element_children(parent) if item.tag == el.tag]
		if el not in siblings:
			return False
		idx = siblings.index(el) + 1
		total = len(siblings)
		if name == "first-of-type":
			return idx == 1
		if name == "last-of-type":
			return idx == total
		if name == "only-of-type":
			return total == 1
		if name == "nth-of-type":
			return _nth_matches(entry["nth"], idx)
		return _nth_matches(entry["nth"], total - idx + 1)
	if name == "empty":
		for child in el.children:
			if isinstance(child, DOMElement):
				return False
			if isinstance(child, (DOMText, DOMComment)) and child.data:
				return False
		return True
	if name == "root":
		return el.tag == "html" and isinstance(el.parent, DOMDocument)
	if name == "checked":
		return el.is_checked()
	if name == "selected":
		return el.is_selected()
	if name == "disabled":
		return el.is_disabled()
	if name == "enabled":
		return el.tag in _FORM_CONTROL_TAGS and not el.is_disabled() and el.tag != "option" and el.tag != "optgroup" and el.tag != "fieldset"
	if name in ("focus", "focus-visible"):
		return el.dom is not None and el.dom.active_element is el
	if name == "hover" or name == "active" or name == "visited":
		return False
	if name in ("link", "any-link"):
		return el.tag in ("a", "area") and "href" in el.attrs
	if name == "required":
		return "required" in el.attrs
	if name == "optional":
		return el.tag in ("input", "select", "textarea") and "required" not in el.attrs
	if name == "read-only":
		return "readonly" in el.attrs or el.tag not in ("input", "textarea")
	if name == "read-write":
		return el.tag in ("input", "textarea") and "readonly" not in el.attrs and "disabled" not in el.attrs
	if name == "placeholder-shown":
		return el.tag in ("input", "textarea") and "placeholder" in el.attrs and el.get_value_text() == ""
	if name == "target":
		if el.dom is None:
			return False
		frag = _url_parts(el.dom.url).fragment
		return bool(frag) and el.attrs.get("id") == frag
	if name == "lang":
		node = el
		while isinstance(node, DOMElement):
			if "lang" in node.attrs:
				lang = node.attrs.get("lang", "").lower()
				return lang == str(arg or "").strip().lower() or lang.startswith(str(arg or "").strip().lower() + "-")
			node = node.parent
		return False
	if name in ("first", "left", "right", "scope"):
		return False
	if name == "empty":
		return True
	return False


def _match_compound(el, comp):
	if not isinstance(el, DOMElement) or comp.get("never"):
		return False
	tag = comp.get("tag")
	if tag and tag != "*" and el.tag != tag:
		return False
	for name in comp.get("ids", []):
		if el.attrs.get("id", "") != name:
			return False
	classes = str(el.attrs.get("class", "")).split()
	for name in comp.get("classes", []):
		if name not in classes:
			return False
	for attr in comp.get("attrs", []):
		if not _match_attr(el, *attr):
			return False
	for entry in comp.get("pseudos", []):
		if not _pseudo_match(el, entry):
			return False
	return True


def match_complex(el, steps):
	last = len(steps) - 1

	def rec(node, idx):
		if not _match_compound(node, steps[idx][1]):
			return False
		if idx == 0:
			return True
		comb = steps[idx][0]
		if comb == ">":
			parent = node.parent
			return isinstance(parent, DOMElement) and rec(parent, idx - 1)
		if comb == " ":
			parent = node.parent
			while isinstance(parent, DOMElement):
				if rec(parent, idx - 1):
					return True
				parent = parent.parent
			return False
		if comb == "+":
			prev = _prev_element(node)
			return prev is not None and rec(prev, idx - 1)
		if comb == "~":
			prev = _prev_element(node)
			while prev is not None:
				if rec(prev, idx - 1):
					return True
				prev = _prev_element(prev)
			return False
		return False

	return rec(el, last)


def matches_selector_list(el, selectors):
	return any(match_complex(el, selector) for selector in selectors)


def _selector_query(root, selector_text, first_only=False):
	selectors = parse_selector_list(selector_text)
	if first_only:
		for el in _iter_descendant_elements(root):
			if matches_selector_list(el, selectors):
				return el
		return None
	return [el for el in _iter_descendant_elements(root) if matches_selector_list(el, selectors)]


# ---------------------------------------------------------------------------
# CSS declarations / stylesheets
# ---------------------------------------------------------------------------

def parse_declarations(text):
	out = {}
	for part in _split_top(str(text or ""), ";"):
		if ":" not in part:
			continue
		prop, value = part.split(":", 1)
		prop = prop.strip().lower()
		if not prop:
			continue
		value = re.sub(r"\s*!important\s*$", "", value.strip(), flags=re.I)
		out[prop] = value
	return out


def parse_stylesheet(text):
	text = re.sub(r"/\*.*?\*/", "", str(text or ""), flags=re.S)
	rules = []
	for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", text):
		selector_text = match.group(1).strip()
		if not selector_text or selector_text.startswith("@"):
			continue
		declarations = parse_declarations(match.group(2))
		if not declarations:
			continue
		try:
			selectors = parse_selector_list(selector_text)
		except SelectorError:
			continue
		rules.append((selector_text, selectors, declarations))
	return rules


def _default_display(tag):
	if tag in _BLOCK_TAGS:
		return "block"
	if tag == "li":
		return "list-item"
	if tag == "table":
		return "table"
	if tag == "tr":
		return "table-row"
	if tag in ("td", "th"):
		return "table-cell"
	if tag in ("script", "style", "head", "meta", "link", "title", "template"):
		return "none"
	if tag in ("input", "button", "select", "textarea", "img"):
		return "inline-block"
	if tag in ("option", "optgroup"):
		return "none"
	return "inline"


# ---------------------------------------------------------------------------
# DOM objects
# ---------------------------------------------------------------------------

class DOMCollection(JSArray):
	def __init__(self, runtime, items):
		super().__init__(runtime, list(items))

		def item_fn(ctx, this, args):
			try:
				index = int(to_number(ctx, _arg(args, 0)))
			except Exception:
				return UNDEFINED
			if 0 <= index < len(this.items):
				value = this.items[index]
				return UNDEFINED if value is HOLE else value
			return UNDEFINED

		def named_item_fn(ctx, this, args):
			name = _js_str(ctx, _arg(args, 0))
			for value in this.items:
				if isinstance(value, JSObject):
					try:
						if to_string(ctx, ctx.runtime.get_prop(ctx, value, "name")) == name or to_string(ctx, ctx.runtime.get_prop(ctx, value, "id")) == name:
							return value
					except ThrowSignal:
						pass
			return None

		self.props["item"] = _native(runtime, "item", item_fn, 1)
		self.props["namedItem"] = _native(runtime, "namedItem", named_item_fn, 1)
		self.props["getNamedItem"] = self.props["namedItem"]


class DOMNode(JSObject):
	node_type = 0
	node_name = "#node"

	def __init__(self, dom, proto, class_name="Node"):
		super().__init__(proto, class_name)
		self.dom = dom
		self._dom_session = dom
		self.parent = None
		self.children = []
		self._listeners = {}

	def _owner_document(self):
		return self.dom.document if self.dom is not None and getattr(self.dom, "document", None) is not self else self

	def _mark(self):
		if self.dom is not None:
			self.dom._mark_dirty()

	def _text_content(self):
		parts = []
		stack = list(reversed(self.children))
		while stack:
			node = stack.pop()
			if isinstance(node, DOMText):
				parts.append(node.data)
			elif isinstance(node, DOMElement):
				stack.extend(reversed(node.children))
			elif isinstance(node, DOMDocumentFragment):
				stack.extend(reversed(node.children))
		return "".join(parts)

	def _set_text_content(self, text):
		for child in list(self.children):
			child.parent = None
		self.children = []
		if text:
			node = DOMText(self.dom, text)
			node.parent = self
			self.children.append(node)
		self._mark()

	def get_own(self, ctx, key):
		if key == "nodeType":
			return self.node_type
		if key in ("nodeName", "tagName"):
			return self.node_name
		if key == "nodeValue":
			return self._node_value()
		if key == "textContent":
			return self._text_content()
		if key == "parentNode":
			return self.parent if self.parent is not None else None
		if key == "parentElement":
			return self.parent if isinstance(self.parent, DOMElement) else None
		if key == "childNodes":
			return DOMCollection(ctx.runtime, list(self.children))
		if key == "children":
			return DOMCollection(ctx.runtime, _element_children(self))
		if key == "firstChild":
			return self.children[0] if self.children else None
		if key == "lastChild":
			return self.children[-1] if self.children else None
		if key == "previousSibling":
			if self.parent is None:
				return None
			try:
				index = self.parent.children.index(self)
			except ValueError:
				return None
			return self.parent.children[index - 1] if index > 0 else None
		if key == "nextSibling":
			if self.parent is None:
				return None
			try:
				index = self.parent.children.index(self)
			except ValueError:
				return None
			return self.parent.children[index + 1] if index + 1 < len(self.parent.children) else None
		if key == "previousElementSibling":
			return _prev_element(self)
		if key == "nextElementSibling":
			return _next_element(self)
		if key == "firstElementChild":
			children = _element_children(self)
			return children[0] if children else None
		if key == "lastElementChild":
			children = _element_children(self)
			return children[-1] if children else None
		if key == "childElementCount":
			return len(_element_children(self))
		if key == "ownerDocument":
			if isinstance(self, DOMDocument):
				return None
			return self.dom.document if self.dom is not None else None
		if key == "isConnected":
			node = self
			while node is not None:
				if isinstance(node, DOMDocument):
					return True
				node = getattr(node, "parent", None)
			return False
		if key == "baseURI":
			return self.dom.url if self.dom is not None else ""
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key in (
			"nodeType", "nodeName", "tagName", "nodeValue", "textContent",
			"parentNode", "parentElement", "childNodes", "children", "firstChild",
			"lastChild", "previousSibling", "nextSibling", "previousElementSibling",
			"nextElementSibling", "firstElementChild", "lastElementChild",
			"childElementCount", "ownerDocument", "isConnected", "baseURI",
		):
			return True
		return super().has_own(key)

	def set_own(self, ctx, key, value):
		if key == "nodeValue":
			self._set_node_value(value)
			return
		if key == "textContent":
			if value is None or value is UNDEFINED:
				self._set_text_content("")
			else:
				self._set_text_content(to_string(ctx, value))
			return
		super().set_own(ctx, key, value)

	def _node_value(self):
		return None

	def _set_node_value(self, value):
		pass

	def own_keys(self):
		return super().own_keys()


class DOMText(DOMNode):
	node_type = 3
	node_name = "#text"

	def __init__(self, dom, data=""):
		super().__init__(dom, dom.text_proto if dom is not None else None, "Text")
		self.data = str(data)

	def _node_value(self):
		return self.data

	def _set_node_value(self, value):
		self.data = "" if value is None or value is UNDEFINED else str(value)
		self._mark()

	def _text_content(self):
		return self.data

	def _set_text_content(self, text):
		self.data = str(text or "")
		self._mark()

	def get_own(self, ctx, key):
		if key in ("data", "nodeValue", "textContent"):
			return self.data
		if key == "length":
			return len(self.data)
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key in ("data", "length"):
			return True
		return super().has_own(key)

	def set_own(self, ctx, key, value):
		if key in ("data", "nodeValue", "textContent"):
			self.data = "" if value is None or value is UNDEFINED else to_string(ctx, value)
			self._mark()
			return
		super().set_own(ctx, key, value)


class DOMComment(DOMText):
	node_type = 8
	node_name = "#comment"

	def __init__(self, dom, data=""):
		DOMNode.__init__(self, dom, dom.comment_proto if dom is not None else None, "Comment")
		self.data = str(data)


class DOMDocumentFragment(DOMNode):
	node_type = 11
	node_name = "#document-fragment"

	def __init__(self, dom):
		super().__init__(dom, dom.document_fragment_proto if dom is not None else None, "DocumentFragment")


class DOMDocument(DOMNode):
	node_type = 9
	node_name = "#document"

	def __init__(self, dom):
		super().__init__(dom, dom.document_proto if dom is not None else None, "Document")

	def _owner_document(self):
		return self

	def _node_value(self):
		return None

	def _text_content(self):
		return None

	def _find_html(self):
		for child in self.children:
			if isinstance(child, DOMElement) and child.tag == "html":
				return child
		return None

	def get_own(self, ctx, key):
		dom = self.dom
		if key == "documentElement":
			html = self._find_html()
			if html is not None:
				return html
			for child in self.children:
				if isinstance(child, DOMElement):
					return child
			return None
		if key == "head":
			html = self._find_html()
			if html is not None:
				for child in html.children:
					if isinstance(child, DOMElement) and child.tag == "head":
						return child
			return None
		if key == "body":
			html = self._find_html()
			if html is not None:
				for child in html.children:
					if isinstance(child, DOMElement) and child.tag == "body":
						return child
			return None
		if key == "title":
			for el in _iter_elements(self):
				if el.tag == "title":
					return _collapse(el._text_content())
			return ""
		if key in ("URL", "documentURI"):
			return dom.url if dom is not None else ""
		if key == "readyState":
			return dom.ready_state if dom is not None else "complete"
		if key == "cookie":
			return dom._get_cookie() if dom is not None else ""
		if key == "activeElement":
			if dom is None:
				return None
			if dom.active_element is not None:
				return dom.active_element
			body = self.get_body()
			return body
		if key == "defaultView":
			return ctx.runtime.global_object
		if key == "location":
			return dom.location if dom is not None else None
		if key == "domain":
			return _url_parts(dom.url).hostname if dom is not None else ""
		if key == "compatMode":
			return "CSS1Compat"
		if key in ("characterSet", "charset", "inputEncoding"):
			return "UTF-8"
		if key == "contentType":
			return "text/html"
		if key == "referrer":
			return ""
		if key == "hidden":
			return False
		if key == "visibilityState":
			return "visible"
		if key == "currentScript":
			return dom.current_script if dom is not None else None
		if key == "scripts":
			return DOMCollection(ctx.runtime, [el for el in _iter_elements(self) if el.tag == "script"])
		if key == "forms":
			return DOMCollection(ctx.runtime, [el for el in _iter_elements(self) if el.tag == "form"])
		if key == "images":
			return DOMCollection(ctx.runtime, [el for el in _iter_elements(self) if el.tag == "img"])
		if key == "links":
			return DOMCollection(ctx.runtime, [el for el in _iter_elements(self) if el.tag in ("a", "area") and "href" in el.attrs])
		if key == "styleSheets":
			return DOMCollection(ctx.runtime, [])
		if key == "designMode":
			return "off"
		if key == "doctype":
			return None
		if key == "fullscreenElement":
			return None
		if key == "pointerLockElement":
			return None
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key in (
			"documentElement", "head", "body", "title", "URL", "documentURI",
			"readyState", "cookie", "activeElement", "defaultView", "location",
			"domain", "compatMode", "characterSet", "charset", "contentType",
			"referrer", "hidden", "visibilityState", "currentScript", "scripts",
			"forms", "images", "links", "styleSheets", "designMode", "doctype",
		):
			return True
		return super().has_own(key)

	def set_own(self, ctx, key, value):
		if key == "title":
			text = _js_str(ctx, value)
			for el in _iter_elements(self):
				if el.tag == "title":
					el._set_text_content(text)
					return
			head = self.get_own(ctx, "head")
			if head is None:
				html = self._find_html() or self.dom._make_element("html")
				if html.parent is None:
					self._raw_append(html)
				head = self.dom._make_element("head")
				self.dom._raw_insert(html, head, 0)
			title_el = self.dom._make_element("title")
			head._raw_append(title_el)
			title_el._set_text_content(text)
			return
		if key == "cookie":
			if self.dom is not None:
				self.dom._set_cookie(_js_str(ctx, value))
			return
		if key == "location" and self.dom is not None:
			self.dom.navigate_url(_js_str(ctx, value), replace=False)
			return
		super().set_own(ctx, key, value)

	def _raw_append(self, node):
		node.parent = self
		self.children.append(node)

	def get_body(self):
		dom = self.dom
		if dom is None:
			return None
		for child in self.children:
			if isinstance(child, DOMElement) and child.tag == "body":
				return child
		for el in _iter_elements(self):
			if el.tag == "body":
				return el
		return None


class DOMElement(DOMNode):
	node_type = 1

	def __init__(self, dom, tag, proto=None):
		super().__init__(dom, proto if proto is not None else (dom.element_proto if dom is not None else None), "HTMLElement")
		self.tag = str(tag or "").lower()
		self.node_name = self.tag.upper()
		self.attrs = {}
		self.input_value = _UNSET
		self.checked_state = None
		self.selected_state = None
		self._style_obj = None
		self._classlist = None
		self._dataset = None
		self._executed = False
		self._prefetched_text = None
		self._script_url = None
		self._caret = None

	def _raw_append(self, node):
		node.parent = self
		self.children.append(node)

	def _raw_insert(self, node, index):
		node.parent = self
		self.children.insert(index, node)

	def _detach_children(self):
		for child in list(self.children):
			child.parent = None
		self.children = []

	def _text_content(self):
		return DOMNode._text_content(self)

	def _set_text_content(self, text):
		self._detach_children()
		if text:
			node = DOMText(self.dom, text)
			node.parent = self
			self.children.append(node)
		self._mark()

	def _attr(self, name, default=""):
		return self.attrs.get(str(name).lower(), default)

	def _set_attr_raw(self, name, value):
		name = str(name).lower()
		self.attrs[name] = str(value)

	def _remove_attr_raw(self, name):
		self.attrs.pop(str(name).lower(), None)

	def _input_type(self):
		if self.tag == "input":
			return (self.attrs.get("type") or "text").strip().lower()
		if self.tag == "button":
			return (self.attrs.get("type") or "submit").strip().lower()
		return (self.attrs.get("type") or "").strip().lower()

	def get_value_text(self):
		if self.tag == "input":
			if self.input_value is not _UNSET:
				return self.input_value
			if "value" in self.attrs:
				return self.attrs.get("value", "")
			return "on" if self._input_type() in ("checkbox", "radio") else ""
		if self.tag == "textarea":
			if self.input_value is not _UNSET:
				return self.input_value
			return self._text_content()
		if self.tag == "select":
			options = self.get_options()
			if not options:
				return ""
			index = self.get_selected_index()
			if 0 <= index < len(options):
				return options[index].get_value_text()
			return ""
		if self.tag == "option":
			if "value" in self.attrs:
				return self.attrs.get("value", "")
			return _collapse(self._text_content())
		if self.tag == "button":
			return self.attrs.get("value", "")
		return self.attrs.get("value", "")

	def _set_value_text(self, text):
		if self.tag in ("input", "textarea", "button"):
			self.input_value = text
			self._mark()
		elif self.tag == "select":
			for idx, option in enumerate(self.get_options()):
				if option.get_value_text() == text:
					self.set_selected_index(idx)
					return
		elif self.tag == "option":
			self.attrs["value"] = text
			self._mark()
		else:
			self.attrs["value"] = text
			self._mark()

	def is_checked(self):
		if self.tag == "input":
			if self.checked_state is not None:
				return self.checked_state
			return "checked" in self.attrs
		if self.tag == "option":
			return self.is_selected()
		return False

	def is_selected(self):
		if self.tag != "option":
			return False
		if self.selected_state is not None:
			return self.selected_state
		return "selected" in self.attrs

	def get_options(self):
		options = []
		for el in _iter_descendant_elements(self):
			if el.tag == "option":
				options.append(el)
		return options

	def get_selected_index(self):
		options = self.get_options()
		if not options:
			return -1
		marked = None
		for idx, option in enumerate(options):
			if option.selected_state is True or (option.selected_state is None and "selected" in option.attrs):
				marked = idx
		if marked is not None:
			return marked
		return 0

	def set_selected_index(self, index, mark=True):
		options = self.get_options()
		if not options:
			return
		for idx, option in enumerate(options):
			option.selected_state = (idx == index)
		if mark:
			self._mark()

	def is_disabled(self):
		if "disabled" in self.attrs:
			return True
		if self.tag == "option":
			parent = self.parent
			while parent is not None:
				if isinstance(parent, DOMElement) and parent.tag == "optgroup" and "disabled" in parent.attrs:
					return True
				parent = parent.parent
		return False

	def _form_owner(self):
		node = self.parent
		while isinstance(node, DOMElement):
			if node.tag == "form":
				return node
			node = node.parent
		form_id = self.attrs.get("form")
		if form_id and self.dom is not None:
			for el in _iter_elements(self.dom.document):
				if el.attrs.get("id") == form_id and el.tag == "form":
					return el
		return None

	def _is_focusable(self):
		if self.is_disabled():
			return False
		if self.tag in ("input", "textarea", "select", "button"):
			if self.tag == "input" and self._input_type() == "hidden":
				return False
			return True
		if self.tag in ("a", "area"):
			return "href" in self.attrs
		if self.tag == "summary":
			return True
		if "tabindex" in self.attrs:
			try:
				return int(self.attrs.get("tabindex")) >= 0
			except (TypeError, ValueError):
				return True
		if "contenteditable" in self.attrs:
			return self.attrs.get("contenteditable") != "false"
		return False

	def get_own(self, ctx, key):
		dom = self.dom
		if key == "tagName":
			return self.tag.upper()
		if key == "localName":
			return self.tag
		if key == "id":
			return self.attrs.get("id", "")
		if key == "className":
			return self.attrs.get("class", "")
		if key == "classList":
			if self._classlist is None:
				self._classlist = DOMTokenList(self)
			return self._classlist
		if key == "style":
			if self._style_obj is None:
				self._style_obj = CSSStyleDeclaration(self)
			return self._style_obj
		if key == "dataset":
			if self._dataset is None:
				self._dataset = DOMStringMap(self)
			return self._dataset
		if key == "attributes":
			items = []
			for name, value in self.attrs.items():
				attr = JSObject(ctx.runtime.object_proto, "Attr")
				attr.props["name"] = name
				attr.props["localName"] = name
				attr.props["value"] = value
				attr.props["specified"] = True
				attr.props["ownerElement"] = self
				items.append(attr)
			collection = DOMCollection(ctx.runtime, items)
			return collection
		if key == "attributeNames":
			return JSArray(ctx.runtime, list(self.attrs.keys()))
		if key == "innerHTML":
			return "".join(_serialize_node(child) for child in self.children)
		if key == "outerHTML":
			return _serialize_node(self)
		if key == "innerText" or key == "outerText":
			return _collapse(self._text_content())
		if key == "scrollTop" or key == "scrollLeft":
			return getattr(self, "_" + key, 0)
		if key in ("scrollWidth", "scrollHeight", "clientWidth", "clientHeight", "offsetWidth", "offsetHeight", "offsetTop", "offsetLeft"):
			return 0
		# Reflected attributes and form control state.
		attr_alias = {
			"title": "title", "name": "name", "placeholder": "placeholder",
			"alt": "alt", "lang": "lang", "dir": "dir", "role": "role",
			"rel": "rel", "target": "target", "accept": "accept",
			"autocomplete": "autocomplete", "pattern": "pattern", "min": "min",
			"max": "max", "step": "step", "cols": "cols", "rows": "rows",
			"size": "size", "wrap": "wrap", "enctype": "enctype",
			"htmlFor": "for", "accessKey": "accesskey", "slot": "slot",
			"draggable": "draggable", "spellcheck": "spellcheck",
		}
		if key in attr_alias:
			attr_name = attr_alias[key]
			if key in ("cols", "rows", "size") and attr_name in self.attrs:
				try:
					return int(self.attrs.get(attr_name))
				except (TypeError, ValueError):
					return 0
			return self.attrs.get(attr_name, "")
		if key == "href":
			raw = self.attrs.get("href")
			if raw is None:
				return None
			if raw.strip().lower().startswith("javascript:"):
				return raw
			return _resolve_url(dom.url if dom is not None else "", raw)
		if key in ("src", "action"):
			raw = self.attrs.get(key)
			if raw is None:
				return ""
			return _resolve_url(dom.url if dom is not None else "", raw)
		if key == "type":
			if self.tag == "input":
				return self._input_type()
			if self.tag == "button":
				return self._input_type()
			if self.tag == "select":
				return "select-multiple" if "multiple" in self.attrs else "select-one"
			return self.attrs.get("type", "")
		if key == "method":
			if self.tag == "form":
				return (self.attrs.get("method") or "get").lower()
			return self.attrs.get("method", "")
		if key == "value":
			return self.get_value_text()
		if key == "defaultValue":
			if self.tag == "textarea":
				return self._text_content()
			return self.attrs.get("value", "")
		if key == "checked":
			return self.is_checked()
		if key == "defaultChecked":
			return "checked" in self.attrs
		if key == "selected":
			return self.is_selected()
		if key == "defaultSelected":
			return "selected" in self.attrs
		if key == "disabled":
			return "disabled" in self.attrs
		if key == "hidden":
			return "hidden" in self.attrs
		if key == "readOnly":
			return "readonly" in self.attrs
		if key == "required":
			return "required" in self.attrs
		if key == "multiple":
			return "multiple" in self.attrs
		if key == "selectedIndex":
			return self.get_selected_index() if self.tag == "select" else -1
		if key == "selectedOptions":
			if self.tag == "select":
				index = self.get_selected_index()
				options = self.get_options()
				return DOMCollection(ctx.runtime, [options[index]] if 0 <= index < len(options) else [])
			return DOMCollection(ctx.runtime, [])
		if key == "options":
			return DOMCollection(ctx.runtime, self.get_options() if self.tag == "select" else [])
		if key == "length":
			if self.tag == "select":
				return len(self.get_options())
			if self.tag == "textarea":
				return len(self.get_value_text())
			return UNDEFINED
		if key == "elements":
			if self.tag == "form":
				items = [el for el in _iter_descendant_elements(self) if el.tag in ("input", "select", "textarea", "button", "fieldset", "output")]
				return DOMCollection(ctx.runtime, items)
			return DOMCollection(ctx.runtime, [])
		if key == "form":
			return self._form_owner()
		if key == "tabIndex":
			if "tabindex" in self.attrs:
				try:
					return int(self.attrs.get("tabindex"))
				except (TypeError, ValueError):
					return 0
			return 0 if self._is_focusable() else -1
		if key == "text" and self.tag == "option":
			return _collapse(self._text_content())
		if key == "label" and self.tag == "option":
			return _collapse(self._text_content())
		if key == "index" and self.tag == "option":
			parent = self.parent
			while parent is not None and not (isinstance(parent, DOMElement) and parent.tag == "select"):
				parent = parent.parent
			if parent is not None:
				options = parent.get_options()
				if self in options:
					return options.index(self)
			return 0
		if key == "noValidate":
			return "novalidate" in self.attrs
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key in (
			"tagName", "localName", "id", "className", "classList", "style",
			"dataset", "attributes", "attributeNames",
			"innerHTML", "outerHTML", "innerText", "outerText", "scrollTop",
			"scrollLeft", "href", "src", "action", "type", "value",
			"defaultValue", "checked", "defaultChecked", "selected",
			"defaultSelected", "disabled", "hidden", "readOnly", "required",
			"multiple", "selectedIndex", "selectedOptions", "options", "form",
			"elements", "length", "tabIndex", "title", "name", "placeholder",
		):
			return True
		return super().has_own(key)

	def set_own(self, ctx, key, value):
		dom = self.dom
		if key == "id":
			self.attrs["id"] = _js_str(ctx, value)
			self._mark()
			return
		if key == "className":
			self.attrs["class"] = _js_str(ctx, value)
			self._mark()
			return
		if key == "style":
			if isinstance(value, str):
				self.attrs["style"] = str(value)
				if self._style_obj is not None:
					self._style_obj._load()
				self._mark()
			return
		if key == "dataset":
			return
		if key in ("innerHTML", "outerHTML"):
			text = _js_str(ctx, value)
			if key == "innerHTML":
				if dom is not None:
					dom._set_inner_html(self, text)
				return
			if dom is not None:
				dom._set_outer_html(self, text)
			return
		if key in ("innerText", "outerText"):
			DOMNode.set_own(self, ctx, "textContent", value)
			return
		if key == "value":
			self._set_value_text(_js_str(ctx, value))
			return
		if key == "defaultValue":
			if self.tag == "textarea":
				DOMNode.set_own(self, ctx, "textContent", value)
			else:
				self.attrs["value"] = _js_str(ctx, value)
			self._mark()
			return
		if key == "checked":
			checked = to_boolean(value)
			self.checked_state = checked
			if checked and self.tag == "input" and self._input_type() == "radio":
				self._uncheck_radio_group()
			self._mark()
			return
		if key == "selected":
			self.selected_state = to_boolean(value)
			if self.selected_state and self.tag == "option":
				parent = self.parent
				while parent is not None and not (isinstance(parent, DOMElement) and parent.tag == "select"):
					parent = parent.parent
				if parent is not None:
					for option in parent.get_options():
						if option is not self:
							option.selected_state = False
			self._mark()
			return
		if key == "selectedIndex" and self.tag == "select":
			try:
				index = int(to_number(ctx, value))
			except Exception:
				index = -1
			self.set_selected_index(index)
			return
		if key in ("disabled", "hidden", "readOnly", "required", "multiple", "noValidate"):
			attr_name = "readonly" if key == "readOnly" else ("novalidate" if key == "noValidate" else key)
			if to_boolean(value):
				self.attrs[attr_name] = ""
			else:
				self.attrs.pop(attr_name, None)
			self._mark()
			return
		if key in ("href", "src", "action", "type", "name", "placeholder", "title", "alt", "role", "rel", "target", "method", "value"):
			attr_name = key
			self.attrs[attr_name] = _js_str(ctx, value)
			self._mark()
			return
		if key == "tabIndex":
			try:
				self.attrs["tabindex"] = str(int(to_number(ctx, value)))
			except Exception:
				pass
			self._mark()
			return
		if key in ("scrollTop", "scrollLeft"):
			try:
				setattr(self, "_" + key, max(0, int(to_number(ctx, value))))
			except Exception:
				pass
			return
		if key == "text" and self.tag == "option":
			DOMNode.set_own(self, ctx, "textContent", value)
			return
		super().set_own(ctx, key, value)

	def _uncheck_radio_group(self):
		name = self.attrs.get("name")
		if not name or self.dom is None:
			return
		root = self._form_owner() or self.dom.document
		for el in _iter_elements(root):
			if el is self or el.tag != "input" or el._input_type() != "radio":
				continue
			if el.attrs.get("name") != name:
				continue
			if el._form_owner() is not self._form_owner():
				continue
			el.checked_state = False

	def click(self):
		if self.dom is not None:
			return self.dom.click(self)
		return False

	def focus(self):
		if self.dom is not None:
			self.dom.focus(self)
		return UNDEFINED

	def blur(self):
		if self.dom is not None:
			self.dom.blur(self)
		return UNDEFINED

	def own_keys(self):
		keys = super().own_keys()
		for key in ("id", "className", "tagName", "innerHTML", "textContent", "value", "checked"):
			if key not in keys:
				keys.append(key)
		return keys


# ---------------------------------------------------------------------------
# DOMTokenList / DOMStringMap / CSSStyleDeclaration / ComputedStyle
# ---------------------------------------------------------------------------

class DOMTokenList(JSObject):
	class_name = "DOMTokenList"

	def __init__(self, element):
		super().__init__(element.dom.dom_token_list_proto, "DOMTokenList")
		self.element = element
		self.dom = element.dom
		self._listeners = {}

	def _tokens(self):
		return str(self.element.attrs.get("class", "")).split()

	def _write(self, tokens):
		self.element.attrs["class"] = " ".join(tokens)
		self.element._mark()

	def get_own(self, ctx, key):
		if key == "length":
			return len(self._tokens())
		if key == "value":
			return self.element.attrs.get("class", "")
		index = key if isinstance(key, str) and key.isdigit() else None
		if index is not None:
			idx = int(index)
			tokens = self._tokens()
			if 0 <= idx < len(tokens):
				return tokens[idx]
			return UNDEFINED
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key in ("length", "value"):
			return True
		if isinstance(key, str) and key.isdigit():
			return True
		return super().has_own(key)

	def set_own(self, ctx, key, value):
		if key == "value":
			self._write(str(value).split())
			return
		super().set_own(ctx, key, value)

	def own_keys(self):
		return [str(i) for i in range(len(self._tokens()))] + ["length", "value"]


class DOMStringMap(JSObject):
	class_name = "DOMStringMap"

	def __init__(self, element):
		super().__init__(element.dom.string_map_proto, "DOMStringMap")
		self.element = element
		self.dom = element.dom

	def _attr_for(self, key):
		return "data-" + _kw_to_css(key)

	def _key_for(self, attr):
		rest = attr[5:]
		return _css_to_kw(rest)

	def get_own(self, ctx, key):
		attr = self._attr_for(key)
		if attr in self.element.attrs:
			return self.element.attrs[attr]
		raise KeyError(key)

	def has_own(self, key):
		return self._attr_for(key) in self.element.attrs

	def set_own(self, ctx, key, value):
		self.element.attrs[self._attr_for(key)] = _js_str(ctx, value)
		self.element._mark()

	def delete_own(self, key):
		self.element.attrs.pop(self._attr_for(key), None)
		self.element._mark()
		return True

	def own_keys(self):
		keys = []
		for attr in self.element.attrs:
			if attr.startswith("data-"):
				keys.append(self._key_for(attr))
		return keys


class CSSStyleDeclaration(JSObject):
	class_name = "CSSStyleDeclaration"

	def __init__(self, element, read_only=False):
		proto = element.dom.css_style_proto if element is not None else None
		super().__init__(proto, "CSSStyleDeclaration")
		self.element = element
		self.dom = element.dom if element is not None else None
		self.read_only = read_only
		self.decl = {}
		self._computed = {}
		if element is not None:
			self._load()

	def _load(self):
		self.decl = parse_declarations(self.element.attrs.get("style", ""))

	def _write(self):
		if self.read_only or self.element is None:
			return
		self.element.attrs["style"] = "; ".join(
			"%s: %s" % (prop, value) for prop, value in self.decl.items()
		)
		self.element._mark()

	def _css_name(self, key):
		return _kw_to_css(key)

	def get_own(self, ctx, key):
		if key == "cssText":
			if self.read_only:
				return "; ".join("%s: %s" % (p, v) for p, v in self._computed.items())
			return self.element.attrs.get("style", "")
		if key == "length":
			return len(self._computed) if self.read_only else len(self.decl)
		if key in ("parentRule",):
			return None
		if key == "item" or key == "getPropertyValue" or key == "setProperty" or key == "removeProperty" or key == "getPropertyPriority":
			return super().get_own(ctx, key)
		css_name = self._css_name(key)
		if self.read_only:
			if css_name in self._computed:
				return self._computed[css_name]
			return ""
		if css_name in self.decl:
			return self.decl[css_name]
		return ""

	def has_own(self, key):
		if key in ("cssText", "length"):
			return True
		if self.read_only:
			return self._css_name(key) in self._computed
		return self._css_name(key) in self.decl

	def set_own(self, ctx, key, value):
		if self.read_only:
			return
		if key == "cssText":
			self.element.attrs["style"] = _js_str(ctx, value)
			self._load()
			self.element._mark()
			return
		css_name = self._css_name(key)
		text = _js_str(ctx, value).strip()
		if text == "":
			self.decl.pop(css_name, None)
		else:
			self.decl[css_name] = text
		self._write()

	def delete_own(self, key):
		if self.read_only:
			return True
		self.decl.pop(self._css_name(key), None)
		self._write()
		return True

	def own_keys(self):
		if self.read_only:
			return [_css_to_kw(k) for k in self._computed]
		return [_css_to_kw(k) for k in self.decl]


# ---------------------------------------------------------------------------
# HTML parsing
# ---------------------------------------------------------------------------

class _DOMBuilder(HTMLParser):
	def __init__(self, session, root):
		super().__init__(convert_charrefs=True)
		self.session = session
		self.root = root
		self.stack = [root]

	def _current(self):
		return self.stack[-1]

	def _append(self, node):
		parent = self._current()
		node.parent = parent
		parent.children.append(node)

	def _autoclose(self, tag):
		stack = self.stack
		if tag == "li":
			while len(stack) > 1 and isinstance(stack[-1], DOMElement) and stack[-1].tag == "li":
				stack.pop()
		elif tag in ("dt", "dd"):
			while len(stack) > 1 and isinstance(stack[-1], DOMElement) and stack[-1].tag in ("dt", "dd"):
				stack.pop()
		elif tag == "option":
			if len(stack) > 1 and isinstance(stack[-1], DOMElement) and stack[-1].tag == "option":
				stack.pop()
		elif tag == "optgroup":
			while len(stack) > 1 and isinstance(stack[-1], DOMElement) and stack[-1].tag in ("option", "optgroup"):
				stack.pop()
		elif tag == "tr":
			while len(stack) > 1 and isinstance(stack[-1], DOMElement) and stack[-1].tag in ("td", "th", "tr"):
				stack.pop()
		elif tag in ("td", "th"):
			while len(stack) > 1 and isinstance(stack[-1], DOMElement) and stack[-1].tag in ("td", "th"):
				stack.pop()
		elif tag in ("thead", "tbody", "tfoot"):
			while len(stack) > 1 and isinstance(stack[-1], DOMElement) and stack[-1].tag in ("td", "th", "tr", "thead", "tbody", "tfoot"):
				stack.pop()
		elif tag == "body":
			while len(stack) > 1 and isinstance(stack[-1], DOMElement) and stack[-1].tag == "head":
				stack.pop()
			if len(stack) > 1 and isinstance(stack[-1], DOMElement) and stack[-1].tag == "body":
				stack.pop()
		if tag in _BLOCK_TAGS and tag not in ("a", "span", "li"):
			if len(stack) > 1 and isinstance(stack[-1], DOMElement) and stack[-1].tag == "p":
				stack.pop()

	def _attrs_dict(self, attrs):
		result = {}
		for name, value in attrs:
			if not name:
				continue
			result[str(name).lower()] = "" if value is None else str(value)
		return result

	def handle_starttag(self, tag, attrs):
		tag = str(tag).lower()
		self._autoclose(tag)
		element = self.session._make_element(tag, self._attrs_dict(attrs))
		self._append(element)
		if tag not in _VOID_TAGS:
			self.stack.append(element)

	def handle_startendtag(self, tag, attrs):
		tag = str(tag).lower()
		self._autoclose(tag)
		element = self.session._make_element(tag, self._attrs_dict(attrs))
		self._append(element)

	def handle_endtag(self, tag):
		tag = str(tag).lower()
		if tag in _VOID_TAGS:
			return
		for index in range(len(self.stack) - 1, 0, -1):
			item = self.stack[index]
			if isinstance(item, DOMElement) and item.tag == tag:
				del self.stack[index:]
				return

	def handle_data(self, data):
		if not data:
			return
		parent = self._current()
		if parent.children and isinstance(parent.children[-1], DOMText):
			parent.children[-1].data += data
		else:
			node = DOMText(self.session, data)
			node.parent = parent
			parent.children.append(node)

	def handle_comment(self, data):
		node = DOMComment(self.session, data)
		node.parent = self._current()
		self._current().children.append(node)

	def handle_decl(self, decl):
		pass

	def handle_pi(self, data):
		pass

	def unknown_decl(self, data):
		pass


def _normalize_document(session, document):
	html = None
	for child in document.children:
		if isinstance(child, DOMElement) and child.tag == "html":
			html = child
			break
	if html is None:
		html = session._make_element("html")
		old = list(document.children)
		document.children = []
		html.parent = document
		document.children.append(html)
		for child in old:
			html._raw_append(child)
	else:
		others = [child for child in document.children if child is not html]
		document.children = [html]
		html.parent = document
		for child in others:
			html._raw_append(child)
	head = None
	body = None
	for child in html.children:
		if isinstance(child, DOMElement):
			if child.tag == "head" and head is None:
				head = child
			elif child.tag == "body" and body is None:
				body = child
	if head is None:
		head = session._make_element("head")
		for child in list(html.children):
			if isinstance(child, DOMElement) and child.tag in _HEAD_TAGS:
				html.children.remove(child)
				head._raw_append(child)
		html._raw_insert(head, 0)
	if body is None:
		body = session._make_element("body")
		for child in list(html.children):
			if child is head:
				continue
			html.children.remove(child)
			body._raw_append(child)
		html._raw_append(body)
	else:
		for child in list(html.children):
			if child is head or child is body:
				continue
			html.children.remove(child)
			body._raw_append(child)
		html.children = [head, body]
	for child in html.children:
		child.parent = html


_SCRIPT_TAG_RE = re.compile(r"<\s*script\b", re.I)
_INLINE_HANDLER_RE = re.compile(
	r"""\son[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.I)
_JS_URL_RE = re.compile(
	r"""\b(?:href|src|action)\s*=\s*(?:"\s*javascript:|'\s*javascript:|javascript:)""", re.I)


def page_has_scripts(html_text):
	text = str(html_text or "")
	return bool(_SCRIPT_TAG_RE.search(text) or _INLINE_HANDLER_RE.search(text) or _JS_URL_RE.search(text))


class _ScriptSourceCollector(HTMLParser):
	def __init__(self, base_url):
		super().__init__(convert_charrefs=True)
		self.base_url = base_url
		self._initial_base = base_url
		self.sources = []

	def handle_starttag(self, tag, attrs):
		tag = str(tag).lower()
		data = {}
		for name, value in attrs:
			if name:
				data[str(name).lower()] = "" if value is None else str(value)
		if tag == "base" and data.get("href"):
			if self.base_url == self._initial_base:
				self.base_url = _resolve_url(self.base_url, data["href"])
		elif tag == "script":
			src = str(data.get("src") or "").strip()
			if not src:
				return
			low = src.lower()
			if low.startswith(("javascript:", "data:", "blob:", "about:", "boomer:")):
				return
			self.sources.append(_resolve_url(self.base_url, src))

	def handle_startendtag(self, tag, attrs):
		self.handle_starttag(tag, attrs)


def extract_script_sources(html_text, base_url):
	collector = _ScriptSourceCollector(base_url)
	try:
		collector.feed(str(html_text or ""))
		collector.close()
	except Exception:
		pass
	result = []
	for source in collector.sources:
		if source not in result:
			result.append(source)
	return result


# ---------------------------------------------------------------------------
# DOM mutation helpers
# ---------------------------------------------------------------------------

def _is_ancestor(ancestor, node):
	current = node
	while current is not None:
		if current is ancestor:
			return True
		current = current.parent
	return False


def _check_insertable(ctx, parent, child):
	if not isinstance(parent, (DOMElement, DOMDocument, DOMDocumentFragment)):
		raise ctx.runtime.error("HierarchyRequestError", "This node type does not support children.")
	if child is parent or _is_ancestor(child, parent):
		raise ctx.runtime.error("HierarchyRequestError", "The new child contains the parent.")
	if isinstance(child, DOMDocument):
		raise ctx.runtime.error("HierarchyRequestError", "A Document cannot be inserted into another node.")


def _insert_one(parent, child, ref, inserted):
	old_parent = child.parent
	if old_parent is not None:
		try:
			old_parent.children.remove(child)
		except ValueError:
			pass
		child.parent = None
		if old_parent is not parent:
			old_parent._mark()
	index = len(parent.children)
	if ref is not None:
		try:
			index = parent.children.index(ref)
		except ValueError:
			raise ValueError("reference node is not a child")
	parent.children.insert(index, child)
	child.parent = parent
	inserted.append(child)


def _apply_insert(parent, nodes, ref):
	session = parent.dom
	inserted = []
	moved_ref = False
	for node in list(nodes):
		if isinstance(node, DOMDocumentFragment):
			fragment_children = list(node.children)
			for item in fragment_children:
				node.children.remove(item)
				item.parent = None
				_insert_one(parent, item, ref, inserted)
			node._mark()
		else:
			_insert_one(parent, node, ref, inserted)
	if inserted:
		parent._mark()
		if session is not None:
			session._on_nodes_inserted(inserted)
	return inserted


def _detach_from_parent(node):
	parent = node.parent
	if parent is None:
		return
	try:
		parent.children.remove(node)
	except ValueError:
		pass
	node.parent = None
	if getattr(parent, "dom", None) is not None:
		parent._mark()


def _node_append_child(ctx, this, args):
	child = _arg(args, 0)
	if not isinstance(child, DOMNode):
		raise ctx.runtime.error("TypeError", "Failed to execute 'appendChild': parameter 1 is not of type 'Node'.")
	_check_insertable(ctx, this, child)
	_apply_insert(this, [child], None)
	return child


def _node_insert_before(ctx, this, args):
	child = _arg(args, 0)
	ref = _arg(args, 1, None)
	if not isinstance(child, DOMNode):
		raise ctx.runtime.error("TypeError", "Failed to execute 'insertBefore': parameter 1 is not of type 'Node'.")
	if ref is UNDEFINED:
		ref = None
	if ref is not None:
		if not isinstance(ref, DOMNode):
			raise ctx.runtime.error("TypeError", "Reference node must be a Node.")
		if ref.parent is not this:
			raise ctx.runtime.error("NotFoundError", "The node before which the new node is to be inserted is not a child of this node.")
	_check_insertable(ctx, this, child)
	_apply_insert(this, [child], ref)
	return child


def _node_remove_child(ctx, this, args):
	child = _arg(args, 0)
	if not isinstance(child, DOMNode):
		raise ctx.runtime.error("TypeError", "Failed to execute 'removeChild': parameter 1 is not of type 'Node'.")
	if child.parent is not this:
		raise ctx.runtime.error("NotFoundError", "The node to be removed is not a child of this node.")
	_detach_from_parent(child)
	this._mark()
	return child


def _node_replace_child(ctx, this, args):
	new_child = _arg(args, 0)
	old_child = _arg(args, 1)
	if not isinstance(new_child, DOMNode) or not isinstance(old_child, DOMNode):
		raise ctx.runtime.error("TypeError", "replaceChild requires two nodes.")
	if old_child.parent is not this:
		raise ctx.runtime.error("NotFoundError", "The node to be replaced is not a child of this node.")
	_check_insertable(ctx, this, new_child)
	if new_child is old_child:
		return old_child
	_apply_insert(this, [new_child], old_child)
	try:
		this.children.remove(old_child)
	except ValueError:
		pass
	old_child.parent = None
	this._mark()
	return old_child


def _clone_node_value(session, node, deep):
	if isinstance(node, DOMComment):
		return DOMComment(session, node.data)
	if isinstance(node, DOMText):
		return DOMText(session, node.data)
	if isinstance(node, DOMElement):
		clone = session._make_element(node.tag, dict(node.attrs))
		clone.input_value = node.input_value
		clone.checked_state = node.checked_state
		clone.selected_state = node.selected_state
		if node.dom is not None:
			session._compile_element_handlers(clone)
		if deep:
			for child in node.children:
				cloned_child = _clone_node_value(session, child, True)
				cloned_child.parent = clone
				clone.children.append(cloned_child)
		return clone
	if isinstance(node, DOMDocumentFragment):
		clone = DOMDocumentFragment(session)
		if deep:
			for child in node.children:
				cloned_child = _clone_node_value(session, child, True)
				cloned_child.parent = clone
				clone.children.append(cloned_child)
		return clone
	if isinstance(node, DOMDocument):
		clone = DOMDocument(session)
		if deep:
			for child in node.children:
				cloned_child = _clone_node_value(session, child, True)
				cloned_child.parent = clone
				clone.children.append(cloned_child)
		return clone
	return None


def _node_clone_node(ctx, this, args):
	deep = to_boolean(_arg(args, 0, False))
	clone = _clone_node_value(this.dom, this, deep)
	if clone is None:
		return None
	return clone


def _node_contains(ctx, this, args):
	other = _arg(args, 0)
	if not isinstance(other, DOMNode):
		return False
	return _is_ancestor(this, other)


def _node_has_child_nodes(ctx, this, args):
	return bool(this.children)


def _node_normalize(ctx, this, args):
	merged = []
	previous_text = None
	for child in list(this.children):
		if isinstance(child, DOMText) and not isinstance(child, DOMComment):
			if child.data == "":
				child.parent = None
				continue
			if previous_text is not None:
				previous_text.data += child.data
				child.parent = None
				continue
			previous_text = child
			merged.append(child)
		else:
			previous_text = None
			merged.append(child)
	if len(merged) != len(this.children):
		this.children = merged
		this._mark()
	for child in list(this.children):
		if isinstance(child, (DOMElement, DOMDocumentFragment)):
			_node_normalize(ctx, child, [])
	return UNDEFINED


def _node_get_root_node(ctx, this, args):
	node = this
	while node.parent is not None:
		node = node.parent
	return node


def _node_append(ctx, this, args):
	nodes = []
	for value in args:
		if isinstance(value, DOMNode):
			nodes.append(value)
		else:
			nodes.append(DOMText(this.dom, _js_str(ctx, value)))
	for node in nodes:
		if isinstance(node, DOMNode):
			_check_insertable(ctx, this, node)
	_apply_insert(this, nodes, None)
	return UNDEFINED


def _node_prepend(ctx, this, args):
	nodes = []
	for value in args:
		if isinstance(value, DOMNode):
			nodes.append(value)
		else:
			nodes.append(DOMText(this.dom, _js_str(ctx, value)))
	for node in nodes:
		if isinstance(node, DOMNode):
			_check_insertable(ctx, this, node)
	ref = this.children[0] if this.children else None
	_apply_insert(this, nodes, ref)
	return UNDEFINED


def _node_before(ctx, this, args):
	parent = this.parent
	if parent is None:
		return UNDEFINED
	nodes = []
	for value in args:
		nodes.append(value if isinstance(value, DOMNode) else DOMText(this.dom, _js_str(ctx, value)))
	for node in nodes:
		if isinstance(node, DOMNode):
			_check_insertable(ctx, parent, node)
	_apply_insert(parent, nodes, this)
	return UNDEFINED


def _node_after(ctx, this, args):
	parent = this.parent
	if parent is None:
		return UNDEFINED
	nodes = []
	for value in args:
		nodes.append(value if isinstance(value, DOMNode) else DOMText(this.dom, _js_str(ctx, value)))
	for node in nodes:
		if isinstance(node, DOMNode):
			_check_insertable(ctx, parent, node)
	try:
		index = parent.children.index(this) + 1
	except ValueError:
		index = len(parent.children)
	ref = parent.children[index] if index < len(parent.children) else None
	_apply_insert(parent, nodes, ref)
	return UNDEFINED


def _node_replace_with(ctx, this, args):
	parent = this.parent
	if parent is None:
		return UNDEFINED
	nodes = []
	for value in args:
		nodes.append(value if isinstance(value, DOMNode) else DOMText(this.dom, _js_str(ctx, value)))
	for node in nodes:
		if isinstance(node, DOMNode):
			_check_insertable(ctx, parent, node)
	_apply_insert(parent, nodes, this)
	_detach_from_parent(this)
	parent._mark()
	return UNDEFINED


def _node_remove(ctx, this, args):
	parent = this.parent
	if parent is not None:
		_detach_from_parent(this)
		parent._mark()
	return UNDEFINED


def _node_replace_children(ctx, this, args):
	_clean_children(this)
	nodes = []
	for value in args:
		nodes.append(value if isinstance(value, DOMNode) else DOMText(this.dom, _js_str(ctx, value)))
	for node in nodes:
		if isinstance(node, DOMNode):
			_check_insertable(ctx, this, node)
	_apply_insert(this, nodes, None)
	return UNDEFINED


def _clean_children(node):
	for child in list(node.children):
		child.parent = None
	node.children = []
	node._mark()


def _node_query_selector(ctx, this, args):
	text = _js_str(ctx, _arg(args, 0))
	try:
		return _selector_query(this, text, first_only=True)
	except SelectorError as error:
		raise ctx.runtime.error("SyntaxError", str(error))


def _node_query_selector_all(ctx, this, args):
	text = _js_str(ctx, _arg(args, 0))
	try:
		return DOMCollection(ctx.runtime, _selector_query(this, text, first_only=False))
	except SelectorError as error:
		raise ctx.runtime.error("SyntaxError", str(error))


def _node_get_elements_by_tag_name(ctx, this, args):
	tag = _js_str(ctx, _arg(args, 0)).lower()
	if tag == "*":
		return DOMCollection(ctx.runtime, list(_iter_descendant_elements(this)))
	return DOMCollection(ctx.runtime, [el for el in _iter_descendant_elements(this) if el.tag == tag])


def _node_get_elements_by_class_name(ctx, this, args):
	names = _js_str(ctx, _arg(args, 0)).split()
	if not names:
		return DOMCollection(ctx.runtime, [])
	result = []
	for el in _iter_descendant_elements(this):
		classes = str(el.attrs.get("class", "")).split()
		if all(name in classes for name in names):
			result.append(el)
	return DOMCollection(ctx.runtime, result)


def _node_get_element_by_id(ctx, this, args):
	target = _js_str(ctx, _arg(args, 0))
	if not target:
		return None
	for el in _iter_descendant_elements(this):
		if el.attrs.get("id") == target:
			return el
	return None


# ---------------------------------------------------------------------------
# Element APIs
# ---------------------------------------------------------------------------

def _element_get_attribute(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0)).lower()
	if name not in this.attrs:
		return None
	return this.attrs.get(name)


def _element_set_attribute(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0)).lower()
	value = _js_str(ctx, _arg(args, 1))
	if not name:
		raise ctx.runtime.error("InvalidCharacterError", "Attribute name cannot be empty.")
	this.attrs[name] = value
	if name == "style" and this._style_obj is not None:
		this._style_obj._load()
	if name.startswith("on") and this.dom is not None:
		this.dom._compile_handler(this, name, value)
	this._mark()


def _element_remove_attribute(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0)).lower()
	this.attrs.pop(name, None)
	if name.startswith("on"):
		this.props.pop(name, None)
	if name == "style" and this._style_obj is not None:
		this._style_obj._load()
	this._mark()


def _element_has_attribute(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0)).lower()
	return name in this.attrs


def _element_toggle_attribute(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0)).lower()
	force = _arg(args, 1)
	if force is UNDEFINED:
		if name in this.attrs:
			this.attrs.pop(name, None)
			this._mark()
			return False
		this.attrs[name] = ""
		this._mark()
		return True
	if to_boolean(force):
		this.attrs[name] = ""
		this._mark()
		return True
	this.attrs.pop(name, None)
	this._mark()
	return False


def _element_get_attribute_names(ctx, this, args):
	return JSArray(ctx.runtime, list(this.attrs.keys()))


def _element_matches(ctx, this, args):
	text = _js_str(ctx, _arg(args, 0))
	try:
		return matches_selector_list(this, parse_selector_list(text))
	except SelectorError as error:
		raise ctx.runtime.error("SyntaxError", str(error))


def _element_closest(ctx, this, args):
	text = _js_str(ctx, _arg(args, 0))
	try:
		selectors = parse_selector_list(text)
	except SelectorError as error:
		raise ctx.runtime.error("SyntaxError", str(error))
	node = this
	while isinstance(node, DOMElement):
		if matches_selector_list(node, selectors):
			return node
		node = node.parent
	return None


def _element_focus(ctx, this, args):
	if this.dom is not None:
		this.dom.focus(this)
	return UNDEFINED


def _element_blur(ctx, this, args):
	if this.dom is not None:
		this.dom.blur(this)
	return UNDEFINED


def _element_click(ctx, this, args):
	if this.dom is not None:
		this.dom.click(this)
	return UNDEFINED


def _element_scroll_into_view(ctx, this, args):
	return UNDEFINED


def _element_get_bounding_client_rect(ctx, this, args):
	obj = JSObject(ctx.runtime.object_proto, "DOMRect")
	obj.props.update({
		"x": 0, "y": 0, "top": 0, "left": 0, "right": 0, "bottom": 0,
		"width": 0, "height": 0,
	})
	obj.props["toJSON"] = _native(ctx.runtime, "toJSON", lambda c, t, a: t, 0)
	return obj


def _element_get_client_rects(ctx, this, args):
	return DOMCollection(ctx.runtime, [_element_get_bounding_client_rect(ctx, this, [])])


def _insert_adjacent_nodes(session, target, position, nodes):
	pos = str(position or "").lower()
	if pos == "beforebegin":
		parent = target.parent
		if parent is not None:
			_apply_insert(parent, nodes, target)
	elif pos == "afterbegin":
		ref = target.children[0] if target.children else None
		_apply_insert(target, nodes, ref)
	elif pos == "beforeend":
		_apply_insert(target, nodes, None)
	elif pos == "afterend":
		parent = target.parent
		if parent is not None:
			try:
				index = parent.children.index(target) + 1
			except ValueError:
				index = len(parent.children)
			ref = parent.children[index] if index < len(parent.children) else None
			_apply_insert(parent, nodes, ref)
	else:
		raise ValueError("Invalid position")


def _element_insert_adjacent_html(ctx, this, args):
	position = _js_str(ctx, _arg(args, 0))
	markup = _js_str(ctx, _arg(args, 1))
	if this.dom is None:
		return UNDEFINED
	fragment = this.dom._parse_fragment(markup, context=this)
	nodes = list(fragment.children)
	fragment.children = []
	for node in nodes:
		node.parent = None
	try:
		_insert_adjacent_nodes(this.dom, this, position, nodes)
	except ValueError as error:
		raise ctx.runtime.error("SyntaxError", str(error))
	return UNDEFINED


def _element_insert_adjacent_element(ctx, this, args):
	position = _js_str(ctx, _arg(args, 0))
	node = _arg(args, 1)
	if not isinstance(node, DOMNode):
		raise ctx.runtime.error("TypeError", "insertAdjacentElement requires a Node.")
	if node is this or _is_ancestor(node, this):
		return None
	try:
		_insert_adjacent_nodes(this.dom, this, position, [node])
	except ValueError:
		return None
	return node


def _element_insert_adjacent_text(ctx, this, args):
	position = _js_str(ctx, _arg(args, 0))
	text = _js_str(ctx, _arg(args, 1))
	node = DOMText(this.dom, text)
	try:
		_insert_adjacent_nodes(this.dom, this, position, [node])
	except ValueError:
		return UNDEFINED
	return UNDEFINED


def _element_get_attribute_ns(ctx, this, args):
	return _element_get_attribute(ctx, this, [_arg(args, 1)])


def _element_set_attribute_ns(ctx, this, args):
	return _element_set_attribute(ctx, this, [_arg(args, 1), _arg(args, 2)])


def _element_animate(ctx, this, args):
	obj = JSObject(ctx.runtime.object_proto, "Animation")
	obj.props["cancel"] = _native(ctx.runtime, "cancel", lambda c, t, a: UNDEFINED, 0)
	obj.props["finish"] = _native(ctx.runtime, "finish", lambda c, t, a: UNDEFINED, 0)
	obj.props["play"] = _native(ctx.runtime, "play", lambda c, t, a: UNDEFINED, 0)
	obj.props["pause"] = _native(ctx.runtime, "pause", lambda c, t, a: UNDEFINED, 0)
	obj.props["finished"] = ctx.runtime.promise_of(UNDEFINED)
	return obj


# ---------------------------------------------------------------------------
# Document APIs
# ---------------------------------------------------------------------------

def _document_create_element(ctx, this, args):
	tag = _js_str(ctx, _arg(args, 0)).strip()
	if not tag:
		raise ctx.runtime.error("InvalidCharacterError", "Tag name cannot be empty.")
	return this.dom._make_element(tag.lower())


def _document_create_element_ns(ctx, this, args):
	return _document_create_element(ctx, this, [_arg(args, 1)])


def _document_create_text_node(ctx, this, args):
	return DOMText(this.dom, _js_str(ctx, _arg(args, 0)))


def _document_create_comment(ctx, this, args):
	return DOMComment(this.dom, _js_str(ctx, _arg(args, 0)))


def _document_create_document_fragment(ctx, this, args):
	return DOMDocumentFragment(this.dom)


def _document_get_elements_by_name(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0))
	return DOMCollection(ctx.runtime, [el for el in _iter_elements(this) if el.attrs.get("name") == name])


def _document_write_value(ctx, args):
	return "".join(_js_str(ctx, value) for value in args)


def _document_write(ctx, this, args):
	if this.dom is None:
		return UNDEFINED
	text = _document_write_value(ctx, args)
	fragment = this.dom._parse_fragment(text)
	body = this.get_body()
	target = body if body is not None else this
	nodes = list(fragment.children)
	fragment.children = []
	for node in nodes:
		node.parent = None
	_apply_insert(target, nodes, None)
	return UNDEFINED


def _document_writeln(ctx, this, args):
	args = list(args) + ["\n"]
	return _document_write(ctx, this, args)


def _document_import_node(ctx, this, args):
	node = _arg(args, 0)
	if not isinstance(node, DOMNode):
		raise ctx.runtime.error("TypeError", "importNode requires a Node.")
	deep = to_boolean(_arg(args, 1, False))
	return _clone_node_value(this.dom, node, deep)


def _document_adopt_node(ctx, this, args):
	node = _arg(args, 0)
	if not isinstance(node, DOMNode):
		raise ctx.runtime.error("TypeError", "adoptNode requires a Node.")
	_detach_from_parent(node)
	return node


def _document_create_event(ctx, this, args):
	interface = _js_str(ctx, _arg(args, 0)).lower()
	if "mouse" in interface:
		kind = "mouse"
	elif "keyboard" in interface:
		kind = "keyboard"
	elif "custom" in interface:
		kind = "custom"
	elif "hashchange" in interface:
		kind = "hashchange"
	elif "popstate" in interface:
		kind = "popstate"
	else:
		kind = "event"
	return this.dom._new_event(kind)


def _document_has_focus(ctx, this, args):
	return True


def _document_get_selection(ctx, this, args):
	obj = JSObject(ctx.runtime.object_proto, "Selection")
	noop = _native(ctx.runtime, "noop", lambda c, t, a: UNDEFINED, 0)
	for name in ("removeAllRanges", "addRange", "empty", "collapse", "collapseToStart", "collapseToEnd", "selectAllChildren"):
		obj.props[name] = noop
	obj.props["toString"] = _native(ctx.runtime, "toString", lambda c, t, a: "", 0)
	return obj


def _document_element_from_point(ctx, this, args):
	return this.dom.document.get_body() if this.dom is not None else None


def _text_split_text(ctx, this, args):
	try:
		offset = max(0, int(to_number(ctx, _arg(args, 0))))
	except Exception:
		offset = 0
	offset = min(offset, len(this.data))
	rest = this.data[offset:]
	this.data = this.data[:offset]
	new_node = DOMText(this.dom, rest)
	new_node.parent = this.parent
	if this.parent is not None:
		try:
			index = this.parent.children.index(this)
		except ValueError:
			index = len(this.parent.children) - 1
		this.parent.children.insert(index + 1, new_node)
		this.parent._mark()
	this._mark()
	return new_node


# ---------------------------------------------------------------------------
# CSSStyleDeclaration / DOMTokenList methods
# ---------------------------------------------------------------------------

def _style_get_property_value(ctx, this, args):
	prop = _js_str(ctx, _arg(args, 0)).lower()
	if this.read_only:
		return this._computed.get(prop, "")
	if this.element is not None:
		# Keep in sync if the style attribute was edited directly.
		attr_decl = parse_declarations(this.element.attrs.get("style", ""))
		if attr_decl != this.decl:
			this.decl = attr_decl
	return this.decl.get(prop, "")


def _style_set_property(ctx, this, args):
	if this.read_only:
		return UNDEFINED
	prop = _js_str(ctx, _arg(args, 0)).lower()
	if not prop:
		return UNDEFINED
	value = _js_str(ctx, _arg(args, 1)).strip()
	priority = _js_str(ctx, _arg(args, 2)).strip().lower() if len(args) > 2 else ""
	if value == "":
		this.decl.pop(prop, None)
	else:
		if priority == "important":
			value = value + " !important"
		this.decl[prop] = value
	this._write()
	return UNDEFINED


def _style_remove_property(ctx, this, args):
	prop = _js_str(ctx, _arg(args, 0)).lower()
	if this.read_only:
		return ""
	if this.element is not None:
		attr_decl = parse_declarations(this.element.attrs.get("style", ""))
		if attr_decl != this.decl:
			this.decl = attr_decl
	old = this.decl.pop(prop, "")
	this._write()
	return old


def _style_get_property_priority(ctx, this, args):
	prop = _js_str(ctx, _arg(args, 0)).lower()
	value = _style_get_property_value(ctx, this, [prop])
	if isinstance(value, str) and re.search(r"!important\s*$", value, re.I):
		return "important"
	return ""


def _style_item(ctx, this, args):
	try:
		index = int(to_number(ctx, _arg(args, 0)))
	except Exception:
		return ""
	if this.read_only:
		keys = list(this._computed.keys())
	else:
		keys = list(this.decl.keys())
	return keys[index] if 0 <= index < len(keys) else ""


def _style_to_string(ctx, this, args):
	if this.read_only:
		return "; ".join("%s: %s" % (k, v) for k, v in this._computed.items())
	return this.element.attrs.get("style", "") if this.element is not None else ""


def _token_add(ctx, this, args):
	tokens = this._tokens()
	changed = False
	for raw in args:
		token = _js_str(ctx, raw)
		if not token or any(ch.isspace() for ch in token):
			raise ctx.runtime.error("SyntaxError", "The token provided must not be empty or contain whitespace.")
		if token not in tokens:
			tokens.append(token)
			changed = True
	if changed:
		this._write(tokens)
	return UNDEFINED


def _token_remove(ctx, this, args):
	tokens = this._tokens()
	changed = False
	for raw in args:
		token = _js_str(ctx, raw)
		if not token or any(ch.isspace() for ch in token):
			raise ctx.runtime.error("SyntaxError", "The token provided must not be empty or contain whitespace.")
		while token in tokens:
			tokens.remove(token)
			changed = True
	if changed:
		this._write(tokens)
	return UNDEFINED


def _token_toggle(ctx, this, args):
	token = _js_str(ctx, _arg(args, 0))
	if not token or any(ch.isspace() for ch in token):
		raise ctx.runtime.error("SyntaxError", "The token provided must not be empty or contain whitespace.")
	force = _arg(args, 1)
	tokens = this._tokens()
	if force is UNDEFINED:
		if token in tokens:
			tokens.remove(token)
			this._write(tokens)
			return False
		tokens.append(token)
		this._write(tokens)
		return True
	if to_boolean(force):
		if token not in tokens:
			tokens.append(token)
			this._write(tokens)
		return True
	while token in tokens:
		tokens.remove(token)
	this._write(tokens)
	return False


def _token_replace(ctx, this, args):
	old = _js_str(ctx, _arg(args, 0))
	new = _js_str(ctx, _arg(args, 1))
	tokens = this._tokens()
	if old not in tokens:
		return False
	if old == new:
		return True
	index = tokens.index(old)
	while old in tokens:
		tokens.remove(old)
	if new and new not in tokens:
		tokens.insert(min(index, len(tokens)), new)
	this._write(tokens)
	return True


def _token_contains(ctx, this, args):
	return _js_str(ctx, _arg(args, 0)) in this._tokens()


def _token_item(ctx, this, args):
	try:
		index = int(to_number(ctx, _arg(args, 0)))
	except Exception:
		return None
	tokens = this._tokens()
	return tokens[index] if 0 <= index < len(tokens) else None


def _token_for_each(ctx, this, args):
	callback = _arg(args, 0)
	this_arg = _arg(args, 1, UNDEFINED)
	if not is_callable(callback):
		return UNDEFINED
	for entry in list(this._tokens()):
		ctx.runtime.call(ctx, callback, this_arg, [entry, this])
	return UNDEFINED


def _token_to_string(ctx, this, args):
	return this.element.attrs.get("class", "")


def _token_supports(ctx, this, args):
	return False


def _token_entries(ctx, this, args):
	tokens = this._tokens()
	return _iter_from_list(ctx.runtime, [DOMIteratorPair(ctx.runtime, i, token) for i, token in enumerate(tokens)])


def _token_keys(ctx, this, args):
	return JSArray(ctx.runtime, list(range(len(this._tokens()))))


def _token_values(ctx, this, args):
	return JSArray(ctx.runtime, list(this._tokens()))


class DOMIteratorPair(JSArray):
	def __init__(self, runtime, index, value):
		super().__init__(runtime, [index, value])

# ---------------------------------------------------------------------------
# Iterators and events
# ---------------------------------------------------------------------------

def _iter_result(rt, value=UNDEFINED, done=False):
	obj = JSObject(rt.object_proto, "Object")
	obj.props["value"] = value
	obj.props["done"] = bool(done)
	return obj


def _iter_from_list(rt, items):
	items = list(items)
	state = {"index": 0}
	obj = JSObject(rt.object_proto, "Iterator")

	def next_fn(ctx, this, args):
		index = state["index"]
		if index >= len(items):
			return _iter_result(rt, UNDEFINED, True)
		state["index"] = index + 1
		return _iter_result(rt, items[index], False)

	obj.props["next"] = _native(rt, "next", next_fn, 0)
	obj.props["@@iterator"] = _native(rt, "@@iterator", lambda ctx, this, args: obj, 0)
	return obj


class DOMEvent(JSObject):
	class_name = "Event"

	def __init__(self, session, kind="event", event_type="", init=None, class_name=None):
		rt = session.rt
		proto = session.event_protos.get(kind, session.event_proto)
		super().__init__(proto, class_name or getattr(proto, "class_name", "Event"))
		self.session = session
		self.kind = kind
		self._stop_propagation = False
		self._stop_immediate = False
		self._dispatching = False
		self._path = []
		self._passive = False
		self.props["type"] = str(event_type or "")
		self.props["bubbles"] = False
		self.props["cancelable"] = False
		self.props["composed"] = False
		self.props["defaultPrevented"] = False
		self.props["eventPhase"] = 0
		self.props["currentTarget"] = None
		self.props["target"] = None
		self.props["isTrusted"] = False
		self.props["timeStamp"] = (time.monotonic() - getattr(rt, "_start_time", time.monotonic())) * 1000.0
		session._apply_event_init(self, kind, init if init is not None else UNDEFINED)

	def get_own(self, ctx, key):
		if key in self.props:
			return self.props[key]
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key in self.props:
			return True
		return super().has_own(key)

	def own_keys(self):
		keys = super().own_keys()
		for key in self.props:
			if key not in keys:
				keys.append(key)
		return keys


def _event_target_store(session, target):
	if target is session.rt.global_object:
		return session.window_listeners
	store = getattr(target, "_listeners", None)
	if store is None:
		store = {}
		try:
			setattr(target, "_listeners", store)
		except Exception:
			pass
	return store


def _listener_options(ctx, options):
	capture = False
	once = False
	passive = False
	if options is not UNDEFINED and options is not None:
		if isinstance(options, JSObject):
			try:
				value = ctx.runtime.get_prop(ctx, options, "capture")
				if value is not UNDEFINED:
					capture = to_boolean(value)
				value = ctx.runtime.get_prop(ctx, options, "once")
				if value is not UNDEFINED:
					once = to_boolean(value)
				value = ctx.runtime.get_prop(ctx, options, "passive")
				if value is not UNDEFINED:
					passive = to_boolean(value)
			except ThrowSignal:
				pass
		else:
			capture = to_boolean(options)
	return capture, once, passive


def _event_target_add(ctx, this, args):
	event_type = _js_str(ctx, _arg(args, 0))
	callback = _arg(args, 1)
	if not event_type or callback is None or callback is UNDEFINED:
		return UNDEFINED
	if not is_callable(callback) and not isinstance(callback, JSObject):
		return UNDEFINED
	capture, once, passive = _listener_options(ctx, _arg(args, 2))
	store = _event_target_store(ctx.runtime._dom_session, this)
	entries = store.setdefault(event_type, [])
	for entry in entries:
		if entry["callback"] is callback and entry["capture"] == capture:
			return UNDEFINED
	entries.append({
		"callback": callback, "capture": capture, "once": once, "passive": passive,
	})
	return UNDEFINED


def _event_target_remove(ctx, this, args):
	event_type = _js_str(ctx, _arg(args, 0))
	callback = _arg(args, 1)
	if not event_type:
		return UNDEFINED
	capture, _once, _passive = _listener_options(ctx, _arg(args, 2))
	store = _event_target_store(ctx.runtime._dom_session, this)
	entries = store.get(event_type)
	if not entries:
		return UNDEFINED
	for index, entry in enumerate(list(entries)):
		if entry["callback"] is callback and entry["capture"] == capture:
			try:
				entries.remove(entry)
			except ValueError:
				pass
			break
	if not entries:
		store.pop(event_type, None)
	return UNDEFINED


def _event_target_dispatch(ctx, this, args):
	event = _arg(args, 0)
	if not isinstance(event, DOMEvent):
		raise ctx.runtime.error("TypeError", "dispatchEvent requires an Event.")
	return ctx.runtime._dom_session.dispatch_event(this, event, trusted=False)


def _install_event_target_methods(rt, proto):
	proto.props["addEventListener"] = _native(rt, "addEventListener", _event_target_add, 2)
	proto.props["removeEventListener"] = _native(rt, "removeEventListener", _event_target_remove, 2)
	proto.props["dispatchEvent"] = _native(rt, "dispatchEvent", _event_target_dispatch, 1)


def _event_prevent_default(ctx, this, args):
	if getattr(this, "_passive", False):
		return UNDEFINED
	if this.props.get("cancelable", False):
		this.props["defaultPrevented"] = True
	return UNDEFINED


def _event_stop_propagation(ctx, this, args):
	this._stop_propagation = True
	return UNDEFINED


def _event_stop_immediate(ctx, this, args):
	this._stop_propagation = True
	this._stop_immediate = True
	return UNDEFINED


def _event_composed_path(ctx, this, args):
	path = getattr(this, "_path", [])
	result = []
	for item in path:
		if item is ctx.runtime.global_object:
			result.append(ctx.runtime.global_object)
		else:
			result.append(item)
	return JSArray(ctx.runtime, result)


def _event_init_event(ctx, this, args):
	this.props["type"] = _js_str(ctx, _arg(args, 0))
	this.props["bubbles"] = to_boolean(_arg(args, 1, False))
	this.props["cancelable"] = to_boolean(_arg(args, 2, False))
	this._stop_propagation = False
	this._stop_immediate = False
	this.props["defaultPrevented"] = False
	return UNDEFINED


def _event_init_custom_event(ctx, this, args):
	this.props["type"] = _js_str(ctx, _arg(args, 0))
	this.props["bubbles"] = to_boolean(_arg(args, 1, False))
	this.props["cancelable"] = to_boolean(_arg(args, 2, False))
	this.props["detail"] = _arg(args, 3, None)
	return UNDEFINED


def _event_default_prevented_get(ctx, this, args):
	return bool(this.props.get("defaultPrevented", False))


def _event_return_value_get(ctx, this, args):
	return not bool(this.props.get("defaultPrevented", False))


def _event_return_value_set(ctx, this, args):
	value = _arg(args, 0, True)
	if not to_boolean(value):
		_event_prevent_default(ctx, this, [])
	return UNDEFINED


def _event_cancel_bubble_get(ctx, this, args):
	return bool(getattr(this, "_stop_propagation", False))


def _event_cancel_bubble_set(ctx, this, args):
	if to_boolean(_arg(args, 0, False)):
		this._stop_propagation = True
	return UNDEFINED


def _event_src_element_get(ctx, this, args):
	return this.props.get("target")


def _event_target_props_get(ctx, this, args):
	return this.props.get("target")


def _event_current_target_get(ctx, this, args):
	return this.props.get("currentTarget")


def _event_phase_get(ctx, this, args):
	return this.props.get("eventPhase", 0)


def _event_modifier_state(ctx, this, args):
	key = _js_str(ctx, _arg(args, 0))
	mapping = {
		"Control": "ctrlKey", "Shift": "shiftKey", "Alt": "altKey", "Meta": "metaKey",
		"AltGraph": "altKey",
	}
	return bool(this.props.get(mapping.get(key, ""), False))


def _event_composed_get(ctx, this, args):
	return bool(this.props.get("composed", False))


def _install_event_classes(session):
	rt = session.rt
	event_proto = JSObject(rt.object_proto, "Event")
	session.event_proto = event_proto
	session.event_protos = {}

	_install_event_target_methods(rt, session.event_target_proto)

	for name, fn, length in (
		("preventDefault", _event_prevent_default, 0),
		("stopPropagation", _event_stop_propagation, 0),
		("stopImmediatePropagation", _event_stop_immediate, 0),
		("composedPath", _event_composed_path, 0),
		("initEvent", _event_init_event, 1),
	):
		event_proto.props[name] = _native(rt, name, fn, length)
	event_proto.getters["defaultPrevented"] = _native(rt, "get defaultPrevented", _event_default_prevented_get, 0)
	event_proto.getters["returnValue"] = _native(rt, "get returnValue", _event_return_value_get, 0)
	event_proto.setters["returnValue"] = _native(rt, "set returnValue", _event_return_value_set, 1)
	event_proto.getters["cancelBubble"] = _native(rt, "get cancelBubble", _event_cancel_bubble_get, 0)
	event_proto.setters["cancelBubble"] = _native(rt, "set cancelBubble", _event_cancel_bubble_set, 1)
	event_proto.getters["srcElement"] = _native(rt, "get srcElement", _event_src_element_get, 0)
	event_proto.getters["target"] = _native(rt, "get target", _event_target_props_get, 0)
	event_proto.getters["currentTarget"] = _native(rt, "get currentTarget", _event_current_target_get, 0)
	event_proto.getters["eventPhase"] = _native(rt, "get eventPhase", _event_phase_get, 0)
	event_proto.getters["composed"] = _native(rt, "get composed", _event_composed_get, 0)

	def make_proto(name, parent=None):
		proto = JSObject(parent or event_proto, name)
		return proto

	events = {
		"event": ("Event", event_proto),
		"customevent": ("CustomEvent", make_proto("CustomEvent")),
		"uievent": ("UIEvent", make_proto("UIEvent")),
		"mouseevent": ("MouseEvent", make_proto("MouseEvent", None)),
		"pointerevent": ("PointerEvent", make_proto("PointerEvent", None)),
		"wheelevent": ("WheelEvent", make_proto("WheelEvent", None)),
		"keyboardevent": ("KeyboardEvent", make_proto("KeyboardEvent")),
		"inputevent": ("InputEvent", make_proto("InputEvent", None)),
		"beforeinputevent": ("InputEvent", make_proto("InputEvent", None)),
		"focusevent": ("FocusEvent", make_proto("FocusEvent", None)),
		"hashchangeevent": ("HashChangeEvent", make_proto("HashChangeEvent")),
		"popstateevent": ("PopStateEvent", make_proto("PopStateEvent")),
		"messageevent": ("MessageEvent", make_proto("MessageEvent")),
		"errorevent": ("ErrorEvent", make_proto("ErrorEvent")),
		"progressevent": ("ProgressEvent", make_proto("ProgressEvent")),
		"storageevent": ("StorageEvent", make_proto("StorageEvent")),
	}
	# Mouse-related prototypes share an Event ancestor; set explicitly.
	for key in ("mouseevent", "pointerevent", "wheelevent", "inputevent", "beforeinputevent", "focusevent"):
		events[key][1].proto = events["uievent"][1] if key != "focusevent" else event_proto
	events["pointerevent"][1].proto = events["mouseevent"][1]
	events["wheelevent"][1].proto = events["mouseevent"][1]
	events["inputevent"][1].proto = events["uievent"][1]
	events["beforeinputevent"] = ("InputEvent", events["inputevent"][1])
	for key, (name, proto) in events.items():
		session.event_protos[key] = proto
		proto.props["initCustomEvent"] = _native(rt, "initCustomEvent", _event_init_custom_event, 1)
		proto.props["getModifierState"] = _native(rt, "getModifierState", _event_modifier_state, 1)

	ctor_specs = [
		("Event", "event", "Event", event_proto),
		("CustomEvent", "customevent", "CustomEvent", events["customevent"][1]),
		("UIEvent", "uievent", "UIEvent", events["uievent"][1]),
		("MouseEvent", "mouseevent", "MouseEvent", events["mouseevent"][1]),
		("PointerEvent", "pointerevent", "PointerEvent", events["pointerevent"][1]),
		("WheelEvent", "wheelevent", "WheelEvent", events["wheelevent"][1]),
		("KeyboardEvent", "keyboardevent", "KeyboardEvent", events["keyboardevent"][1]),
		("InputEvent", "inputevent", "InputEvent", events["inputevent"][1]),
		("FocusEvent", "focusevent", "FocusEvent", events["focusevent"][1]),
		("HashChangeEvent", "hashchangeevent", "HashChangeEvent", events["hashchangeevent"][1]),
		("PopStateEvent", "popstateevent", "PopStateEvent", events["popstateevent"][1]),
		("MessageEvent", "messageevent", "MessageEvent", events["messageevent"][1]),
		("ErrorEvent", "errorevent", "ErrorEvent", events["errorevent"][1]),
		("ProgressEvent", "progressevent", "ProgressEvent", events["progressevent"][1]),
		("StorageEvent", "storageevent", "StorageEvent", events["storageevent"][1]),
	]
	for name, kind, class_name, proto in ctor_specs:
		def make_ctor(cname=name, ckind=kind, cclass=class_name):
			def call_fn(ctx, this, args):
				raise ctx.runtime.error("TypeError", "Failed to construct '%s': Please use the 'new' operator." % cname)

			def construct_fn(ctx, args):
				event_type = "" if not args or args[0] is UNDEFINED else to_string(ctx, args[0])
				init = args[1] if len(args) > 1 else UNDEFINED
				return session.create_event(ckind, event_type, init, cclass)

			return _native(rt, cname, call_fn, 1, construct_fn)
		ctor = make_ctor()
		ctor.props["prototype"] = proto
		proto.props["constructor"] = ctor
		rt.global_object.props[name] = ctor

	# EventTarget constructor
	def event_target_call(ctx, this, args):
		raise ctx.runtime.error("TypeError", "Illegal constructor")

	def event_target_construct(ctx, args):
		obj = JSObject(session.event_target_proto, "EventTarget")
		obj._listeners = {}
		return obj

	event_target_ctor = _native(rt, "EventTarget", event_target_call, 0, event_target_construct)
	event_target_ctor.props["prototype"] = session.event_target_proto
	session.event_target_proto.props["constructor"] = event_target_ctor
	rt.global_object.props["EventTarget"] = event_target_ctor


def _event_init_read(session, init, key, default=UNDEFINED):
	if not isinstance(init, JSObject):
		return default
	ctx = session.rt.current_ctx()
	try:
		value = session.rt.get_prop(ctx, init, key)
	except ThrowSignal:
		return default
	return default if value is UNDEFINED else value

# ---------------------------------------------------------------------------
# URL, URLSearchParams, Headers, FormData, Request, Response, Abort, Storage
# ---------------------------------------------------------------------------

def _py_to_js(rt, value):
	if value is None:
		return None
	if isinstance(value, bool):
		return value
	if isinstance(value, (int, float)):
		return value
	if isinstance(value, str):
		return value
	if isinstance(value, (list, tuple)):
		return JSArray(rt, [_py_to_js(rt, item) for item in value])
	if isinstance(value, dict):
		obj = JSObject(rt.object_proto, "Object")
		for key, item in value.items():
			obj.props[str(key)] = _py_to_js(rt, item)
		return obj
	return value


def _url_from_parts(parts):
	return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, parts.fragment))


def _url_parse(raw, base=None):
	text = str(raw)
	if base is not None:
		text = _resolve_url(str(base), text)
	else:
		text = text.strip()
		if not text:
			raise ValueError("Invalid URL")
	parts = _url_parts(text)
	if not parts.scheme:
		raise ValueError("Invalid URL: %s" % raw)
	return _url_from_parts(parts)


def _url_update(parts, **changes):
	values = {
		"scheme": parts.scheme, "netloc": parts.netloc, "path": parts.path,
		"query": parts.query, "fragment": parts.fragment,
	}
	values.update(changes)
	return urllib.parse.urlunsplit((values["scheme"], values["netloc"], values["path"], values["query"], values["fragment"]))


def _parse_data_url(url):
	text = str(url)
	if not text.lower().startswith("data:"):
		return None
	header, sep, data = text[5:].partition(",")
	if not sep:
		return None
	meta = header.split(";") if header else []
	is_base64 = any(part.strip().lower() == "base64" for part in meta[1:])
	content_type = (meta[0].strip() if meta and meta[0].strip() else "text/plain")
	if is_base64:
		import base64
		try:
			raw = base64.b64decode(urllib.parse.unquote_to_bytes(data), validate=False)
			body = raw.decode("utf-8", "replace")
		except Exception:
			body = ""
	else:
		body = urllib.parse.unquote(data)
	return body, content_type


class DOMURLSearchParams(JSObject):
	class_name = "URLSearchParams"

	def __init__(self, session, initial=None, on_change=None):
		super().__init__(session.url_search_params_proto, "URLSearchParams")
		self.session = session
		self.on_change = on_change
		self.pairs = []
		if initial is not None and initial is not UNDEFINED:
			self._init_from(session.rt.current_ctx(), initial)

	def _init_from(self, ctx, initial):
		if isinstance(initial, DOMURLSearchParams):
			self.pairs = [list(pair) for pair in initial.pairs]
		elif isinstance(initial, str):
			text = initial[1:] if initial.startswith("?") else initial
			if text:
				for name, value in urllib.parse.parse_qsl(text, keep_blank_values=True):
					self.pairs.append([name, value])
		elif isinstance(initial, JSArray):
			for item in initial.items:
				if item is HOLE:
					continue
				if isinstance(item, JSArray) and len(item.items) >= 2:
					self.pairs.append([to_string(ctx, item.items[0]), to_string(ctx, item.items[1])])
				elif isinstance(item, JSObject):
					key = ctx.runtime.get_prop(ctx, item, "0")
					value = ctx.runtime.get_prop(ctx, item, "1")
					self.pairs.append([to_string(ctx, key), to_string(ctx, value)])
		elif isinstance(initial, JSObject):
			rt = ctx.runtime
			for key in rt.own_keys(ctx, initial):
				try:
					value = rt.get_prop(ctx, initial, key)
				except ThrowSignal:
					continue
				self.pairs.append([str(key), to_string(ctx, value)])

	def _changed(self):
		if callable(self.on_change):
			self.on_change(self._query_string())

	def _query_string(self):
		return urllib.parse.urlencode([tuple(pair) for pair in self.pairs])

	def get_own(self, ctx, key):
		if key == "size":
			return len(self.pairs)
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key == "size":
			return True
		return super().has_own(key)


def _usp_append(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0))
	value = _js_str(ctx, _arg(args, 1))
	this.pairs.append([name, value])
	this._changed()
	return UNDEFINED


def _usp_delete(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0))
	value_arg = _arg(args, 1)
	if value_arg is UNDEFINED:
		this.pairs = [p for p in this.pairs if p[0] != name]
	else:
		value = _js_str(ctx, value_arg)
		this.pairs = [p for p in this.pairs if not (p[0] == name and p[1] == value)]
	this._changed()
	return UNDEFINED


def _usp_get(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0))
	for pair in this.pairs:
		if pair[0] == name:
			return pair[1]
	return None


def _usp_get_all(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0))
	return JSArray(ctx.runtime, [pair[1] for pair in this.pairs if pair[0] == name])


def _usp_has(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0))
	value_arg = _arg(args, 1)
	if value_arg is UNDEFINED:
		return any(pair[0] == name for pair in this.pairs)
	value = _js_str(ctx, value_arg)
	return any(pair[0] == name and pair[1] == value for pair in this.pairs)


def _usp_set(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0))
	value = _js_str(ctx, _arg(args, 1))
	found = False
	new_pairs = []
	for pair in this.pairs:
		if pair[0] == name:
			if not found:
				new_pairs.append([name, value])
				found = True
		else:
			new_pairs.append(pair)
	if not found:
		new_pairs.append([name, value])
	this.pairs = new_pairs
	this._changed()
	return UNDEFINED


def _usp_sort(ctx, this, args):
	this.pairs.sort(key=lambda pair: pair[0])
	this._changed()
	return UNDEFINED


def _usp_to_string(ctx, this, args):
	return this._query_string()


def _usp_for_each(ctx, this, args):
	callback = _arg(args, 0)
	this_arg = _arg(args, 1, UNDEFINED)
	if not is_callable(callback):
		return UNDEFINED
	for name, value in list(this.pairs):
		ctx.runtime.call(ctx, callback, this_arg, [value, name, this])
	return UNDEFINED


def _usp_entries(ctx, this, args):
	return _iter_from_list(ctx.runtime, [JSArray(ctx.runtime, [pair[0], pair[1]]) for pair in this.pairs])


def _usp_keys(ctx, this, args):
	return _iter_from_list(ctx.runtime, [pair[0] for pair in this.pairs])


def _usp_values(ctx, this, args):
	return _iter_from_list(ctx.runtime, [pair[1] for pair in this.pairs])


class DOMURL(JSObject):
	class_name = "URL"

	def __init__(self, session, raw, base=None):
		super().__init__(session.url_proto, "URL")
		self.session = session
		self._base = base
		self._url = _url_parse(raw, base)
		self._search_params = None

	def _sync_search_params(self):
		if self._search_params is not None:
			query = _url_parts(self._url).query
			self._search_params.pairs = [[k, v] for k, v in urllib.parse.parse_qsl(query, keep_blank_values=True)]
		return self._search_params

	def _set_query(self, query):
		parts = _url_parts(self._url)
		self._url = _url_update(parts, query=query.strip().lstrip("?"))

	def _parts(self):
		return _url_parts(self._url)

	def get_own(self, ctx, key):
		parts = self._parts()
		if key == "href":
			return self._url
		if key == "origin":
			return _url_origin(self._url)
		if key == "protocol":
			return (parts.scheme + ":") if parts.scheme else ""
		if key == "username":
			return parts.username or ""
		if key == "password":
			return parts.password or ""
		if key == "host":
			host = parts.hostname or ""
			if ":" in host and not host.startswith("["):
				host = "[" + host + "]"
			return host + ((":" + str(parts.port)) if parts.port is not None else "")
		if key == "hostname":
			return parts.hostname or ""
		if key == "port":
			return str(parts.port) if parts.port is not None else ""
		if key == "pathname":
			return parts.path or ("/" if parts.netloc else "")
		if key == "search":
			return ("?" + parts.query) if parts.query else ""
		if key == "hash":
			return ("#" + parts.fragment) if parts.fragment else ""
		if key == "searchParams":
			if self._search_params is None:
				self._search_params = DOMURLSearchParams(self.session, parts.query, self._set_query)
			return self._search_params
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key in ("href", "origin", "protocol", "username", "password", "host", "hostname", "port", "pathname", "search", "hash", "searchParams"):
			return True
		return super().has_own(key)

	def set_own(self, ctx, key, value):
		parts = self._parts()
		text = _js_str(ctx, value)
		if key == "href":
			self._url = _url_parse(text)
			self._sync_search_params()
			return
		if key == "protocol":
			scheme = text.rstrip(":").lower()
			if scheme:
				self._url = _url_update(parts, scheme=scheme)
			return
		if key == "username":
			netloc = parts.netloc
			userinfo, sep, hostport = netloc.rpartition("@")
			hostport = hostport if sep else netloc
			userinfo = text
			if parts.password:
				userinfo += ":" + parts.password
			self._url = _url_update(parts, netloc=(userinfo + "@" if userinfo else "") + hostport)
			return
		if key == "password":
			hostport = parts.netloc.split("@")[-1]
			userinfo = (parts.username or "") + (":" + text if text else "")
			self._url = _url_update(parts, netloc=(userinfo + "@" if userinfo else "") + hostport)
			return
		if key in ("host", "hostname", "port"):
			host = parts.hostname or ""
			port = parts.port
			if key == "host":
				if ":" in text and not text.startswith("["):
					host, _, port_text = text.rpartition(":")
					if port_text.isdigit():
						port = int(port_text)
					else:
						host = text
						port = None
				else:
					host = text
					port = None
			elif key == "hostname":
				host = text
			else:
				if text == "":
					port = None
				elif text.isdigit():
					port = int(text)
			userinfo = ""
			if parts.username:
				userinfo = parts.username + (":" + parts.password if parts.password else "") + "@"
			netloc = userinfo + host + ((":" + str(port)) if port is not None else "")
			self._url = _url_update(parts, netloc=netloc)
			return
		if key == "pathname":
			self._url = _url_update(parts, path=text)
			return
		if key == "search":
			self._url = _url_update(parts, query=text.lstrip("?"))
			self._sync_search_params()
			return
		if key == "hash":
			self._url = _url_update(parts, fragment=text.lstrip("#"))
			return
		super().set_own(ctx, key, value)

	def delete_own(self, key):
		return False if key in ("href", "origin", "protocol", "username", "password", "host", "hostname", "port", "pathname", "search", "hash", "searchParams") else super().delete_own(key)


def _url_to_string(ctx, this, args):
	return this._url


def _url_to_json(ctx, this, args):
	return this._url


class DOMHeaders(JSObject):
	class_name = "Headers"

	def __init__(self, session, initial=None):
		super().__init__(session.headers_proto, "Headers")
		self.session = session
		self._map = {}
		if initial is not None and initial is not UNDEFINED:
			self._init_from(session.rt.current_ctx(), initial)

	def _init_from(self, ctx, initial):
		if isinstance(initial, DOMHeaders):
			self._map = dict(initial._map)
		elif isinstance(initial, JSArray):
			for item in initial.items:
				if isinstance(item, JSArray) and len(item.items) >= 2:
					self.append(to_string(ctx, item.items[0]), to_string(ctx, item.items[1]))
				elif isinstance(item, JSObject):
					key = ctx.runtime.get_prop(ctx, item, "0")
					value = ctx.runtime.get_prop(ctx, item, "1")
					self.append(to_string(ctx, key), to_string(ctx, value))
		elif isinstance(initial, JSObject):
			for key in ctx.runtime.own_keys(ctx, initial):
				try:
					value = ctx.runtime.get_prop(ctx, initial, key)
				except ThrowSignal:
					continue
				self.append(str(key), to_string(ctx, value))

	def append(self, name, value):
		name = str(name).strip().lower()
		if not name:
			return
		value = str(value).strip()
		if name in self._map:
			self._map[name] = self._map[name] + ", " + value
		else:
			self._map[name] = value

	def set(self, name, value):
		name = str(name).strip().lower()
		if name:
			self._map[name] = str(value).strip()

	def delete(self, name):
		self._map.pop(str(name).strip().lower(), None)

	def get(self, name, default=None):
		return self._map.get(str(name).strip().lower(), default)

	def has(self, name):
		return str(name).strip().lower() in self._map


def _headers_append(ctx, this, args):
	this.append(_js_str(ctx, _arg(args, 0)), _js_str(ctx, _arg(args, 1)))
	return UNDEFINED


def _headers_set(ctx, this, args):
	this.set(_js_str(ctx, _arg(args, 0)), _js_str(ctx, _arg(args, 1)))
	return UNDEFINED


def _headers_delete(ctx, this, args):
	this.delete(_js_str(ctx, _arg(args, 0)))
	return UNDEFINED


def _headers_get(ctx, this, args):
	return this.get(_js_str(ctx, _arg(args, 0)), None)


def _headers_has(ctx, this, args):
	return this.has(_js_str(ctx, _arg(args, 0)))


def _headers_for_each(ctx, this, args):
	callback = _arg(args, 0)
	this_arg = _arg(args, 1, UNDEFINED)
	if not is_callable(callback):
		return UNDEFINED
	for name, value in list(this._map.items()):
		ctx.runtime.call(ctx, callback, this_arg, [value, name, this])
	return UNDEFINED


def _headers_keys(ctx, this, args):
	return _iter_from_list(ctx.runtime, list(this._map.keys()))


def _headers_values(ctx, this, args):
	return _iter_from_list(ctx.runtime, list(this._map.values()))


def _headers_entries(ctx, this, args):
	return _iter_from_list(ctx.runtime, [JSArray(ctx.runtime, [k, v]) for k, v in this._map.items()])


class DOMFormData(JSObject):
	class_name = "FormData"

	def __init__(self, session, form=None):
		super().__init__(session.form_data_proto, "FormData")
		self.session = session
		self.pairs = []
		if isinstance(form, DOMElement) and form.tag == "form":
			for name, value in session.form_entries(form):
				self.pairs.append([name, value])

	def get_own(self, ctx, key):
		if key == "size":
			return len(self.pairs)
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key == "size":
			return True
		return super().has_own(key)


def _fd_append(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0))
	value = _arg(args, 1)
	if isinstance(value, DOMElement) and value.tag == "input" and value._input_type() == "file":
		value = ""
	else:
		value = _js_str(ctx, value)
	this.pairs.append([name, value])
	return UNDEFINED


def _fd_delete(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0))
	this.pairs = [p for p in this.pairs if p[0] != name]
	return UNDEFINED


def _fd_get(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0))
	for pair in this.pairs:
		if pair[0] == name:
			return pair[1]
	return None


def _fd_get_all(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0))
	return JSArray(ctx.runtime, [pair[1] for pair in this.pairs if pair[0] == name])


def _fd_has(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0))
	return any(pair[0] == name for pair in this.pairs)


def _fd_set(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0))
	value = _js_str(ctx, _arg(args, 1))
	found = False
	new_pairs = []
	for pair in this.pairs:
		if pair[0] == name:
			if not found:
				new_pairs.append([name, value])
				found = True
		else:
			new_pairs.append(pair)
	if not found:
		new_pairs.append([name, value])
	this.pairs = new_pairs
	return UNDEFINED


def _fd_entries(ctx, this, args):
	return _iter_from_list(ctx.runtime, [JSArray(ctx.runtime, [pair[0], pair[1]]) for pair in this.pairs])


def _fd_keys(ctx, this, args):
	return _iter_from_list(ctx.runtime, [pair[0] for pair in this.pairs])


def _fd_values(ctx, this, args):
	return _iter_from_list(ctx.runtime, [pair[1] for pair in this.pairs])


def _fd_for_each(ctx, this, args):
	callback = _arg(args, 0)
	this_arg = _arg(args, 1, UNDEFINED)
	if not is_callable(callback):
		return UNDEFINED
	for name, value in list(this.pairs):
		ctx.runtime.call(ctx, callback, this_arg, [value, name, this])
	return UNDEFINED


class DOMResponse(JSObject):
	class_name = "Response"

	def __init__(self, session, body="", status=200, status_text=None, headers=None, url="", response_type="basic", redirected=False):
		super().__init__(session.response_proto, "Response")
		self.session = session
		self._body = "" if body is None or body is UNDEFINED else str(body)
		try:
			self._status = int(status)
		except Exception:
			self._status = 200
		if status_text is None:
			status_text = {
				200: "OK", 201: "Created", 202: "Accepted", 204: "No Content",
				301: "Moved Permanently", 302: "Found", 303: "See Other",
				304: "Not Modified", 307: "Temporary Redirect", 308: "Permanent Redirect",
				400: "Bad Request", 401: "Unauthorized", 403: "Forbidden",
				404: "Not Found", 405: "Method Not Allowed", 409: "Conflict",
				422: "Unprocessable Entity", 429: "Too Many Requests",
				500: "Internal Server Error", 502: "Bad Gateway", 503: "Service Unavailable",
			}.get(self._status, "OK" if 200 <= self._status < 300 else "")
		self._status_text = str(status_text)
		self.headers = headers if isinstance(headers, DOMHeaders) else DOMHeaders(session, headers)
		self._url = str(url or "")
		self._response_type = response_type
		self._redirected = bool(redirected)
		self._used = False

	def get_own(self, ctx, key):
		if key == "status":
			return self._status
		if key == "statusText":
			return self._status_text
		if key == "ok":
			return 200 <= self._status < 300
		if key == "url":
			return self._url
		if key == "headers":
			return self.headers
		if key == "bodyUsed":
			return self._used
		if key == "redirected":
			return self._redirected
		if key == "type":
			return self._response_type
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key in ("status", "statusText", "ok", "url", "headers", "bodyUsed", "redirected", "type"):
			return True
		return super().has_own(key)


def _response_text(ctx, this, args):
	this._used = True
	return ctx.runtime.promise_of(this._body)


def _response_json(ctx, this, args):
	this._used = True
	rt = ctx.runtime
	try:
		data = json.loads(this._body)
	except Exception as error:
		promise = JSPromise(rt)
		promise.reject(rt.make_error("SyntaxError", str(error) or "Invalid JSON"))
		return promise
	return rt.promise_of(_py_to_js(rt, data))


def _response_clone(ctx, this, args):
	if this._used:
		raise ctx.runtime.error("TypeError", "Response body is already used")
	return DOMResponse(this.session, this._body, this._status, this._status_text, this.headers, this._url, this._response_type, this._redirected)


def _response_blob(ctx, this, args):
	this._used = True
	obj = JSObject(ctx.runtime.object_proto, "Blob")
	body = this._body
	size = len(body.encode("utf-8"))
	obj.props.update({"size": size, "type": this.headers.get("content-type", "")})
	obj.props["text"] = _native(ctx.runtime, "text", lambda c, t, a: c.runtime.promise_of(body), 0)
	return ctx.runtime.promise_of(obj)


def _response_array_buffer(ctx, this, args):
	this._used = True
	return ctx.runtime.promise_of(JSArray(ctx.runtime, list(this._body.encode("utf-8"))))


class DOMRequest(JSObject):
	class_name = "Request"

	def __init__(self, session, input, init=None):
		super().__init__(session.request_proto, "Request")
		ctx = session.rt.current_ctx()
		self.session = session
		if isinstance(input, DOMRequest):
			self.url = input.url
			self.method = input.method
			self.headers = DOMHeaders(session, input.headers)
			self.body = input.body
			self.signal = input.signal
			self._init = dict(input._init)
		else:
			raw = input._url if isinstance(input, DOMURL) else _js_str(ctx, input)
			self.url = _resolve_url(session.url, raw)
			self.method = "GET"
			self.headers = DOMHeaders(session)
			self.body = None
			self.signal = None
			self._init = {}
		if isinstance(init, JSObject):
			rt = session.rt

			def read(name, default=UNDEFINED):
				try:
					value = rt.get_prop(ctx, init, name)
				except ThrowSignal:
					return default
				return default if value is UNDEFINED else value

			method = read("method")
			if method is not UNDEFINED:
				self.method = to_string(ctx, method).upper()
			headers = read("headers")
			if headers is not UNDEFINED:
				self.headers = DOMHeaders(session, headers)
			body = read("body")
			if body is not UNDEFINED and body is not None:
				self.body = session.body_to_text(ctx, body)
			signal = read("signal")
			if isinstance(signal, DOMAbortSignal):
				self.signal = signal

	def get_own(self, ctx, key):
		if key == "url":
			return self.url
		if key == "method":
			return self.method
		if key == "headers":
			return self.headers
		if key == "body":
			return self.body
		if key == "signal":
			return self.signal
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key in ("url", "method", "headers", "body", "signal"):
			return True
		return super().has_own(key)


def _request_clone(ctx, this, args):
	req = DOMRequest(this.session, this)
	return req


class DOMAbortSignal(JSObject):
	class_name = "AbortSignal"

	def __init__(self, session):
		super().__init__(session.abort_signal_proto, "AbortSignal")
		self.session = session
		self._listeners = {}
		self.aborted = False
		self.reason = UNDEFINED
		self._abort_listeners = []

	def get_own(self, ctx, key):
		if key == "aborted":
			return self.aborted
		if key == "reason":
			return self.reason
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key in ("aborted", "reason"):
			return True
		return super().has_own(key)

	def _abort(self, reason=UNDEFINED):
		if self.aborted:
			return
		self.aborted = True
		self.reason = reason
		listeners = list(self._abort_listeners)
		self._abort_listeners = []
		for callback in listeners:
			try:
				callback(reason)
			except Exception:
				pass
		event = self.session.create_event("event", "abort")
		self.session.dispatch_event(self, event, trusted=False)


class DOMAbortController(JSObject):
	class_name = "AbortController"

	def __init__(self, session):
		super().__init__(session.abort_controller_proto, "AbortController")
		self.session = session
		self.signal = DOMAbortSignal(session)

	def get_own(self, ctx, key):
		if key == "signal":
			return self.signal
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key == "signal":
			return True
		return super().has_own(key)


def _abort_controller_abort(ctx, this, args):
	this.signal._abort(_arg(args, 0, UNDEFINED))
	return UNDEFINED


class DOMStorage(JSObject):
	class_name = "Storage"

	def __init__(self, session, kind):
		super().__init__(session.storage_proto, "Storage")
		self.session = session
		self.kind = kind

	def _data(self):
		return self.session.browser._storage_for(self.kind, self.session.origin)

	def _keys(self):
		return list(self._data().keys())

	def get_own(self, ctx, key):
		if key == "length":
			return len(self._data())
		if isinstance(key, str) and key.isdigit():
			keys = self._keys()
			index = int(key)
			if 0 <= index < len(keys):
				return self._data().get(keys[index], "")
			return UNDEFINED
		data = self._data()
		if key in data:
			return data[key]
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key == "length":
			return True
		if isinstance(key, str) and key.isdigit():
			return int(key) < len(self._data())
		return key in self._data() or super().has_own(key)

	def set_own(self, ctx, key, value):
		if key == "length":
			return
		if key in ("getItem", "setItem", "removeItem", "clear", "key"):
			# Assigning over a prototype method name still stores the key.
			pass
		self._data()[key] = _js_str(ctx, value)

	def delete_own(self, key):
		self._data().pop(key, None)
		return True

	def own_keys(self):
		return self._keys()


def _storage_length(ctx, this, args):
	return len(this._data())


def _storage_key(ctx, this, args):
	try:
		index = int(to_number(ctx, _arg(args, 0)))
	except Exception:
		return None
	keys = this._keys()
	return keys[index] if 0 <= index < len(keys) else None


def _storage_get_item(ctx, this, args):
	key = _js_str(ctx, _arg(args, 0))
	return this._data().get(key, None)


def _storage_set_item(ctx, this, args):
	key = _js_str(ctx, _arg(args, 0))
	value = _js_str(ctx, _arg(args, 1))
	this._data()[key] = value
	return UNDEFINED


def _storage_remove_item(ctx, this, args):
	key = _js_str(ctx, _arg(args, 0))
	this._data().pop(key, None)
	return UNDEFINED


def _storage_clear(ctx, this, args):
	this._data().clear()
	return UNDEFINED

# ---------------------------------------------------------------------------
# Location, history, XMLHttpRequest, DOMParser and observer objects
# ---------------------------------------------------------------------------

class DOMLocation(JSObject):
	class_name = "Location"

	def __init__(self, session):
		super().__init__(session.location_proto, "Location")
		self.session = session

	def _parts(self):
		return _url_parts(self.session.url)

	def get_own(self, ctx, key):
		parts = self._parts()
		if key == "href":
			return self.session.url
		if key == "origin":
			return _url_origin(self.session.url)
		if key == "protocol":
			return (parts.scheme + ":") if parts.scheme else ""
		if key == "host":
			host = parts.hostname or ""
			if ":" in host and not host.startswith("["):
				host = "[" + host + "]"
			return host + ((":" + str(parts.port)) if parts.port is not None else "")
		if key == "hostname":
			return parts.hostname or ""
		if key == "port":
			return str(parts.port) if parts.port is not None else ""
		if key == "pathname":
			return parts.path or ("/" if parts.netloc else "")
		if key == "search":
			return ("?" + parts.query) if parts.query else ""
		if key == "hash":
			return ("#" + parts.fragment) if parts.fragment else ""
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key in ("href", "origin", "protocol", "host", "hostname", "port", "pathname", "search", "hash"):
			return True
		return super().has_own(key)

	def set_own(self, ctx, key, value):
		text = _js_str(ctx, value)
		parts = self._parts()
		if key == "href":
			self.session.navigate_location(_resolve_url(self.session.url, text), replace=False)
			return
		if key == "hash":
			self.session.navigate_hash(text, replace=False)
			return
		if key == "pathname":
			self.session.navigate_location(_url_update(parts, path=text), replace=False)
			return
		if key == "search":
			self.session.navigate_location(_url_update(parts, query=text.lstrip("?")), replace=False)
			return
		if key == "protocol":
			scheme = text.rstrip(":").lower()
			if scheme:
				self.session.navigate_location(_url_update(parts, scheme=scheme), replace=False)
			return
		if key == "hostname":
			host = parts.hostname or ""
			if ":" in host and not host.startswith("["):
				host = "[" + host + "]"
			self.session.navigate_location(_url_update(parts, netloc=text + ((":" + str(parts.port)) if parts.port is not None else "")), replace=False)
			return
		if key == "host":
			self.session.navigate_location(_url_update(parts, netloc=text), replace=False)
			return
		if key == "port":
			host = parts.hostname or ""
			if ":" in host and not host.startswith("["):
				host = "[" + host + "]"
			netloc = host + ((":" + text) if text else "")
			self.session.navigate_location(_url_update(parts, netloc=netloc), replace=False)
			return
		super().set_own(ctx, key, value)

	def delete_own(self, key):
		if key in ("href", "origin", "protocol", "host", "hostname", "port", "pathname", "search", "hash"):
			return False
		return super().delete_own(key)


def _location_assign(ctx, this, args):
	this.session.navigate_location(_resolve_url(this.session.url, _js_str(ctx, _arg(args, 0))), replace=False)
	return UNDEFINED


def _location_replace(ctx, this, args):
	this.session.navigate_location(_resolve_url(this.session.url, _js_str(ctx, _arg(args, 0))), replace=True)
	return UNDEFINED


def _location_reload(ctx, this, args):
	handler = getattr(this.session.browser, "_reload", None)
	if callable(handler):
		handler()
	return UNDEFINED


def _location_to_string(ctx, this, args):
	return this.session.url


class DOMHistory(JSObject):
	class_name = "History"

	def __init__(self, session):
		super().__init__(session.history_proto, "History")
		self.session = session
		self._scroll_restoration = "auto"

	def get_own(self, ctx, key):
		if key == "length":
			return len(self.session.browser.history)
		if key == "state":
			return self.session.history_state()
		if key == "scrollRestoration":
			return self._scroll_restoration
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key in ("length", "state", "scrollRestoration"):
			return True
		return super().has_own(key)

	def set_own(self, ctx, key, value):
		if key == "scrollRestoration":
			text = _js_str(ctx, value)
			if text in ("auto", "manual"):
				self._scroll_restoration = text
			return
		if key in ("length", "state"):
			return
		super().set_own(ctx, key, value)


def _history_push_state(ctx, this, args):
	this.session.history_push(_arg(args, 0, None), _js_str(ctx, _arg(args, 1, "")), _arg(args, 2, None))
	return UNDEFINED


def _history_replace_state(ctx, this, args):
	this.session.history_replace(_arg(args, 0, None), _js_str(ctx, _arg(args, 1, "")), _arg(args, 2, None))
	return UNDEFINED


def _history_go(ctx, this, args):
	delta_arg = _arg(args, 0, 0)
	try:
		delta = int(to_number(ctx, delta_arg))
	except Exception:
		delta = 0
	this.session.history_go(delta)
	return UNDEFINED


def _history_back(ctx, this, args):
	this.session.history_go(-1)
	return UNDEFINED


def _history_forward(ctx, this, args):
	this.session.history_go(1)
	return UNDEFINED


class DOMXHRUpload(JSObject):
	class_name = "XMLHttpRequestUpload"

	def __init__(self, session):
		super().__init__(session.event_target_proto, "XMLHttpRequestUpload")
		self._listeners = {}


class DOMXHR(JSObject):
	class_name = "XMLHttpRequest"

	def __init__(self, session):
		super().__init__(session.xhr_proto, "XMLHttpRequest")
		self.session = session
		self._listeners = {}
		self.upload = DOMXHRUpload(session)
		self.ready_state = 0
		self.status = 0
		self.status_text = ""
		self.response_text = ""
		self.response_value = ""
		self.response_url = ""
		self.response_type = ""
		self.timeout = 0
		self.with_credentials = False
		self.request_method = "GET"
		self.request_url = ""
		self.request_headers = {}
		self.request_body = None
		self._response_headers = {}
		self._sent = False
		self._aborted = False
		self._done = False
		self._request_id = None
		self._mime_override = None
		self._async = True

	def get_own(self, ctx, key):
		if key == "readyState":
			return self.ready_state
		if key == "status":
			return self.status
		if key == "statusText":
			return self.status_text
		if key == "responseText":
			return self.response_text
		if key == "response":
			return self.response_value
		if key == "responseURL":
			return self.response_url
		if key == "responseType":
			return self.response_type
		if key == "timeout":
			return self.timeout
		if key == "withCredentials":
			return self.with_credentials
		if key == "upload":
			return self.upload
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key in ("readyState", "status", "statusText", "responseText", "response", "responseURL", "responseType", "timeout", "withCredentials", "upload"):
			return True
		return super().has_own(key)

	def set_own(self, ctx, key, value):
		if key == "responseType":
			text = _js_str(ctx, value).strip().lower()
			if text in ("", "text", "json", "arraybuffer", "blob", "document"):
				self.response_type = text
			return
		if key == "timeout":
			try:
				self.timeout = max(0, int(to_number(ctx, value)))
			except Exception:
				pass
			return
		if key == "withCredentials":
			self.with_credentials = to_boolean(value)
			return
		super().set_own(ctx, key, value)

	def fire(self, event_type):
		event = self.session.create_event("event", event_type)
		self.session.dispatch_event(self, event, trusted=True)
		return event

	def set_ready_state(self, state):
		self.ready_state = state
		self.fire("readystatechange")


def _xhr_open(ctx, this, args):
	method = _js_str(ctx, _arg(args, 0, "GET")).upper() or "GET"
	url = _resolve_url(this.session.url, _js_str(ctx, _arg(args, 1)))
	async_arg = _arg(args, 2, True)
	this.session.cancel_xhr(this)
	this.request_method = method
	this.request_url = url
	this._async = True if async_arg is UNDEFINED else to_boolean(async_arg)
	this.request_headers = {}
	this._response_headers = {}
	this._sent = False
	this._aborted = False
	this._done = False
	this._request_id = None
	this.status = 0
	this.status_text = ""
	this.response_text = ""
	this.response_value = ""
	this.response_url = ""
	this.set_ready_state(1)
	return UNDEFINED


def _xhr_set_request_header(ctx, this, args):
	if this.ready_state != 1 or this._sent:
		raise ctx.runtime.error("InvalidStateError", "XMLHttpRequest state must be OPENED.")
	name = _js_str(ctx, _arg(args, 0)).strip()
	value = _js_str(ctx, _arg(args, 1)).strip()
	if not name:
		raise ctx.runtime.error("SyntaxError", "Header name cannot be empty.")
	lower = name.lower()
	if lower in this.request_headers:
		this.request_headers[lower] = this.request_headers[lower] + ", " + value
	else:
		this.request_headers[lower] = value
	return UNDEFINED


def _xhr_send(ctx, this, args):
	if this.ready_state != 1 or this._sent:
		raise ctx.runtime.error("InvalidStateError", "XMLHttpRequest state must be OPENED and send() not already called.")
	body = _arg(args, 0)
	if this.request_method in ("GET", "HEAD") or body is None or body is UNDEFINED:
		this.request_body = None
	else:
		this.request_body = this.session.body_to_text(ctx, body)
	this._sent = True
	this._aborted = False
	this._done = False
	this.session.start_xhr(this)
	return UNDEFINED


def _xhr_abort(ctx, this, args):
	this._aborted = True
	this.session.cancel_xhr(this)
	if this._sent and not this._done:
		this._done = True
		this.status = 0
		this.status_text = ""
		this.response_text = ""
		this.response_value = ""
		this.set_ready_state(4)
		this.fire("abort")
		this.fire("loadend")
	this.ready_state = 0
	this._sent = False
	return UNDEFINED


def _xhr_get_response_header(ctx, this, args):
	name = _js_str(ctx, _arg(args, 0)).strip().lower()
	return this._response_headers.get(name, None)


def _xhr_get_all_response_headers(ctx, this, args):
	return "".join("%s: %s\r\n" % (name, value) for name, value in this._response_headers.items())


def _xhr_override_mime_type(ctx, this, args):
	this._mime_override = _js_str(ctx, _arg(args, 0))
	return UNDEFINED


class DOMDOMParser(JSObject):
	class_name = "DOMParser"

	def __init__(self, session):
		super().__init__(session.domparser_proto, "DOMParser")
		self.session = session

	def parse(self, text, content_type):
		return self.session.parse_dom_string(text, content_type)


def _domparser_parse(ctx, this, args):
	return this.parse(_js_str(ctx, _arg(args, 0)), _js_str(ctx, _arg(args, 1, "text/html")))


# ---------------------------------------------------------------------------
# Prototype and global installation
# ---------------------------------------------------------------------------

_TAG_CLASS_NAMES = {
	"a": "HTMLAnchorElement", "area": "HTMLAreaElement", "audio": "HTMLAudioElement",
	"base": "HTMLBaseElement", "body": "HTMLBodyElement", "br": "HTMLBRElement",
	"button": "HTMLButtonElement", "canvas": "HTMLCanvasElement",
	"data": "HTMLDataElement", "datalist": "HTMLDataListElement",
	"details": "HTMLDetailsElement", "dialog": "HTMLDialogElement",
	"div": "HTMLDivElement", "dl": "HTMLDListElement", "embed": "HTMLEmbedElement",
	"fieldset": "HTMLFieldSetElement", "form": "HTMLFormElement",
	"h1": "HTMLHeadingElement", "h2": "HTMLHeadingElement", "h3": "HTMLHeadingElement",
	"h4": "HTMLHeadingElement", "h5": "HTMLHeadingElement", "h6": "HTMLHeadingElement",
	"head": "HTMLHeadElement", "hr": "HTMLHRElement", "html": "HTMLHtmlElement",
	"iframe": "HTMLIFrameElement", "img": "HTMLImageElement", "input": "HTMLInputElement",
	"label": "HTMLLabelElement", "legend": "HTMLLegendElement", "li": "HTMLLIElement",
	"link": "HTMLLinkElement", "map": "HTMLMapElement", "menu": "HTMLMenuElement",
	"meta": "HTMLMetaElement", "meter": "HTMLMeterElement", "object": "HTMLObjectElement",
	"ol": "HTMLOListElement", "optgroup": "HTMLOptGroupElement", "option": "HTMLOptionElement",
	"output": "HTMLOutputElement", "p": "HTMLParagraphElement", "picture": "HTMLPictureElement",
	"pre": "HTMLPreElement", "progress": "HTMLProgressElement", "q": "HTMLQuoteElement",
	"script": "HTMLScriptElement", "select": "HTMLSelectElement", "slot": "HTMLSlotElement",
	"source": "HTMLSourceElement", "span": "HTMLSpanElement", "style": "HTMLStyleElement",
	"summary": "HTMLSummaryElement", "table": "HTMLTableElement", "tbody": "HTMLTableSectionElement",
	"td": "HTMLTableCellElement", "template": "HTMLTemplateElement", "textarea": "HTMLTextAreaElement",
	"tfoot": "HTMLTableSectionElement", "th": "HTMLTableCellElement", "thead": "HTMLTableSectionElement",
	"time": "HTMLTimeElement", "title": "HTMLTitleElement", "tr": "HTMLTableRowElement",
	"track": "HTMLTrackElement", "ul": "HTMLUListElement", "video": "HTMLVideoElement",
	"marquee": "HTMLMarqueeElement", "font": "HTMLFontElement",
}


def _m(rt, proto, name, fn, length=0):
	proto.props[name] = _native(rt, name, fn, length)


def _install_methods(rt, proto, table):
	for name, fn, length in table:
		_m(rt, proto, name, fn, length)


def _illegal_constructor(name):
	def call(ctx, this, args):
		raise ctx.runtime.error("TypeError", "Illegal constructor: %s" % name)

	def construct(ctx, args):
		raise ctx.runtime.error("TypeError", "Illegal constructor: %s" % name)

	return call, construct


def _make_ctor(rt, name, proto, call_fn=None, construct_fn=None, length=0):
	if call_fn is None:
		call_fn, _unused = _illegal_constructor(name)
	if construct_fn is None:
		construct_fn, _unused2 = _illegal_constructor(name)
	ctor = _native(rt, name, call_fn, length, construct_fn)
	ctor.props["prototype"] = proto
	proto.props["constructor"] = ctor
	rt.global_object.props[name] = ctor
	return ctor


def _install_proto_setup(session):
	rt = session.rt
	op = rt.object_proto
	session.object_proto = op
	session.event_target_proto = JSObject(op, "EventTarget")
	_install_event_target_methods(rt, session.event_target_proto)
	_install_event_classes(session)

	def proto(name, parent):
		return JSObject(parent, name)

	session.node_proto = proto("Node", session.event_target_proto)
	session.text_proto = proto("Text", session.node_proto)
	session.comment_proto = proto("Comment", session.text_proto)
	session.document_fragment_proto = proto("DocumentFragment", session.node_proto)
	session.document_proto = proto("Document", session.node_proto)
	session.element_proto = proto("Element", session.node_proto)
	session.htmlelement_proto = proto("HTMLElement", session.element_proto)
	session.dom_token_list_proto = proto("DOMTokenList", op)
	session.string_map_proto = proto("DOMStringMap", op)
	session.css_style_proto = proto("CSSStyleDeclaration", op)
	session.url_proto = proto("URL", op)
	session.url_search_params_proto = proto("URLSearchParams", op)
	session.headers_proto = proto("Headers", op)
	session.form_data_proto = proto("FormData", op)
	session.request_proto = proto("Request", op)
	session.response_proto = proto("Response", op)
	session.abort_signal_proto = proto("AbortSignal", session.event_target_proto)
	session.abort_controller_proto = proto("AbortController", op)
	session.storage_proto = proto("Storage", op)
	session.location_proto = proto("Location", op)
	session.history_proto = proto("History", op)
	session.xhr_proto = proto("XMLHttpRequest", session.event_target_proto)
	session.domparser_proto = proto("DOMParser", op)
	session.mql_proto = proto("MediaQueryList", session.event_target_proto)
	session.tag_protos = {}
	class_to_proto = {}
	for tag, class_name in _TAG_CLASS_NAMES.items():
		if class_name not in class_to_proto:
			class_to_proto[class_name] = proto(class_name, session.htmlelement_proto)
		session.tag_protos[tag] = class_to_proto[class_name]
	session.tag_class_protos = class_to_proto

	# Node methods.
	_install_methods(rt, session.node_proto, (
		("appendChild", _node_append_child, 1), ("insertBefore", _node_insert_before, 2),
		("removeChild", _node_remove_child, 1), ("replaceChild", _node_replace_child, 2),
		("cloneNode", _node_clone_node, 0), ("contains", _node_contains, 1),
		("hasChildNodes", _node_has_child_nodes, 0), ("normalize", _node_normalize, 0),
		("getRootNode", _node_get_root_node, 0), ("append", _node_append, 0),
		("prepend", _node_prepend, 0), ("before", _node_before, 0),
		("after", _node_after, 0), ("replaceWith", _node_replace_with, 0),
		("remove", _node_remove, 0), ("replaceChildren", _node_replace_children, 0),
		("querySelector", _node_query_selector, 1), ("querySelectorAll", _node_query_selector_all, 1),
		("getElementsByTagName", _node_get_elements_by_tag_name, 1),
		("getElementsByClassName", _node_get_elements_by_class_name, 1),
		("getElementById", _node_get_element_by_id, 1),
	))
	constants = {
		"ELEMENT_NODE": 1, "ATTRIBUTE_NODE": 2, "TEXT_NODE": 3,
		"CDATA_SECTION_NODE": 4, "PROCESSING_INSTRUCTION_NODE": 7,
		"COMMENT_NODE": 8, "DOCUMENT_NODE": 9, "DOCUMENT_TYPE_NODE": 10,
		"DOCUMENT_FRAGMENT_NODE": 11,
	}
	for key, value in constants.items():
		session.node_proto.props[key] = value
		for p in (session.element_proto, session.document_proto, session.text_proto):
			p.props[key] = value

	# Element methods.
	_install_methods(rt, session.element_proto, (
		("getAttribute", _element_get_attribute, 1), ("setAttribute", _element_set_attribute, 2),
		("removeAttribute", _element_remove_attribute, 1), ("hasAttribute", _element_has_attribute, 1),
		("toggleAttribute", _element_toggle_attribute, 1), ("getAttributeNames", _element_get_attribute_names, 0),
		("matches", _element_matches, 1), ("closest", _element_closest, 1),
		("focus", _element_focus, 0), ("blur", _element_blur, 0),
		("click", _element_click, 0), ("scrollIntoView", _element_scroll_into_view, 0),
		("getBoundingClientRect", _element_get_bounding_client_rect, 0),
		("getClientRects", _element_get_client_rects, 0),
		("insertAdjacentHTML", _element_insert_adjacent_html, 2),
		("insertAdjacentElement", _element_insert_adjacent_element, 2),
		("insertAdjacentText", _element_insert_adjacent_text, 2),
		("getAttributeNS", _element_get_attribute_ns, 2),
		("setAttributeNS", _element_set_attribute_ns, 3),
		("removeAttributeNS", _element_remove_attribute, 2),
		("hasAttributeNS", _element_get_attribute_ns, 2),
		("animate", _element_animate, 1),
	))
	session.element_proto.props["remove"] = session.node_proto.props["remove"]

	# Text methods.
	_install_methods(rt, session.text_proto, (
		("splitText", _text_split_text, 1),
	))

	# Document methods.
	_install_methods(rt, session.document_proto, (
		("createElement", _document_create_element, 1), ("createElementNS", _document_create_element_ns, 2),
		("createTextNode", _document_create_text_node, 1), ("createComment", _document_create_comment, 1),
		("createDocumentFragment", _document_create_document_fragment, 0),
		("getElementsByName", _document_get_elements_by_name, 1),
		("write", _document_write, 0), ("writeln", _document_writeln, 0),
		("importNode", _document_import_node, 1), ("adoptNode", _document_adopt_node, 1),
		("createEvent", _document_create_event, 1), ("hasFocus", _document_has_focus, 0),
		("getSelection", _document_get_selection, 0),
		("elementFromPoint", _document_element_from_point, 2),
	))

	# DOMTokenList, CSSStyleDeclaration methods.
	_install_methods(rt, session.dom_token_list_proto, (
		("add", _token_add, 0), ("remove", _token_remove, 0),
		("toggle", _token_toggle, 1), ("replace", _token_replace, 2),
		("contains", _token_contains, 1), ("item", _token_item, 1),
		("forEach", _token_for_each, 1), ("toString", _token_to_string, 0),
		("supports", _token_supports, 1), ("entries", _token_entries, 0),
		("keys", _token_keys, 0), ("values", _token_values, 0),
	))
	session.dom_token_list_proto.props["@@iterator"] = _native(rt, "values", _token_values, 0)
	_install_methods(rt, session.css_style_proto, (
		("getPropertyValue", _style_get_property_value, 1),
		("setProperty", _style_set_property, 2),
		("removeProperty", _style_remove_property, 1),
		("getPropertyPriority", _style_get_property_priority, 1),
		("item", _style_item, 1),
	))

	# URLSearchParams methods.
	_install_methods(rt, session.url_search_params_proto, (
		("append", _usp_append, 2), ("delete", _usp_delete, 1), ("get", _usp_get, 1),
		("getAll", _usp_get_all, 1), ("has", _usp_has, 1), ("set", _usp_set, 2),
		("sort", _usp_sort, 0), ("toString", _usp_to_string, 0),
		("forEach", _usp_for_each, 1), ("entries", _usp_entries, 0),
		("keys", _usp_keys, 0), ("values", _usp_values, 0),
	))
	session.url_search_params_proto.props["@@iterator"] = _native(rt, "entries", _usp_entries, 0)

	# URL methods.
	_install_methods(rt, session.url_proto, (
		("toString", _url_to_string, 0), ("toJSON", _url_to_json, 0),
	))

	# Headers methods.
	_install_methods(rt, session.headers_proto, (
		("append", _headers_append, 2), ("set", _headers_set, 2), ("delete", _headers_delete, 1),
		("get", _headers_get, 1), ("has", _headers_has, 1), ("forEach", _headers_for_each, 1),
		("keys", _headers_keys, 0), ("values", _headers_values, 0), ("entries", _headers_entries, 0),
	))
	session.headers_proto.props["@@iterator"] = _native(rt, "entries", _headers_entries, 0)

	# FormData methods.
	_install_methods(rt, session.form_data_proto, (
		("append", _fd_append, 2), ("delete", _fd_delete, 1), ("get", _fd_get, 1),
		("getAll", _fd_get_all, 1), ("has", _fd_has, 1), ("set", _fd_set, 2),
		("entries", _fd_entries, 0), ("keys", _fd_keys, 0), ("values", _fd_values, 0),
		("forEach", _fd_for_each, 1),
	))
	session.form_data_proto.props["@@iterator"] = _native(rt, "entries", _fd_entries, 0)

	# Response methods.
	_install_methods(rt, session.response_proto, (
		("text", _response_text, 0), ("json", _response_json, 0),
		("clone", _response_clone, 0), ("blob", _response_blob, 0),
		("arrayBuffer", _response_array_buffer, 0),
	))
	# Request methods.
	_install_methods(rt, session.request_proto, (("clone", _request_clone, 0),))
	# AbortController / AbortSignal methods.
	_install_methods(rt, session.abort_controller_proto, (("abort", _abort_controller_abort, 0),))
	session.abort_signal_proto.props["throwIfAborted"] = _native(rt, "throwIfAborted", lambda ctx, this, args: (_ for _ in ()).throw(ctx.runtime.error("AbortError", "The operation was aborted.")) if this.aborted else UNDEFINED, 0)
	# Storage methods.
	_install_methods(rt, session.storage_proto, (
		("getItem", _storage_get_item, 1), ("setItem", _storage_set_item, 2),
		("removeItem", _storage_remove_item, 1), ("clear", _storage_clear, 0),
		("key", _storage_key, 1),
	))
	# Location methods.
	_install_methods(rt, session.location_proto, (
		("assign", _location_assign, 1), ("replace", _location_replace, 1),
		("reload", _location_reload, 0), ("toString", _location_to_string, 0),
	))
	# History methods.
	_install_methods(rt, session.history_proto, (
		("pushState", _history_push_state, 3), ("replaceState", _history_replace_state, 3),
		("go", _history_go, 1), ("back", _history_back, 0), ("forward", _history_forward, 0),
	))
	# XMLHttpRequest methods.
	_install_methods(rt, session.xhr_proto, (
		("open", _xhr_open, 2), ("setRequestHeader", _xhr_set_request_header, 2),
		("send", _xhr_send, 1), ("abort", _xhr_abort, 0),
		("getResponseHeader", _xhr_get_response_header, 1),
		("getAllResponseHeaders", _xhr_get_all_response_headers, 0),
		("overrideMimeType", _xhr_override_mime_type, 1),
	))
	# DOMParser methods.
	_install_methods(rt, session.domparser_proto, (("parseFromString", _domparser_parse, 2),))
	# MediaQueryList methods.
	for name in ("addListener", "removeListener"):
		session.mql_proto.props[name] = _native(rt, name, lambda ctx, this, args: UNDEFINED, 1)


def _install_constructors(session):
	rt = session.rt
	op = rt.object_proto
	# ---- DOM node constructors ----
	def illegal(name, proto):
		call, construct = _illegal_constructor(name)
		_make_ctor(rt, name, proto, call, construct)

	illegal("EventTarget", session.event_target_proto)
	illegal("Node", session.node_proto)
	illegal("Element", session.element_proto)
	illegal("HTMLElement", session.htmlelement_proto)
	illegal("CharacterData", session.text_proto)
	illegal("DOMTokenList", session.dom_token_list_proto)
	illegal("CSSStyleDeclaration", session.css_style_proto)
	illegal("DOMStringMap", session.string_map_proto)
	illegal("Storage", session.storage_proto)
	illegal("Location", session.location_proto)
	illegal("History", session.history_proto)
	illegal("XMLHttpRequestUpload", session.event_target_proto)

	# Text / Comment / DocumentFragment / Document / DOMParser.
	def text_construct(ctx, args):
		text = "" if not args or args[0] is UNDEFINED else to_string(ctx, args[0])
		return DOMText(session, text)

	_make_ctor(rt, "Text", session.text_proto,
		lambda ctx, this, args: text_construct(ctx, args), text_construct, 0)

	def comment_construct(ctx, args):
		text = "" if not args or args[0] is UNDEFINED else to_string(ctx, args[0])
		return DOMComment(session, text)

	_make_ctor(rt, "Comment", session.comment_proto,
		lambda ctx, this, args: comment_construct(ctx, args), comment_construct, 0)

	_make_ctor(rt, "DocumentFragment", session.document_fragment_proto,
		lambda ctx, this, args: DOMDocumentFragment(session), lambda ctx, args: DOMDocumentFragment(session), 0)

	def document_construct(ctx, args):
		doc = DOMDocument(session)
		session.parse_document("", doc)
		return doc

	_make_ctor(rt, "Document", session.document_proto,
		lambda ctx, this, args: document_construct(ctx, args), document_construct, 0)

	_make_ctor(rt, "DOMParser", session.domparser_proto,
		lambda ctx, this, args: DOMDOMParser(session), lambda ctx, args: DOMDOMParser(session), 0)

	# HTML*Element constructors.
	for class_name, proto in session.tag_class_protos.items():
		illegal(class_name, proto)

	# ---- URL / URLSearchParams / Headers / etc ----
	def url_call(ctx, this, args):
		return url_construct(ctx, args)

	def url_construct(ctx, args):
		if not args or args[0] is UNDEFINED:
			raise rt.error("TypeError", "Failed to construct 'URL': 1 argument required.")
		raw = to_string(ctx, args[0])
		base = None
		if len(args) > 1 and args[1] is not UNDEFINED:
			base = to_string(ctx, args[1])
		try:
			return DOMURL(session, raw, base)
		except ValueError as error:
			raise rt.error("TypeError", "Failed to construct 'URL': Invalid URL")

	url_ctor = _make_ctor(rt, "URL", session.url_proto, url_call, url_construct, 1)
	url_ctor.props["canParse"] = _native(rt, "canParse", lambda ctx, this, args: _url_can_parse(ctx, args), 1)

	def usp_construct(ctx, args):
		initial = args[0] if args else UNDEFINED
		return DOMURLSearchParams(session, initial)

	_make_ctor(rt, "URLSearchParams", session.url_search_params_proto,
		lambda ctx, this, args: usp_construct(ctx, args), usp_construct, 0)

	def headers_construct(ctx, args):
		return DOMHeaders(session, args[0] if args else UNDEFINED)

	_make_ctor(rt, "Headers", session.headers_proto,
		lambda ctx, this, args: headers_construct(ctx, args), headers_construct, 0)

	def form_data_construct(ctx, args):
		form = args[0] if args and isinstance(args[0], DOMElement) and args[0].tag == "form" else None
		return DOMFormData(session, form)

	_make_ctor(rt, "FormData", session.form_data_proto,
		lambda ctx, this, args: form_data_construct(ctx, args), form_data_construct, 0)

	def request_construct(ctx, args):
		if not args or args[0] is UNDEFINED:
			raise rt.error("TypeError", "Failed to construct 'Request': 1 argument required.")
		return DOMRequest(session, args[0], args[1] if len(args) > 1 else UNDEFINED)

	_make_ctor(rt, "Request", session.request_proto,
		lambda ctx, this, args: request_construct(ctx, args), request_construct, 1)

	def response_construct(ctx, args):
		body = args[0] if args else None
		if body is None or body is UNDEFINED:
			body = ""
		elif isinstance(body, str):
			pass
		else:
			body = session.body_to_text(ctx, body)
		status = 200
		status_text = None
		headers = None
		if len(args) > 1 and isinstance(args[1], JSObject):
			init = args[1]
			try:
				value = rt.get_prop(ctx, init, "status")
				if value is not UNDEFINED:
					status = int(to_number(ctx, value))
				value = rt.get_prop(ctx, init, "statusText")
				if value is not UNDEFINED:
					status_text = to_string(ctx, value)
				value = rt.get_prop(ctx, init, "headers")
				if value is not UNDEFINED:
					headers = value
			except ThrowSignal:
				pass
		return DOMResponse(session, body, status, status_text, headers)

	_make_ctor(rt, "Response", session.response_proto,
		lambda ctx, this, args: response_construct(ctx, args), response_construct, 0)

	def abort_controller_construct(ctx, args):
		return DOMAbortController(session)

	_make_ctor(rt, "AbortController", session.abort_controller_proto,
		lambda ctx, this, args: abort_controller_construct(ctx, args), abort_controller_construct, 0)

	def abort_signal_construct(ctx, args):
		return DOMAbortSignal(session)

	_make_ctor(rt, "AbortSignal", session.abort_signal_proto,
		lambda ctx, this, args: abort_signal_construct(ctx, args), abort_signal_construct, 0)

	def xhr_construct(ctx, args):
		return DOMXHR(session)

	_make_ctor(rt, "XMLHttpRequest", session.xhr_proto,
		lambda ctx, this, args: xhr_construct(ctx, args), xhr_construct, 0)

	# DOMException
	dom_exception_proto = JSObject(rt.error_proto, "DOMException")
	session.dom_exception_proto = dom_exception_proto
	names_codes = {
		"IndexSizeError": 1, "DOMStringSizeError": 2, "HierarchyRequestError": 3,
		"WrongDocumentError": 4, "InvalidCharacterError": 5, "NoDataAllowedError": 6,
		"NoModificationAllowedError": 7, "NotFoundError": 8, "NotSupportedError": 9,
		"InUseAttributeError": 10, "InvalidStateError": 11, "SyntaxError": 12,
		"InvalidModificationError": 13, "NamespaceError": 14, "InvalidAccessError": 15,
		"ValidationError": 16, "TypeMismatchError": 17, "SecurityError": 18,
		"NetworkError": 19, "AbortError": 20, "URLMismatchError": 21,
		"QuotaExceededError": 22, "TimeoutError": 23, "InvalidNodeTypeError": 24,
		"DataCloneError": 25,
	}

	def dom_exception_make(ctx, args):
		message = "" if not args or args[0] is UNDEFINED else to_string(ctx, args[0])
		name = "Error" if len(args) < 2 or args[1] is UNDEFINED else to_string(ctx, args[1])
		err = rt.make_error("DOMException", message)
		err.proto = dom_exception_proto
		err.props["name"] = name or "Error"
		err.props["message"] = message
		err.props["code"] = names_codes.get(name, 0)
		return err

	_make_ctor(rt, "DOMException", dom_exception_proto,
		lambda ctx, this, args: dom_exception_make(ctx, args), dom_exception_make, 1)
	for key, value in names_codes.items():
		dom_exception_proto.props[key] = value
	# Error name constants on DOMException prototype are usually static; expose both.
	for key, value in names_codes.items():
		rt.global_object.props["DOMException"].props[key] = value

	# ---- Observers and small browser APIs ----
	def install_noop_observer(name, methods):
		obj_proto = JSObject(op, name)
		session_observer_protos = getattr(session, "observer_protos", {})
		session_observer_protos[name] = obj_proto
		session.observer_protos = session_observer_protos

		def construct(ctx, args):
			obj = JSObject(obj_proto, name)
			obj._listeners = {}
			return obj

		_make_ctor(rt, name, obj_proto, lambda ctx, this, args: construct(ctx, args), construct, 1)
		for method in methods:
			_m(rt, obj_proto, method, lambda ctx, this, args, _method=method: JSArray(ctx.runtime, []) if _method == "takeRecords" else UNDEFINED, 1 if method == "observe" else 0)

	install_noop_observer("MutationObserver", ("observe", "disconnect", "takeRecords"))
	install_noop_observer("ResizeObserver", ("observe", "unobserve", "disconnect"))
	install_noop_observer("IntersectionObserver", ("observe", "unobserve", "disconnect", "takeRecords"))


def _url_can_parse(ctx, args):
	if not args or args[0] is UNDEFINED:
		return False
	try:
		raw = to_string(ctx, args[0])
		base = to_string(ctx, args[1]) if len(args) > 1 and args[1] is not UNDEFINED else None
		_url_parse(raw, base)
		return True
	except Exception:
		return False


def _parse_media_query(session, query):
	text = str(query or "").lower()
	width = max(320, int(getattr(session.browser, "_last_w", 80)) * 8)
	height = max(240, int(getattr(session.browser, "_last_h", 24)) * 16)
	matches = True
	if "prefers-color-scheme" in text and "dark" in text:
		matches = False
	if "prefers-reduced-motion" in text and "reduce" in text:
		matches = False
	for kind, value in re.findall(r"(min|max)-(width|height)\s*:\s*(\d+(?:\.\d+)?)px", text):
		pass
	for match in re.finditer(r"\(\s*(min|max)-(width|height)\s*:\s*(\d+(?:\.\d+)?)px\s*\)", text):
		bound, dimension, number = match.group(1), match.group(2), float(match.group(3))
		actual = width if dimension == "width" else height
		if bound == "min" and actual < number:
			matches = False
		if bound == "max" and actual > number:
			matches = False
	return matches


def _install_browser_globals(session):
	rt = session.rt
	global_obj = rt.global_object
	collector = session
	# EventTarget methods on window.
	global_obj.props.setdefault("addEventListener", _native(rt, "addEventListener", _event_target_add, 2))
	global_obj.props.setdefault("removeEventListener", _native(rt, "removeEventListener", _event_target_remove, 2))
	global_obj.props.setdefault("dispatchEvent", _native(rt, "dispatchEvent", _event_target_dispatch, 1))
	# window aliases.
	global_obj.props["window"] = global_obj
	global_obj.props["self"] = global_obj
	global_obj.props["top"] = global_obj
	global_obj.props["parent"] = global_obj
	global_obj.props["frames"] = global_obj
	global_obj.props["document"] = session.document
	global_obj.props["location"] = session.location
	global_obj.props["history"] = session.history
	global_obj.props["localStorage"] = DOMStorage(session, "local")
	global_obj.props["sessionStorage"] = DOMStorage(session, "session")
	global_obj.props["name"] = ""
	global_obj.props["closed"] = False
	global_obj.props["opener"] = None
	global_obj.props["origin"] = session.origin

	# Live viewport metrics through getters so they track resizing and scroll.
	def metric_getter(key, default=0):
		def get(ctx, this, args):
			if key == "innerWidth":
				return max(1, int(getattr(session.browser, "_last_w", 80)))
			if key == "innerHeight":
				return max(1, int(getattr(session.browser, "_last_h", 24)))
			if key == "outerWidth":
				return max(1, int(getattr(session.browser, "_last_w", 80)))
			if key == "outerHeight":
				return max(1, int(getattr(session.browser, "_last_h", 24)))
			if key in ("scrollX", "pageXOffset"):
				return int(getattr(session.browser, "scroll", 0))
			if key in ("scrollY", "pageYOffset"):
				return int(getattr(session.browser, "scroll", 0))
			if key == "devicePixelRatio":
				return 1
			if key in ("screenX", "screenY"):
				return 0
			return default
		return _native(rt, "get " + key, get, 0)

	for key in ("innerWidth", "innerHeight", "outerWidth", "outerHeight", "scrollX", "scrollY", "pageXOffset", "pageYOffset", "devicePixelRatio", "screenX", "screenY"):
		if key not in global_obj.props:
			global_obj.getters[key] = metric_getter(key)

	# window.location setter must navigate.
	def location_get(ctx, this, args):
		return session.location

	def location_set(ctx, this, args):
		value = _arg(args, 0)
		if isinstance(value, DOMLocation):
			session.navigate_location(value.session.url, replace=False)
		else:
			session.navigate_location(_resolve_url(session.url, _js_str(ctx, value)), replace=False)
		return UNDEFINED

	global_obj.getters["location"] = _native(rt, "get location", location_get, 0)
	global_obj.setters["location"] = _native(rt, "set location", location_set, 1)

	def get_computed_style(ctx, this, args):
		el = _arg(args, 0)
		if not isinstance(el, DOMElement):
			return CSSStyleDeclaration(None, read_only=True)
		obj = CSSStyleDeclaration(el, read_only=True)
		obj._computed = session.computed_style(el)
		return obj

	global_obj.props["getComputedStyle"] = _native(rt, "getComputedStyle", get_computed_style, 1)

	def match_media(ctx, this, args):
		query = _js_str(ctx, _arg(args, 0))
		obj = JSObject(session.mql_proto, "MediaQueryList")
		obj._listeners = {}
		obj.props["media"] = query
		obj.props["matches"] = _parse_media_query(session, query)
		obj.props["onchange"] = None
		return obj

	global_obj.props["matchMedia"] = _native(rt, "matchMedia", match_media, 1)

	def fetch_fn(ctx, this, args):
		if not args or args[0] is UNDEFINED:
			promise = JSPromise(rt)
			promise.reject(rt.make_error("TypeError", "Failed to execute 'fetch': 1 argument required."))
			return promise
		try:
			request = DOMRequest(session, args[0], args[1] if len(args) > 1 else UNDEFINED)
		except ThrowSignal:
			raise
		except Exception as exc:
			promise = JSPromise(rt)
			promise.reject(rt.make_error("TypeError", str(exc) or "Invalid request"))
			return promise
		if request.signal is not None and request.signal.aborted:
			promise = JSPromise(rt)
			promise.reject(rt.make_error("AbortError", "The operation was aborted."))
			return promise
		promise = JSPromise(rt)
		session.start_fetch(request, promise)
		return promise

	global_obj.props["fetch"] = _native(rt, "fetch", fetch_fn, 1)

	# navigator / screen
	navigator = JSObject(rt.object_proto, "Navigator")
	browser_ua = getattr(session.browser, "USER_AGENT", None) or "BoomerOS/2.0.0"
	navigator.props.update({
		"userAgent": str(browser_ua), "appName": "Netscape", "appVersion": "5.0 (BoomerOS)",
		"platform": "BoomerOS", "language": "en-US", "languages": JSArray(rt, ["en-US", "en"]),
		"cookieEnabled": True, "onLine": True, "hardwareConcurrency": 1,
		"vendor": "BoomerOS", "product": "Gecko",
	})
	global_obj.props["navigator"] = navigator

	screen = JSObject(rt.object_proto, "Screen")
	screen.props.update({
		"width": 1024, "height": 768, "availWidth": 1024, "availHeight": 768,
		"colorDepth": 24, "pixelDepth": 24,
	})
	global_obj.props["screen"] = screen

	# requestIdleCallback support.
	def request_idle(ctx, this, args):
		callback = _arg(args, 0)
		if is_callable(callback):
			deadline = JSObject(rt.object_proto, "IdleDeadline")
			deadline.props["didTimeout"] = False
			deadline.props["timeRemaining"] = _native(rt, "timeRemaining", lambda c, t, a: 50, 0)
			return rt.set_timer(callback, 1, [deadline], False)
		return 0

	global_obj.props.setdefault("requestIdleCallback", _native(rt, "requestIdleCallback", request_idle, 1))
	global_obj.props.setdefault("cancelIdleCallback", _native(rt, "cancelIdleCallback", lambda ctx, this, args: rt.clear_timer(_arg(args, 0)) or UNDEFINED, 1))

	# URL static helpers.
	url_ctor = global_obj.props.get("URL")
	if isinstance(url_ctor, JSObject):
		def create_object_url(ctx, this, args):
			blob = _arg(args, 0)
			if not isinstance(blob, JSObject):
				raise rt.error("TypeError", "URL.createObjectURL requires a Blob.")
			session._blob_seq = getattr(session, "_blob_seq", 0) + 1
			key = "blob:boomeros/%d" % session._blob_seq
			session._blobs = getattr(session, "_blobs", {})
			session._blobs[key] = blob
			return key

		url_ctor.props["createObjectURL"] = _native(rt, "createObjectURL", create_object_url, 1)
		url_ctor.props["revokeObjectURL"] = _native(rt, "revokeObjectURL", lambda ctx, this, args: getattr(session, "_blobs", {}).pop(_js_str(ctx, _arg(args, 0)), None) and UNDEFINED or UNDEFINED, 1)

# ---------------------------------------------------------------------------
# BrowserSession: DOM tree, events, scripting and browser semantics
# ---------------------------------------------------------------------------

def _to_number_or(ctx, value, default=0):
	try:
		number = to_number(ctx, value)
	except Exception:
		return default
	if isinstance(number, float) and (math.isnan(number) or math.isinf(number)):
		return default
	return number


def _to_int_or(ctx, value, default=0):
	try:
		return int(_to_number_or(ctx, value, default))
	except Exception:
		return default


def _event_init_value(session, init, key, default=UNDEFINED):
	if isinstance(init, dict):
		value = init.get(key, UNDEFINED)
		return default if value is UNDEFINED else value
	if not isinstance(init, JSObject):
		return default
	ctx = session.rt.current_ctx()
	try:
		value = session.rt.get_prop(ctx, init, key)
	except ThrowSignal:
		return default
	return default if value is UNDEFINED else value


class BrowserSession:
	def __init__(self, browser, html_text, url, scripts=None):
		self.browser = browser
		self.url = str(url or "")
		self.scripts = dict(scripts or {})
		self.rt = Runtime(host=self)
		self.rt._dom_session = self
		self.closed = False
		self.dirty = True
		self.ready_state = "loading"
		self.current_script = None
		self.active_element = None
		self.window_listeners = {}
		self.errors = []
		self._next_req_id = 1
		self.pending_requests = {}
		self._state = None
		self._history_guard = False
		self._cookie_jar = {}
		self.blocks = []
		self.block_owners = []
		self.controls = []
		self.links = []
		self.title = ""
		self._style_cache = {}
		self._style_rules = None
		self._style_rules_scanned = False
		self._layout_mode = False
		self._blob_seq = 0
		self._blobs = {}
		self._executed_scripts = {}
		# Set up prototypes before constructing any DOM nodes.
		_install_proto_setup(self)
		self.document = DOMDocument(self)
		self.location = DOMLocation(self)
		self.history = DOMHistory(self)
		_install_constructors(self)
		self.parse_document(html_text, self.document)
		# The host browser's current history index anchors same-document history.
		base_index = getattr(browser, "index", -1)
		self.history_base = base_index
		self.history_entries = {base_index: {"url": self.url, "state": None}}
		self.origin = _url_origin(self.url)
		_install_browser_globals(self)

	# ---------- host hooks ----------

	def console(self, level, text):
		entries = getattr(self.browser, "console_entries", None)
		if entries is None:
			entries = []
			self.browser.console_entries = entries
		entries.append((str(level), str(text)))
		if len(entries) > 200:
			del entries[:-200]

	def js_error(self, text):
		text = str(text)
		self.errors.append(text)
		if len(self.errors) > 50:
			del self.errors[:-50]
		errors = getattr(self.browser, "js_errors", None)
		if errors is None:
			errors = []
			self.browser.js_errors = errors
		errors.append(text)
		if len(errors) > 50:
			del errors[:-50]
		self.browser.status = "JS: " + text[:180]

	def js_alert(self, message):
		self._record_dialog("alert", message)
		self.browser.status = "Alert: " + str(message)[:180]

	def js_confirm(self, message):
		self._record_dialog("confirm", message)
		self.browser.status = "Confirm: " + str(message)[:180]
		return True

	def js_prompt(self, message, default=""):
		self._record_dialog("prompt", message)
		self.browser.status = "Prompt: " + str(message)[:180]
		return "" if default is None else str(default)

	def _record_dialog(self, kind, message):
		dialogs = getattr(self.browser, "js_dialogs", None)
		if dialogs is None:
			dialogs = []
			self.browser.js_dialogs = dialogs
		dialogs.append((kind, str(message)))

	# ---------- tree construction ----------

	def _mark_dirty(self):
		self.dirty = True
		self._style_cache = {}
		self._style_rules = None
		if self.browser is not None:
			self.browser._lines_stale = True

	def _make_element(self, tag, attrs=None):
		tag = str(tag or "").lower()
		proto = self.tag_protos.get(tag, self.htmlelement_proto)
		element = DOMElement(self, tag, proto)
		if attrs:
			for name, value in attrs.items():
				element.attrs[str(name).lower()] = str(value)
		return element

	def parse_document(self, html_text, document=None):
		doc = document if document is not None else self.document
		for child in list(doc.children):
			child.parent = None
		doc.children = []
		builder = _DOMBuilder(self, doc)
		try:
			builder.feed(str(html_text or ""))
			builder.close()
		except Exception:
			pass
		_normalize_document(self, doc)
		for el in _iter_elements(doc):
			self._compile_element_handlers(el)
		if doc is getattr(self, "document", None):
			self._mark_dirty()
		return doc

	def _parse_fragment(self, markup, context=None):
		fragment = DOMDocumentFragment(self)
		builder = _DOMBuilder(self, fragment)
		try:
			builder.feed(str(markup or ""))
			builder.close()
		except Exception:
			pass
		for child in fragment.children:
			for el in ([child] if isinstance(child, DOMElement) else []):
				self._compile_element_handlers(el)
			if isinstance(child, DOMElement):
				for el in _iter_descendant_elements(child):
					self._compile_element_handlers(el)
		return fragment

	def parse_dom_string(self, text, content_type):
		doc = DOMDocument(self)
		self.parse_document(str(text or ""), doc)
		return doc

	def _compile_element_handlers(self, element):
		if not isinstance(element, DOMElement):
			return
		for name, value in list(element.attrs.items()):
			if name.startswith("on") and len(name) > 2:
				self._compile_handler(element, name, value)

	def _compile_handler(self, element, name, code):
		name = str(name).lower()
		source = "(function(event){\n%s\n})" % str(code or "")
		ctx = self.rt.current_ctx()
		try:
			fn = self.rt.eval_code(ctx, source)
		except Exception as error:
			text = "SyntaxError: %s" % (getattr(error, "message", None) or error)
			self.rt.errors.append(text)
			try:
				self.js_error(text)
			except Exception:
				pass
			return None
		if is_callable(fn):
			element.props[name] = fn
		return fn

	def _new_event(self, kind="event", event_type="", init=None, class_name=None):
		return DOMEvent(self, kind, event_type, init, class_name)

	def create_event(self, kind="event", event_type="", init=None, class_name=None):
		kind = str(kind or "event").lower()
		return DOMEvent(self, kind, event_type, init, class_name)

	# ---------- event initialization ----------

	def _apply_event_init(self, event, kind, init):
		props = event.props
		kind = str(kind or "event").lower()
		bubbles = _event_init_value(self, init, "bubbles", False)
		cancelable = _event_init_value(self, init, "cancelable", False)
		composed = _event_init_value(self, init, "composed", False)
		try:
			props["bubbles"] = to_boolean(bubbles)
			props["cancelable"] = to_boolean(cancelable)
			props["composed"] = to_boolean(composed)
		except Exception:
			pass
		ctx = self.rt.current_ctx()
		if kind in ("customevent",):
			detail = _event_init_value(self, init, "detail", None)
			props["detail"] = None if detail is UNDEFINED else detail
		elif kind in ("uievent", "mouseevent", "pointerevent", "wheelevent", "keyboardevent", "inputevent", "beforeinputevent", "focusevent", "mouse"):
			props["detail"] = _event_init_value(self, init, "detail", 0)
			view = _event_init_value(self, init, "view", None)
			props["view"] = None if view is UNDEFINED else view
		if kind in ("mouseevent", "pointerevent", "wheelevent", "mouse"):
			defaults = {
				"screenX": 0, "screenY": 0, "clientX": 0, "clientY": 0,
				"button": 0, "buttons": 0, "ctrlKey": False, "shiftKey": False,
				"altKey": False, "metaKey": False, "relatedTarget": None,
				"movementX": 0, "movementY": 0,
			}
			if kind in ("wheelevent", "wheel"):
				defaults.update({"deltaX": 0, "deltaY": 0, "deltaZ": 0, "deltaMode": 0})
			if kind == "pointerevent":
				defaults.update({"pointerId": 0, "pointerType": "", "pressure": 0, "isPrimary": False})
			for key, default in defaults.items():
				if key in ("ctrlKey", "shiftKey", "altKey", "metaKey", "isPrimary"):
					value = _event_init_value(self, init, key, default)
					props[key] = to_boolean(value)
				elif key in ("screenX", "screenY", "clientX", "clientY", "button", "buttons", "movementX", "movementY", "deltaX", "deltaY", "deltaZ", "deltaMode", "pointerId", "pressure"):
					value = _event_init_value(self, init, key, default)
					props[key] = _to_int_or(ctx, value, default) if key in ("button", "buttons", "deltaMode", "pointerId") else _to_number_or(ctx, value, default)
				else:
					value = _event_init_value(self, init, key, default)
					props[key] = default if value is UNDEFINED else value
		if kind in ("keyboardevent", "keyboard"):
			for key, default in (("key", ""), ("code", ""), ("keyCode", 0), ("which", 0), ("charCode", 0), ("location", 0)):
				value = _event_init_value(self, init, key, default)
				if key in ("keyCode", "which", "charCode", "location"):
					props[key] = _to_int_or(ctx, value, default)
				else:
					props[key] = default if value is UNDEFINED else to_string(ctx, value)
			for key in ("ctrlKey", "shiftKey", "altKey", "metaKey", "repeat", "isComposing"):
				props[key] = to_boolean(_event_init_value(self, init, key, False))
		if kind in ("inputevent", "beforeinputevent"):
			props["inputType"] = to_string(ctx, _event_init_value(self, init, "inputType", ""))
			data = _event_init_value(self, init, "data", None)
			props["data"] = None if data is UNDEFINED else data
			props["isComposing"] = to_boolean(_event_init_value(self, init, "isComposing", False))
			props["dataTransfer"] = None
		if kind == "focusevent":
			related = _event_init_value(self, init, "relatedTarget", None)
			props["relatedTarget"] = None if related is UNDEFINED else related
		if kind == "hashchangeevent":
			for key in ("oldURL", "newURL"):
				value = _event_init_value(self, init, key, "")
				props[key] = to_string(ctx, value)
		if kind == "popstateevent":
			state = _event_init_value(self, init, "state", None)
			props["state"] = None if state is UNDEFINED else state
		if kind == "messageevent":
			data = _event_init_value(self, init, "data", None)
			props["data"] = None if data is UNDEFINED else data
			props["origin"] = to_string(ctx, _event_init_value(self, init, "origin", ""))
			props["lastEventId"] = to_string(ctx, _event_init_value(self, init, "lastEventId", ""))
			source = _event_init_value(self, init, "source", None)
			props["source"] = None if source is UNDEFINED else source
			ports = _event_init_value(self, init, "ports", None)
			props["ports"] = JSArray(self.rt, []) if ports is None or ports is UNDEFINED else ports
		if kind == "errorevent":
			props["message"] = to_string(ctx, _event_init_value(self, init, "message", ""))
			props["filename"] = to_string(ctx, _event_init_value(self, init, "filename", ""))
			props["lineno"] = _to_int_or(ctx, _event_init_value(self, init, "lineno", 0), 0)
			props["colno"] = _to_int_or(ctx, _event_init_value(self, init, "colno", 0), 0)
			error = _event_init_value(self, init, "error", None)
			props["error"] = None if error is UNDEFINED else error
		if kind == "progressevent":
			props["lengthComputable"] = to_boolean(_event_init_value(self, init, "lengthComputable", False))
			props["loaded"] = _to_number_or(ctx, _event_init_value(self, init, "loaded", 0), 0)
			props["total"] = _to_number_or(ctx, _event_init_value(self, init, "total", 0), 0)
		if kind == "storageevent":
			props["key"] = _event_init_value(self, init, "key", None)
			props["newValue"] = _event_init_value(self, init, "newValue", None)
			props["oldValue"] = _event_init_value(self, init, "oldValue", None)
			props["url"] = to_string(ctx, _event_init_value(self, init, "url", ""))
			storage = _event_init_value(self, init, "storageArea", None)
			props["storageArea"] = None if storage is UNDEFINED else storage

	# ---------- event dispatch ----------

	def _event_path(self, target):
		window = self.rt.global_object
		if target is window:
			return [window]
		if isinstance(target, DOMNode):
			path = []
			node = target
			while node is not None:
				path.append(node)
				node = getattr(node, "parent", None)
			if isinstance(target, (DOMElement, DOMText, DOMComment, DOMDocumentFragment)) and self.document not in path:
				path.append(self.document)
			if self.document not in path and not isinstance(target, DOMDocument):
				path.append(self.document)
			if window not in path:
				path.append(window)
			return path
		return [target, window] if target is not window else [window]

	def dispatch_event(self, target, event, trusted=False):
		if not isinstance(event, DOMEvent):
			raise self.rt.error("TypeError", "dispatchEvent requires an Event.")
		rt = self.rt
		ctx = rt.current_ctx()
		path = self._event_path(target)
		event._dispatching = True
		event._stop_propagation = False
		event._stop_immediate = False
		event._path = list(path)
		event.props["target"] = target
		event.props["currentTarget"] = None
		event.props["eventPhase"] = 0
		event.props["isTrusted"] = bool(trusted)
		rt.begin_task()
		try:
			# Capture phase.
			for node in reversed(path[1:]):
				if event._stop_propagation:
					break
				event.props["currentTarget"] = node
				event.props["eventPhase"] = 1
				self._invoke_listeners(node, event, True)
				if event._stop_immediate:
					event._stop_propagation = True
			# Target phase.
			if not event._stop_propagation:
				event.props["currentTarget"] = target
				event.props["eventPhase"] = 2
				event._stop_immediate = False
				self._invoke_listeners(target, event, True)
				if not event._stop_immediate:
					self._invoke_handler(target, event)
				if not event._stop_immediate:
					self._invoke_listeners(target, event, False)
			# Bubble phase.
			if event.props.get("bubbles") and not event._stop_propagation:
				for node in path[1:]:
					if event._stop_propagation:
						break
					event.props["currentTarget"] = node
					event.props["eventPhase"] = 3
					event._stop_immediate = False
					self._invoke_listeners(node, event, False)
					if not event._stop_immediate:
						self._invoke_handler(node, event)
			event.props["currentTarget"] = None
			event.props["eventPhase"] = 0
			event._passive = False
			# Activation behavior for click.
			if event.props.get("type") == "click" and not event.props.get("defaultPrevented") and isinstance(target, DOMNode):
				if not self.closed:
					self._activate_click(target, event, trusted)
			return not bool(event.props.get("defaultPrevented"))
		finally:
			event._dispatching = False
			event.props["currentTarget"] = None
			event.props["eventPhase"] = 0
			event._passive = False

	def _invoke_listeners(self, node, event, capture):
		rt = self.rt
		ctx = rt.current_ctx()
		store = _event_target_store(self, node)
		entries = store.get(event.props.get("type", ""))
		if not entries:
			return
		for entry in list(entries):
			if event._stop_immediate:
				break
			if bool(entry.get("capture")) != bool(capture):
				continue
			if entry.get("once"):
				try:
					entries.remove(entry)
				except ValueError:
					pass
				if not entries:
					store.pop(event.props.get("type", ""), None)
			callback = entry.get("callback")
			event._passive = bool(entry.get("passive"))
			try:
				if is_callable(callback):
					rt.call(ctx, callback, node, [event])
				elif isinstance(callback, JSObject):
					handle = rt.get_prop(ctx, callback, "handleEvent")
					if is_callable(handle):
						rt.call(ctx, handle, callback, [event])
			except ThrowSignal as thrown:
				rt._report_uncaught(thrown.value)
			except JSBudgetError as budget:
				rt._record_budget(budget)
				event._stop_immediate = True
			except Exception as exc:
				rt._report_uncaught(rt.make_error("Error", str(exc) or exc.__class__.__name__))
			event._passive = False

	def _invoke_handler(self, node, event):
		rt = self.rt
		ctx = rt.current_ctx()
		key = "on" + str(event.props.get("type", ""))
		try:
			handler = rt.get_prop(ctx, node, key)
		except ThrowSignal as thrown:
			rt._report_uncaught(thrown.value)
			return
		if not is_callable(handler):
			return
		try:
			result = rt.call(ctx, handler, node, [event])
		except ThrowSignal as thrown:
			rt._report_uncaught(thrown.value)
			return
		except JSBudgetError as budget:
			rt._record_budget(budget)
			return
		except Exception as exc:
			rt._report_uncaught(rt.make_error("Error", str(exc) or exc.__class__.__name__))
			return
		if result is False and event.props.get("cancelable"):
			event.props["defaultPrevented"] = True

	def _fire(self, target, event_type, kind="event", init=None, bubbles=None, cancelable=None, trusted=True):
		event = self.create_event(kind, event_type, init)
		if bubbles is not None:
			event.props["bubbles"] = bool(bubbles)
		if cancelable is not None:
			event.props["cancelable"] = bool(cancelable)
		return self.dispatch_event(target, event, trusted=trusted)

	# ---------- scripts and lifecycle ----------

	def _run_script_text(self, text, filename=None):
		if self.closed or text is None:
			return
		text = str(text)
		if not text.strip():
			return
		self.rt.execute_script(text, filename=filename or self.url)
		self._mark_dirty()

	def execute_script_element(self, element):
		if self.closed or not isinstance(element, DOMElement) or element.tag != "script":
			return
		if getattr(element, "_executed", False):
			return
		type_name = (element.attrs.get("type") or "").split(";")[0].strip().lower()
		if type_name not in ("", "text/javascript", "application/javascript", "text/ecmascript",
			"application/ecmascript", "application/x-javascript", "module"):
			element._executed = True
			return
		src = (element.attrs.get("src") or "").strip()
		if src:
			url = _resolve_url(self.url, src)
			text = self.scripts.get(url)
			if text is None:
				text = self.scripts.get(src)
			if text is None:
				data = _parse_data_url(url)
				if data is not None:
					text = data[0]
			if text is None:
				element._executed = True
				return
			element._executed = True
			self.current_script = element
			try:
				self._run_script_text(text, url)
			finally:
				self.current_script = None
			if not self.closed:
				self._fire(element, "load", trusted=True)
			return
		element._executed = True
		self.current_script = element
		try:
			self._run_script_text(element._text_content(), self.url + "#inline")
		finally:
			self.current_script = None

	def start(self):
		if self.closed:
			return
		# Execute parser-inserted scripts in document order.
		for element in list(_iter_elements(self.document)):
			if element.tag == "script":
				self.execute_script_element(element)
				if self.closed:
					return
		try:
			self.rt._run_microtasks()
		except Exception:
			pass
		self.ready_state = "interactive"
		self._fire(self.document, "DOMContentLoaded", bubbles=True, cancelable=False, trusted=True)
		if self.closed:
			return
		try:
			self.rt._run_microtasks()
		except Exception:
			pass
		self.ready_state = "complete"
		self._fire(self.rt.global_object, "load", bubbles=False, cancelable=False, trusted=True)
		# body onload handler as well.
		body = self.document.get_body()
		if body is not None and not self.closed:
			load_event = self.create_event("event", "load")
			self._invoke_handler(body, load_event)
		try:
			self.rt._run_microtasks()
		except Exception:
			pass
		self._mark_dirty()

	def pump(self):
		if self.closed:
			return False
		did = False
		try:
			if self.rt._run_microtasks():
				did = True
		except Exception:
			pass
		try:
			if self.rt.pump():
				did = True
		except Exception:
			pass
		return did or self.dirty

	def has_pending_work(self):
		if self.closed:
			return False
		if self.pending_requests:
			return True
		try:
			return bool(self.rt.has_pending_work())
		except Exception:
			return False

	def next_timer_delay(self):
		try:
			return self.rt.next_timer_delay()
		except Exception:
			return None

	def _on_nodes_inserted(self, nodes):
		found = []
		stack = list(nodes)
		while stack:
			node = stack.pop(0)
			if isinstance(node, DOMElement):
				if node.tag == "script" and not getattr(node, "_executed", False) and not getattr(node, "_script_started", False):
					found.append(node)
				if node.children:
					stack.extend(node.children)
			elif isinstance(node, DOMDocumentFragment):
				stack.extend(node.children)
		for element in found:
			if self.closed:
				break
			type_name = (element.attrs.get("type") or "").split(";")[0].strip().lower()
			if type_name not in ("", "text/javascript", "application/javascript", "text/ecmascript",
				"application/ecmascript", "application/x-javascript", "module"):
				element._executed = True
				continue
			src = (element.attrs.get("src") or "").strip()
			if src:
				element._script_started = True
				url = _resolve_url(self.url, src)
				self._load_dynamic_script(element, url)
			else:
				self.execute_script_element(element)
		self._mark_dirty()

	def _load_dynamic_script(self, element, url):
		if self.closed:
			return
		req_id = self._next_request_id()
		self.pending_requests[req_id] = {"kind": "script", "element": element, "url": url, "started": time.monotonic()}
		if url in self.scripts:
			text = self.scripts[url]
			self.rt.set_timer(lambda: self._complete_script_request(req_id, text, None), 0, [], False)
			return
		data = _parse_data_url(url)
		if data is not None:
			body, content_type = data
			self.rt.set_timer(lambda: self._complete_script_request(req_id, body, None), 0, [], False)
			return
		spawn = getattr(self.browser, "_spawn", None)
		if callable(spawn):
			if not spawn(self.browser._worker_js_script, req_id, url):
				info = self.pending_requests.pop(req_id, None)
		else:
			self.pending_requests.pop(req_id, None)

	def _complete_script_request(self, req_id, text, error):
		info = self.pending_requests.pop(req_id, None)
		if info is None or info.get("kind") != "script" or self.closed:
			return
		element = info.get("element")
		url = info.get("url") or self.url
		if isinstance(element, DOMElement):
			element._executed = True
		if error:
			if isinstance(element, DOMElement) and not self.closed:
				self._fire(element, "error", trusted=True)
			self.js_error("Failed to load script: %s" % error)
			return
		if isinstance(element, DOMElement):
			self.current_script = element
			try:
				self._run_script_text(text, url)
			finally:
				self.current_script = None
			if not self.closed:
				self._fire(element, "load", trusted=True)

	# ---------- focus and form control editing ----------

	def _is_text_editable(self, element):
		if not isinstance(element, DOMElement):
			return False
		if element.is_disabled() or "readonly" in element.attrs:
			return False
		if element.tag == "textarea":
			return True
		if element.tag == "input":
			kind = element._input_type()
			return kind not in ("checkbox", "radio", "button", "submit", "reset", "file", "image", "hidden", "range", "color")
		return False

	def _scroll_element_into_view(self, element):
		handler = getattr(self.browser, "_scroll_element_into_view", None)
		if callable(handler):
			try:
				handler(element)
			except Exception:
				pass

	def _dispatch_focus_event(self, target, event_type, related, bubbles):
		event = self.create_event("focusevent", event_type)
		event.props["bubbles"] = bubbles
		event.props["cancelable"] = False
		event.props["composed"] = True
		event.props["relatedTarget"] = related
		self.dispatch_event(target, event, trusted=True)

	def focus(self, element):
		if self.closed or not isinstance(element, DOMElement):
			return
		if element is self.active_element:
			if self._is_text_editable(element):
				element._caret = len(element.get_value_text())
			return
		old = self.active_element
		if old is not None:
			self._fire_change_if_needed(old)
			self.active_element = None
			self._dispatch_focus_event(old, "blur", element, False)
			self._dispatch_focus_event(old, "focusout", element, True)
		if self.closed:
			return
		self.active_element = element
		if self._is_text_editable(element):
			text = element.get_value_text()
			element._caret = len(text)
			element._focus_value = text
		self._dispatch_focus_event(element, "focus", old, False)
		self._dispatch_focus_event(element, "focusin", old, True)
		self._scroll_element_into_view(element)

	def blur(self, element=None):
		if self.closed:
			return
		old = self.active_element
		if old is None:
			return
		if element is not None and element is not old:
			return
		self._fire_change_if_needed(old)
		self.active_element = None
		self._dispatch_focus_event(old, "blur", element, False)
		self._dispatch_focus_event(old, "focusout", element, True)

	def _fire_change_if_needed(self, element):
		if not self._is_text_editable(element):
			return
		if not hasattr(element, "_focus_value"):
			return
		current = element.get_value_text()
		if current != element._focus_value:
			element._focus_value = current
			self._fire_change(element)

	def _fire_input(self, element, data=None, input_type="insertText", bubbles=True):
		event = self.create_event("inputevent", "input")
		event.props["bubbles"] = bool(bubbles)
		event.props["cancelable"] = False
		event.props["composed"] = True
		event.props["inputType"] = input_type
		event.props["data"] = data
		return self.dispatch_event(element, event, trusted=True)

	def _fire_before_input(self, element, data=None, input_type="insertText"):
		event = self.create_event("inputevent", "beforeinput")
		event.props["bubbles"] = True
		event.props["cancelable"] = True
		event.props["composed"] = True
		event.props["inputType"] = input_type
		event.props["data"] = data
		self.dispatch_event(element, event, trusted=True)
		return bool(event.props.get("defaultPrevented"))

	def _fire_change(self, element):
		event = self.create_event("event", "change")
		event.props["bubbles"] = True
		event.props["cancelable"] = False
		return self.dispatch_event(element, event, trusted=True)

	def _caret_position(self, element):
		text = element.get_value_text()
		if not hasattr(element, "_caret") or element._caret is None:
			element._caret = len(text)
		try:
			element._caret = max(0, min(len(text), int(element._caret)))
		except Exception:
			element._caret = len(text)
		return element._caret

	def _insert_text_into(self, element, text):
		if not self._is_text_editable(element):
			return False
		if self._fire_before_input(element, text, "insertText"):
			return True
		value = element.get_value_text()
		caret = self._caret_position(element)
		new_value = value[:caret] + text + value[caret:]
		limit = element.attrs.get("maxlength")
		if limit is not None:
			try:
				max_length = int(limit)
				if max_length >= 0 and len(new_value) > max_length:
					allowed = max(0, max_length - len(value))
					new_value = value[:caret] + text[:allowed] + value[caret:]
			except (TypeError, ValueError):
				pass
		if new_value != value:
			element._set_value_text(new_value)
			element._caret = caret + min(len(text), max(0, len(new_value) - len(value)))
			element._mark()
		self._fire_input(element, text, "insertText")
		return True

	def _delete_text_from(self, element, backward=True):
		if not self._is_text_editable(element):
			return False
		input_type = "deleteContentBackward" if backward else "deleteContentForward"
		if self._fire_before_input(element, None, input_type):
			return True
		value = element.get_value_text()
		caret = self._caret_position(element)
		if backward:
			if caret <= 0:
				return True
			new_value = value[: caret - 1] + value[caret:]
			new_caret = caret - 1
		else:
			if caret >= len(value):
				return True
			new_value = value[:caret] + value[caret + 1:]
			new_caret = caret
		element._set_value_text(new_value)
		element._caret = new_caret
		element._mark()
		self._fire_input(element, None, input_type)
		return True

	def _control_value_commit(self, element, new_value, input_event=True, change_event=False):
		old = element.get_value_text()
		element._set_value_text(new_value)
		if input_event and old != new_value:
			self._fire_input(element, new_value, "insertText")
		if change_event and old != new_value:
			self._fire_change(element)
		return old != new_value

	def _focusable_elements(self):
		items = []
		order = 0
		for element in _iter_elements(self.document):
			if not element._is_focusable():
				continue
			if self._layout_hidden(element):
				continue
			tab_index = None
			if "tabindex" in element.attrs:
				try:
					tab_index = int(element.attrs.get("tabindex"))
				except (TypeError, ValueError):
					tab_index = 0
				if tab_index < 0:
					continue
			items.append((0 if (tab_index is not None and tab_index > 0) else 1,
				tab_index if tab_index is not None and tab_index > 0 else 0, order, element))
			order += 1
		items.sort(key=lambda item: (item[0], item[1], item[2]))
		return [item[3] for item in items]

	def _focus_next(self, backward=False):
		focusables = self._focusable_elements()
		if not focusables:
			return False
		if self.active_element in focusables:
			index = focusables.index(self.active_element)
			index = (index - 1 if backward else index + 1) % len(focusables)
		else:
			index = len(focusables) - 1 if backward else 0
		self.focus(focusables[index])
		return True

	# ---------- click activation and forms ----------

	def click(self, element, trusted=False):
		if self.closed or not isinstance(element, DOMElement):
			return False
		if element.is_disabled():
			return False
		event = self.create_event("mouseevent", "click")
		event.props.update({
			"bubbles": True, "cancelable": True, "composed": True,
			"button": 0, "buttons": 0, "clientX": 0, "clientY": 0, "detail": 1,
		})
		self.dispatch_event(element, event, trusted=trusted)
		return True

	def _toggle_checkable(self, element):
		kind = element._input_type()
		if kind == "checkbox":
			element.checked_state = not element.is_checked()
			element._mark()
			self._fire_input(element, None, "insertText", bubbles=True)
			self._fire_change(element)
			return True
		if kind == "radio":
			was_checked = element.is_checked()
			if was_checked:
				return False
			element.checked_state = True
			element._uncheck_radio_group()
			element._mark()
			self._fire_input(element, None, "insertText", bubbles=True)
			self._fire_change(element)
			return True
		return False

	def _find_label_control(self, label):
		doc = self.document
		target_id = label.attrs.get("for")
		if target_id:
			for el in _iter_elements(doc):
				if el.attrs.get("id") == target_id:
					if el.tag in ("input", "select", "textarea", "button"):
						return el
			return None
		for el in _iter_descendant_elements(label):
			if el.tag in ("input", "select", "textarea", "button"):
				return el
		return None

	def _activate_click(self, target, event, trusted):
		element = target if isinstance(target, DOMElement) else None
		if element is None and isinstance(target, DOMText) and isinstance(target.parent, DOMElement):
			element = target.parent
		if element is None:
			return False
		if element.is_disabled():
			return False
		if element.tag == "label":
			control = self._find_label_control(element)
			if control is not None and not control.is_disabled():
				self.click(control, trusted=trusted)
			return True
		if element.tag == "input":
			kind = element._input_type()
			if kind in ("checkbox", "radio"):
				return self._toggle_checkable(element)
			if kind in ("submit", "image"):
				form = element._form_owner()
				return self.submit_form(form, submitter=element, trusted=trusted) if form is not None else False
			if kind == "reset":
				form = element._form_owner()
				return self.reset_form(form) if form is not None else False
			return False
		if element.tag == "button":
			kind = element._input_type()
			if kind == "submit":
				form = element._form_owner()
				return self.submit_form(form, submitter=element, trusted=trusted) if form is not None else False
			if kind == "reset":
				form = element._form_owner()
				return self.reset_form(form) if form is not None else False
			return False
		if element.tag in ("a", "area"):
			raw = element.attrs.get("href")
			if raw is None:
				return False
			raw = str(raw).strip()
			if raw.lower().startswith("javascript:"):
				code = urllib.parse.unquote(raw[len("javascript:"):])
				if code.strip():
					self.rt.execute_script(code, filename=self.url + "#javascript-url")
					self._mark_dirty()
				return True
			if raw.lower().startswith(("mailto:", "tel:")):
				return False
			url = _resolve_url(self.url, raw)
			if _url_without_fragment(url) == _url_without_fragment(self.url):
				self.navigate_hash(_url_parts(url).fragment, push=True, replace=False)
				return True
			handler = getattr(self.browser, "_js_navigate", None)
			if callable(handler):
				handler(url, replace=False)
			else:
				self.browser._navigate(url)
			return True
		if element.tag == "summary":
			parent = element.parent
			if isinstance(parent, DOMElement) and parent.tag == "details":
				if "open" in parent.attrs:
					parent.attrs.pop("open", None)
				else:
					parent.attrs["open"] = ""
				parent._mark()
				return True
		return False

	def _validate_form(self, form):
		if isinstance(form, DOMElement) and "novalidate" in form.attrs:
			return True
		for element in _iter_elements(form):
			if element.tag not in ("input", "select", "textarea"):
				continue
			if element.is_disabled() or element._form_owner() is not form:
				continue
			if getattr(element, "_custom_validity", ""):
				self._fire(element, "invalid", bubbles=False, cancelable=True, trusted=True)
				self.focus(element)
				return False
			if "required" in element.attrs:
				if element.tag == "select":
					options = element.get_options()
					index = element.get_selected_index()
					empty = not options or index < 0 or options[index].get_value_text() == ""
				else:
					empty = element.get_value_text() == ""
				if empty:
					self._fire(element, "invalid", bubbles=False, cancelable=True, trusted=True)
					self.focus(element)
					return False
		return True

	def form_entries(self, form, submitter=None):
		pairs = []
		if not isinstance(form, DOMElement):
			return pairs
		for element in _iter_elements(self.document):
			tag = element.tag
			if tag not in ("input", "select", "textarea"):
				continue
			if element.is_disabled():
				continue
			if element._form_owner() is not form:
				continue
			name = element.attrs.get("name", "")
			if not name:
				continue
			if tag == "input":
				kind = element._input_type()
				if kind in ("submit", "button", "reset", "image", "file"):
					continue
				if kind in ("checkbox", "radio") and not element.is_checked():
					continue
				pairs.append((name, element.get_value_text()))
			elif tag == "textarea":
				pairs.append((name, element.get_value_text()))
			elif tag == "select":
				if "multiple" in element.attrs:
					for option in element.get_options():
						if option.is_selected():
							pairs.append((name, option.get_value_text()))
				else:
					return_index = element.get_selected_index()
					options = element.get_options()
					if 0 <= return_index < len(options):
						pairs.append((name, options[return_index].get_value_text()))
		if isinstance(submitter, DOMElement) and submitter.attrs.get("name"):
			pairs.append((submitter.attrs.get("name"), submitter.get_value_text()))
		return pairs

	def submit_form(self, form, submitter=None, trusted=False):
		if self.closed or not isinstance(form, DOMElement) or form.tag != "form":
			return False
		event = self.create_event("event", "submit")
		event.props["bubbles"] = True
		event.props["cancelable"] = True
		self.dispatch_event(form, event, trusted=bool(trusted))
		if self.closed or event.props.get("defaultPrevented"):
			return False
		if not self._validate_form(form):
			return False
		action = (form.attrs.get("action") or "").strip() or self.url
		target_url = _resolve_url(self.url, action)
		method = (form.attrs.get("method") or "get").strip().lower()
		if method == "dialog":
			return False
		pairs = self.form_entries(form, submitter)
		encoded = urllib.parse.urlencode(pairs)
		parts = _url_parts(target_url)
		if method == "post":
			# The terminal browser has no separate POST navigation channel;
			# encode fields into the query so submissions still reach the page.
			query = encoded
		else:
			query = encoded
		final_url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))
		self.navigate_location(final_url, replace=False)
		return True

	def _submit_form_programmatic(self, form):
		if self.closed or not isinstance(form, DOMElement) or form.tag != "form":
			return False
		action = (form.attrs.get("action") or "").strip() or self.url
		target_url = _resolve_url(self.url, action)
		method = (form.attrs.get("method") or "get").strip().lower()
		pairs = self.form_entries(form)
		encoded = urllib.parse.urlencode(pairs)
		parts = _url_parts(target_url)
		final_url = urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, encoded, parts.fragment))
		self.navigate_location(final_url, replace=False)
		return True

	def reset_form(self, form, trusted=True):
		if self.closed or not isinstance(form, DOMElement) or form.tag != "form":
			return False
		event = self.create_event("event", "reset")
		event.props["bubbles"] = True
		event.props["cancelable"] = True
		self.dispatch_event(form, event, trusted=bool(trusted))
		if event.props.get("defaultPrevented"):
			return False
		for element in _iter_elements(form):
			if element.tag in ("input", "textarea"):
				element.input_value = _UNSET
				element.checked_state = None
				element.selected_state = None
				element._mark()
			elif element.tag == "select":
				element.selected_state = None
				element._mark()
				for option in element.get_options():
					option.selected_state = None
					option._mark()
		self._mark_dirty()
		return True

	def _activate_focused_control(self, active):
		if not isinstance(active, DOMElement) or active.is_disabled():
			return False
		if active.tag == "select":
			return True
		if active.tag in ("input", "button", "a", "area", "summary"):
			return self.click(active, trusted=True)
		return False

	def _select_move(self, select, delta):
		options = select.get_options()
		if not options:
			return False
		current = select.get_selected_index()
		index = current
		for _ in range(len(options)):
			index = (index + delta) % len(options)
			if not options[index].is_disabled():
				break
		if index == current:
			return True
		select.set_selected_index(index)
		self._fire_input(select, None, "insertText", bubbles=True)
		self._fire_change(select)
		return True

	def _select_typeahead(self, select, char):
		options = select.get_options()
		if not options or not char:
			return False
		needle = char.lower()
		current = select.get_selected_index()
		for step in range(1, len(options) + 1):
			index = (max(0, current) + step) % len(options)
			option = options[index]
			if option.is_disabled():
				continue
			text = option.get_value_text()
			if text.lower().startswith(needle) or _collapse(option._text_content()).lower().startswith(needle):
				if index != current:
					select.set_selected_index(index)
					self._fire_input(select, char, "insertText", bubbles=True)
					self._fire_change(select)
				return True
		return False

	# ---------- keyboard events ----------

	def _key_details(self, key):
		name = getattr(key, "name", "")
		char = getattr(key, "char", "") or ""
		info = {
			"key": "Unidentified", "code": "", "keyCode": 0, "charCode": 0,
			"ctrlKey": False, "shiftKey": False, "altKey": False, "metaKey": False,
			"printable": False, "char": "", "name": name,
		}
		if name == "char":
			info["key"] = char
			info["char"] = char
			info["printable"] = True
			info["charCode"] = ord(char[0]) if char else 0
			if char:
				ch = char[0]
				if ch.isalpha():
					info["code"] = "Key" + ch.upper()
					info["keyCode"] = ord(ch.upper())
				elif ch.isdigit():
					info["code"] = "Digit" + ch
					info["keyCode"] = ord(ch)
				elif ch == " ":
					info["code"] = "Space"
					info["keyCode"] = 32
				else:
					info["keyCode"] = ord(ch.upper()) if ch.isalpha() else ord(ch)
				info["shiftKey"] = bool(ch.isalpha() and ch.isupper())
			return info
		if name.startswith("ctrl+") and len(name) > 5:
			letter = name[5:]
			info["ctrlKey"] = True
			info["key"] = letter
			info["code"] = "Key" + letter.upper() if letter.isalpha() else ""
			info["keyCode"] = ord(letter.upper()) if letter.isalpha() else 0
			return info
		mapping = {
			"enter": ("Enter", "Enter", 13), "tab": ("Tab", "Tab", 9),
			"backspace": ("Backspace", "Backspace", 8), "esc": ("Escape", "Escape", 27),
			"delete": ("Delete", "Delete", 46), "up": ("ArrowUp", "ArrowUp", 38),
			"down": ("ArrowDown", "ArrowDown", 40), "left": ("ArrowLeft", "ArrowLeft", 37),
			"right": ("ArrowRight", "ArrowRight", 39), "home": ("Home", "Home", 36),
			"end": ("End", "End", 35), "pgup": ("PageUp", "PageUp", 33),
			"pgdn": ("PageDown", "PageDown", 34), "insert": ("Insert", "Insert", 45),
		}
		if name in mapping:
			info["key"], info["code"], info["keyCode"] = mapping[name]
			return info
		if name.startswith("f") and name[1:].isdigit():
			number = int(name[1:])
			if 1 <= number <= 12:
				info["key"] = info["code"] = "F%d" % number
				info["keyCode"] = 111 + number
				return info
		return info

	def _make_key_event(self, event_type, info, repeat=False, char_code=False):
		event = self.create_event("keyboardevent", event_type)
		event.props["bubbles"] = True
		event.props["cancelable"] = event_type != "keyup"
		event.props["composed"] = True
		event.props["key"] = info["key"]
		event.props["code"] = info["code"]
		event.props["keyCode"] = info["charCode"] if char_code else info["keyCode"]
		event.props["which"] = info["charCode"] if char_code else info["keyCode"]
		event.props["charCode"] = info["charCode"] if char_code else 0
		event.props["ctrlKey"] = info["ctrlKey"]
		event.props["shiftKey"] = info["shiftKey"]
		event.props["altKey"] = info["altKey"]
		event.props["metaKey"] = info["metaKey"]
		event.props["repeat"] = bool(repeat)
		return event

	def handle_key(self, key):
		if self.closed:
			return False
		info = self._key_details(key)
		target = self.active_element if isinstance(self.active_element, DOMElement) else (self.document.get_body() or self.document)
		keydown = self._make_key_event("keydown", info)
		self.dispatch_event(target, keydown, trusted=True)
		if self.closed:
			return True
		prevented = bool(keydown.props.get("defaultPrevented"))
		handled = prevented
		if not prevented and info["printable"] and not (info["ctrlKey"] or info["altKey"] or info["metaKey"]):
			keypress = self._make_key_event("keypress", info, char_code=True)
			self.dispatch_event(target, keypress, trusted=True)
			if self.closed:
				return True
			if keypress.props.get("defaultPrevented"):
				prevented = True
				handled = True
		if not self.closed and not prevented:
			handled = self._default_key_action(info, target)
		if not self.closed:
			keyup = self._make_key_event("keyup", info)
			self.dispatch_event(target, keyup, trusted=True)
		return bool(handled or prevented)

	def _default_key_action(self, info, target):
		name = info["name"]
		active = self.active_element
		if name == "tab":
			if info["ctrlKey"] or info["altKey"] or info["metaKey"]:
				return False
			return self._focus_next(backward=info["shiftKey"])
		editable = self._is_text_editable(active)
		if editable:
			if info["printable"] and not (info["ctrlKey"] or info["metaKey"]):
				return self._insert_text_into(active, info["char"])
			if name == "backspace" and not info["ctrlKey"]:
				return self._delete_text_from(active, backward=True)
			if name == "delete" and not info["ctrlKey"]:
				return self._delete_text_from(active, backward=False)
			if name == "left" and not info["ctrlKey"] and not info["altKey"]:
				active._caret = max(0, self._caret_position(active) - 1)
				return True
			if name == "right" and not info["ctrlKey"] and not info["altKey"]:
				active._caret = min(len(active.get_value_text()), self._caret_position(active) + 1)
				return True
			if name == "home":
				active._caret = 0
				return True
			if name == "end":
				active._caret = len(active.get_value_text())
				return True
			if name == "enter" and not info["ctrlKey"] and not info["altKey"] and not info["metaKey"]:
				if active.tag == "textarea":
					return self._insert_text_into(active, "\n")
				form = active._form_owner()
				if form is not None:
					return self.submit_form(form, submitter=None, trusted=True)
				self._fire_change(active)
				return True
			if name == "ctrl+a":
				active._caret = len(active.get_value_text())
				return True
			if name in ("up", "down"):
				return True
			return False
		if active is not None and active.tag == "select":
			if name in ("down", "right"):
				return self._select_move(active, 1)
			if name in ("up", "left"):
				return self._select_move(active, -1)
			if name == "home":
				return self._select_move(active, -len(active.get_options()) - 1)
			if name == "end":
				return self._select_move(active, len(active.get_options()) + 1)
			if info["printable"]:
				return self._select_typeahead(active, info["char"])
			if name == "enter":
				return True
		if name == "enter":
			if self._activate_focused_control(active):
				return True
			return False
		if info["printable"] and info["char"] == " ":
			if isinstance(active, DOMElement) and active.tag in ("button", "input", "a", "area"):
				if self._activate_focused_control(active):
					return True
			return False
		if name == "ctrl+a":
			return False
		return False

	# ---------- URL change, cookies and inner/outer HTML ----------

	def _next_request_id(self):
		handler = getattr(self.browser, "_next_js_request_id", None)
		if callable(handler):
			return handler()
		rid = self._next_req_id
		self._next_req_id += 1
		return rid

	def close(self):
		if self.closed:
			return
		self.closed = True
		self.active_element = None
		self.pending_requests.clear()
		try:
			self.rt.microtasks.clear()
		except Exception:
			pass
		try:
			self.rt.timers.clear()
			self.rt.timers_by_id.clear()
		except Exception:
			pass

	def _raw_insert(self, parent, node, index):
		if parent is None or node is None:
			return
		if getattr(node, "parent", None) is not None:
			try:
				node.parent.children.remove(node)
			except (ValueError, AttributeError):
				pass
		node.parent = parent
		try:
			index = max(0, min(int(index), len(parent.children)))
		except Exception:
			index = len(parent.children)
		parent.children.insert(index, node)
		if hasattr(parent, "_mark"):
			parent._mark()

	def _set_inner_html(self, element, text):
		if not isinstance(element, DOMElement):
			return
		fragment = self._parse_fragment(text, context=element)
		nodes = list(fragment.children)
		for child in list(element.children):
			child.parent = None
		element.children = []
		element._mark()
		_apply_insert(element, nodes, None)

	def _set_outer_html(self, element, text):
		if not isinstance(element, DOMElement):
			return
		parent = element.parent
		if parent is None:
			return
		context = parent if isinstance(parent, DOMElement) else None
		fragment = self._parse_fragment(text, context=context)
		nodes = list(fragment.children)
		_apply_insert(parent, nodes, element)
		try:
			parent.children.remove(element)
		except ValueError:
			pass
		element.parent = None
		parent._mark()

	def _get_cookie(self):
		return "; ".join("%s=%s" % (name, value) for name, value in self._cookie_jar.items())

	def _set_cookie(self, text):
		raw = str(text or "")
		first = raw.split(";", 1)[0]
		if "=" not in first:
			return
		name, _sep, value = first.partition("=")
		name = name.strip()
		if not name:
			return
		value = value.strip()
		lower = raw.lower().replace(" ", "")
		if value == "" and ("max-age=0" in lower or "expires=thu,01jan1970" in lower or "1970" in lower and "expires" in lower):
			self._cookie_jar.pop(name, None)
			return
		self._cookie_jar[name] = value

	# ---------- location / history ----------

	def navigate_location(self, url, replace=False):
		if self.closed:
			return
		target = _resolve_url(self.url, str(url or ""))
		if not target:
			return
		if target != self.url and _url_without_fragment(target) == _url_without_fragment(self.url):
			self.navigate_hash(_url_parts(target).fragment, push=not replace, replace=replace)
			return
		browser = self.browser
		handler = getattr(browser, "_js_navigate", None)
		if callable(handler):
			handler(target, replace=replace)
		elif callable(getattr(browser, "_navigate", None)):
			browser._navigate(target, push=not replace)

	def navigate_url(self, url, replace=False):
		self.navigate_location(url, replace=replace)

	def navigate_hash(self, hash_text, push=True, replace=False):
		if self.closed:
			return
		text = str(hash_text or "")
		if text.startswith("#"):
			text = text[1:]
		old_url = self.url
		parts = _url_parts(old_url)
		new_url = _url_update(parts, fragment=text)
		if new_url == old_url:
			return
		if _url_without_fragment(new_url) != _url_without_fragment(old_url):
			self.navigate_location(new_url, replace=replace)
			return
		browser = self.browser
		self.url = new_url
		browser.url = new_url
		idx = browser.index
		if replace and 0 <= idx < len(browser.history):
			browser.history[idx] = new_url
			entry = self.history_entries.get(idx) or {"url": new_url, "state": self._state}
			entry["url"] = new_url
			self.history_entries[idx] = entry
		elif push:
			if idx < 0 or idx >= len(browser.history):
				if not browser.history:
					browser.history.append(old_url)
					idx = 0
				else:
					idx = len(browser.history) - 1
			browser.history = browser.history[: idx + 1]
			browser.history.append(new_url)
			browser.index = len(browser.history) - 1
			for key in list(self.history_entries):
				if key > idx:
					del self.history_entries[key]
			self._state = None
			self.history_entries[browser.index] = {"url": new_url, "state": None}
		else:
			if 0 <= idx < len(browser.history):
				browser.history[idx] = new_url
			self.history_entries[idx] = {"url": new_url, "state": self._state}
		browser._lines_stale = True
		event = self.create_event("hashchangeevent", "hashchange", {"oldURL": old_url, "newURL": new_url})
		self.dispatch_event(self.rt.global_object, event, trusted=True)

	def _resolve_history_url(self, url):
		raw = "" if url is None else str(url).strip()
		if not raw:
			return None
		target = _resolve_url(self.url, raw)
		origin = _url_origin(target)
		if origin != self.origin:
			raise self.rt.error(
				"SecurityError",
				"Failed to execute 'pushState' on 'History': A history state object with URL '%s' cannot be created in a document with origin '%s'." % (target, self.origin),
			)
		return target

	def history_push(self, state, title, url):
		if self.closed:
			return
		browser = self.browser
		target = self._resolve_history_url(url)
		if target is None:
			target = self.url
		idx = browser.index
		if idx < 0 or idx >= len(browser.history):
			if not browser.history:
				browser.history.append(target)
				idx = 0
			else:
				idx = len(browser.history) - 1
			browser.index = idx
		browser.history = browser.history[: idx + 1]
		browser.history.append(target)
		browser.index = len(browser.history) - 1
		for key in list(self.history_entries):
			if key > idx:
				del self.history_entries[key]
		cloned = _clone_state_value(self.rt.current_ctx(), state)
		self.history_entries[browser.index] = {"url": target, "state": cloned}
		self._state = cloned
		self.url = target
		browser.url = target
		browser._lines_stale = True

	def history_replace(self, state, title, url):
		if self.closed:
			return
		browser = self.browser
		target = self._resolve_history_url(url)
		if target is None:
			target = self.url
		idx = browser.index
		if 0 <= idx < len(browser.history):
			browser.history[idx] = target
		cloned = _clone_state_value(self.rt.current_ctx(), state)
		self.history_entries[idx] = {"url": target, "state": cloned}
		self._state = cloned
		self.url = target
		browser.url = target
		browser._lines_stale = True

	def history_state(self):
		return self._state

	def history_go(self, delta):
		if self.closed:
			return
		try:
			delta = int(delta)
		except Exception:
			delta = 0
		browser = self.browser
		if delta == 0:
			handler = getattr(browser, "_reload", None)
			if callable(handler):
				handler()
			return
		target = browser.index + delta
		if target < 0 or target >= len(browser.history) or target == browser.index:
			return
		handler = getattr(browser, "_go_to_index", None)
		if callable(handler):
			handler(target)
		elif target in self.history_entries:
			self.traverse_to(target)

	def traverse_to(self, target):
		if self.closed or self._history_guard:
			return False
		entry = self.history_entries.get(target)
		if entry is None:
			return False
		self._history_guard = True
		try:
			browser = self.browser
			old_url = self.url
			browser.index = target
			self.url = entry.get("url") or self.url
			browser.url = self.url
			self._state = entry.get("state")
			browser._lines_stale = True
			ctx = self.rt.current_ctx()
			pop = self.create_event("popstateevent", "popstate", {"state": _clone_state_value(ctx, self._state)})
			self.dispatch_event(self.rt.global_object, pop, trusted=True)
			if self.closed or self._history_guard is False:
				pass
			if not self.closed and old_url != self.url and _url_without_fragment(old_url) == _url_without_fragment(self.url):
				hash_event = self.create_event("hashchangeevent", "hashchange", {"oldURL": old_url, "newURL": self.url})
				self.dispatch_event(self.rt.global_object, hash_event, trusted=True)
			return True
		finally:
			self._history_guard = False

	# ---------- fetch / XHR / dynamic scripts ----------

	def body_to_text(self, ctx, body):
		if body is None or body is UNDEFINED:
			return None
		if isinstance(body, DOMURLSearchParams):
			return body._query_string()
		if isinstance(body, DOMFormData):
			return urllib.parse.urlencode([tuple(pair) for pair in body.pairs])
		if isinstance(body, str):
			return body
		try:
			return to_string(ctx, body)
		except ThrowSignal:
			raise
		except Exception:
			return str(body)

	def _boomer_fetch_result(self, url):
		browser = self.browser
		page = None
		handler = getattr(browser, "_boomer_page", None)
		if callable(handler):
			try:
				page = handler(url)
			except Exception:
				page = None
		if not page:
			return None
		parts = ["<!doctype html><html><head><title>", _html_escape(page.get("title", "")), "</title></head><body>"]
		for kind, text, href in page.get("blocks", []):
			if kind == "link" and href:
				parts.append('<p><a href="%s">%s</a></p>' % (_html_escape(href), _html_escape(text)))
			elif kind == "h":
				parts.append("<h2>%s</h2>" % _html_escape(text))
			else:
				parts.append("<p>%s</p>" % _html_escape(text))
		parts.append("</body></html>")
		return {"body": "".join(parts), "url": url, "status": 200, "status_text": "OK", "headers": {"content-type": "text/html; charset=utf-8"}}

	def start_fetch(self, request, promise):
		if self.closed:
			promise.reject(self.rt.make_error("TypeError", "The document is not active."))
			return
		if request.signal is not None and getattr(request.signal, "aborted", False):
			promise.reject(self.rt.make_error("AbortError", "The operation was aborted."))
			return
		url = request.url
		method = str(request.method or "GET").upper()
		headers = dict(request.headers._map) if isinstance(request.headers, DOMHeaders) else {}
		body = request.body
		req_id = self._next_request_id()
		info = {
			"kind": "fetch", "promise": promise, "url": url, "method": method,
			"started": time.monotonic(), "cancelled": False,
		}
		self.pending_requests[req_id] = info
		if request.signal is not None:
			def on_abort(_reason, rid=req_id, signal=request.signal):
				entry = self.pending_requests.pop(rid, None)
				if entry is not None:
					entry["cancelled"] = True
					target = entry.get("promise")
					if isinstance(target, JSPromise) and target.state == "pending":
						target.reject(self.rt.make_error("AbortError", "The operation was aborted."))
			request.signal._abort_listeners.append(on_abort)
		data = _parse_data_url(url)
		if data is not None:
			text, content_type = data
			result = {"body": text, "url": url, "status": 200, "status_text": "OK", "headers": {"content-type": content_type}}
			self.rt.set_timer(lambda: self.complete_fetch(req_id, result, ""), 0, [], False)
			return
		if url.lower().startswith("boomer://"):
			result = self._boomer_fetch_result(url)
			if result is not None:
				self.rt.set_timer(lambda: self.complete_fetch(req_id, result, ""), 0, [], False)
				return
			self.pending_requests.pop(req_id, None)
			promise.reject(self.rt.make_error("TypeError", "Failed to fetch"))
			return
		spawn = getattr(self.browser, "_spawn", None)
		worker = getattr(self.browser, "_worker_js_fetch", None)
		if callable(spawn) and callable(worker):
			if not spawn(worker, req_id, url, method, headers, body):
				self.pending_requests.pop(req_id, None)
				promise.reject(self.rt.make_error("TypeError", "Failed to fetch"))
		else:
			self.pending_requests.pop(req_id, None)
			promise.reject(self.rt.make_error("TypeError", "Failed to fetch"))

	def complete_fetch(self, req_id, result, error=""):
		info = self.pending_requests.pop(req_id, None)
		if info is None or info.get("kind") != "fetch" or self.closed:
			return
		if info.get("cancelled"):
			return
		promise = info.get("promise")
		if not isinstance(promise, JSPromise) or promise.state != "pending":
			return
		if error:
			promise.reject(self.rt.make_error("TypeError", str(error)))
		else:
			result = result or {}
			try:
				status = int(result.get("status", 200))
			except Exception:
				status = 200
			headers = result.get("headers") or {}
			if not isinstance(headers, DOMHeaders):
				headers = DOMHeaders(self, headers)
			body = result.get("body", "")
			if body is None:
				body = ""
			response = DOMResponse(
				self, body, status, result.get("status_text") or None, headers,
				url=result.get("url") or info.get("url") or self.url,
			)
			promise.resolve(response)
		self._mark_dirty()

	def start_xhr(self, xhr):
		if self.closed:
			return
		method = str(xhr.request_method or "GET").upper()
		url = xhr.request_url
		req_id = self._next_request_id()
		xhr._request_id = req_id
		xhr._done = False
		xhr._aborted = False
		data = _parse_data_url(url)
		if data is not None:
			text, content_type = data
			result = {"body": text, "url": url, "status": 200, "status_text": "OK", "headers": {"content-type": content_type}}
			self.pending_requests[req_id] = {"kind": "xhr", "xhr": xhr, "url": url, "started": time.monotonic()}
			self.rt.set_timer(lambda: self.complete_xhr(req_id, result, ""), 0, [], False)
			return
		if url.lower().startswith("boomer://"):
			result = self._boomer_fetch_result(url)
			if result is not None:
				self.pending_requests[req_id] = {"kind": "xhr", "xhr": xhr, "url": url, "started": time.monotonic()}
				self.rt.set_timer(lambda: self.complete_xhr(req_id, result, ""), 0, [], False)
				return
		if not xhr._async:
			result = None
			error = ""
			try:
				runner = getattr(self.browser, "_perform_fetch_request", None)
				if not callable(runner):
					raise RuntimeError("No network transport available")
				result = runner(url, method, dict(xhr.request_headers), xhr.request_body)
			except Exception as exc:
				formatter = getattr(self.browser, "friendly_error", None)
				if callable(formatter):
					try:
						error = formatter(exc)
					except Exception:
						error = str(exc)
				else:
					error = str(exc) or exc.__class__.__name__
			self._finish_xhr(xhr, result, error)
			return
		self.pending_requests[req_id] = {"kind": "xhr", "xhr": xhr, "url": url, "started": time.monotonic()}
		headers = dict(xhr.request_headers)
		body = xhr.request_body
		spawn = getattr(self.browser, "_spawn", None)
		worker = getattr(self.browser, "_worker_js_fetch", None)
		if callable(spawn) and callable(worker):
			if not spawn(worker, req_id, url, method, headers, body):
				self.pending_requests.pop(req_id, None)
				self._finish_xhr(xhr, None, "Network unavailable")
		else:
			self.pending_requests.pop(req_id, None)
			self._finish_xhr(xhr, None, "Network unavailable")

	def complete_xhr(self, req_id, result, error=""):
		info = self.pending_requests.pop(req_id, None)
		if info is None or info.get("kind") != "xhr" or self.closed:
			return
		xhr = info.get("xhr")
		if xhr is None or getattr(xhr, "_request_id", None) != req_id or getattr(xhr, "_aborted", False) or getattr(xhr, "_done", False):
			return
		self._finish_xhr(xhr, result, error)

	def _finish_xhr(self, xhr, result, error):
		if self.closed:
			return
		xhr._done = True
		if error:
			xhr.status = 0
			xhr.status_text = ""
			xhr.response_text = ""
			xhr.response_value = ""
			xhr.response_url = ""
			xhr._response_headers = {}
			xhr.set_ready_state(4)
			if self.closed:
				return
			xhr.fire("error")
			if self.closed:
				return
			xhr.fire("loadend")
			self._mark_dirty()
			return
		result = result or {}
		try:
			status = int(result.get("status", 200))
		except Exception:
			status = 200
		xhr.status = status
		status_text = str(result.get("status_text") or "")
		if not status_text:
			status_text = {
				200: "OK", 201: "Created", 204: "No Content", 301: "Moved Permanently",
				302: "Found", 304: "Not Modified", 400: "Bad Request", 401: "Unauthorized",
				403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed",
				500: "Internal Server Error", 502: "Bad Gateway", 503: "Service Unavailable",
			}.get(status, "OK" if 200 <= status < 300 else "")
		xhr.status_text = status_text
		raw_headers = result.get("headers") or {}
		if isinstance(raw_headers, DOMHeaders):
			raw_headers = raw_headers._map
		xhr._response_headers = {str(key).lower(): str(value) for key, value in dict(raw_headers).items()}
		xhr.response_url = str(result.get("url") or xhr.request_url or self.url)
		body = result.get("body", "")
		if body is None:
			body = ""
		body = str(body)
		xhr.response_text = body
		response_type = (xhr.response_type or "").strip().lower()
		if response_type == "json":
			try:
				xhr.response_value = _py_to_js(self.rt, json.loads(body))
			except Exception:
				xhr.response_value = None
		elif response_type == "arraybuffer":
			xhr.response_value = JSArray(self.rt, list(body.encode("utf-8")))
		else:
			xhr.response_value = body
		xhr.set_ready_state(2)
		if self.closed or xhr._aborted:
			return
		xhr.set_ready_state(3)
		if self.closed or xhr._aborted:
			return
		xhr.set_ready_state(4)
		if self.closed or xhr._aborted:
			return
		xhr.fire("load")
		if self.closed or xhr._aborted:
			return
		xhr.fire("loadend")
		self._mark_dirty()

	def cancel_xhr(self, xhr):
		if xhr is None:
			return
		rid = getattr(xhr, "_request_id", None)
		if rid is not None and rid in self.pending_requests:
			self.pending_requests.pop(rid, None)
		xhr._request_id = None

	def complete_script(self, req_id, text, error=""):
		self._complete_script_request(req_id, text, error)

	# ---------- computed style ----------

	def _style_rules_list(self):
		if self._style_rules is None:
			rules = []
			for element in _iter_elements(self.document):
				if element.tag == "style":
					rules.extend(parse_stylesheet(element._text_content()))
			self._style_rules = rules
		return self._style_rules

	def computed_style(self, element):
		if not isinstance(element, DOMElement):
			return {}
		cached = self._style_cache.get(element)
		if cached is not None:
			return cached
		decl = {}
		matched = []
		try:
			rules = self._style_rules_list()
		except Exception:
			rules = []
		for order, (_selector_text, selectors, declarations) in enumerate(rules):
			try:
				if not matches_selector_list(element, selectors):
					continue
			except Exception:
				continue
			specificity = _selector_specificity(selectors, element)
			matched.append((specificity, order, declarations))
		matched.sort(key=lambda item: (item[0], item[1]))
		for _specificity, _order, declarations in matched:
			for prop, value in declarations.items():
				decl[prop] = value
		if "style" in element.attrs:
			for prop, value in parse_declarations(element.attrs.get("style", "")).items():
				decl[prop] = value
		result = {"display": _default_display(element.tag), "visibility": "visible"}
		for prop, value in decl.items():
			text = str(value or "").strip()
			low = text.lower()
			if low in ("inherit", "unset", "revert"):
				continue
			if low == "initial" and prop in result:
				result[prop] = {"visibility": "visible"}.get(prop, result[prop])
				continue
			result[str(prop).strip().lower()] = text
		if "hidden" in element.attrs:
			result["display"] = "none"
		self._style_cache[element] = result
		return result

	def _layout_hidden(self, element):
		node = element
		while isinstance(node, DOMElement):
			tag = node.tag
			if tag in _SKIP_TAGS or tag in ("option", "optgroup", "datalist", "template"):
				return True
			if "hidden" in node.attrs:
				return True
			style = self.computed_style(node)
			if str(style.get("display", "")).strip().lower() == "none":
				return True
			if str(style.get("visibility", "")).strip().lower() in ("hidden", "collapse"):
				return True
			node = node.parent
		return False

	# ---------- layout and browser sync ----------

	def _control_block_text(self, element, kind, label=""):
		tag = element.tag
		if kind == "button":
			if tag == "button":
				text = _collapse(element._text_content()) or str(element.attrs.get("value") or "").strip()
			else:
				text = str(element.attrs.get("value") or "").strip()
				input_type = element._input_type()
				if not text:
					text = "Submit" if input_type == "submit" else ("Reset" if input_type == "reset" else "Button")
			return "[" + (text or "Button") + "]"
		if kind == "checkbox":
			return "[" + ("x" if element.is_checked() else " ") + "]" + ((" " + label) if label else "")
		if kind == "radio":
			return "(" + ("o" if element.is_checked() else " ") + ")" + ((" " + label) if label else "")
		if kind == "select":
			value = element.get_value_text()
			if not value:
				options = element.get_options()
				if options:
					value = _collapse(options[0]._text_content())
			return "< " + (value or "(choose)") + " >"
		if kind == "textarea":
			value = element.get_value_text()
			return "[" + value.replace("\n", " ⏎ ") + "]"
		input_type = element._input_type() if tag == "input" else ""
		value = element.get_value_text()
		if input_type == "password":
			value = "*" * len(value)
		if not value:
			value = str(element.attrs.get("placeholder") or "")
		if input_type == "file":
			value = value or "No file chosen"
		return "[" + value + "]"

	def control_line_text(self, control):
		element = control.get("element")
		kind = control.get("kind")
		if not isinstance(element, DOMElement):
			return str(control.get("label") or "")
		base = self._control_block_text(element, kind, control.get("label") or "")
		focused = element is self.active_element
		if kind in ("input", "textarea") and focused:
			value = element.get_value_text()
			input_type = element._input_type() if element.tag == "input" else ""
			shown = ("*" * len(value)) if input_type == "password" else value
			if kind == "textarea":
				shown = shown.replace("\n", " ⏎ ")
			caret = self._caret_position(element)
			caret = max(0, min(len(shown), int(caret)))
			shown = shown[:caret] + "█" + shown[caret:]
			base = "[" + shown + "]"
		if focused:
			base = "▸ " + base
		return base

	def _compute_layout(self):
		blocks = []
		owners = []
		links = []
		controls = []
		body = self.document.get_body() or self.document
		buf = []
		buf_owner = [None]
		buf_container = [None]
		emitted_controls = set()
		max_blocks = 400

		def flush(kind):
			if not buf:
				return
			text = _collapse("".join(buf))
			del buf[:]
			owner = buf_owner[0] if buf_owner[0] is not None else buf_container[0]
			buf_owner[0] = None
			buf_container[0] = None
			if text and len(blocks) < max_blocks:
				blocks.append((kind, text, None))
				owners.append(owner)

		def add_text(data, parent, container):
			if not data:
				return
			if not buf:
				buf_container[0] = container
				buf_owner[0] = parent
			elif buf_owner[0] is not parent:
				buf_owner[0] = buf_container[0]
			buf.append(data)

		def emit_block(kind, text, payload, owner):
			if len(blocks) >= max_blocks:
				return False
			blocks.append((kind, text, payload))
			owners.append(owner)
			return True

		def emit_control(element, control_kind, block_kind, label=""):
			flush(block_kind)
			if len(blocks) >= max_blocks:
				return
			index = len(controls)
			control = {"kind": control_kind, "element": element, "label": label or ""}
			controls.append(control)
			text = self._control_block_text(element, control_kind, control["label"])
			blocks.append((control_kind, text, index))
			owners.append(element)

		def walk(node, kind, container):
			if isinstance(node, DOMComment):
				return
			if isinstance(node, DOMText):
				parent = node.parent if isinstance(node.parent, DOMElement) else container
				add_text(node.data, parent, container)
				return
			if not isinstance(node, DOMElement):
				return
			tag = node.tag
			if self._layout_hidden(node):
				return
			if node in emitted_controls:
				return
			if tag == "br":
				flush(kind)
				return
			if tag == "label":
				wrapped = [
					item for item in _iter_descendant_elements(node)
					if item.tag == "input" and item._input_type() in ("checkbox", "radio") and item not in emitted_controls
				]
				if wrapped:
					label_text = _collapse(node._text_content())
					for item in wrapped:
						emitted_controls.add(item)
						control_kind = "checkbox" if item._input_type() == "checkbox" else "radio"
						emit_control(item, control_kind, kind, label_text)
					flush(kind)
					return
				for child in node.children:
					walk(child, kind, container)
				return
			if tag == "a" and "href" in node.attrs:
				raw = str(node.attrs.get("href") or "").strip()
				label = _collapse(node._text_content())
				if not label:
					return
				flush(kind)
				if raw.startswith("#") or raw.lower().startswith(("javascript:", "mailto:", "tel:")):
					emit_block(kind, label, None, node)
					return
				href = _resolve_url(self.url, raw)
				if emit_block("link", label, href, node):
					links.append((label, href))
				return
			if tag == "button":
				emit_control(node, "button", kind)
				return
			if tag == "input":
				input_type = node._input_type()
				if input_type == "hidden":
					return
				if input_type in ("checkbox",):
					emit_control(node, "checkbox", kind)
				elif input_type in ("radio",):
					emit_control(node, "radio", kind)
				elif input_type in ("submit", "reset", "button", "image"):
					emit_control(node, "button", kind)
				else:
					emit_control(node, "input", kind)
				return
			if tag == "textarea":
				emit_control(node, "textarea", kind)
				return
			if tag == "select":
				emit_control(node, "select", kind)
				return
			if tag in _BLOCK_TAGS:
				flush(kind)
				if tag == "li":
					new_kind = "li"
				elif tag in ("h1", "h2", "h3"):
					new_kind = "h"
				elif tag in ("html", "body"):
					new_kind = kind
				elif tag in ("ul", "ol", "dl", "menu", "table", "tbody", "thead", "tfoot", "tr"):
					new_kind = "p"
				else:
					new_kind = "p"
				for child in node.children:
					walk(child, new_kind, node)
				flush(new_kind)
				return
			for child in node.children:
				walk(child, kind, container)

		for child in body.children:
			walk(child, "p", body)
		flush("p")
		if not blocks:
			blocks = [("p", "(This page has no readable text.)", None)]
			owners = [body]
		self.blocks = blocks
		self.block_owners = owners
		self.links = links
		self.controls = controls

	def sync_to_browser(self):
		if self.closed:
			return False
		if not self.dirty and getattr(self, "_layout_ready", False):
			return False
		ctx = self.rt.current_ctx()
		try:
			title = _collapse(to_string(ctx, self.document.get_own(ctx, "title")))
		except Exception:
			title = ""
		if not title:
			title = self.url
		self._compute_layout()
		self.title = title
		browser = self.browser
		if browser is not None and (getattr(browser, "session", None) is self or getattr(browser, "_session", None) is self):
			browser.title = title
			browser.blocks = list(self.blocks)
			browser.links = list(self.links)
			browser.controls = list(self.controls)
			browser.block_owners = list(self.block_owners)
			page = getattr(browser, "page", None)
			if isinstance(page, dict):
				page["title"] = title
				page["blocks"] = list(self.blocks)
				page["links"] = list(self.links)
				page["controls"] = list(self.controls)
				page["block_owners"] = list(self.block_owners)
			browser._lines_stale = True
		self.dirty = False
		self._layout_ready = True
		return True

	# ---------- mouse clicks on page lines ----------

	def _nearest_focusable(self, target):
		node = target
		if isinstance(node, DOMText):
			node = node.parent
		while isinstance(node, DOMElement):
			if node._is_focusable():
				return node
			node = node.parent
		if isinstance(target, DOMElement) and target.tag == "label":
			control = self._find_label_control(target)
			if control is not None and control._is_focusable():
				return control
		return None

	def mouse_activate(self, target, x=0, y=0):
		if self.closed:
			return False
		if target is None:
			target = self.document.get_body() or self.document
		if isinstance(target, DOMText) and isinstance(target.parent, DOMElement):
			target = target.parent
		if not isinstance(target, (DOMNode, JSObject)):
			target = self.document
		client_x = int(x) * 8
		client_y = max(0, int(y)) * 16

		def make_mouse(event_type):
			event = self.create_event("mouseevent", event_type)
			event.props.update({
				"bubbles": True, "cancelable": event_type != "mouseup", "composed": True,
				"button": 0, "buttons": 1 if event_type == "mousedown" else 0,
				"clientX": client_x, "clientY": client_y, "screenX": client_x, "screenY": client_y,
				"detail": 1 if event_type == "click" else 0, "view": self.rt.global_object,
			})
			return event

		down = make_mouse("mousedown")
		self.dispatch_event(target, down, trusted=True)
		if self.closed:
			return True
		if not down.props.get("defaultPrevented"):
			if isinstance(target, DOMElement) and target.tag == "label":
				control = self._find_label_control(target)
				if control is not None and not control.is_disabled():
					self.focus(control)
				else:
					focusable = self._nearest_focusable(target)
					if focusable is not None:
						self.focus(focusable)
					else:
						self.blur()
			else:
				focusable = self._nearest_focusable(target)
				if focusable is not None:
					self.focus(focusable)
				else:
					self.blur()
		if self.closed:
			return True
		up = make_mouse("mouseup")
		self.dispatch_event(target, up, trusted=True)
		if self.closed:
			return True
		click = make_mouse("click")
		self.dispatch_event(target, click, trusted=True)
		return True


# ---------------------------------------------------------------------------
# Module-level helpers used by the session
# ---------------------------------------------------------------------------

def _url_without_fragment(url):
	parts = _url_parts(url)
	return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, parts.query, ""))


def _clone_state_value(ctx, value, memo=None):
	if value is None or value is UNDEFINED or isinstance(value, (bool, int, float, str)):
		return value
	if memo is None:
		memo = {}
	identity = id(value)
	if identity in memo:
		return memo[identity]
	if isinstance(value, JSArray):
		clone = JSArray(ctx.runtime, [])
		memo[identity] = clone
		clone.items = [HOLE if item is HOLE else _clone_state_value(ctx, item, memo) for item in value.items]
		return clone
	if isinstance(value, JSObject):
		clone = JSObject(ctx.runtime.object_proto, "Object")
		memo[identity] = clone
		try:
			keys = ctx.runtime.own_keys(ctx, value)
		except Exception:
			keys = []
		for key in keys:
			try:
				item = ctx.runtime.get_prop(ctx, value, key)
			except Exception:
				continue
			clone.props[str(key)] = _clone_state_value(ctx, item, memo)
		return clone
	return value


def _selector_specificity(selectors, element):
	best = (0, 0, 0)
	for steps in selectors:
		try:
			if not match_complex(element, steps):
				continue
		except Exception:
			continue
		ids = 0
		classes = 0
		tags = 0
		for _combinator, comp in steps:
			ids += len(comp.get("ids", []))
			classes += len(comp.get("classes", [])) + len(comp.get("attrs", []))
			for entry in comp.get("pseudos", []):
				name = entry.get("name")
				if name == "where":
					continue
				if name in ("not", "is", "matches"):
					sub_ids, sub_classes, sub_tags = _selector_specificity(entry.get("selectors", []), element)
					ids += sub_ids
					classes += sub_classes
					tags += sub_tags
				elif name in ("before", "after", "first-line", "first-letter"):
					tags += 1
				else:
					classes += 1
			tag = comp.get("tag")
			if tag and tag != "*":
				tags += 1
		score = (ids, classes, tags)
		if score > best:
			best = score
	return best
