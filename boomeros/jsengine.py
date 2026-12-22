"""A compact, self-contained JavaScript interpreter for the BoomerOS Browser.

Values use Python primitives where practical (strings, booleans, ``None`` for
``null``) with dedicated objects for arrays, functions, errors, promises,
regular expressions and DOM wrappers.  The interpreter supports closures,
prototypes, classes, modern syntax and asynchronous browser callbacks while
enforcing a step/time budget so a broken page can never freeze the desktop.
"""

import datetime
import json
import math
import random
import re
import time
import urllib.parse

from .jsparser import JSSyntaxError, parse_script


class _Undefined:
	def __repr__(self):
		return "undefined"

	def __bool__(self):
		return False


class _Hole:
	def __repr__(self):
		return "<hole>"


UNDEFINED = _Undefined()
HOLE = _Hole()


class ThrowSignal(Exception):
	"""Carries a thrown JavaScript value through the interpreter."""

	def __init__(self, value):
		super().__init__("JavaScript exception")
		self.value = value


class ReturnSignal(Exception):
	def __init__(self, value):
		super().__init__("return")
		self.value = value


class BreakSignal(Exception):
	def __init__(self, label=None):
		super().__init__("break")
		self.label = label


class ContinueSignal(Exception):
	def __init__(self, label=None):
		super().__init__("continue")
		self.label = label


# ---------------------------------------------------------------------------
# Property keys, conversions and equality
# ---------------------------------------------------------------------------

def is_number(value):
	return isinstance(value, (int, float)) and not isinstance(value, bool)


def is_object(value):
	return isinstance(value, JSObject)


def is_callable(value):
	return isinstance(value, (JSFunction, JSNative))


def is_nullish(value):
	return value is UNDEFINED or value is None


def js_number_to_string(value):
	if isinstance(value, bool):
		return "true" if value else "false"
	if isinstance(value, int):
		return str(value)
	if math.isnan(value):
		return "NaN"
	if math.isinf(value):
		return "Infinity" if value > 0 else "-Infinity"
	if value == 0:
		return "0"
	if value == int(value) and abs(value) < 1e21:
		return str(int(value))
	text = repr(float(value))
	if "e" in text or "E" in text:
		mantissa, exponent = text.lower().split("e")
		if mantissa.endswith(".0"):
			mantissa = mantissa[:-2]
		sign = "+"
		if exponent.startswith(("+", "-")):
			sign = exponent[0]
			exponent = exponent[1:]
		exponent = exponent.lstrip("0") or "0"
		return mantissa + "e" + sign + exponent
	if text.endswith(".0"):
		text = text[:-2]
	return text


def to_boolean(value):
	if value is UNDEFINED or value is None or value is False:
		return False
	if is_number(value):
		return not (value == 0 or math.isnan(float(value)))
	if isinstance(value, str):
		return len(value) > 0
	return True


def to_primitive(ctx, value, hint="default"):
	if not isinstance(value, JSObject):
		return value
	if isinstance(value, JSArray):
		# Arrays use their join/toString method (which pages may override).
		method = ctx.runtime.get_prop(ctx, value, "toString")
		if is_callable(method):
			result = ctx.runtime.call(ctx, method, value, [])
			if not isinstance(result, JSObject):
				return result
		return ",".join("" if item is None or item is UNDEFINED or item is HOLE else to_string(ctx, item) for item in value.items)
	if isinstance(value, JSFunction):
		return "function %s() { [native code] }" % (value.name or "")
	if isinstance(value, JSNative):
		return "function %s() { [native code] }" % (value.name or "")
	if isinstance(value, JSRegExp):
		return "/%s/%s" % (value.pattern, value.flags)
	if isinstance(value, JSDate):
		return value.to_js_string()
	if isinstance(value, JSErrorObject):
		name = to_string(ctx, value.get_default(ctx, "name", "Error"))
		message = to_string(ctx, value.get_default(ctx, "message", ""))
		return (name + ": " + message) if message else name
	if isinstance(value, JSPrimitiveWrapper):
		return value.primitive
	order = ("toString", "valueOf") if hint == "string" else ("valueOf", "toString")
	for name in order:
		method = ctx.runtime.get_prop(ctx, value, name)
		if is_callable(method):
			result = ctx.runtime.call(ctx, method, value, [])
			if not isinstance(result, JSObject):
				return result
	raise ctx.runtime.error("TypeError", "Cannot convert object to primitive value")


def to_string(ctx, value):
	if value is UNDEFINED:
		return "undefined"
	if value is None:
		return "null"
	if value is True:
		return "true"
	if value is False:
		return "false"
	if isinstance(value, str):
		return value
	if is_number(value):
		return js_number_to_string(value)
	if isinstance(value, JSObject):
		return to_string(ctx, to_primitive(ctx, value, "string"))
	if value is HOLE:
		return ""
	return str(value)


def _parse_number_string(text):
	text = text.strip()
	if not text:
		return 0
	if text in ("Infinity", "+Infinity"):
		return float("inf")
	if text == "-Infinity":
		return float("-inf")
	sign = 1
	body = text
	if body[:1] in "+-":
		if body[0] == "-":
			sign = -1
		body = body[1:]
	low = body.lower()
	try:
		if low.startswith("0x"):
			return sign * int(body[2:], 16)
		if low.startswith("0b"):
			return sign * int(body[2:], 2)
		if low.startswith("0o"):
			return sign * int(body[2:], 8)
	except ValueError:
		return float("nan")
	if re.fullmatch(r"(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?", body, re.I):
		try:
			number = float(body)
			if number.is_integer() and abs(number) < 1e20 and "e" not in low and "." not in body:
				return sign * int(number)
			return sign * number
		except ValueError:
			return float("nan")
	return float("nan")


def to_number(ctx, value):
	if value is UNDEFINED:
		return float("nan")
	if value is None:
		return 0
	if value is True:
		return 1
	if value is False:
		return 0
	if is_number(value):
		return value
	if isinstance(value, str):
		return _parse_number_string(value)
	if isinstance(value, JSObject):
		return to_number(ctx, to_primitive(ctx, value, "number"))
	return float("nan")


def to_integer(ctx, value):
	number = to_number(ctx, value)
	if isinstance(number, float):
		if math.isnan(number) or number == 0:
			return 0
		if math.isinf(number):
			return number
	return int(number) if float(number) >= 0 else int(math.ceil(number))


def to_int32(ctx, value):
	number = to_number(ctx, value)
	try:
		if isinstance(number, float) and (math.isnan(number) or math.isinf(number)):
			return 0
		num = int(number) & 0xFFFFFFFF
	except (ValueError, OverflowError):
		return 0
	return num - 0x100000000 if num >= 0x80000000 else num


def to_uint32(ctx, value):
	return to_int32(ctx, value) & 0xFFFFFFFF


def to_key(ctx, key):
	if isinstance(key, str):
		return key
	if key is UNDEFINED:
		return "undefined"
	if key is None:
		return "null"
	if key is True:
		return "true"
	if key is False:
		return "false"
	if is_number(key):
		return js_number_to_string(key)
	if isinstance(key, JSObject):
		return to_string(ctx, key)
	return str(key)


def array_index(key):
	if not isinstance(key, str) or not key:
		return None
	if key == "0":
		return 0
	if key[0] == "0" or not key.isdigit():
		return None
	try:
		number = int(key)
	except ValueError:
		return None
	return number if 0 <= number < 0xFFFFFFFF else None


def strict_equal(a, b):
	if a is UNDEFINED or b is UNDEFINED:
		return a is b
	if a is None or b is None:
		return a is b
	if isinstance(a, bool) or isinstance(b, bool):
		return isinstance(a, bool) and isinstance(b, bool) and a == b
	if is_number(a) and is_number(b):
		if math.isnan(float(a)) or math.isnan(float(b)):
			return False
		return float(a) == float(b)
	if isinstance(a, str) and isinstance(b, str):
		return a == b
	if isinstance(a, (JSObject, JSFunction, JSNative)):
		return a is b
	return False


def abstract_equal(ctx, a, b):
	if (a is None and b is UNDEFINED) or (a is UNDEFINED and b is None):
		return True
	if strict_equal(a, b):
		return True
	if is_number(a) and isinstance(b, str):
		return abstract_equal(ctx, a, to_number(ctx, b))
	if isinstance(a, str) and is_number(b):
		return abstract_equal(ctx, to_number(ctx, a), b)
	if isinstance(a, bool):
		return abstract_equal(ctx, to_number(ctx, a), b)
	if isinstance(b, bool):
		return abstract_equal(ctx, a, to_number(ctx, b))
	if isinstance(a, JSObject) and not isinstance(b, JSObject) and b is not None and b is not UNDEFINED:
		return abstract_equal(ctx, to_primitive(ctx, a, "default"), b)
	if isinstance(b, JSObject) and not isinstance(a, JSObject) and a is not None and a is not UNDEFINED:
		return abstract_equal(ctx, a, to_primitive(ctx, b, "default"))
	return False


def typeof_value(value):
	if value is UNDEFINED:
		return "undefined"
	if value is None:
		return "object"
	if isinstance(value, bool):
		return "boolean"
	if is_number(value):
		return "number"
	if isinstance(value, str):
		return "string"
	if is_callable(value):
		return "function"
	return "object"


# ---------------------------------------------------------------------------
# JavaScript objects
# ---------------------------------------------------------------------------

class JSObject:
	class_name = "Object"

	def __init__(self, proto=None, class_name=None):
		self.props = {}
		self.getters = {}
		self.setters = {}
		self.nonwritable = set()
		self.proto = proto
		if class_name:
			self.class_name = class_name

	def get_own(self, ctx, key):
		if key in self.getters:
			return ctx.runtime.call(ctx, self.getters[key], self, [])
		if key in self.props:
			return self.props[key]
		raise KeyError(key)

	def has_own(self, key):
		return key in self.props or key in self.getters

	def set_own(self, ctx, key, value):
		if key in self.setters:
			ctx.runtime.call(ctx, self.setters[key], self, [value])
			return
		if key in self.getters:
			return
		if key in self.nonwritable:
			return
		self.props[key] = value

	def delete_own(self, key):
		if key in self.nonwritable:
			return False
		self.props.pop(key, None)
		self.getters.pop(key, None)
		self.setters.pop(key, None)
		return True

	def own_keys(self):
		keys = list(self.props.keys())
		for key in self.getters:
			if key not in self.props and key not in keys:
				keys.append(key)
		return keys

	def get_default(self, ctx, key, default=UNDEFINED):
		return ctx.runtime.get_prop(ctx, self, key)

	def __repr__(self):
		return "<JSObject %s>" % self.class_name


class JSArray(JSObject):
	class_name = "Array"

	def __init__(self, runtime, items=None):
		super().__init__(runtime.array_proto if runtime else None, "Array")
		self.items = list(items or [])

	def get_own(self, ctx, key):
		if key == "length":
			return len(self.items)
		idx = array_index(key)
		if idx is not None:
			if idx < len(self.items):
				value = self.items[idx]
				if value is HOLE:
					raise KeyError(key)
				return value
			raise KeyError(key)
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key == "length":
			return True
		idx = array_index(key)
		if idx is not None:
			return idx < len(self.items) and self.items[idx] is not HOLE
		return super().has_own(key)

	def set_own(self, ctx, key, value):
		if key == "length":
			length = max(0, int(to_number(ctx, value))) if not (isinstance(to_number(ctx, value), float) and math.isnan(float(to_number(ctx, value)))) else 0
			if length < len(self.items):
				del self.items[length:]
			else:
				self.items.extend([HOLE] * (length - len(self.items)))
			return
		idx = array_index(key)
		if idx is not None:
			if idx >= len(self.items):
				self.items.extend([HOLE] * (idx + 1 - len(self.items)))
			self.items[idx] = value
			return
		super().set_own(ctx, key, value)

	def delete_own(self, key):
		idx = array_index(key)
		if idx is not None:
			if idx < len(self.items):
				self.items[idx] = HOLE
			return True
		return super().delete_own(key)

	def own_keys(self):
		keys = [str(i) for i, value in enumerate(self.items) if value is not HOLE]
		for key in self.props:
			if key not in keys:
				keys.append(key)
		return keys

	def values(self):
		return [UNDEFINED if value is HOLE else value for value in self.items]


class JSPrimitiveWrapper(JSObject):
	def __init__(self, runtime, proto, primitive, class_name="Object"):
		super().__init__(proto, class_name)
		self.primitive = primitive

	def get_own(self, ctx, key):
		if isinstance(self.primitive, str):
			if key == "length":
				return len(self.primitive)
			idx = array_index(key)
			if idx is not None and idx < len(self.primitive):
				return self.primitive[idx]
		return super().get_own(ctx, key)


class JSFunction(JSObject):
	class_name = "Function"

	def __init__(self, runtime, name, params, body, closure, flags=None, is_class=False,
			lexical_this=UNDEFINED, home_object=None, superclass=None, source="", fields=None):
		super().__init__(runtime.function_proto if runtime else None, "Function")
		self.runtime = runtime
		self.name = name or ""
		self.params = params or []
		self.body = body
		self.closure = closure
		self.flags = dict(flags or {})
		self.is_arrow = bool(self.flags.get("arrow"))
		self.is_async = bool(self.flags.get("async"))
		self.is_class = is_class
		self.lexical_this = lexical_this
		self.home_object = home_object
		self.superclass = superclass
		self.source = source
		self.fields = fields or []
		self._prototype_object = None
		self._hoisted = False

	def get_own(self, ctx, key):
		if key == "name":
			return self.name
		if key == "length":
			length = 0
			for kind, _pattern in self.params:
				if kind == "rest":
					break
				length += 1
			if self.params and self.params[-1][0] == "param" and self.params[-1][1][0] == "assign_pat":
				length = max(0, length - 1)
			return length
		if key == "prototype" and not self.is_arrow and not self.is_async:
			if self._prototype_object is None:
				proto = JSObject(ctx.runtime.object_proto, "Object")
				proto.props["constructor"] = self
				self._prototype_object = proto
			return self._prototype_object
		if key == "prototype":
			return UNDEFINED
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key in ("name", "length", "prototype"):
			return self.get_own(None, key) is not UNDEFINED if key == "prototype" else True
		return super().has_own(key)

	def set_own(self, ctx, key, value):
		if key == "prototype":
			if isinstance(value, JSObject):
				self._prototype_object = value
			return
		if key in ("name", "length"):
			return
		super().set_own(ctx, key, value)


class JSNative(JSObject):
	class_name = "Function"

	def __init__(self, runtime, name, call_fn, length=0, construct_fn=None, has_construct=None):
		super().__init__(runtime.function_proto if runtime else None, "Function")
		self.runtime = runtime
		self.name = name or ""
		self.call_fn = call_fn
		self.construct_fn = construct_fn
		self.length = length
		self.can_construct = (construct_fn is not None) if has_construct is None else bool(has_construct)

	def get_own(self, ctx, key):
		if key == "name":
			return self.name
		if key == "length":
			return self.length
		return super().get_own(ctx, key)

	def has_own(self, key):
		if key in ("name", "length"):
			return True
		return super().has_own(key)


class JSRegExp(JSObject):
	def __init__(self, runtime, pattern, flags=""):
		super().__init__(runtime.regexp_proto, "RegExp")
		self.pattern = pattern
		self.flags = "".join(ch for ch in "dgimsuvy" if ch in (flags or ""))
		self.global_flag = "g" in self.flags
		self.ignore_case = "i" in self.flags
		self.multiline = "m" in self.flags
		self.dot_all = "s" in self.flags
		self.unicode = "u" in self.flags or "v" in self.flags
		self.sticky = "y" in self.flags
		self.last_index = 0
		self.compiled = self._compile()

	def _compile(self):
		pattern = self.pattern
		# Translate the most common JavaScript-only regex escapes.
		pattern = re.sub(r"\\k<([A-Za-z_$][\w$]*)>", r"(?P=\1)", pattern)
		pattern = re.sub(r"\(\?<([A-Za-z_$][\w$]*)>", r"(?P<\1>", pattern)
		flags = 0
		if self.ignore_case:
			flags |= re.I
		if self.multiline:
			flags |= re.M
		if self.dot_all:
			flags |= re.S
		try:
			return re.compile(pattern, flags)
		except re.error as error:
			raise ValueError("Invalid regular expression: %s" % error)

	def get_own(self, ctx, key):
		if key == "source":
			return self.pattern or "(?:)"
		if key == "flags":
			return self.flags
		if key == "global":
			return self.global_flag
		if key == "ignoreCase":
			return self.ignore_case
		if key == "multiline":
			return self.multiline
		if key == "dotAll":
			return self.dot_all
		if key == "unicode":
			return self.unicode
		if key == "sticky":
			return self.sticky
		if key == "lastIndex":
			return self.last_index
		return super().get_own(ctx, key)

	def has_own(self, key):
		return key in ("source", "flags", "global", "ignoreCase", "multiline", "dotAll", "unicode", "sticky", "lastIndex") or super().has_own(key)

	def set_own(self, ctx, key, value):
		if key == "lastIndex":
			try:
				self.last_index = max(0, int(to_number(ctx, value)))
			except Exception:
				self.last_index = 0
			return
		super().set_own(ctx, key, value)

	def exec_match(self, text):
		text = str(text)
		start = self.last_index if (self.global_flag or self.sticky) else 0
		if start > len(text):
			if self.global_flag or self.sticky:
				self.last_index = 0
			return None
		match = self.compiled.search(text, start)
		if match is None:
			if self.global_flag or self.sticky:
				self.last_index = 0
			return None
		if self.sticky and match.start() != start:
			self.last_index = 0
			return None
		if self.global_flag or self.sticky:
			self.last_index = match.end()
		return match


class JSErrorObject(JSObject):
	def __init__(self, runtime, name="Error", message="", stack=""):
		super().__init__(runtime.error_proto if runtime else None, "Error")
		self.props["name"] = name
		self.props["message"] = str(message)
		if stack:
			self.props["stack"] = stack

	def __str__(self):
		name = str(self.props.get("name", "Error"))
		message = str(self.props.get("message", ""))
		return (name + ": " + message) if message else name


class JSMap(JSObject):
	class_name = "Map"

	def __init__(self, runtime):
		super().__init__(runtime.map_proto, "Map")
		self.entries = []  # list of [key, value], SameValueZero

	def find_index(self, key):
		for idx, (k, _v) in enumerate(self.entries):
			if strict_equal(k, key) or (is_number(k) and is_number(key) and math.isnan(float(k)) and math.isnan(float(key))):
				return idx
		return None

	def set(self, key, value):
		idx = self.find_index(key)
		if idx is None:
			self.entries.append([key, value])
		else:
			self.entries[idx][1] = value
		return self

	def get(self, key, default=UNDEFINED):
		idx = self.find_index(key)
		return self.entries[idx][1] if idx is not None else default

	def has(self, key):
		return self.find_index(key) is not None

	def delete(self, key):
		idx = self.find_index(key)
		if idx is None:
			return False
		del self.entries[idx]
		return True

	def clear(self):
		self.entries = []

	@property
	def size(self):
		return len(self.entries)

	def get_own(self, ctx, key):
		if key == "size":
			return len(self.entries)
		return super().get_own(ctx, key)

	def has_own(self, key):
		return key == "size" or super().has_own(key)


class JSSet(JSObject):
	class_name = "Set"

	def __init__(self, runtime):
		super().__init__(runtime.set_proto, "Set")
		self.map = JSMap(runtime)

	def add(self, value):
		self.map.set(value, value)
		return self

	def has(self, value):
		return self.map.has(value)

	def delete(self, value):
		return self.map.delete(value)

	def clear(self):
		self.map.clear()

	@property
	def values(self):
		return [k for k, _v in self.map.entries]

	@property
	def size(self):
		return len(self.map.entries)

	def get_own(self, ctx, key):
		if key == "size":
			return len(self.map.entries)
		return super().get_own(ctx, key)

	def has_own(self, key):
		return key == "size" or super().has_own(key)


class JSDate(JSObject):
	def __init__(self, runtime, milliseconds=None):
		super().__init__(runtime.date_proto, "Date")
		if milliseconds is None:
			milliseconds = time.time() * 1000.0
		self.ms = float(milliseconds)

	def to_datetime(self, utc=False):
		if math.isnan(self.ms) or math.isinf(self.ms):
			return None
		try:
			if utc:
				return datetime.datetime.fromtimestamp(self.ms / 1000.0, tz=datetime.timezone.utc)
			return datetime.datetime.fromtimestamp(self.ms / 1000.0)
		except (OverflowError, OSError, ValueError):
			return None

	def to_js_string(self):
		dt = self.to_datetime(False)
		if dt is None:
			return "Invalid Date"
		try:
			text = dt.strftime("%a %b %d %Y %H:%M:%S GMT%z")
			if len(text) > 3 and text[-5] in "+-":
				text = text[:-2] + ":" + text[-2:]
			# JavaScript's day is always two digits.
			parts = text.split(" ")
			if len(parts) > 2 and len(parts[2]) == 1:
				parts[2] = "0" + parts[2]
			return " ".join(parts)
		except ValueError:
			return "Invalid Date"

	def to_iso_string(self):
		dt = self.to_datetime(True)
		if dt is None:
			raise ValueError("Invalid time value")
		return dt.strftime("%Y-%m-%dT%H:%M:%S.") + ("%03dZ" % int(dt.microsecond / 1000))

	def timestamp(self):
		return self.ms if not (math.isnan(self.ms) or math.isinf(self.ms)) else float("nan")


class JSPromise(JSObject):
	class_name = "Promise"

	def __init__(self, runtime):
		super().__init__(runtime.promise_proto if runtime else None, "Promise")
		self._runtime_ref = runtime
		self.state = "pending"
		self.value = UNDEFINED
		self.handlers = []

	def resolve(self, value):
		if self.state != "pending":
			return
		if value is self:
			self.reject(self._runtime_ref.make_error("TypeError", "Chaining cycle detected for promise"))
			return
		if isinstance(value, JSPromise):
			value.then_internal(self.resolve, self.reject)
			return
		if isinstance(value, JSObject):
			runtime = self._runtime_ref
			try:
				ctx = runtime.current_ctx()
				then = runtime.get_prop(ctx, value, "then")
			except ThrowSignal:
				self.reject(runtime.last_thrown)
				return
			if is_callable(then):
				runtime.adopt_thenable(self, value, then)
				return
		self.state = "fulfilled"
		self.value = value
		self._flush()

	def reject(self, reason):
		if self.state != "pending":
			return
		self.state = "rejected"
		self.value = reason
		self._flush()

	def _flush(self):
		handlers = self.handlers
		self.handlers = []
		for handler in handlers:
			self._runtime_ref._queue_promise_job(self, handler)

	def then_internal(self, on_fulfilled, on_rejected):
		handler = (on_fulfilled, on_rejected)
		if self.state == "pending":
			self.handlers.append(handler)
		else:
			self._runtime_ref._queue_promise_job(self, handler)

	def run_reaction(self, on_fulfilled, on_rejected):
		if self.state == "fulfilled":
			if on_fulfilled is not None:
				on_fulfilled(self.value)
		else:
			if on_rejected is not None:
				on_rejected(self.value)


class JSPrimitiveError(Exception):
	pass


# ---------------------------------------------------------------------------
# Environments and execution context
# ---------------------------------------------------------------------------

class Binding:
	__slots__ = ("value", "kind", "initialized")

	def __init__(self, value=UNDEFINED, kind="let", initialized=True):
		self.value = value
		self.kind = kind
		self.initialized = initialized


class Environment:
	def __init__(self, runtime=None, parent=None, global_object=None, is_function=False):
		self.runtime = runtime
		self.parent = parent
		self.bindings = {}
		self.global_object = global_object
		self.is_function = is_function
		self.with_object = None

	def declare(self, name, value=UNDEFINED, kind="let", initialized=True):
		if self.global_object is not None and kind in ("var", "function"):
			self.global_object.set_own(self.runtime.current_ctx(), name, value)
			return
		if name in self.bindings and kind == "var":
			existing = self.bindings[name]
			existing.value = value
			existing.initialized = True
			return
		self.bindings[name] = Binding(value, kind, initialized)

	def initialize(self, name, value):
		binding = self.bindings.get(name)
		if binding is None:
			self.bindings[name] = Binding(value, "let", True)
		else:
			binding.value = value
			binding.initialized = True

	def find(self, name):
		env = self
		while env is not None:
			if name in env.bindings:
				return env
			env = env.parent
		return None

	def has(self, name, ctx):
		env = self
		while env is not None:
			if env.with_object is not None and ctx.runtime.has_prop(ctx, env.with_object, name):
				return True
			if name in env.bindings:
				return True
			env = env.parent
		root = self
		while root.parent is not None:
			root = root.parent
		if root.global_object is not None and ctx.runtime.has_prop(ctx, root.global_object, name):
			return True
		return False

	def get(self, name, ctx):
		env = self
		while env is not None:
			if env.with_object is not None and ctx.runtime.has_prop(ctx, env.with_object, name):
				return ctx.runtime.get_prop(ctx, env.with_object, name)
			binding = env.bindings.get(name)
			if binding is not None:
				if not binding.initialized:
					raise ctx.runtime.throw_error("ReferenceError", "Cannot access '%s' before initialization" % name)
				return binding.value
			env = env.parent
		root = self
		while root.parent is not None:
			root = root.parent
		if root.global_object is not None:
			if ctx.runtime.has_prop(ctx, root.global_object, name):
				return ctx.runtime.get_prop(ctx, root.global_object, name)
		raise ctx.runtime.throw_error("ReferenceError", "%s is not defined" % name)

	def set(self, name, value, ctx):
		env = self
		while env is not None:
			if env.with_object is not None and ctx.runtime.has_prop(ctx, env.with_object, name):
				ctx.runtime.set_prop(ctx, env.with_object, name, value)
				return value
			binding = env.bindings.get(name)
			if binding is not None:
				if not binding.initialized:
					raise ctx.runtime.throw_error("ReferenceError", "Cannot access '%s' before initialization" % name)
				if binding.kind == "const":
					raise ctx.runtime.throw_error("TypeError", "Assignment to constant variable.")
				binding.value = value
				return value
			env = env.parent
		root = self
		while root.parent is not None:
			root = root.parent
		if root.global_object is not None:
			ctx.runtime.set_prop(ctx, root.global_object, name, value)
			return value
		raise ctx.runtime.throw_error("ReferenceError", "%s is not defined" % name)

	def root(self):
		env = self
		while env.parent is not None:
			env = env.parent
		return env


class Context:
	def __init__(self, runtime, env=None, this=UNDEFINED, strict=False, filename="<script>"):
		self.runtime = runtime
		self.env = env if env is not None else (runtime.global_env if runtime else None)
		self.this = this
		self.strict = strict
		self.filename = filename
		self.function = None

	def step(self):
		self.runtime.tick_step()

	def child(self, env=None, this=None, strict=None):
		new = Context(self.runtime, self.env if env is None else env,
			self.this if this is None else this,
			self.strict if strict is None else strict, self.filename)
		new.function = self.function
		return new


class JSBudgetError(Exception):
	"""Raised when a script exceeds its step or time budget (not catchable by JS)."""


LOOP_KINDS = ("while", "do", "for", "forin", "forof")


class Runtime:
	def __init__(self, host=None, max_steps=2_000_000, timeout=4.0, filename="<script>"):
		self.host = host
		self.max_steps = max_steps
		self.timeout = timeout
		self.steps = 0
		self.deadline = None
		self._budget_tripped = False
		self._ctx_stack = []
		self.last_thrown = UNDEFINED
		self.console_output = []
		self.errors = []
		self.filename = filename

		# Prototypes are created before any JSArray/JSFunction construction.
		self.object_proto = JSObject(None, "Object")
		self.function_proto = JSObject(self.object_proto, "Function")
		self.array_proto = JSObject(self.object_proto, "Array")
		self.string_proto = JSObject(self.object_proto, "String")
		self.number_proto = JSObject(self.object_proto, "Number")
		self.boolean_proto = JSObject(self.object_proto, "Boolean")
		self.promise_proto = JSObject(self.object_proto, "Promise")
		self.map_proto = JSObject(self.object_proto, "Map")
		self.set_proto = JSObject(self.object_proto, "Set")
		self.date_proto = JSObject(self.object_proto, "Date")
		self.regexp_proto = JSObject(self.object_proto, "RegExp")
		self.error_proto = JSObject(self.object_proto, "Error")
		self.symbol_counter = 0

		self.global_object = JSObject(self.object_proto, "global")
		self.global_env = Environment(self, None, self.global_object, is_function=False)
		self._default_ctx = Context(self, self.global_env, this=self.global_object, filename=filename)

		from collections import deque
		import heapq
		self.microtasks = deque()
		self.timers = []
		self.timers_by_id = {}
		self._timer_seq = 0
		self._next_timer_id = 1
		self._heapq = heapq

		_install_builtins(self)

	# ------------------------------------------------------------------
	# Task budget and context stack
	# ------------------------------------------------------------------

	def begin_task(self):
		self.steps = 0
		self.deadline = time.monotonic() + self.timeout

	def tick_step(self, count=1):
		self.steps += count
		if self.steps > self.max_steps or (self.deadline is not None and time.monotonic() > self.deadline):
			raise JSBudgetError("Script execution timed out")

	def current_ctx(self):
		return self._ctx_stack[-1] if self._ctx_stack else self._default_ctx

	def _push_ctx(self, ctx):
		self._ctx_stack.append(ctx)

	def _pop_ctx(self):
		if self._ctx_stack:
			self._ctx_stack.pop()

	# ------------------------------------------------------------------
	# Errors and helpers
	# ------------------------------------------------------------------

	def make_error(self, name, message="", stack=""):
		error = JSErrorObject(self, name or "Error", message, stack)
		global_obj = getattr(self, "global_object", None)
		if isinstance(global_obj, JSObject):
			ctor = global_obj.props.get(name or "Error")
			if isinstance(ctor, JSObject):
				proto = ctor.props.get("prototype")
				if isinstance(proto, JSObject):
					error.proto = proto
		return error

	def error(self, name, message=""):
		return ThrowSignal(self.make_error(name, message))

	def throw_error(self, name, message=""):
		return ThrowSignal(self.make_error(name, message))

	def _report_uncaught(self, value):
		ctx = self.current_ctx()
		text = self.format_error(ctx, value)
		self.errors.append(text)
		if len(self.errors) > 50:
			del self.errors[:-50]
		handler = getattr(self.host, "js_error", None) or getattr(self.host, "report_error", None)
		if callable(handler):
			try:
				handler(text)
			except Exception:
				pass

	def _record_budget(self, err):
		message = str(err) or "Script execution timed out"
		text = "Error: " + message
		self.errors.append(text)
		if len(self.errors) > 50:
			del self.errors[:-50]
		handler = getattr(self.host, "js_error", None) or getattr(self.host, "report_error", None)
		if callable(handler):
			try:
				handler(text)
			except Exception:
				pass

	def format_error(self, ctx, value):
		if isinstance(value, JSErrorObject):
			name = to_string(ctx, self.get_prop(ctx, value, "name"))
			message = to_string(ctx, self.get_prop(ctx, value, "message"))
			return (name + ": " + message) if message else name
		if isinstance(value, ThrowSignal):
			return self.format_error(ctx, value.value)
		try:
			return to_string(ctx, value)
		except Exception:
			return str(value)

	def _console_write(self, level, args):
		ctx = self.current_ctx()
		pieces = [self.inspect(ctx, arg) for arg in args]
		text = " ".join(pieces)
		self.console_output.append((level, text))
		if len(self.console_output) > 200:
			del self.console_output[:-200]
		handler = getattr(self.host, "console", None)
		if callable(handler):
			try:
				handler(level, text)
			except Exception:
				pass

	def inspect(self, ctx, value, depth=0, seen=None):
		if value is UNDEFINED:
			return "undefined"
		if value is None:
			return "null"
		if value is True:
			return "true"
		if value is False:
			return "false"
		if isinstance(value, str):
			return value if depth == 0 else "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
		if is_number(value):
			return js_number_to_string(value)
		if isinstance(value, JSErrorObject):
			return str(value)
		if isinstance(value, (JSFunction, JSNative)):
			return "[Function %s]" % (value.name or "anonymous")
		if seen is None:
			seen = set()
		if isinstance(value, JSObject):
			oid = id(value)
			if oid in seen:
				return "[Circular]"
			if depth > 4:
				return "[Object]"
			seen = seen | {oid}
			cls = getattr(value, "class_name", "Object")
			if isinstance(value, JSArray):
				return "[" + ", ".join(self.inspect(ctx, item, depth + 1, seen) for item in value.values()) + "]"
			if cls == "Map":
				return "Map(%d)" % value.size
			if cls == "Set":
				return "Set(%d)" % value.size
			if cls == "RegExp":
				return "/%s/%s" % (value.pattern, value.flags)
			if cls == "Date":
				return value.to_js_string()
			if cls == "String":
				return "'" + str(value.primitive) + "'"
			if cls in ("Number", "Boolean"):
				return to_string(ctx, value.primitive)
			keys = value.own_keys()
			parts = []
			for key in keys[:30]:
				if key in ("constructor",):
					continue
				try:
					item = self.get_prop(ctx, value, key)
				except ThrowSignal:
					item = UNDEFINED
				parts.append("%s: %s" % (key, self.inspect(ctx, item, depth + 1, seen)))
			if parts:
				return "{" + ", ".join(parts) + "}"
			return "[object %s]" % cls
		return str(value)

	# ------------------------------------------------------------------
	# Property operations
	# ------------------------------------------------------------------

	def _primitive_proto(self, value):
		if isinstance(value, str):
			return self.string_proto
		if isinstance(value, bool):
			return self.boolean_proto
		if is_number(value):
			return self.number_proto
		return None

	def _primitive_own(self, value, key):
		if isinstance(value, str):
			if key == "length":
				return True, len(value)
			idx = array_index(key)
			if idx is not None and idx < len(value):
				return True, value[idx]
		return False, UNDEFINED

	def get_prop(self, ctx, obj, key):
		if ctx is None:
			ctx = self.current_ctx()
		key = to_key(ctx, key)
		if obj is UNDEFINED or obj is None:
			raise self.error("TypeError", "Cannot read properties of %s (reading '%s')" % (to_string(ctx, obj), key))
		if not isinstance(obj, JSObject):
			proto = self._primitive_proto(obj)
			if proto is None:
				raise self.error("TypeError", "Cannot read properties of %s (reading '%s')" % (to_string(ctx, obj), key))
			found, value = self._primitive_own(obj, key)
			if found:
				return value
			holder = proto
			while holder is not None:
				if key in holder.getters:
					return self.call(ctx, holder.getters[key], obj, [])
				if type(holder).get_own is JSObject.get_own:
					if key in holder.props:
						return holder.props[key]
					if key in holder.getters:
						return self.call(ctx, holder.getters[key], obj, [])
				else:
					try:
						return holder.get_own(ctx, key)
					except KeyError:
						pass
				holder = holder.proto
			return UNDEFINED
		holder = obj
		while holder is not None:
			if isinstance(holder, JSObject):
				if key in holder.getters:
					return self.call(ctx, holder.getters[key], obj, [])
				if type(holder).get_own is JSObject.get_own:
					if key in holder.props:
						return holder.props[key]
					if key in holder.getters:
						return self.call(ctx, holder.getters[key], obj, [])
				else:
					try:
						return holder.get_own(ctx, key)
					except KeyError:
						pass
				holder = holder.proto
			else:
				break
		return UNDEFINED

	def set_prop(self, ctx, obj, key, value):
		if ctx is None:
			ctx = self.current_ctx()
		key = to_key(ctx, key)
		if obj is UNDEFINED or obj is None:
			raise self.error("TypeError", "Cannot set properties of %s (setting '%s')" % (to_string(ctx, obj), key))
		if isinstance(obj, JSObject):
			# Find inherited setter first.
			holder = obj
			while holder is not None:
				if isinstance(holder, JSObject):
					if key in holder.setters:
						self.call(ctx, holder.setters[key], obj, [value])
						return value
					if key in holder.getters and key not in holder.setters:
						# Getter without setter blocks assignment in strict mode; ignore here.
						if type(holder).get_own is JSObject.get_own and key not in holder.props:
							return value
					holder = holder.proto
				else:
					break
			obj.set_own(ctx, key, value)
			return value
		# Assignment to a property of a primitive is ignored.
		return value

	def has_prop(self, ctx, obj, key):
		if ctx is None:
			ctx = self.current_ctx()
		key = to_key(ctx, key)
		if obj is UNDEFINED or obj is None:
			return False
		if not isinstance(obj, JSObject):
			if self._primitive_proto(obj) is None:
				return False
			found, _ = self._primitive_own(obj, key)
			if found:
				return True
			holder = self._primitive_proto(obj)
			while holder is not None:
				if isinstance(holder, JSObject) and (holder.has_own(key) or key in holder.getters or key in holder.setters):
					return True
				holder = holder.proto
			return False
		holder = obj
		while holder is not None:
			if isinstance(holder, JSObject):
				try:
					if holder.has_own(key):
						return True
				except Exception:
					pass
				if key in holder.getters or key in holder.setters:
					return True
				holder = holder.proto
			else:
				break
		return False

	def delete_prop(self, ctx, obj, key):
		if ctx is None:
			ctx = self.current_ctx()
		key = to_key(ctx, key)
		if isinstance(obj, JSObject):
			return obj.delete_own(key)
		return True

	def own_keys(self, ctx, obj, include_non_enum=True):
		if ctx is None:
			ctx = self.current_ctx()
		if isinstance(obj, str):
			return ["%d" % i for i in range(len(obj))] + ["length"]
		if isinstance(obj, JSObject):
			return obj.own_keys()
		return []

	def enumerable_own_keys(self, obj):
		if isinstance(obj, str):
			return ["%d" % i for i in range(len(obj))]
		if isinstance(obj, JSObject):
			return obj.own_keys()
		return []

	def enumerable_keys(self, ctx, obj):
		if obj is UNDEFINED or obj is None:
			return []
		if isinstance(obj, str):
			return ["%d" % i for i in range(len(obj))]
		if not isinstance(obj, JSObject):
			return []
		keys = []
		seen = set()
		# Built-in prototype methods are non-enumerable; expose own
		# enumerable properties (for..in over page objects in practice).
		for key in obj.own_keys():
			if key not in seen:
				seen.add(key)
				keys.append(key)
		return keys

	def get_default(self, ctx, obj, key, default=UNDEFINED):
		value = self.get_prop(ctx, obj, key)
		return default if value is UNDEFINED else value

	# ------------------------------------------------------------------
	# Calls and construction
	# ------------------------------------------------------------------

	def call(self, ctx, fn, this, args):
		if ctx is None:
			ctx = self.current_ctx()
		args = list(args or [])
		if isinstance(fn, JSNative):
			try:
				return fn.call_fn(ctx, this, args)
			except (ThrowSignal, ReturnSignal, BreakSignal, ContinueSignal, JSBudgetError):
				raise
			except Exception as exc:
				raise self.error("TypeError", str(exc) or exc.__class__.__name__)
		if isinstance(fn, JSFunction):
			try:
				return self._call_js(ctx, fn, this, args)
			except (ThrowSignal, ReturnSignal, BreakSignal, ContinueSignal, JSBudgetError):
				raise
			except Exception as exc:
				raise self.error("TypeError", str(exc) or exc.__class__.__name__)
		raise self.error("TypeError", "%s is not a function" % self.inspect(ctx, fn))

	def _drive_sync(self, gen):
		send = None
		started = False
		while True:
			try:
				if not started:
					started = True
					yielded = next(gen)
				else:
					yielded = gen.send(send)
			except StopIteration as stop:
				return stop.value
			if isinstance(yielded, tuple) and len(yielded) == 2 and yielded[0] == "await":
				# Await in a synchronous context simply passes the value through.
				send = yielded[1]
			else:
				send = UNDEFINED

	def _make_function_env(self, ctx, fn, this, args):
		env = Environment(self, fn.closure, None, is_function=True)
		env.bindings["arguments"] = Binding(JSArray(self, [UNDEFINED if a is HOLE else a for a in args]), "var", True)
		env.bindings["arguments"].value.props["callee"] = fn
		if fn.name and fn.flags.get("named_expr"):
			env.bindings[fn.name] = Binding(fn, "const", True)
		temp_ctx = Context(self, env, this, ctx.strict if ctx else False, ctx.filename if ctx else self.filename)
		temp_ctx.function = fn
		temp_ctx.arguments = list(args)
		index = 0
		for kind, pattern in fn.params:
			if kind == "rest":
				value = JSArray(self, list(args[index:]))
				yield from self._bind_pattern(temp_ctx, pattern, value, env, "param", True)
				break
			value = args[index] if index < len(args) else UNDEFINED
			index += 1
			yield from self._bind_pattern(temp_ctx, pattern, value, env, "param", True)
		return env

	def _prepare_call(self, ctx, fn, this, args):
		args = list(args)
		env = yield from self._make_function_env(ctx, fn, this, args)
		fn_ctx = Context(self, env, this, ctx.strict if ctx else False, ctx.filename if ctx else self.filename)
		fn_ctx.function = fn
		fn_ctx.arguments = list(args)
		return fn_ctx, self._run_function_body(fn_ctx, fn)

	def _run_function_body(self, ctx, fn):
		if fn.is_class and fn.fields:
			for key, init_node in fn.fields:
				if init_node is None:
					value = UNDEFINED
				else:
					value = yield from self._eval_expr(ctx, init_node)
				self.set_prop(ctx, ctx.this, key, value)
		if fn.body is None:
			if fn.is_class and fn.superclass is not None:
				yield from self._super_construct(ctx, getattr(ctx, "arguments", []))
			return ctx.this if fn.is_class else UNDEFINED
		self._prepare_scope(ctx, fn.body[1], ctx.env, False)
		result = UNDEFINED
		for stmt in fn.body[1]:
			result = yield from self._exec_stmt(ctx, stmt)
		return result

	def _call_js(self, ctx, fn, this, args):
		if fn.is_arrow:
			this = fn.lexical_this
		elif this is UNDEFINED or this is None:
			this = self.global_object
		if fn.is_class:
			raise self.error("TypeError", "Class constructor %s cannot be invoked without 'new'" % (fn.name or ""))
		if fn.is_async:
			return self._start_async(ctx, fn, this, args)
		prep = self._prepare_call(ctx, fn, this, args)
		fn_ctx, body = self._drive_sync(prep)
		self._push_ctx(fn_ctx)
		try:
			return self._drive_sync(body)
		except ReturnSignal as ret:
			return ret.value
		finally:
			self._pop_ctx()

	def _invoke_direct(self, ctx, fn, this, args):
		"""Generator that runs a JSFunction in the current generator chain."""
		args = list(args)
		fn_ctx, body = yield from self._prepare_call(ctx, fn, this, args)
		return (yield from body)

	def _start_async(self, ctx, fn, this, args):
		promise = JSPromise(self)
		state = {"promise": promise, "gen": None, "ctx": None, "first": True, "done": False}
		try:
			prep = self._prepare_call(ctx, fn, this, args)
			fn_ctx, body = self._drive_sync(prep)
			state["ctx"] = fn_ctx
			state["gen"] = body
		except ThrowSignal as thrown:
			promise.reject(thrown.value)
			state["done"] = True
			return promise
		except JSBudgetError as err:
			self._record_budget(err)
			promise.reject(self.make_error("Error", str(err)))
			state["done"] = True
			return promise
		self._async_step(state, initial=True)
		return promise

	def _async_step(self, state, initial=False, value=UNDEFINED, is_throw=False):
		if state["done"]:
			return
		gen = state["gen"]
		ctx = state["ctx"]
		promise = state["promise"]
		self._push_ctx(ctx)
		try:
			if initial:
				state["first"] = False
				yielded = next(gen)
			elif is_throw:
				yielded = gen.throw(ThrowSignal(value))
			else:
				yielded = gen.send(value)
			while True:
				if isinstance(yielded, tuple) and len(yielded) == 2 and yielded[0] == "await":
					awaited = self.promise_of(yielded[1])
					self._attach_async_await(state, awaited)
					return
				yielded = gen.send(UNDEFINED)
		except StopIteration as stop:
			state["done"] = True
			promise.resolve(stop.value)
		except ReturnSignal as ret:
			state["done"] = True
			promise.resolve(ret.value)
		except ThrowSignal as thrown:
			state["done"] = True
			promise.reject(thrown.value)
		except JSBudgetError as err:
			state["done"] = True
			self._record_budget(err)
			promise.reject(self.make_error("Error", str(err)))
		finally:
			self._pop_ctx()

	def _attach_async_await(self, state, awaited):
		def on_ok(value):
			self._async_step(state, initial=False, value=value, is_throw=False)

		def on_err(reason):
			self._async_step(state, initial=False, value=reason, is_throw=True)

		awaited.then_internal(on_ok, on_err)

	def _super_construct(self, ctx, args):
		fn = ctx.function
		parent = getattr(fn, "superclass", None) if fn is not None else None
		if parent is None:
			if fn is not None and fn.is_class and fn.name and fn.superclass is None and fn.body is not None:
				pass
			return ctx.this
		if isinstance(parent, JSFunction) and parent.is_class:
			yield from self._construct_class_gen(ctx, parent, ctx.this, args)
			return ctx.this
		if isinstance(parent, JSFunction):
			try:
				yield from self._invoke_direct(ctx, parent, ctx.this, args)
			except ReturnSignal:
				pass
			return ctx.this
		if isinstance(parent, JSNative):
			value = self.construct(ctx, parent, args)
			if isinstance(value, JSObject) and value is not ctx.this:
				# Copy properties onto the instance as a best effort.
				for key in value.own_keys():
					try:
						self.set_prop(ctx, ctx.this, key, self.get_prop(ctx, value, key))
					except ThrowSignal:
						pass
			return ctx.this
		raise self.error("TypeError", "Super constructor is not a constructor")

	def _construct_class_gen(self, ctx, cls, instance, args):
		try:
			yield from self._invoke_direct(ctx, cls, instance, args)
		except ReturnSignal as ret:
			if isinstance(ret.value, JSObject):
				return ret.value
			return instance
		return instance

	def construct(self, ctx, fn, args):
		if ctx is None:
			ctx = self.current_ctx()
		args = list(args or [])
		if isinstance(fn, JSNative):
			if not fn.can_construct:
				raise self.error("TypeError", "%s is not a constructor" % (fn.name or "value"))
			try:
				if fn.construct_fn is not None:
					return fn.construct_fn(ctx, args)
				result = fn.call_fn(ctx, UNDEFINED, args)
				return result
			except (ThrowSignal, ReturnSignal, BreakSignal, ContinueSignal, JSBudgetError):
				raise
			except Exception as exc:
				raise self.error("TypeError", str(exc) or exc.__class__.__name__)
		if not isinstance(fn, JSFunction):
			raise self.error("TypeError", "%s is not a constructor" % self.inspect(ctx, fn))
		if fn.is_arrow or fn.is_async:
			raise self.error("TypeError", "%s is not a constructor" % (fn.name or "value"))
		proto = self.get_prop(ctx, fn, "prototype")
		if not isinstance(proto, JSObject):
			proto = self.object_proto
		instance = JSObject(proto)
		if fn.is_class:
			return self._drive_sync(self._construct_class_gen(ctx, fn, instance, args))
		saved = self._ctx_stack[-1] if self._ctx_stack else self._default_ctx
		result = self._call_js_saved_ctx(saved, fn, instance, args)
		if isinstance(result, JSObject):
			return result
		return instance

	def _call_js_saved_ctx(self, ctx, fn, this, args):
		# Like _call_js but avoids turning null `this` into globalThis for constructors.
		if fn.is_async:
			return self._start_async(ctx, fn, this, args)
		prep = self._prepare_call(ctx, fn, this, args)
		fn_ctx, body = self._drive_sync(prep)
		self._push_ctx(fn_ctx)
		try:
			return self._drive_sync(body)
		except ReturnSignal as ret:
			return ret.value
		finally:
			self._pop_ctx()

	# ------------------------------------------------------------------
	# Promise plumbing
	# ------------------------------------------------------------------

	def promise_of(self, value):
		if isinstance(value, JSPromise):
			return value
		promise = JSPromise(self)
		promise.resolve(value)
		return promise

	def adopt_thenable(self, promise, value, then):
		called = [False]

		def resolve_fn(ctx, this, args):
			if not called[0]:
				called[0] = True
				promise.resolve(args[0] if args else UNDEFINED)
			return UNDEFINED

		def reject_fn(ctx, this, args):
			if not called[0]:
				called[0] = True
				promise.reject(args[0] if args else UNDEFINED)
			return UNDEFINED

		try:
			self.call(self.current_ctx(), then, value, [resolve_fn, reject_fn])
		except ThrowSignal as thrown:
			if not called[0]:
				called[0] = True
				promise.reject(thrown.value)

	def _queue_promise_job(self, promise, handler):
		self.microtasks.append((promise, handler))

	def _run_microtasks(self, limit=5000):
		did = False
		count = 0
		while self.microtasks:
			promise, handler = self.microtasks.popleft()
			count += 1
			if count > limit:
				self._record_budget(JSBudgetError("Too many promise callbacks"))
				self.microtasks.clear()
				break
			did = True
			self.begin_task()
			try:
				promise.run_reaction(handler[0], handler[1])
			except JSBudgetError as err:
				self._record_budget(err)
			except ThrowSignal as thrown:
				self._report_uncaught(thrown.value)
		return did

	# ------------------------------------------------------------------
	# Timers
	# ------------------------------------------------------------------

	def set_timer(self, callback, delay_ms=0, args=None, repeat=False):
		try:
			delay = float(delay_ms)
		except (TypeError, ValueError):
			delay = 0.0
		if math.isnan(delay) or delay < 0:
			delay = 0.0
		if repeat and delay <= 0:
			delay = 1.0
		if not is_callable(callback) and not isinstance(callback, str) and not (callable(callback) and not isinstance(callback, JSObject)):
			raise self.error("TypeError", "Timer callback must be a function")
		timer_id = self._next_timer_id
		self._next_timer_id += 1
		timer = {
			"id": timer_id,
			"callback": callback,
			"args": list(args or []),
			"delay": delay,
			"repeat": bool(repeat),
			"cancelled": False,
		}
		self.timers_by_id[timer_id] = timer
		self._timer_seq += 1
		due = time.monotonic() + delay / 1000.0
		self._heapq.heappush(self.timers, (due, self._timer_seq, timer_id))
		return timer_id

	def clear_timer(self, timer_id):
		try:
			timer_id = int(to_number(self.current_ctx(), timer_id))
		except Exception:
			return
		timer = self.timers_by_id.pop(timer_id, None)
		if timer is not None:
			timer["cancelled"] = True

	def next_timer_delay(self):
		while self.timers:
			due, seq, timer_id = self.timers[0]
			timer = self.timers_by_id.get(timer_id)
			if timer is None or timer.get("cancelled"):
				self._heapq.heappop(self.timers)
				continue
			delay = due - time.monotonic()
			return max(0.0, delay)
		return None

	def has_pending_work(self):
		if self.microtasks:
			return True
		if self.next_timer_delay() is not None:
			return True
		for promise in list(self._tracked_promises()):
			if promise.state == "pending":
				return True
		return False

	def _tracked_promises(self):
		# Pending host fetches are tracked by the embedder; nothing else to do here.
		return []

	def pump(self, max_timers=200):
		did = self._run_microtasks()
		ran = 0
		while ran < max_timers:
			due = self.next_timer_delay()
			if due is None or due > 0:
				break
			if not self.timers:
				break
			due_at, seq, timer_id = self._heapq.heappop(self.timers)
			timer = self.timers_by_id.get(timer_id)
			if timer is None or timer.get("cancelled"):
				continue
			if timer["repeat"]:
				self._timer_seq += 1
				next_due = time.monotonic() + max(timer["delay"], 1.0) / 1000.0
				self._heapq.heappush(self.timers, (next_due, self._timer_seq, timer_id))
			else:
				self.timers_by_id.pop(timer_id, None)
			ran += 1
			did = True
			self.begin_task()
			ctx = self.current_ctx()
			try:
				callback = timer["callback"]
				if isinstance(callback, str):
					self._eval_and_drive(ctx, callback, ctx.env)
				elif callable(callback) and not isinstance(callback, JSObject):
					callback(*timer["args"])
				else:
					self.call(ctx, callback, self.global_object, timer["args"])
			except JSBudgetError as err:
				self._record_budget(err)
				timer["cancelled"] = True
			except ThrowSignal as thrown:
				self._report_uncaught(thrown.value)
			except Exception as exc:
				self._report_uncaught(self.make_error("Error", str(exc) or exc.__class__.__name__))
			if self._run_microtasks():
				did = True
		return did

	# ------------------------------------------------------------------
	# Script execution entry points
	# ------------------------------------------------------------------

	def _parse(self, source):
		return parse_script(str(source))

	def _eval_and_drive(self, ctx, source, env=None):
		ast = parse_script(str(source))
		run_ctx = Context(self, env if env is not None else self.global_env, this=self.global_object, filename=ctx.filename if ctx else self.filename)
		self._prepare_scope(run_ctx, ast[1], run_ctx.env, False)
		self._push_ctx(run_ctx)
		try:
			gen = self._run_program_statements(run_ctx, ast[1])
			return self._drive_sync(gen)
		except ReturnSignal as ret:
			return ret.value
		finally:
			self._pop_ctx()

	def _run_program_statements(self, ctx, stmts):
		result = UNDEFINED
		for stmt in stmts:
			result = yield from self._exec_stmt(ctx, stmt)
		return result

	def execute_script(self, source, filename=None):
		"""Parse and run a script, reporting errors through the host hook."""
		if filename:
			self.filename = filename
		try:
			ast = parse_script(str(source))
		except JSSyntaxError as err:
			text = "SyntaxError: %s" % err.message
			self.errors.append(text)
			handler = getattr(self.host, "js_error", None) or getattr(self.host, "report_error", None)
			if callable(handler):
				try:
					handler(text)
				except Exception:
					pass
			return UNDEFINED
		ctx = Context(self, self.global_env, this=self.global_object, filename=self.filename)
		self.begin_task()
		self._push_ctx(ctx)
		try:
			self._prepare_scope(ctx, ast[1], ctx.env, False)
			gen = self._run_program_statements(ctx, ast[1])
			return self._drive_sync(gen)
		except ReturnSignal as ret:
			return ret.value
		except ThrowSignal as thrown:
			self._report_uncaught(thrown.value)
			return UNDEFINED
		except JSBudgetError as err:
			self._record_budget(err)
			return UNDEFINED
		finally:
			self._pop_ctx()

	def eval_code(self, ctx, source, env=None):
		"""Evaluate a code string and raise ThrowSignal on errors (for eval())."""
		ast = parse_script(str(source))
		run_env = env if env is not None else self.global_env
		run_ctx = Context(self, run_env, this=self.global_object, filename=ctx.filename if ctx else self.filename)
		self._prepare_scope(run_ctx, ast[1], run_ctx.env, False)
		self._push_ctx(run_ctx)
		try:
			gen = self._run_program_statements(run_ctx, ast[1])
			return self._drive_sync(gen)
		except ReturnSignal as ret:
			return ret.value
		finally:
			self._pop_ctx()

	# ------------------------------------------------------------------
	# Scope preparation and pattern binding
	# ------------------------------------------------------------------

	@staticmethod
	def _collect_pattern_names(pattern, out):
		if pattern is None:
			return
		tag = pattern[0]
		if tag == "id":
			out.append(pattern[1])
		elif tag == "array_pat":
			for item in pattern[1]:
				Runtime._collect_pattern_names(item, out)
		elif tag == "object_pat":
			for _key, _computed, sub in pattern[1]:
				Runtime._collect_pattern_names(sub, out)
			if pattern[2] is not None:
				Runtime._collect_pattern_names(pattern[2], out)
		elif tag == "assign_pat":
			Runtime._collect_pattern_names(pattern[1], out)
		elif tag == "rest":
			Runtime._collect_pattern_names(pattern[1], out)

	def _scan_var_decls(self, stmts, out):
		for stmt in stmts:
			self._scan_var_stmt(stmt, out)

	def _scan_var_stmt(self, stmt, out):
		if not isinstance(stmt, tuple) or not stmt:
			return
		tag = stmt[0]
		if tag == "var":
			for pattern, _init in stmt[1]:
				self._collect_pattern_names(pattern, out)
		elif tag in ("let", "const", "func_decl", "class_decl"):
			return
		elif tag == "block":
			self._scan_var_decls(stmt[1], out)
		elif tag == "if":
			self._scan_var_stmt(stmt[2], out)
			if stmt[3] is not None:
				self._scan_var_stmt(stmt[3], out)
		elif tag in ("while", "do"):
			self._scan_var_stmt(stmt[1] if tag == "while" else stmt[1], out)
		elif tag == "for":
			init = stmt[1]
			if init is not None and init[0] == "var":
				for pattern, _i in init[1]:
					self._collect_pattern_names(pattern, out)
			self._scan_var_stmt(stmt[4], out)
		elif tag in ("forin", "forof"):
			if stmt[1] == "var":
				self._collect_pattern_names(stmt[2], out)
			self._scan_var_stmt(stmt[5], out)
		elif tag == "switch":
			for _test, body in stmt[2]:
				self._scan_var_decls(body, out)
		elif tag == "try":
			self._scan_var_decls(stmt[1][1], out)
			if stmt[3] is not None:
				self._scan_var_decls(stmt[3][1], out)
			if stmt[4] is not None:
				self._scan_var_decls(stmt[4][1], out)
		elif tag == "label":
			self._scan_var_stmt(stmt[2], out)
		elif tag == "with":
			self._scan_var_stmt(stmt[2], out)

	def _var_env_for(self, env):
		while env is not None and not env.is_function and env.global_object is None:
			env = env.parent
		return env if env is not None else self.global_env

	def _prepare_scope(self, ctx, stmts, env, is_block):
		var_names = []
		self._scan_var_decls(stmts, var_names)
		var_env = env if not is_block else self._var_env_for(env)
		for name in var_names:
			if var_env.global_object is not None:
				if name not in var_env.global_object.props:
					var_env.global_object.props[name] = UNDEFINED
			else:
				if name not in var_env.bindings:
					var_env.bindings[name] = Binding(UNDEFINED, "var", True)
		hoist_ctx = ctx.child(env)
		for stmt in stmts:
			if not isinstance(stmt, tuple) or not stmt:
				continue
			tag = stmt[0]
			if tag in ("let", "const"):
				names = []
				for pattern, _init in stmt[1]:
					self._collect_pattern_names(pattern, names)
				for name in names:
					if tag == "const":
						env.bindings[name] = Binding(UNDEFINED, "const", False)
					else:
						env.bindings[name] = Binding(UNDEFINED, "let", False)
			elif tag == "class_decl" and stmt[1]:
				env.bindings[stmt[1]] = Binding(UNDEFINED, "let", False)
			elif tag == "func_decl" and stmt[1]:
				name = stmt[1]
				fn = self._make_func_from_ast(hoist_ctx, stmt, name)
				if env.global_object is not None:
					env.global_object.props[name] = fn
				else:
					env.bindings[name] = Binding(fn, "function", True)

	def _make_func_from_ast(self, ctx, node, name_override=None, home_object=None):
		tag = node[0]
		_name = node[1]
		params = node[2]
		body = node[3]
		flags = dict(node[4] or {})
		name = name_override if name_override is not None else (_name or "")
		fn = JSFunction(
			self, name, params, body, ctx.env, flags,
			lexical_this=ctx.this if flags.get("arrow") else UNDEFINED,
			home_object=home_object,
		)
		if tag in ("func", "func_decl") and _name:
			fn.flags["named_expr"] = True
		return fn

	def _bind_pattern(self, ctx, pattern, value, env, kind="let", declare=True):
		if pattern is None:
			return
		if not isinstance(pattern, tuple):
			return
		tag = pattern[0]
		if tag == "id":
			name = pattern[1]
			if declare:
				if kind == "var":
					env.declare(name, value, "var")
				else:
					if name in env.bindings:
						env.initialize(name, value)
					else:
						env.declare(name, value, kind if kind != "param" else "param")
			else:
				env.set(name, value, ctx)
			return
		if tag == "member":
			yield from self._assign_member(ctx, pattern, value)
			return
		if tag == "assign_pat":
			inner = pattern[1]
			if value is UNDEFINED:
				value = yield from self._eval_expr(ctx, pattern[2])
			yield from self._bind_pattern(ctx, inner, value, env, kind, declare)
			return
		if tag == "rest":
			yield from self._bind_pattern(ctx, pattern[1], value, env, kind, declare)
			return
		if tag == "array_pat":
			values = self.iterate_values(ctx, value)
			index = 0
			for item in pattern[1]:
				if item is None:
					index += 1
					continue
				if isinstance(item, tuple) and item and item[0] == "rest":
					rest = JSArray(self, values[index:])
					yield from self._bind_pattern(ctx, item[1], rest, env, kind, declare)
					index = len(values)
					break
				item_value = values[index] if index < len(values) else UNDEFINED
				index += 1
				yield from self._bind_pattern(ctx, item, item_value, env, kind, declare)
			return
		if tag == "object_pat":
			if value is UNDEFINED or value is None:
				raise self.error("TypeError", "Cannot destructure '%s' as it is %s" % ("value", to_string(ctx, value)))
			used = set()
			for key, computed, sub in pattern[1]:
				if computed:
					key_value = yield from self._eval_expr(ctx, key)
					prop_key = to_key(ctx, key_value)
				else:
					prop_key = str(key)
				prop_value = self.get_prop(ctx, value, prop_key)
				used.add(prop_key)
				yield from self._bind_pattern(ctx, sub, prop_value, env, kind, declare)
			if pattern[2] is not None:
				rest_obj = JSObject(self.object_proto, "Object")
				if isinstance(value, JSObject):
					for key in self.enumerable_own_keys(value):
						if key not in used:
							rest_obj.props[key] = self.get_prop(ctx, value, key)
				yield from self._bind_pattern(ctx, pattern[2], rest_obj, env, kind, declare)
			return
		raise self.error("SyntaxError", "Unsupported binding pattern")

	def _assign_member(self, ctx, node, value):
		obj = yield from self._eval_expr(ctx, node[1])
		key_node = node[2]
		if node[3]:
			key = yield from self._eval_expr(ctx, key_node)
		else:
			key = key_node[1]
		self.set_prop(ctx, obj, key, value)

	def _assign_target(self, ctx, target, value):
		tag = target[0]
		if tag == "id":
			ctx.env.set(target[1], value, ctx)
			return
		if tag == "member":
			obj = yield from self._eval_expr(ctx, target[1])
			if target[3]:
				key = yield from self._eval_expr(ctx, target[2])
			else:
				key = target[2][1]
			self.set_prop(ctx, obj, key, value)
			return
		yield from self._bind_pattern(ctx, target, value, ctx.env, "let", False)

	def _read_target(self, ctx, target):
		if target[0] == "id":
			return ctx.env.get(target[1], ctx)
		obj = yield from self._eval_expr(ctx, target[1])
		if target[3]:
			key = yield from self._eval_expr(ctx, target[2])
		else:
			key = target[2][1]
		return self.get_prop(ctx, obj, key)

	# ------------------------------------------------------------------
	# Statement evaluation
	# ------------------------------------------------------------------

	def _exec_stmt(self, ctx, node):
		self.tick_step()
		if node is None:
			return UNDEFINED
		tag = node[0]
		if tag == "empty":
			return UNDEFINED
		if tag == "expr":
			return (yield from self._eval_expr(ctx, node[1]))
		if tag == "block":
			return (yield from self._exec_block(ctx, node))
		if tag in ("var", "let", "const"):
			return (yield from self._exec_var_stmt(ctx, node))
		if tag == "func_decl":
			return UNDEFINED
		if tag == "class_decl":
			cls = yield from self._eval_class(ctx, node)
			name = node[1]
			if name in ctx.env.bindings:
				ctx.env.initialize(name, cls)
			else:
				ctx.env.declare(name, cls, "let")
			return cls
		if tag == "if":
			test = yield from self._eval_expr(ctx, node[1])
			if to_boolean(test):
				return (yield from self._exec_stmt(ctx, node[2]))
			if node[3] is not None:
				return (yield from self._exec_stmt(ctx, node[3]))
			return UNDEFINED
		if tag == "while":
			return (yield from self._exec_while(ctx, node, None))
		if tag == "do":
			return (yield from self._exec_do(ctx, node, None))
		if tag == "for":
			return (yield from self._exec_for(ctx, node, None))
		if tag == "forin":
			return (yield from self._exec_forin(ctx, node, None))
		if tag == "forof":
			return (yield from self._exec_forof(ctx, node, None))
		if tag == "switch":
			return (yield from self._exec_switch(ctx, node))
		if tag == "try":
			return (yield from self._exec_try(ctx, node))
		if tag == "throw":
			value = yield from self._eval_expr(ctx, node[1])
			self.last_thrown = value
			raise ThrowSignal(value)
		if tag == "return":
			value = UNDEFINED if node[1] is None else (yield from self._eval_expr(ctx, node[1]))
			raise ReturnSignal(value)
		if tag == "break":
			raise BreakSignal(node[1])
		if tag == "continue":
			raise ContinueSignal(node[1])
		if tag == "label":
			label = node[1]
			inner = node[2]
			if isinstance(inner, tuple) and inner and inner[0] in LOOP_KINDS:
				kind = inner[0]
				if kind == "while":
					return (yield from self._exec_while(ctx, inner, label))
				if kind == "do":
					return (yield from self._exec_do(ctx, inner, label))
				if kind == "for":
					return (yield from self._exec_for(ctx, inner, label))
				if kind == "forin":
					return (yield from self._exec_forin(ctx, inner, label))
				return (yield from self._exec_forof(ctx, inner, label))
			try:
				return (yield from self._exec_stmt(ctx, inner))
			except BreakSignal as sig:
				if sig.label == label or sig.label is None:
					return UNDEFINED
				raise
		if tag == "with":
			obj = yield from self._eval_expr(ctx, node[1])
			if obj is None or obj is UNDEFINED:
				raise self.error("TypeError", "Cannot convert undefined or null to object")
			with_env = Environment(self, ctx.env, None, is_function=False)
			with_env.with_object = obj
			with_ctx = ctx.child(with_env)
			return (yield from self._exec_stmt(with_ctx, node[2]))
		return UNDEFINED

	def _exec_block(self, ctx, block_node, env=None):
		stmts = block_node[1]
		if env is None:
			env = Environment(self, ctx.env, None, is_function=False)
		self._prepare_scope(ctx, stmts, env, True)
		block_ctx = ctx.child(env)
		result = UNDEFINED
		for stmt in stmts:
			result = yield from self._exec_stmt(block_ctx, stmt)
		return result

	def _exec_var_stmt(self, ctx, node):
		kind, decls = node
		target_env = self._var_env_for(ctx.env) if kind == "var" else ctx.env
		result = UNDEFINED
		for pattern, init in decls:
			if init is not None:
				value = yield from self._eval_expr(ctx, init)
				result = value
				if kind in ("let", "const"):
					target_env = ctx.env
				yield from self._bind_pattern(ctx, pattern, value, target_env, kind, True)
			elif kind in ("let", "const"):
				if pattern[0] == "id":
					if pattern[1] in target_env.bindings:
						target_env.initialize(pattern[1], UNDEFINED)
					else:
						target_env.declare(pattern[1], UNDEFINED, kind)
				else:
					yield from self._bind_pattern(ctx, pattern, UNDEFINED, target_env, kind, True)
		return result

	def _loop_signal_break(self, sig, label):
		if sig.label is not None and sig.label != label:
			return False
		return True

	def _loop_signal_continue(self, sig, label):
		if sig.label is not None and sig.label != label:
			return False
		return True

	def _exec_while(self, ctx, node, label):
		_, test, body = node
		result = UNDEFINED
		while True:
			self.tick_step()
			value = yield from self._eval_expr(ctx, test)
			if not to_boolean(value):
				break
			try:
				result = yield from self._exec_stmt(ctx, body)
			except ContinueSignal as sig:
				if self._loop_signal_continue(sig, label):
					continue
				raise
			except BreakSignal as sig:
				if self._loop_signal_break(sig, label):
					break
				raise
		return result

	def _exec_do(self, ctx, node, label):
		_, body, test = node
		result = UNDEFINED
		while True:
			self.tick_step()
			try:
				result = yield from self._exec_stmt(ctx, body)
			except ContinueSignal as sig:
				if not self._loop_signal_continue(sig, label):
					raise
			except BreakSignal as sig:
				if self._loop_signal_break(sig, label):
					break
				raise
			value = yield from self._eval_expr(ctx, test)
			if not to_boolean(value):
				break
		return result

	def _exec_for(self, ctx, node, label):
		_, init, test, update, body = node
		loop_ctx = ctx
		loop_env = None
		iter_names = []
		if init is not None and init[0] in ("let", "const"):
			loop_env = Environment(self, ctx.env, None, is_function=False)
			names = []
			for pattern, _i in init[1]:
				self._collect_pattern_names(pattern, names)
			for name in names:
				loop_env.bindings[name] = Binding(UNDEFINED, init[0], False)
			iter_names = names
			loop_ctx = ctx.child(loop_env)
			yield from self._exec_var_stmt(loop_ctx, init)
		elif init is not None:
			yield from self._exec_stmt(ctx, init)
		result = UNDEFINED
		while True:
			self.tick_step()
			if loop_env is not None:
				iter_env = Environment(self, loop_env, None, is_function=False)
				for name in iter_names:
					binding = loop_env.bindings.get(name)
					if binding is not None:
						iter_env.bindings[name] = Binding(binding.value, binding.kind, binding.initialized)
				iter_ctx = ctx.child(iter_env)
				cond_ctx = ctx.child(loop_env)
			else:
				iter_env = None
				iter_ctx = ctx
				cond_ctx = ctx
			if test is not None:
				value = yield from self._eval_expr(cond_ctx, test)
				if not to_boolean(value):
					break
			try:
				result = yield from self._exec_stmt(iter_ctx, body)
			except ContinueSignal as sig:
				if not self._loop_signal_continue(sig, label):
					raise
			except BreakSignal as sig:
				if self._loop_signal_break(sig, label):
					break
				raise
			if iter_env is not None:
				upd_ctx = iter_ctx
			else:
				upd_ctx = ctx
			if update is not None:
				try:
					yield from self._eval_expr(upd_ctx, update)
				except ContinueSignal as sig:
					if not self._loop_signal_continue(sig, label):
						raise
			if iter_env is not None:
				for name in iter_names:
					if name in iter_env.bindings:
						loop_env.bindings[name].value = iter_env.bindings[name].value
						loop_env.bindings[name].initialized = iter_env.bindings[name].initialized
		return result

	def _iter_binding_exec(self, ctx, kind, left, value, body_fn):
		# Helper generator for for-in / for-of single iteration binding.
		if kind in ("let", "const"):
			iter_env = Environment(self, ctx.env, None, is_function=False)
			iter_ctx = ctx.child(iter_env)
			yield from self._bind_pattern(iter_ctx, left, value, iter_env, kind, True)
			return (yield from body_fn(iter_ctx))
		if kind is not None:
			var_env = self._var_env_for(ctx.env)
			yield from self._bind_pattern(ctx, left, value, var_env, kind, True)
			return (yield from body_fn(ctx))
		yield from self._assign_target(ctx, left, value)
		return (yield from body_fn(ctx))

	def _exec_forin(self, ctx, node, label):
		_, kind, left, _unused, right, body = node
		obj = yield from self._eval_expr(ctx, right)
		keys = self.enumerable_keys(ctx, obj)
		result = UNDEFINED
		if kind in ("let", "const"):
			loop_env = Environment(self, ctx.env, None, is_function=False)
			loop_ctx = ctx.child(loop_env)
		else:
			loop_env = None
			loop_ctx = ctx
		for key in keys:
			self.tick_step()
			try:
				result = yield from self._iter_binding_exec(loop_ctx, kind, left, key, lambda c: self._exec_stmt(c, body))
			except ContinueSignal as sig:
				if self._loop_signal_continue(sig, label):
					continue
				raise
			except BreakSignal as sig:
				if self._loop_signal_break(sig, label):
					break
				raise
		return result

	def _exec_forof(self, ctx, node, label):
		_, kind, left, _unused, right, body = node
		iterable = yield from self._eval_expr(ctx, right)
		values = self.iterate_values(ctx, iterable)
		result = UNDEFINED
		if kind in ("let", "const"):
			loop_env = Environment(self, ctx.env, None, is_function=False)
			loop_ctx = ctx.child(loop_env)
		else:
			loop_env = None
			loop_ctx = ctx
		for item in values:
			self.tick_step()
			try:
				result = yield from self._iter_binding_exec(loop_ctx, kind, left, item, lambda c: self._exec_stmt(c, body))
			except ContinueSignal as sig:
				if self._loop_signal_continue(sig, label):
					continue
				raise
			except BreakSignal as sig:
				if self._loop_signal_break(sig, label):
					break
				raise
		return result

	def _exec_switch(self, ctx, node):
		_, disc_node, cases = node
		disc = yield from self._eval_expr(ctx, disc_node)
		switch_env = Environment(self, ctx.env, None, is_function=False)
		all_stmts = []
		for _test, body in cases:
			all_stmts.extend(body)
		self._prepare_scope(ctx, all_stmts, switch_env, True)
		switch_ctx = ctx.child(switch_env)
		match_index = None
		default_index = None
		for index, (test, _body) in enumerate(cases):
			if test is None:
				default_index = index
				continue
			test_value = yield from self._eval_expr(switch_ctx, test)
			if strict_equal(disc, test_value):
				match_index = index
				break
		if match_index is None:
			match_index = default_index
		result = UNDEFINED
		if match_index is None:
			return result
		try:
			for index in range(match_index, len(cases)):
				for stmt in cases[index][1]:
					result = yield from self._exec_stmt(switch_ctx, stmt)
		except BreakSignal as sig:
			if sig.label is not None:
				raise
		return result

	def _exec_try(self, ctx, node):
		_, block, param, handler, finalizer = node
		pending = None
		try:
			yield from self._exec_block(ctx, block)
		except JSBudgetError as err:
			pending = err
		except ThrowSignal as thrown:
			if handler is not None:
				catch_env = Environment(self, ctx.env, None, is_function=False)
				catch_ctx = ctx.child(catch_env)
				try:
					if param is not None:
						yield from self._bind_pattern(catch_ctx, param, thrown.value, catch_env, "let", True)
					yield from self._exec_block(catch_ctx, handler)
				except (ThrowSignal, ReturnSignal, BreakSignal, ContinueSignal, JSBudgetError) as sig:
					pending = sig
			else:
				pending = thrown
		except (ReturnSignal, BreakSignal, ContinueSignal) as sig:
			pending = sig
		if finalizer is not None:
			yield from self._exec_stmt(ctx, finalizer)
		if pending is not None:
			raise pending
		return UNDEFINED

	# ------------------------------------------------------------------
	# Expression evaluation
	# ------------------------------------------------------------------

	def iterate_values(self, ctx, value):
		if value is UNDEFINED or value is None:
			raise self.error("TypeError", "%s is not iterable" % to_string(ctx, value))
		if isinstance(value, JSArray):
			return value.values()
		if isinstance(value, str):
			return list(value)
		if isinstance(value, JSSet):
			return list(value.values)
		if isinstance(value, JSMap):
			return [JSArray(self, [k, v]) for k, v in value.entries]
		if isinstance(value, JSObject):
			iterator = self.get_prop(ctx, value, "@@iterator")
			if is_callable(iterator):
				iterator_obj = self.call(ctx, iterator, value, [])
				next_fn = self.get_prop(ctx, iterator_obj, "next")
				results = []
				guard = 0
				while True:
					guard += 1
					if guard > 200000:
						raise JSBudgetError("Iteration limit exceeded")
					step = self.call(ctx, next_fn, iterator_obj, [])
					if not isinstance(step, JSObject):
						raise self.error("TypeError", "Iterator result is not an object")
					done = self.get_prop(ctx, step, "done")
					if to_boolean(done):
						break
					results.append(self.get_prop(ctx, step, "value"))
				return results
			length_val = self.get_prop(ctx, value, "length")
			if is_number(length_val):
				length = max(0, int(to_int32(ctx, length_val)))
				return [self.get_prop(ctx, value, str(i)) for i in range(length)]
		raise self.error("TypeError", "%s is not iterable" % self.inspect(ctx, value))

	def _eval_args(self, ctx, arg_nodes):
		args = []
		for arg in arg_nodes:
			if isinstance(arg, tuple) and arg and arg[0] == "spread":
				spread_value = yield from self._eval_expr(ctx, arg[1])
				args.extend(self.iterate_values(ctx, spread_value))
			else:
				args.append((yield from self._eval_expr(ctx, arg)))
		return args

	def _get_super_prop(self, ctx, key):
		fn = ctx.function
		home = getattr(fn, "home_object", None) if fn is not None else None
		if home is None:
			return UNDEFINED
		base = home.proto
		if base is None:
			return UNDEFINED
		return self.get_prop(ctx, base, key)

	def _eval_member_value(self, ctx, node):
		obj_node = node[1]
		key_node = node[2]
		computed = node[3]
		if computed:
			key = yield from self._eval_expr(ctx, key_node)
		else:
			key = key_node[1]
		if isinstance(obj_node, tuple) and obj_node and obj_node[0] == "super":
			return self._get_super_prop(ctx, to_key(ctx, key)), ctx.this
		obj = yield from self._eval_expr(ctx, obj_node)
		if obj is UNDEFINED or obj is None:
			raise self.error("TypeError", "Cannot read properties of %s (reading '%s')" % (to_string(ctx, obj), to_key(ctx, key)))
		return self.get_prop(ctx, obj, key), obj

	def _eval_expr(self, ctx, node):
		self.tick_step()
		if not isinstance(node, tuple):
			return node
		tag = node[0]
		if tag == "lit":
			return node[1]
		if tag == "id":
			return ctx.env.get(node[1], ctx)
		if tag == "this":
			return ctx.this
		if tag == "template":
			strings = node[1]
			exprs = node[2]
			parts = [strings[0] if strings else ""]
			for index, expr in enumerate(exprs):
				value = yield from self._eval_expr(ctx, expr)
				parts.append(to_string(ctx, value))
				parts.append(strings[index + 1] if index + 1 < len(strings) else "")
			return "".join(parts)
		if tag == "regex":
			try:
				return JSRegExp(self, node[1], node[2])
			except ValueError as exc:
				raise self.error("SyntaxError", str(exc))
		if tag == "array":
			items = []
			for item in node[1]:
				if item is None:
					items.append(HOLE)
				elif isinstance(item, tuple) and item and item[0] == "spread":
					spread_value = yield from self._eval_expr(ctx, item[1])
					items.extend(self.iterate_values(ctx, spread_value))
				else:
					items.append((yield from self._eval_expr(ctx, item)))
			return JSArray(self, items)
		if tag == "object":
			obj = JSObject(self.object_proto, "Object")
			for prop in node[1]:
				if prop[0] == "spread":
					source = yield from self._eval_expr(ctx, prop[1])
					if isinstance(source, JSObject):
						for key in self.enumerable_own_keys(source):
							obj.props[key] = self.get_prop(ctx, source, key)
					elif isinstance(source, str):
						for index, char in enumerate(source):
							obj.props[str(index)] = char
					continue
				_, key, computed, kind, value_node = prop
				if computed is not None:
					key_value = yield from self._eval_expr(ctx, computed)
					key = to_key(ctx, key_value)
				else:
					key = str(key)
				if kind == "get":
					fn = self._make_func_from_ast(ctx, value_node, key)
					fn.home_object = obj
					obj.getters[key] = fn
				elif kind == "set":
					fn = self._make_func_from_ast(ctx, value_node, key)
					fn.home_object = obj
					obj.setters[key] = fn
				else:
					value = yield from self._eval_expr(ctx, value_node)
					obj.props[key] = value
			return obj
		if tag == "func":
			return self._make_func_from_ast(ctx, node)
		if tag == "class":
			return (yield from self._eval_class(ctx, node))
		if tag == "member":
			value, _this = yield from self._eval_member_value(ctx, node)
			return value
		if tag == "call":
			return (yield from self._eval_call(ctx, node))
		if tag == "new":
			callee = yield from self._eval_expr(ctx, node[1])
			args = yield from self._eval_args(ctx, node[2])
			return self.construct(ctx, callee, args)
		if tag == "new_target":
			return ctx.function if isinstance(getattr(ctx, "function", None), (JSFunction, JSNative)) else UNDEFINED
		if tag == "chain":
			return (yield from self._eval_chain(ctx, node))
		if tag == "unary":
			return (yield from self._eval_unary(ctx, node))
		if tag == "binary":
			left = yield from self._eval_expr(ctx, node[2])
			right = yield from self._eval_expr(ctx, node[3])
			return self._binary_values(ctx, node[1], left, right)
		if tag == "logical":
			op = node[1]
			left = yield from self._eval_expr(ctx, node[2])
			if op == "&&":
				if not to_boolean(left):
					return left
			elif op == "||":
				if to_boolean(left):
					return left
			elif op == "??":
				if left is not UNDEFINED and left is not None:
					return left
			return (yield from self._eval_expr(ctx, node[3]))
		if tag == "cond":
			test = yield from self._eval_expr(ctx, node[1])
			if to_boolean(test):
				return (yield from self._eval_expr(ctx, node[2]))
			return (yield from self._eval_expr(ctx, node[3]))
		if tag == "assign":
			return (yield from self._eval_assign(ctx, node))
		if tag == "update":
			return (yield from self._eval_update(ctx, node))
		if tag == "seq":
			result = UNDEFINED
			for expr in node[1]:
				result = yield from self._eval_expr(ctx, expr)
			return result
		if tag == "super":
			raise self.error("SyntaxError", "'super' keyword unexpected here")
		if tag == "spread":
			return (yield from self._eval_expr(ctx, node[1]))
		raise self.error("SyntaxError", "Unsupported expression: %s" % (tag,))

	def _eval_call(self, ctx, node):
		callee_node = node[1]
		arg_nodes = node[2]
		if isinstance(callee_node, tuple) and callee_node and callee_node[0] == "super":
			args = yield from self._eval_args(ctx, arg_nodes)
			return (yield from self._super_construct(ctx, args))
		this_value = UNDEFINED
		if isinstance(callee_node, tuple) and callee_node and callee_node[0] == "member":
			callee, this_value = yield from self._eval_member_value(ctx, callee_node)
		elif isinstance(callee_node, tuple) and callee_node and callee_node[0] == "id":
			callee = ctx.env.get(callee_node[1], ctx)
		else:
			callee = yield from self._eval_expr(ctx, callee_node)
		args = yield from self._eval_args(ctx, arg_nodes)
		if not is_callable(callee):
			callee_name = callee_node[1] if isinstance(callee_node, tuple) and len(callee_node) > 1 and isinstance(callee_node[1], str) else self.inspect(ctx, callee)
			raise self.error("TypeError", "%s is not a function" % callee_name)
		return self.call(ctx, callee, this_value, args)

	def _eval_chain(self, ctx, node):
		base = node[1]
		ops = node[2]
		current = yield from self._eval_expr(ctx, base)
		this_value = UNDEFINED
		for op in ops:
			if op[0] == "m":
				_, key_node, computed, optional = op
				if current is UNDEFINED or current is None:
					if optional:
						return UNDEFINED
					raise self.error("TypeError", "Cannot read properties of %s" % to_string(ctx, current))
				if computed:
					key = yield from self._eval_expr(ctx, key_node)
				else:
					key = key_node[1]
				this_value = current
				current = self.get_prop(ctx, current, key)
			else:
				_, arg_nodes, optional = op
				if current is UNDEFINED or current is None:
					if optional:
						return UNDEFINED
					raise self.error("TypeError", "%s is not a function" % to_string(ctx, current))
				args = yield from self._eval_args(ctx, arg_nodes)
				if not is_callable(current):
					raise self.error("TypeError", "Value is not a function")
				current = self.call(ctx, current, this_value, args)
				this_value = UNDEFINED
		return current

	def _eval_unary(self, ctx, node):
		op = node[1]
		arg = node[2]
		if op == "typeof":
			if isinstance(arg, tuple) and arg and arg[0] == "id":
				name = arg[1]
				if not ctx.env.has(name, ctx):
					return "undefined"
			value = yield from self._eval_expr(ctx, arg)
			return typeof_value(value)
		if op == "void":
			yield from self._eval_expr(ctx, arg)
			return UNDEFINED
		if op == "delete":
			if isinstance(arg, tuple) and arg:
				if arg[0] == "member":
					obj = yield from self._eval_expr(ctx, arg[1])
					if arg[3]:
						key = yield from self._eval_expr(ctx, arg[2])
					else:
						key = arg[2][1]
					if isinstance(obj, JSObject):
						return self.delete_prop(ctx, obj, key)
					return True
				if arg[0] == "id":
					name = arg[1]
					if ctx.env.find(name) is not None:
						return False
					root = ctx.env.root()
					if root.global_object is not None:
						return self.delete_prop(ctx, root.global_object, name)
					return True
			yield from self._eval_expr(ctx, arg)
			return True
		if op == "await":
			value = yield from self._eval_expr(ctx, arg)
			fn = getattr(ctx, "function", None)
			if isinstance(fn, JSFunction) and fn.is_async and fn.flags.get("async_body", True):
				result = yield ("await", value)
				return result
			return value
		value = yield from self._eval_expr(ctx, arg)
		if op == "!":
			return not to_boolean(value)
		if op == "-":
			number = to_number(ctx, value)
			return -number
		if op == "+":
			return to_number(ctx, value)
		if op == "~":
			return ~to_int32(ctx, value)
		raise self.error("SyntaxError", "Unsupported unary operator %s" % op)

	def _binary_values(self, ctx, op, left, right):
		if op == "===":
			return strict_equal(left, right)
		if op == "!==":
			return not strict_equal(left, right)
		if op == "==":
			return abstract_equal(ctx, left, right)
		if op == "!=":
			return not abstract_equal(ctx, left, right)
		if op in ("<", ">", "<=", ">="):
			pa = to_primitive(ctx, left, "number") if isinstance(left, JSObject) else left
			pb = to_primitive(ctx, right, "number") if isinstance(right, JSObject) else right
			if isinstance(pa, str) and isinstance(pb, str):
				if op == "<":
					return pa < pb
				if op == ">":
					return pa > pb
				if op == "<=":
					return pa <= pb
				return pa >= pb
			na = to_number(ctx, pa)
			nb = to_number(ctx, pb)
			if (isinstance(na, float) and math.isnan(na)) or (isinstance(nb, float) and math.isnan(nb)):
				return False
			if op == "<":
				return na < nb
			if op == ">":
				return na > nb
			if op == "<=":
				return na <= nb
			return na >= nb
		if op == "in":
			if not isinstance(right, JSObject):
				raise self.error("TypeError", "Cannot use 'in' operator to search for '%s' in %s" % (to_string(ctx, left), to_string(ctx, right)))
			if isinstance(left, str):
				key = left
			else:
				key = to_string(ctx, left)
			return self.has_prop(ctx, right, key)
		if op == "instanceof":
			if not isinstance(right, (JSFunction, JSNative)):
				raise self.error("TypeError", "Right-hand side of 'instanceof' is not callable")
			if not isinstance(left, JSObject):
				return False
			proto = self.get_prop(ctx, right, "prototype")
			if not isinstance(proto, JSObject):
				raise self.error("TypeError", "Function has non-object prototype in instanceof check")
			holder = left
			while isinstance(holder, JSObject):
				if holder.proto is proto:
					return True
				if holder.proto is None:
					return False
				holder = holder.proto
			return False
		if op == "+":
			pa = to_primitive(ctx, left, "default") if isinstance(left, JSObject) else left
			pb = to_primitive(ctx, right, "default") if isinstance(right, JSObject) else right
			if isinstance(pa, str) or isinstance(pb, str):
				return to_string(ctx, pa) + to_string(ctx, pb)
			return to_number(ctx, pa) + to_number(ctx, pb)
		if op in ("-", "*", "/", "%", "**"):
			na = to_number(ctx, left)
			nb = to_number(ctx, right)
			if op == "-":
				return na - nb
			if op == "*":
				return na * nb
			if op == "/":
				fa, fb = float(na), float(nb)
				if math.isnan(fa) or math.isnan(fb):
					return float("nan")
				if fb == 0.0:
					if fa == 0.0:
						return float("nan")
					sign = (1 if (fa >= 0) == (math.copysign(1.0, fb) > 0) else -1)
					return float("inf") * sign
				return fa / fb
			if op == "%":
				fa, fb = float(na), float(nb)
				if math.isnan(fa) or math.isnan(fb) or fb == 0.0 or math.isinf(fa):
					return float("nan")
				if math.isinf(fb):
					return fa
				return math.fmod(fa, fb)
			try:
				return float(na) ** float(nb)
			except (OverflowError, ZeroDivisionError):
				return float("inf")
			except ValueError:
				return float("nan")
		if op in ("&", "|", "^", "<<", ">>", ">>>"):
			a = to_int32(ctx, left)
			b = to_int32(ctx, right)
			if op == "&":
				return to_int32(ctx, a & b)
			if op == "|":
				return to_int32(ctx, a | b)
			if op == "^":
				return to_int32(ctx, a ^ b)
			shift = to_uint32(ctx, right) & 31
			if op == "<<":
				return to_int32(ctx, (a << shift) & 0xFFFFFFFF)
			if op == ">>":
				return to_int32(ctx, a >> shift)
			return (a & 0xFFFFFFFF) >> shift
		raise self.error("SyntaxError", "Unsupported binary operator %s" % op)

	def _eval_assign(self, ctx, node):
		op = node[1]
		target = node[2]
		right_node = node[3]
		tag = target[0]
		if op == "=":
			if tag == "member":
				obj = yield from self._eval_expr(ctx, target[1])
				if target[3]:
					key = yield from self._eval_expr(ctx, target[2])
				else:
					key = target[2][1]
				if obj is UNDEFINED or obj is None:
					raise self.error("TypeError", "Cannot set properties of %s" % to_string(ctx, obj))
				value = yield from self._eval_expr(ctx, right_node)
				self.set_prop(ctx, obj, key, value)
				return value
			if tag == "id":
				value = yield from self._eval_expr(ctx, right_node)
				ctx.env.set(target[1], value, ctx)
				return value
			value = yield from self._eval_expr(ctx, right_node)
			yield from self._bind_pattern(ctx, target, value, ctx.env, "let", False)
			return value
		# Compound or logical assignment.
		if tag == "id":
			old = ctx.env.get(target[1], ctx)
			obj = None
			key = None
			is_member = False
		elif tag == "member":
			is_member = True
			obj = yield from self._eval_expr(ctx, target[1])
			if target[3]:
				key = yield from self._eval_expr(ctx, target[2])
			else:
				key = target[2][1]
			if obj is UNDEFINED or obj is None:
				raise self.error("TypeError", "Cannot set properties of %s" % to_string(ctx, obj))
			old = self.get_prop(ctx, obj, key)
		else:
			raise self.error("SyntaxError", "Invalid assignment target")
		if op == "&&=":
			if not to_boolean(old):
				return old
		elif op == "||=":
			if to_boolean(old):
				return old
		elif op == "??=":
			if old is not UNDEFINED and old is not None:
				return old
		elif op in ("&&=", "||=", "??="):
			pass
		if op in ("&&=", "||=", "??="):
			value = yield from self._eval_expr(ctx, right_node)
		else:
			right = yield from self._eval_expr(ctx, right_node)
			value = self._binary_values(ctx, op[:-1], old, right)
		if is_member:
			self.set_prop(ctx, obj, key, value)
		else:
			ctx.env.set(target[1], value, ctx)
		return value

	def _eval_update(self, ctx, node):
		op = node[1]
		prefix = node[2]
		target = node[3]
		delta = 1 if op == "++" else -1
		if target[0] == "id":
			old = ctx.env.get(target[1], ctx)
			number = to_number(ctx, old)
			new = number + delta
			if isinstance(number, float) and math.isnan(number):
				new = number
			ctx.env.set(target[1], new, ctx)
			return new if prefix else number
		if target[0] == "member":
			obj = yield from self._eval_expr(ctx, target[1])
			if target[3]:
				key = yield from self._eval_expr(ctx, target[2])
			else:
				key = target[2][1]
			if obj is UNDEFINED or obj is None:
				raise self.error("TypeError", "Cannot set properties of %s" % to_string(ctx, obj))
			old = self.get_prop(ctx, obj, key)
			number = to_number(ctx, old)
			new = number + delta
			if isinstance(number, float) and math.isnan(number):
				new = number
			self.set_prop(ctx, obj, key, new)
			return new if prefix else number
		raise self.error("ReferenceError", "Invalid left-hand side in assignment")

	def _eval_class(self, ctx, node):
		_, name, parent_node, members = node
		parent = None
		if parent_node is not None:
			parent = yield from self._eval_expr(ctx, parent_node)
			if parent is not None and not isinstance(parent, (JSFunction, JSNative)):
				raise self.error("TypeError", "Class extends value is not a constructor or null")
		class_env = Environment(self, ctx.env, None, is_function=False)
		if name:
			class_env.bindings[name] = Binding(UNDEFINED, "const", False)
		class_ctx = ctx.child(class_env)
		parent_proto = self.object_proto
		if parent is not None:
			parent_proto = self.get_prop(ctx, parent, "prototype")
			if not isinstance(parent_proto, JSObject):
				parent_proto = self.object_proto
		elif parent_node is not None:
			parent_proto = None
		proto = JSObject(parent_proto, "Object")

		descs = []
		constructor_node = None
		for member in members:
			kind = member[0]
			if kind == "method":
				_, key, computed, func_node, is_static, accessor = member
				if computed:
					key_value = yield from self._eval_expr(class_ctx, key)
					key = to_key(ctx, key_value)
				else:
					key = str(key)
				if not is_static and accessor == "method" and key == "constructor":
					constructor_node = func_node
				else:
					descs.append(("method", key, func_node, bool(is_static), accessor))
			else:
				_, key, computed, init_node, is_static, _unused = member
				if computed:
					key_value = yield from self._eval_expr(class_ctx, key)
					key = to_key(ctx, key_value)
				else:
					key = str(key)
				descs.append(("field", key, init_node, bool(is_static)))

		instance_fields = [(desc[1], desc[2]) for desc in descs if desc[0] == "field" and not desc[3]]
		if constructor_node is not None:
			class_fn = JSFunction(
				self, name or "", constructor_node[2], constructor_node[3], class_env,
				dict(constructor_node[4] or {}), is_class=True, home_object=proto,
			)
		else:
			class_fn = JSFunction(self, name or "", [], None, class_env, {}, is_class=True, home_object=proto)
		class_fn.is_class = True
		class_fn.superclass = parent
		class_fn.fields = instance_fields
		class_fn._prototype_object = proto
		if parent is not None and isinstance(parent, JSObject):
			class_fn.proto = parent
		if name:
			class_env.initialize(name, class_fn)
		proto.props["constructor"] = class_fn

		for desc in descs:
			if desc[0] == "method":
				_, key, func_node, is_static, accessor = desc
				fn = self._make_func_from_ast(class_ctx, func_node, key, home_object=class_fn if is_static else proto)
				fn.lexical_this = UNDEFINED
				target = class_fn if is_static else proto
				if accessor == "get":
					target.getters[key] = fn
				elif accessor == "set":
					target.setters[key] = fn
				else:
					target.props[key] = fn
			else:
				_, key, init_node, is_static = desc
				if is_static:
					static_ctx = class_ctx.child(this=class_fn)
					if init_node is None:
						value = UNDEFINED
					else:
						value = yield from self._eval_expr(static_ctx, init_node)
					class_fn.props[key] = value
		return class_fn



# ---------------------------------------------------------------------------
# Built-in objects
# ---------------------------------------------------------------------------

def _native(rt, name, fn, length=0, construct=None):
	return JSNative(rt, name, fn, length, construct)


def _method(rt, target, name, fn, length=0):
	target.props[name] = _native(rt, name, fn, length)


def _arg(args, index, default=UNDEFINED):
	return args[index] if index < len(args) else default


def _box(rt, value):
	if isinstance(value, str):
		wrapper = JSPrimitiveWrapper(rt, rt.string_proto, value, "String")
	elif isinstance(value, bool):
		wrapper = JSPrimitiveWrapper(rt, rt.boolean_proto, value, "Boolean")
	elif is_number(value):
		wrapper = JSPrimitiveWrapper(rt, rt.number_proto, value, "Number")
	else:
		wrapper = JSPrimitiveWrapper(rt, rt.object_proto, value, "Object")
	return wrapper


def _array_like_values(rt, ctx, value):
	if value is UNDEFINED or value is None:
		return []
	if isinstance(value, JSArray):
		return value.values()
	if isinstance(value, str):
		return list(value)
	if isinstance(value, JSSet):
		return list(value.values)
	if isinstance(value, JSMap):
		return [JSArray(rt, [k, v]) for k, v in value.entries]
	if isinstance(value, JSObject):
		length_val = rt.get_prop(ctx, value, "length")
		if is_number(length_val):
			length = int(to_uint32(ctx, length_val))
			if length > 200000:
				raise rt.error("RangeError", "Invalid array length")
			return [rt.get_prop(ctx, value, str(i)) for i in range(length)]
		try:
			return rt.iterate_values(ctx, value)
		except ThrowSignal:
			return []
	return []


def _this_array(rt, ctx, this):
	if isinstance(this, JSArray):
		return this
	if this is UNDEFINED or this is None:
		raise rt.error("TypeError", "Array.prototype method called on null or undefined")
	if isinstance(this, (JSObject, str, JSSet, JSMap)):
		return JSArray(rt, _array_like_values(rt, ctx, this))
	raise rt.error("TypeError", "Array.prototype method called on incompatible receiver")


def _this_string(rt, ctx, this):
	if this is UNDEFINED or this is None:
		raise rt.error("TypeError", "String.prototype method called on null or undefined")
	if isinstance(this, JSPrimitiveWrapper):
		return to_string(ctx, this.primitive)
	if isinstance(this, JSObject):
		return to_string(ctx, this)
	if isinstance(this, str):
		return this
	return to_string(ctx, this)


def _this_number(rt, ctx, this):
	if this is UNDEFINED or this is None:
		raise rt.error("TypeError", "Number.prototype method called on null or undefined")
	return to_number(ctx, this)


def _has_own(rt, ctx, obj, key):
	key = to_key(ctx, key)
	if isinstance(obj, str):
		return key == "length" or (array_index(key) is not None and array_index(key) < len(obj))
	if isinstance(obj, JSPrimitiveWrapper) and isinstance(obj.primitive, str):
		if key == "length" or (array_index(key) is not None and array_index(key) < len(obj.primitive)):
			return True
	if isinstance(obj, JSObject):
		return obj.has_own(key)
	return False


def _install_builtins(rt):
	rt.global_object.props["globalThis"] = rt.global_object
	rt.global_object.props["window"] = rt.global_object
	rt.global_object.props["self"] = rt.global_object
	rt.global_object.props["top"] = rt.global_object
	rt.global_object.props["parent"] = rt.global_object
	rt.global_object.props["frames"] = rt.global_object
	rt.global_object.props["undefined"] = UNDEFINED
	rt.global_object.props["NaN"] = float("nan")
	rt.global_object.props["Infinity"] = float("inf")
	rt.global_object.nonwritable.update({"undefined", "NaN", "Infinity"})
	_install_object_array(rt)
	_install_functions(rt)
	_install_string_number_math(rt)
	_install_json_date_regexp(rt)
	_install_collections_promises(rt)
	_install_console_timers_globals(rt)


def _install_object_array(rt):
	# ---------------- Object ----------------
	def object_call(ctx, this, args):
		value = _arg(args, 0)
		if value is UNDEFINED or value is None:
			return JSObject(rt.object_proto, "Object")
		if isinstance(value, JSObject):
			return value
		return _box(rt, value)

	Object = _native(rt, "Object", object_call, 1, lambda ctx, args: object_call(ctx, UNDEFINED, args))
	Object.props["prototype"] = rt.object_proto
	rt.object_proto.props["constructor"] = Object
	rt.global_object.props["Object"] = Object

	# __proto__ accessor installed on Object.prototype
	def proto_get(ctx, this, args):
		if isinstance(this, JSObject):
			return this.proto
		if isinstance(this, str):
			return rt.string_proto
		if isinstance(this, bool):
			return rt.boolean_proto
		if is_number(this):
			return rt.number_proto
		return None

	def proto_set(ctx, this, args):
		if isinstance(this, JSObject):
			value = _arg(args, 0)
			if value is None or isinstance(value, JSObject):
				this.proto = value
		return UNDEFINED

	rt.object_proto.getters["__proto__"] = _native(rt, "get __proto__", proto_get)
	rt.object_proto.setters["__proto__"] = _native(rt, "set __proto__", proto_set)

	def own_keys_list(ctx, obj, enumerable_only=True):
		if obj is UNDEFINED or obj is None:
			raise rt.error("TypeError", "Cannot convert undefined or null to object")
		if isinstance(obj, str):
			return ["%d" % i for i in range(len(obj))]
		if isinstance(obj, JSPrimitiveWrapper) and isinstance(obj.primitive, str):
			return ["%d" % i for i in range(len(obj.primitive))]
		if isinstance(obj, JSObject):
			keys = obj.own_keys()
			if not enumerable_only and isinstance(obj, JSArray):
				keys = keys + ["length"]
			return keys
		return []

	def object_keys(ctx, this, args):
		return JSArray(rt, own_keys_list(ctx, _arg(args, 0)))

	def object_values(ctx, this, args):
		obj = _arg(args, 0)
		keys = own_keys_list(ctx, obj)
		return JSArray(rt, [rt.get_prop(ctx, obj, key) for key in keys])

	def object_entries(ctx, this, args):
		obj = _arg(args, 0)
		keys = own_keys_list(ctx, obj)
		return JSArray(rt, [JSArray(rt, [key, rt.get_prop(ctx, obj, key)]) for key in keys])

	Object.props["keys"] = _native(rt, "keys", object_keys, 1)
	Object.props["values"] = _native(rt, "values", object_values, 1)
	Object.props["entries"] = _native(rt, "entries", object_entries, 1)

	def object_assign(ctx, this, args):
		target = _arg(args, 0)
		if target is UNDEFINED or target is None:
			raise rt.error("TypeError", "Cannot convert undefined or null to object")
		for source in args[1:]:
			if source is UNDEFINED or source is None:
				continue
			if isinstance(source, str):
				for i, ch in enumerate(source):
					rt.set_prop(ctx, target, str(i), ch)
			elif isinstance(source, JSObject):
				for key in rt.enumerable_own_keys(source):
					rt.set_prop(ctx, target, key, rt.get_prop(ctx, source, key))
		return target

	Object.props["assign"] = _native(rt, "assign", object_assign, 2)

	def object_create(ctx, this, args):
		proto = _arg(args, 0)
		if proto is not None and not isinstance(proto, JSObject):
			raise rt.error("TypeError", "Object prototype may only be an Object or null")
		obj = JSObject(proto, "Object")
		props = _arg(args, 1)
		if isinstance(props, JSObject):
			for key in props.own_keys():
				descriptor = rt.get_prop(ctx, props, key)
				_define_property(rt, ctx, obj, key, descriptor)
		return obj

	Object.props["create"] = _native(rt, "create", object_create, 2)

	def object_get_proto(ctx, this, args):
		obj = _arg(args, 0)
		if obj is UNDEFINED or obj is None:
			raise rt.error("TypeError", "Cannot convert undefined or null to object")
		if isinstance(obj, JSObject):
			return obj.proto
		if isinstance(obj, str):
			return rt.string_proto
		if isinstance(obj, bool):
			return rt.boolean_proto
		if is_number(obj):
			return rt.number_proto
		return rt.object_proto

	Object.props["getPrototypeOf"] = _native(rt, "getPrototypeOf", object_get_proto, 1)

	def object_set_proto(ctx, this, args):
		obj = _arg(args, 0)
		proto = _arg(args, 1)
		if obj is UNDEFINED or obj is None:
			raise rt.error("TypeError", "Object.setPrototypeOf called on null or undefined")
		if proto is not None and not isinstance(proto, JSObject):
			raise rt.error("TypeError", "Object prototype may only be an Object or null")
		if isinstance(obj, JSObject):
			obj.proto = proto
		return obj

	Object.props["setPrototypeOf"] = _native(rt, "setPrototypeOf", object_set_proto, 2)

	def object_define_property(ctx, this, args):
		obj = _arg(args, 0)
		if not isinstance(obj, JSObject):
			raise rt.error("TypeError", "Object.defineProperty called on non-object")
		_define_property(rt, ctx, obj, _arg(args, 1), _arg(args, 2))
		return obj

	Object.props["defineProperty"] = _native(rt, "defineProperty", object_define_property, 3)

	def object_define_properties(ctx, this, args):
		obj = _arg(args, 0)
		if not isinstance(obj, JSObject):
			raise rt.error("TypeError", "Object.defineProperties called on non-object")
		props = _arg(args, 1)
		if isinstance(props, JSObject):
			for key in props.own_keys():
				_define_property(rt, ctx, obj, key, rt.get_prop(ctx, props, key))
		return obj

	Object.props["defineProperties"] = _native(rt, "defineProperties", object_define_properties, 2)

	def object_get_own_descriptor(ctx, this, args):
		obj = _arg(args, 0)
		if obj is UNDEFINED or obj is None:
			raise rt.error("TypeError", "Cannot convert undefined or null to object")
		key = to_key(ctx, _arg(args, 1))
		if not isinstance(obj, JSObject):
			if _has_own(rt, ctx, obj, key):
				return JSObject(rt.object_proto, "Object") if False else _descriptor_object(rt, ctx, value=rt.get_prop(ctx, obj, key))
			return UNDEFINED
		if isinstance(obj, JSArray):
			if key == "length":
				desc = JSObject(rt.object_proto, "Object")
				desc.props.update({"value": len(obj.items), "writable": True, "enumerable": False, "configurable": False})
				return desc
			idx = array_index(key)
			if idx is not None:
				if idx < len(obj.items) and obj.items[idx] is not HOLE:
					return _descriptor_object(rt, ctx, value=obj.items[idx])
				return UNDEFINED
		if key in obj.getters or key in obj.setters:
			desc = JSObject(rt.object_proto, "Object")
			desc.props["get"] = obj.getters.get(key, UNDEFINED)
			desc.props["set"] = obj.setters.get(key, UNDEFINED)
			desc.props["enumerable"] = True
			desc.props["configurable"] = True
			return desc
		if key in obj.props:
			return _descriptor_object(rt, ctx, value=obj.props[key], writable=key not in obj.nonwritable)
		if obj.has_own(key):
			return _descriptor_object(rt, ctx, value=rt.get_prop(ctx, obj, key))
		return UNDEFINED

	Object.props["getOwnPropertyDescriptor"] = _native(rt, "getOwnPropertyDescriptor", object_get_own_descriptor, 2)

	def object_get_own_names(ctx, this, args):
		obj = _arg(args, 0)
		if obj is UNDEFINED or obj is None:
			raise rt.error("TypeError", "Cannot convert undefined or null to object")
		if isinstance(obj, str):
			return JSArray(rt, ["%d" % i for i in range(len(obj))] + ["length"])
		if isinstance(obj, JSObject):
			keys = list(obj.own_keys())
			if isinstance(obj, JSArray):
				keys.append("length")
			elif isinstance(obj, JSFunction):
				for extra in ("length", "name", "prototype"):
					if rt.has_prop(ctx, obj, extra) and extra not in keys:
						keys.append(extra)
			elif isinstance(obj, JSNative):
				for extra in ("length", "name"):
					if extra not in keys:
						keys.append(extra)
			return JSArray(rt, keys)
		return JSArray(rt, [])

	Object.props["getOwnPropertyNames"] = _native(rt, "getOwnPropertyNames", object_get_own_names, 1)
	Object.props["getOwnPropertySymbols"] = _native(rt, "getOwnPropertySymbols", lambda ctx, this, args: JSArray(rt, []), 1)

	def object_is(ctx, this, args):
		a = _arg(args, 0)
		b = _arg(args, 1)
		if is_number(a) and is_number(b):
			fa, fb = float(a), float(b)
			if math.isnan(fa) and math.isnan(fb):
				return True
			if fa == 0 and fb == 0:
				return math.copysign(1.0, fa) == math.copysign(1.0, fb)
		return strict_equal(a, b)

	Object.props["is"] = _native(rt, "is", object_is, 2)

	def object_has_own(ctx, this, args):
		obj = _arg(args, 0)
		if obj is UNDEFINED or obj is None:
			raise rt.error("TypeError", "Cannot convert undefined or null to object")
		return _has_own(rt, ctx, obj, _arg(args, 1))

	Object.props["hasOwn"] = _native(rt, "hasOwn", object_has_own, 2)

	def object_freeze(ctx, this, args):
		obj = _arg(args, 0)
		if isinstance(obj, JSObject):
			setattr(obj, "frozen", True)
			obj.nonwritable.update(obj.own_keys())
		return obj

	Object.props["freeze"] = _native(rt, "freeze", object_freeze, 1)
	Object.props["seal"] = _native(rt, "seal", object_freeze, 1)
	Object.props["preventExtensions"] = _native(rt, "preventExtensions", object_freeze, 1)
	Object.props["isFrozen"] = _native(rt, "isFrozen", lambda ctx, this, args: isinstance(_arg(args, 0), JSObject) and bool(getattr(_arg(args, 0), "frozen", False)), 1)
	Object.props["isSealed"] = Object.props["isFrozen"]
	Object.props["isExtensible"] = _native(rt, "isExtensible", lambda ctx, this, args: not (isinstance(_arg(args, 0), JSObject) and bool(getattr(_arg(args, 0), "frozen", False))), 1)

	def object_from_entries(ctx, this, args):
		obj = JSObject(rt.object_proto, "Object")
		for pair in rt.iterate_values(ctx, _arg(args, 0)):
			if not isinstance(pair, JSObject):
				raise rt.error("TypeError", "Iterator value is not an entry object")
			key = rt.get_prop(ctx, pair, "0")
			value = rt.get_prop(ctx, pair, "1")
			obj.props[to_key(ctx, key)] = value
		return obj

	Object.props["fromEntries"] = _native(rt, "fromEntries", object_from_entries, 1)

	def object_proto_to_string(ctx, this, args):
		if this is UNDEFINED:
			return "[object Undefined]"
		if this is None:
			return "[object Null]"
		if isinstance(this, bool):
			return "[object Boolean]"
		if is_number(this):
			return "[object Number]"
		if isinstance(this, str):
			return "[object String]"
		if isinstance(this, JSPrimitiveWrapper):
			return "[object %s]" % this.class_name
		if isinstance(this, JSObject):
			cls = getattr(this, "class_name", "Object")
			if cls in ("global",):
				cls = "global"
			return "[object %s]" % cls
		return "[object Object]"

	def object_proto_value_of(ctx, this, args):
		if this is UNDEFINED or this is None:
			raise rt.error("TypeError", "Object.prototype.valueOf called on null or undefined")
		if isinstance(this, JSObject):
			return this
		return _box(rt, this)

	def object_proto_has_own(ctx, this, args):
		if this is UNDEFINED or this is None:
			return False
		return _has_own(rt, ctx, this, _arg(args, 0))

	def object_proto_is_proto(ctx, this, args):
		value = _arg(args, 0)
		if not isinstance(this, JSObject) or not isinstance(value, JSObject):
			return False
		holder = value.proto
		while holder is not None:
			if holder is this:
				return True
			holder = holder.proto if isinstance(holder, JSObject) else None
		return False

	def object_proto_prop_enum(ctx, this, args):
		if this is UNDEFINED or this is None:
			return False
		return _has_own(rt, ctx, this, _arg(args, 0))

	def object_proto_locale(ctx, this, args):
		toString = rt.get_prop(ctx, this, "toString")
		return rt.call(ctx, toString, this, [])

	_method(rt, rt.object_proto, "toString", object_proto_to_string, 0)
	_method(rt, rt.object_proto, "toLocaleString", object_proto_locale, 0)
	_method(rt, rt.object_proto, "valueOf", object_proto_value_of, 0)
	_method(rt, rt.object_proto, "hasOwnProperty", object_proto_has_own, 1)
	_method(rt, rt.object_proto, "isPrototypeOf", object_proto_is_proto, 1)
	_method(rt, rt.object_proto, "propertyIsEnumerable", object_proto_prop_enum, 1)

	# ---------------- Array ----------------
	def array_create(ctx, args):
		if len(args) == 1 and is_number(args[0]):
			length_val = to_number(ctx, args[0])
			length = 0 if (isinstance(length_val, float) and math.isnan(length_val)) else int(length_val)
			if length < 0 or length != length_val or (isinstance(length_val, float) and math.isinf(length_val)) or length > 4294967295:
				raise rt.error("RangeError", "Invalid array length")
			return JSArray(rt, [HOLE] * length)
		return JSArray(rt, list(args))

	Array = _native(rt, "Array", lambda ctx, this, args: array_create(ctx, args), 1, array_create)
	Array.props["prototype"] = rt.array_proto
	rt.array_proto.props["constructor"] = Array
	rt.global_object.props["Array"] = Array
	Array.props["isArray"] = _native(rt, "isArray", lambda ctx, this, args: isinstance(_arg(args, 0), JSArray), 1)

	def array_from(ctx, this, args):
		source = _arg(args, 0)
		values = _array_like_values(rt, ctx, source)
		map_fn = _arg(args, 1)
		this_arg = _arg(args, 2)
		if map_fn is not UNDEFINED:
			if not is_callable(map_fn):
				raise rt.error("TypeError", "%s is not a function" % rt.inspect(ctx, map_fn))
			values = [rt.call(ctx, map_fn, this_arg, [value, index]) for index, value in enumerate(values)]
		return JSArray(rt, values)

	Array.props["from"] = _native(rt, "from", array_from, 1)
	Array.props["of"] = _native(rt, "of", lambda ctx, this, args: JSArray(rt, list(args)), 0)

	def a_push(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		arr.items.extend(args)
		return len(arr.items)

	def a_pop(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		if not arr.items:
			return UNDEFINED
		value = arr.items.pop()
		return UNDEFINED if value is HOLE else value

	def a_shift(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		if not arr.items:
			return UNDEFINED
		value = arr.items.pop(0)
		return UNDEFINED if value is HOLE else value

	def a_unshift(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		arr.items[0:0] = list(args)
		return len(arr.items)

	def _rel_index(ctx, raw, length, default=0):
		if raw is UNDEFINED:
			return default
		try:
			num = to_integer(ctx, raw)
		except Exception:
			num = 0
		if isinstance(num, float) and math.isnan(num):
			num = 0
		num = int(num)
		if num < 0:
			return max(length + num, 0)
		return min(num, length) if default >= 0 else num

	def a_slice(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		length = len(arr.items)
		start = _rel_index(ctx, _arg(args, 0), length, 0)
		end_raw = _arg(args, 1)
		end = length if end_raw is UNDEFINED else _rel_index(ctx, end_raw, length, 0)
		if end < start:
			end = start
		return JSArray(rt, arr.items[start:end])

	def a_splice(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		length = len(arr.items)
		start = _rel_index(ctx, _arg(args, 0), length, 0)
		if len(args) < 2:
			delete_count = length - start
		else:
			try:
				delete_count = int(to_integer(ctx, args[1]))
			except Exception:
				delete_count = 0
			delete_count = max(0, min(delete_count, length - start))
		insert = list(args[2:])
		removed = arr.items[start:start + delete_count]
		arr.items[start:start + delete_count] = insert
		return JSArray(rt, removed)

	def a_concat(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		items = list(arr.items)
		for arg in args:
			if isinstance(arg, JSArray):
				items.extend(arg.items)
			else:
				items.append(arg)
		return JSArray(rt, items)

	def a_join(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		sep = _arg(args, 0)
		separator = "," if sep is UNDEFINED else to_string(ctx, sep)
		parts = []
		for item in arr.values():
			if item is UNDEFINED or item is None:
				parts.append("")
			else:
				parts.append(to_string(ctx, item))
		return separator.join(parts)

	def a_to_string(ctx, this, args):
		join = rt.get_prop(ctx, this, "join")
		if is_callable(join):
			return rt.call(ctx, join, this, [])
		return "[object Array]"

	def a_index_of(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		search = _arg(args, 0)
		length = len(arr.items)
		start = 0
		if len(args) > 1:
			start = int(to_integer(ctx, args[1]))
			if start < 0:
				start = max(length + start, 0)
		for i in range(start, length):
			item = arr.items[i]
			if item is HOLE:
				continue
			if strict_equal(item, search):
				return i
		return -1

	def a_last_index_of(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		search = _arg(args, 0)
		length = len(arr.items)
		start = length - 1
		if len(args) > 1:
			start = int(to_integer(ctx, args[1]))
			if start < 0:
				start = length + start
			start = min(start, length - 1)
		for i in range(start, -1, -1):
			item = arr.items[i]
			if item is HOLE:
				continue
			if strict_equal(item, search):
				return i
		return -1

	def _same_value_zero(a, b):
		if is_number(a) and is_number(b) and math.isnan(float(a)) and math.isnan(float(b)):
			return True
		return strict_equal(a, b)

	def a_includes(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		search = _arg(args, 0)
		length = len(arr.items)
		start = 0
		if len(args) > 1:
			start = int(to_integer(ctx, args[1]))
			if start < 0:
				start = max(length + start, 0)
		for i in range(start, length):
			item = UNDEFINED if arr.items[i] is HOLE else arr.items[i]
			if _same_value_zero(item, search):
				return True
		return False

	def a_for_each(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		callback = _arg(args, 0)
		this_arg = _arg(args, 1)
		if not is_callable(callback):
			raise rt.error("TypeError", "%s is not a function" % rt.inspect(ctx, callback))
		for i in range(len(arr.items)):
			if i >= len(arr.items):
				break
			if arr.items[i] is HOLE:
				continue
			try:
				rt.call(ctx, callback, this_arg, [arr.items[i], i, arr])
			except ThrowSignal:
				raise
		return UNDEFINED

	def a_map(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		callback = _arg(args, 0)
		this_arg = _arg(args, 1)
		if not is_callable(callback):
			raise rt.error("TypeError", "%s is not a function" % rt.inspect(ctx, callback))
		result = [HOLE] * len(arr.items)
		for i in range(len(arr.items)):
			if arr.items[i] is HOLE:
				continue
			result[i] = rt.call(ctx, callback, this_arg, [arr.items[i], i, arr])
		return JSArray(rt, result)

	def a_filter(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		callback = _arg(args, 0)
		this_arg = _arg(args, 1)
		if not is_callable(callback):
			raise rt.error("TypeError", "%s is not a function" % rt.inspect(ctx, callback))
		copy = list(arr.items)
		result = []
		for i, item in enumerate(copy):
			if item is HOLE:
				continue
			if to_boolean(rt.call(ctx, callback, this_arg, [item, i, arr])):
				result.append(item)
		return JSArray(rt, result)

	def a_reduce(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		callback = _arg(args, 0)
		if not is_callable(callback):
			raise rt.error("TypeError", "%s is not a function" % rt.inspect(ctx, callback))
		items = list(arr.items)
		index = 0
		if len(args) > 1:
			acc = args[1]
		else:
			while index < len(items) and items[index] is HOLE:
				index += 1
			if index >= len(items):
				raise rt.error("TypeError", "Reduce of empty array with no initial value")
			acc = items[index]
			index += 1
		while index < len(items):
			item = items[index]
			if item is not HOLE:
				acc = rt.call(ctx, callback, UNDEFINED, [acc, item, index, arr])
			index += 1
		return acc

	def a_reduce_right(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		callback = _arg(args, 0)
		if not is_callable(callback):
			raise rt.error("TypeError", "%s is not a function" % rt.inspect(ctx, callback))
		items = list(arr.items)
		index = len(items) - 1
		if len(args) > 1:
			acc = args[1]
		else:
			while index >= 0 and items[index] is HOLE:
				index -= 1
			if index < 0:
				raise rt.error("TypeError", "Reduce of empty array with no initial value")
			acc = items[index]
			index -= 1
		while index >= 0:
			item = items[index]
			if item is not HOLE:
				acc = rt.call(ctx, callback, UNDEFINED, [acc, item, index, arr])
			index -= 1
		return acc

	def a_find(ctx, this, args, from_end=False):
		arr = _this_array(rt, ctx, this)
		callback = _arg(args, 0)
		this_arg = _arg(args, 1)
		if not is_callable(callback):
			raise rt.error("TypeError", "%s is not a function" % rt.inspect(ctx, callback))
		indices = range(len(arr.items) - 1, -1, -1) if from_end else range(len(arr.items))
		for i in indices:
			item = UNDEFINED if arr.items[i] is HOLE else arr.items[i]
			if to_boolean(rt.call(ctx, callback, this_arg, [item, i, arr])):
				return item
		return UNDEFINED

	def a_find_index(ctx, this, args, from_end=False):
		arr = _this_array(rt, ctx, this)
		callback = _arg(args, 0)
		this_arg = _arg(args, 1)
		if not is_callable(callback):
			raise rt.error("TypeError", "%s is not a function" % rt.inspect(ctx, callback))
		indices = range(len(arr.items) - 1, -1, -1) if from_end else range(len(arr.items))
		for i in indices:
			item = UNDEFINED if arr.items[i] is HOLE else arr.items[i]
			if to_boolean(rt.call(ctx, callback, this_arg, [item, i, arr])):
				return i
		return -1

	def a_some(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		callback = _arg(args, 0)
		this_arg = _arg(args, 1)
		if not is_callable(callback):
			raise rt.error("TypeError", "%s is not a function" % rt.inspect(ctx, callback))
		for i in range(len(arr.items)):
			if arr.items[i] is HOLE:
				continue
			if to_boolean(rt.call(ctx, callback, this_arg, [arr.items[i], i, arr])):
				return True
		return False

	def a_every(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		callback = _arg(args, 0)
		this_arg = _arg(args, 1)
		if not is_callable(callback):
			raise rt.error("TypeError", "%s is not a function" % rt.inspect(ctx, callback))
		for i in range(len(arr.items)):
			if arr.items[i] is HOLE:
				continue
			if not to_boolean(rt.call(ctx, callback, this_arg, [arr.items[i], i, arr])):
				return False
		return True

	def a_fill(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		value = _arg(args, 0)
		length = len(arr.items)
		start = _rel_index(ctx, _arg(args, 1), length, 0)
		end_raw = _arg(args, 2)
		end = length if end_raw is UNDEFINED else _rel_index(ctx, end_raw, length, 0)
		for i in range(start, end):
			arr.items[i] = value
		return arr

	def a_reverse(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		arr.items.reverse()
		return arr

	def a_sort(ctx, this, args):
		import functools
		arr = _this_array(rt, ctx, this)
		compare = _arg(args, 0)
		if compare is not UNDEFINED and not is_callable(compare):
			raise rt.error("TypeError", "The comparison function must be either a function or undefined")
		holes = sum(1 for item in arr.items if item is HOLE)
		defined = [item for item in arr.items if item is not HOLE and item is not UNDEFINED]
		undefineds = [item for item in arr.items if item is UNDEFINED]

		def cmp(a, b):
			if compare is not UNDEFINED:
				result = to_number(ctx, rt.call(ctx, compare, UNDEFINED, [a, b]))
				if isinstance(result, float) and math.isnan(result):
					return 0
				return -1 if result < 0 else (1 if result > 0 else 0)
			sa, sb = to_string(ctx, a), to_string(ctx, b)
			return -1 if sa < sb else (1 if sa > sb else 0)

		defined.sort(key=functools.cmp_to_key(cmp))
		arr.items = defined + undefineds + [HOLE] * holes
		return arr

	def _flatten(values, depth, out):
		for item in values:
			if isinstance(item, JSArray) and depth > 0:
				_flatten(item.values(), depth - 1, out)
			else:
				out.append(item)

	def a_flat(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		raw_depth = _arg(args, 0)
		if raw_depth is UNDEFINED:
			depth = 1
		else:
			depth_num = to_number(ctx, raw_depth)
			depth = 1000 if (isinstance(depth_num, float) and math.isinf(depth_num) and depth_num > 0) else int(depth_num) if not (isinstance(depth_num, float) and math.isnan(depth_num)) else 0
		out = []
		_flatten(arr.values(), depth, out)
		return JSArray(rt, out)

	def a_flat_map(ctx, this, args):
		mapped = a_map(ctx, this, args)
		return a_flat(ctx, mapped, [1])

	def a_at(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		index = int(to_integer(ctx, _arg(args, 0)))
		if index < 0:
			index += len(arr.items)
		if index < 0 or index >= len(arr.items):
			return UNDEFINED
		item = arr.items[index]
		return UNDEFINED if item is HOLE else item

	def a_copy_within(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		length = len(arr.items)
		target = int(to_integer(ctx, _arg(args, 0)))
		if target < 0:
			target = max(length + target, 0)
		else:
			target = min(target, length)
		start = _rel_index(ctx, _arg(args, 1), length, 0)
		end_raw = _arg(args, 2)
		end = length if end_raw is UNDEFINED else _rel_index(ctx, end_raw, length, 0)
		segment = arr.items[start:end]
		for i, item in enumerate(segment):
			if target + i >= length:
				break
			arr.items[target + i] = item
		return arr

	def a_keys(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		return JSArray(rt, list(range(len(arr.items))))

	def a_values(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		return JSArray(rt, arr.values())

	def a_entries(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		return JSArray(rt, [JSArray(rt, [i, item]) for i, item in enumerate(arr.values())])

	def a_to_reversed(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		return JSArray(rt, list(reversed(arr.items)))

	def a_to_sorted(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		copy = JSArray(rt, list(arr.items))
		a_sort(ctx, copy, args)
		return copy

	def a_to_spliced(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		copy = JSArray(rt, list(arr.items))
		a_splice(ctx, copy, args)
		return copy

	def a_with(ctx, this, args):
		arr = _this_array(rt, ctx, this)
		index = int(to_integer(ctx, _arg(args, 0)))
		if index < 0:
			index += len(arr.items)
		if index < 0 or index >= len(arr.items):
			raise rt.error("RangeError", "Invalid index")
		copy = JSArray(rt, list(arr.items))
		copy.items[index] = _arg(args, 1)
		return copy

	def a_to_locale_string(ctx, this, args):
		return a_join(ctx, this, [])

	_method(rt, rt.array_proto, "push", a_push, 1)
	_method(rt, rt.array_proto, "pop", a_pop, 0)
	_method(rt, rt.array_proto, "shift", a_shift, 0)
	_method(rt, rt.array_proto, "unshift", a_unshift, 1)
	_method(rt, rt.array_proto, "slice", a_slice, 2)
	_method(rt, rt.array_proto, "splice", a_splice, 2)
	_method(rt, rt.array_proto, "concat", a_concat, 1)
	_method(rt, rt.array_proto, "join", a_join, 1)
	_method(rt, rt.array_proto, "toString", a_to_string, 0)
	_method(rt, rt.array_proto, "toLocaleString", a_to_locale_string, 0)
	_method(rt, rt.array_proto, "indexOf", a_index_of, 1)
	_method(rt, rt.array_proto, "lastIndexOf", a_last_index_of, 1)
	_method(rt, rt.array_proto, "includes", a_includes, 1)
	_method(rt, rt.array_proto, "forEach", a_for_each, 1)
	_method(rt, rt.array_proto, "map", a_map, 1)
	_method(rt, rt.array_proto, "filter", a_filter, 1)
	_method(rt, rt.array_proto, "reduce", a_reduce, 1)
	_method(rt, rt.array_proto, "reduceRight", a_reduce_right, 1)
	_method(rt, rt.array_proto, "find", lambda ctx, this, args: a_find(ctx, this, args, False), 1)
	_method(rt, rt.array_proto, "findLast", lambda ctx, this, args: a_find(ctx, this, args, True), 1)
	_method(rt, rt.array_proto, "findIndex", lambda ctx, this, args: a_find_index(ctx, this, args, False), 1)
	_method(rt, rt.array_proto, "findLastIndex", lambda ctx, this, args: a_find_index(ctx, this, args, True), 1)
	_method(rt, rt.array_proto, "some", a_some, 1)
	_method(rt, rt.array_proto, "every", a_every, 1)
	_method(rt, rt.array_proto, "fill", a_fill, 1)
	_method(rt, rt.array_proto, "reverse", a_reverse, 0)
	_method(rt, rt.array_proto, "sort", a_sort, 1)
	_method(rt, rt.array_proto, "flat", a_flat, 0)
	_method(rt, rt.array_proto, "flatMap", a_flat_map, 1)
	_method(rt, rt.array_proto, "at", a_at, 1)
	_method(rt, rt.array_proto, "copyWithin", a_copy_within, 2)
	_method(rt, rt.array_proto, "keys", a_keys, 0)
	_method(rt, rt.array_proto, "values", a_values, 0)
	_method(rt, rt.array_proto, "entries", a_entries, 0)
	_method(rt, rt.array_proto, "toReversed", a_to_reversed, 0)
	_method(rt, rt.array_proto, "toSorted", a_to_sorted, 1)
	_method(rt, rt.array_proto, "toSpliced", a_to_spliced, 2)
	_method(rt, rt.array_proto, "with", a_with, 2)
	rt.array_proto.props["@@iterator"] = rt.array_proto.props["values"]


def _descriptor_object(rt, ctx, value=UNDEFINED, writable=True):
	desc = JSObject(rt.object_proto, "Object")
	desc.props["value"] = value
	desc.props["writable"] = writable
	desc.props["enumerable"] = True
	desc.props["configurable"] = True
	return desc


def _define_property(rt, ctx, obj, key, descriptor):
	key = to_key(ctx, key)
	if not isinstance(descriptor, JSObject):
		raise rt.error("TypeError", "Property description must be an object")
	has_get = rt.has_prop(ctx, descriptor, "get")
	has_set = rt.has_prop(ctx, descriptor, "set")
	has_value = rt.has_prop(ctx, descriptor, "value")
	if has_get:
		getter = rt.get_prop(ctx, descriptor, "get")
		if getter is UNDEFINED:
			obj.getters.pop(key, None)
		elif is_callable(getter):
			obj.getters[key] = getter
		else:
			raise rt.error("TypeError", "Getter must be a function")
	if has_set:
		setter = rt.get_prop(ctx, descriptor, "set")
		if setter is UNDEFINED:
			obj.setters.pop(key, None)
		elif is_callable(setter):
			obj.setters[key] = setter
		else:
			raise rt.error("TypeError", "Setter must be a function")
	if has_value:
		obj.props[key] = rt.get_prop(ctx, descriptor, "value")
		obj.getters.pop(key, None)
		obj.setters.pop(key, None)
	if rt.has_prop(ctx, descriptor, "writable"):
		writable = to_boolean(rt.get_prop(ctx, descriptor, "writable"))
		if writable:
			obj.nonwritable.discard(key)
		else:
			obj.nonwritable.add(key)


# ---------------------------------------------------------------------------
# Function
# ---------------------------------------------------------------------------

def _install_functions(rt):
	def function_ctor(ctx, this, args):
		if args:
			params = ",".join(to_string(ctx, arg) for arg in args[:-1])
			body = to_string(ctx, args[-1])
		else:
			params = ""
			body = ""
		source = "(function anonymous(" + params + ") {\n" + body + "\n})"
		try:
			ast = parse_script(source)
			func_node = ast[1][0][1]
		except (JSSyntaxError, IndexError, TypeError) as err:
			raise rt.error("SyntaxError", str(err) or "Invalid function body")
		fn = rt._make_func_from_ast(ctx, func_node, "anonymous")
		fn.closure = rt.global_env
		fn.flags.pop("named_expr", None)
		fn.name = "anonymous"
		return fn

	Function = _native(rt, "Function", function_ctor, 1, function_ctor)
	Function.props["prototype"] = rt.function_proto
	rt.function_proto.props["constructor"] = Function
	rt.global_object.props["Function"] = Function

	def fn_call(ctx, this, args):
		if not is_callable(this):
			raise rt.error("TypeError", "Function.prototype.call called on non-function")
		this_arg = _arg(args, 0)
		return rt.call(ctx, this, this_arg, list(args[1:]))

	def fn_apply(ctx, this, args):
		if not is_callable(this):
			raise rt.error("TypeError", "Function.prototype.apply called on non-function")
		this_arg = _arg(args, 0)
		arg_array = _arg(args, 1)
		if arg_array is UNDEFINED or arg_array is None:
			call_args = []
		else:
			call_args = _array_like_values(rt, ctx, arg_array)
		return rt.call(ctx, this, this_arg, call_args)

	def fn_bind(ctx, this, args):
		if not is_callable(this):
			raise rt.error("TypeError", "Function.prototype.bind called on non-function")
		target = this
		bound_this = _arg(args, 0)
		bound_args = list(args[1:])
		try:
			target_length = int(to_integer(ctx, rt.get_prop(ctx, target, "length")))
		except Exception:
			target_length = 0
		try:
			target_name = to_string(ctx, rt.get_prop(ctx, target, "name"))
		except ThrowSignal:
			target_name = ""
		construct_fn = None
		if isinstance(target, JSFunction):
			if not target.is_arrow and not target.is_async:
				construct_fn = lambda c, a: rt.construct(c, target, bound_args + list(a))
		elif isinstance(target, JSNative) and target.can_construct:
			construct_fn = lambda c, a: rt.construct(c, target, bound_args + list(a))

		def bound_call(c, _t, a):
			return rt.call(c, target, bound_this, bound_args + list(a))

		bound = JSNative(rt, ("bound " + target_name).strip(), bound_call, max(0, target_length - len(bound_args)), construct_fn)
		bound.name = ("bound " + target_name).strip()
		return bound

	def fn_to_string(ctx, this, args):
		if isinstance(this, JSFunction):
			if this.is_class:
				return "class %s {}" % (this.name or "")
			return "function %s() { [native code] }" % (this.name or "")
		if isinstance(this, JSNative):
			return "function %s() { [native code] }" % (this.name or "")
		raise rt.error("TypeError", "Function.prototype.toString requires a function")

	_method(rt, rt.function_proto, "call", fn_call, 1)
	_method(rt, rt.function_proto, "apply", fn_apply, 2)
	_method(rt, rt.function_proto, "bind", fn_bind, 1)
	_method(rt, rt.function_proto, "toString", fn_to_string, 0)


# ---------------------------------------------------------------------------
# String, Number, Boolean, Math
# ---------------------------------------------------------------------------

def _int_arg(ctx, raw, default=0):
	if raw is UNDEFINED:
		return default
	value = to_number(ctx, raw)
	if isinstance(value, float):
		if math.isnan(value):
			return 0
		if math.isinf(value):
			return 10 ** 18 if value > 0 else -(10 ** 18)
	return int(value)


def _clamp_index(index, length):
	if index < 0:
		return 0
	if index > length:
		return length
	return index


def _iterator_object(rt, values):
	items = list(values)
	state = {"index": 0}

	def next_method(ctx, this, args):
		result = JSObject(rt.object_proto, "Object")
		index = state["index"]
		if index >= len(items):
			result.props["value"] = UNDEFINED
			result.props["done"] = True
		else:
			state["index"] = index + 1
			result.props["value"] = items[index]
			result.props["done"] = False
		return result

	obj = JSObject(rt.object_proto, "Object")
	obj.props["next"] = _native(rt, "next", next_method, 0)
	obj.props["@@iterator"] = _native(rt, "@@iterator", lambda ctx, this, args: obj, 0)
	return obj


def _install_string_number_math(rt):
	# ---------------- String ----------------
	def string_call(ctx, this, args):
		if not args:
			return ""
		return to_string(ctx, args[0])

	def string_construct(ctx, args):
		value = "" if not args else to_string(ctx, args[0])
		return JSPrimitiveWrapper(rt, rt.string_proto, value, "String")

	String = _native(rt, "String", string_call, 1, string_construct)
	String.props["prototype"] = rt.string_proto
	rt.string_proto.props["constructor"] = String
	rt.global_object.props["String"] = String

	def string_from_char_code(ctx, this, args):
		chars = []
		for arg in args:
			code = int(to_uint32(ctx, arg)) & 0xFFFF
			chars.append(chr(code))
		return "".join(chars)

	def string_from_code_point(ctx, this, args):
		chars = []
		for arg in args:
			number = to_number(ctx, arg)
			if isinstance(number, float) and (math.isnan(number) or math.isinf(number) or number != int(number)):
				raise rt.error("RangeError", "Invalid code point %s" % js_number_to_string(number))
			code = int(number)
			if code < 0 or code > 0x10FFFF:
				raise rt.error("RangeError", "Invalid code point %d" % code)
			chars.append(chr(code))
		return "".join(chars)

	def string_raw(ctx, this, args):
		if not args:
			raise rt.error("TypeError", "Cannot convert undefined or null to object")
		template = args[0]
		raw = rt.get_prop(ctx, template, "raw")
		length = _int_arg(ctx, rt.get_prop(ctx, raw, "length"), 0)
		if length <= 0:
			return ""
		parts = []
		for i in range(length):
			parts.append(to_string(ctx, rt.get_prop(ctx, raw, str(i))))
			if i + 1 < length and i + 1 < len(args):
				parts.append(to_string(ctx, args[i + 1]))
		return "".join(parts)

	String.props["fromCharCode"] = _native(rt, "fromCharCode", string_from_char_code, 1)
	String.props["fromCodePoint"] = _native(rt, "fromCodePoint", string_from_code_point, 1)
	String.props["raw"] = _native(rt, "raw", string_raw, 1)

	def _s(ctx, this):
		if this is UNDEFINED or this is None:
			raise rt.error("TypeError", "String.prototype method called on null or undefined")
		if this is rt.string_proto:
			return ""
		if isinstance(this, str):
			return this
		if isinstance(this, JSPrimitiveWrapper) and isinstance(this.primitive, str):
			return this.primitive
		return to_string(ctx, this)

	def s_char_at(ctx, this, args):
		text = _s(ctx, this)
		index = _int_arg(ctx, _arg(args, 0), 0)
		if index < 0 or index >= len(text):
			return ""
		return text[index]

	def s_char_code_at(ctx, this, args):
		text = _s(ctx, this)
		index = _int_arg(ctx, _arg(args, 0), 0)
		if index < 0 or index >= len(text):
			return float("nan")
		return ord(text[index])

	def s_code_point_at(ctx, this, args):
		text = _s(ctx, this)
		index = _int_arg(ctx, _arg(args, 0), 0)
		if index < 0 or index >= len(text):
			return UNDEFINED
		return ord(text[index])

	def s_at(ctx, this, args):
		text = _s(ctx, this)
		index = _int_arg(ctx, _arg(args, 0), 0)
		if index < 0:
			index += len(text)
		if index < 0 or index >= len(text):
			return UNDEFINED
		return text[index]

	def s_index_of(ctx, this, args):
		text = _s(ctx, this)
		search = to_string(ctx, _arg(args, 0))
		position = _clamp_index(_int_arg(ctx, _arg(args, 1), 0), len(text)) if len(args) > 1 else 0
		return text.find(search, position)

	def s_last_index_of(ctx, this, args):
		text = _s(ctx, this)
		search = to_string(ctx, _arg(args, 0))
		if len(args) > 1:
			raw = to_number(ctx, args[1])
			if isinstance(raw, float) and math.isnan(raw):
				position = len(text)
			elif isinstance(raw, float) and math.isinf(raw):
				position = 0 if raw < 0 else len(text)
			else:
				position = _clamp_index(int(raw), len(text))
		else:
			position = len(text)
		if len(search) > len(text):
			return -1
		start = min(position, len(text) - len(search))
		for i in range(start, -1, -1):
			if text.startswith(search, i):
				return i
		return -1

	def s_includes(ctx, this, args):
		text = _s(ctx, this)
		search = to_string(ctx, _arg(args, 0))
		position = _clamp_index(_int_arg(ctx, _arg(args, 1), 0), len(text)) if len(args) > 1 else 0
		return text.find(search, position) != -1

	def s_starts_with(ctx, this, args):
		text = _s(ctx, this)
		search = to_string(ctx, _arg(args, 0))
		position = _clamp_index(_int_arg(ctx, _arg(args, 1), 0), len(text)) if len(args) > 1 else 0
		return text.startswith(search, position)

	def s_ends_with(ctx, this, args):
		text = _s(ctx, this)
		search = to_string(ctx, _arg(args, 0))
		if len(args) > 1 and args[1] is not UNDEFINED:
			end = _clamp_index(_int_arg(ctx, args[1], len(text)), len(text))
		else:
			end = len(text)
		return text.endswith(search, 0, end)

	def s_slice(ctx, this, args):
		text = _s(ctx, this)
		length = len(text)
		start = _int_arg(ctx, _arg(args, 0), 0)
		end = _int_arg(ctx, _arg(args, 1), length) if len(args) > 1 and args[1] is not UNDEFINED else length
		if start < 0:
			start = max(length + start, 0)
		else:
			start = min(start, length)
		if end < 0:
			end = max(length + end, 0)
		else:
			end = min(end, length)
		if end < start:
			return ""
		return text[start:end]

	def s_substring(ctx, this, args):
		text = _s(ctx, this)
		length = len(text)
		start = _clamp_index(_int_arg(ctx, _arg(args, 0), 0), length)
		if len(args) > 1 and args[1] is not UNDEFINED:
			end = _clamp_index(_int_arg(ctx, args[1], length), length)
		else:
			end = length
		if start > end:
			start, end = end, start
		return text[start:end]

	def s_substr(ctx, this, args):
		text = _s(ctx, this)
		length = len(text)
		start = _int_arg(ctx, _arg(args, 0), 0)
		if start < 0:
			start = max(length + start, 0)
		else:
			start = min(start, length)
		if len(args) > 1 and args[1] is not UNDEFINED:
			count = max(0, _int_arg(ctx, args[1], 0))
		else:
			count = length - start
		return text[start:start + count]

	def s_split(ctx, this, args):
		text = _s(ctx, this)
		separator = _arg(args, 0)
		limit = 4294967295
		if len(args) > 1 and args[1] is not UNDEFINED:
			limit = to_uint32(ctx, args[1])
		if limit == 0:
			return JSArray(rt, [])
		if separator is UNDEFINED:
			return JSArray(rt, [text])
		if isinstance(separator, JSRegExp):
			pattern = separator.compiled
			pieces = pattern.split(text)
			result = []
			for piece in pieces:
				result.append(UNDEFINED if piece is None else piece)
				if len(result) >= limit:
					break
			return JSArray(rt, result[:limit])
		sep = to_string(ctx, separator)
		if sep == "":
			return JSArray(rt, [ch for ch in text][:limit])
		parts = text.split(sep)
		return JSArray(rt, parts[:limit])

	def s_replace(ctx, this, args, replace_all=False):
		text = _s(ctx, this)
		search = _arg(args, 0)
		replacement = _arg(args, 1)

		def expand(replacement_text, whole, groups, position, named):
			out = []
			i = 0
			while i < len(replacement_text):
				ch = replacement_text[i]
				if ch == "$" and i + 1 < len(replacement_text):
					nxt = replacement_text[i + 1]
					if nxt == "$":
						out.append("$")
						i += 2
						continue
					if nxt == "&":
						out.append(whole)
						i += 2
						continue
					if nxt == "`":
						out.append(text[:position])
						i += 2
						continue
					if nxt == "'":
						out.append(text[position + len(whole):])
						i += 2
						continue
					if nxt == "<" and named:
						close = replacement_text.find(">", i + 2)
						if close != -1:
							name = replacement_text[i + 2:close]
							if name in named:
								value = named[name]
								out.append("" if value is None else value)
							i = close + 1
							continue
					if nxt.isdigit():
						if i + 2 < len(replacement_text) and replacement_text[i + 2].isdigit():
							two = int(nxt + replacement_text[i + 2])
							if 1 <= two <= len(groups):
								value = groups[two - 1]
								out.append("" if value is None else value)
								i += 3
								continue
						one = int(nxt)
						if 1 <= one <= len(groups):
							value = groups[one - 1]
							out.append("" if value is None else value)
							i += 2
							continue
						if one == 0:
							out.append("$0")
							i += 2
							continue
				out.append(ch)
				i += 1
			return "".join(out)

		def replacement_for(whole, groups, position, named, match_obj):
			if is_callable(replacement):
				call_args = [whole] + [UNDEFINED if g is None else g for g in groups] + [position, text]
				if named:
					named_obj = JSObject(rt.object_proto, "Object")
					for key, value in named.items():
						named_obj.props[key] = UNDEFINED if value is None else value
					call_args.append(named_obj)
				ret = rt.call(ctx, replacement, UNDEFINED, call_args)
				return to_string(ctx, ret)
			return expand(to_string(ctx, replacement), whole, groups, position, named)

		if isinstance(search, JSRegExp):
			regex = search
			global_mode = regex.global_flag or replace_all
			if global_mode:
				pattern = regex.compiled
				if regex.sticky:
					# Sticky replacement matches consecutive positions from the start.
					pos = 0
					out = []
					while pos <= len(text):
						match = pattern.match(text, pos)
						if not match:
							break
						out.append(text[pos:match.start()])
						groups = list(match.groups())
						out.append(replacement_for(match.group(0), groups, match.start(), match.groupdict(), match))
						if match.end() == match.start():
							pos = match.end() + 1
						else:
							pos = match.end()
					out.append(text[min(pos, len(text)):])
					regex.last_index = 0
					return "".join(out)
				out = []
				last = 0
				for match in pattern.finditer(text):
					out.append(text[last:match.start()])
					out.append(replacement_for(match.group(0), list(match.groups()), match.start(), match.groupdict(), match))
					last = match.end()
				out.append(text[last:])
				regex.last_index = 0
				return "".join(out)
			match = regex.compiled.search(text, 0)
			if not match:
				return text
			return text[:match.start()] + replacement_for(match.group(0), list(match.groups()), match.start(), match.groupdict(), match) + text[match.end():]

		needle = to_string(ctx, search)
		positions = []
		if needle == "":
			positions = list(range(0, len(text) + 1)) if replace_all else [0]
		else:
			start = 0
			while True:
				index = text.find(needle, start)
				if index == -1:
					break
				positions.append(index)
				if not replace_all:
					break
				start = index + len(needle)
		if not positions:
			return text
		out = []
		last = 0
		for position in positions:
			out.append(text[last:position])
			out.append(replacement_for(needle, [], position, {}, None))
			last = position + len(needle)
		out.append(text[last:])
		return "".join(out)

	def s_replace_fn(ctx, this, args):
		return s_replace(ctx, this, args, False)

	def s_replace_all_fn(ctx, this, args):
		return s_replace(ctx, this, args, True)

	def _to_regexp(ctx, value, flags=None):
		if isinstance(value, JSRegExp):
			if flags is not None and flags is not UNDEFINED:
				return JSRegExp(rt, value.pattern, to_string(ctx, flags))
			return value
		pattern = "" if value is UNDEFINED else to_string(ctx, value)
		flag_text = "" if flags is None or flags is UNDEFINED else to_string(ctx, flags)
		try:
			return JSRegExp(rt, pattern, flag_text)
		except ValueError as err:
			raise rt.error("SyntaxError", str(err))

	def s_match(ctx, this, args):
		text = _s(ctx, this)
		regex = _to_regexp(ctx, _arg(args, 0))
		if regex.global_flag:
			results = [m.group(0) for m in regex.compiled.finditer(text)]
			regex.last_index = 0
			return JSArray(rt, results) if results else None
		match = regex.compiled.search(text, 0)
		if not match:
			return None
		return _regexp_match_array(rt, regex, text, match)

	def s_match_all(ctx, this, args):
		text = _s(ctx, this)
		value = _arg(args, 0)
		if isinstance(value, JSRegExp):
			if not value.global_flag:
				raise rt.error("TypeError", "String.prototype.matchAll called with a non-global RegExp argument")
			regex = JSRegExp(rt, value.pattern, value.flags)
		else:
			regex = _to_regexp(ctx, value, "g")
		results = []
		for match in regex.compiled.finditer(text):
			results.append(_regexp_match_array(rt, regex, text, match))
		return JSArray(rt, results)

	def s_search(ctx, this, args):
		text = _s(ctx, this)
		regex = _to_regexp(ctx, _arg(args, 0))
		match = regex.compiled.search(text, 0)
		return match.start() if match else -1

	def s_trim(ctx, this, args):
		return _s(ctx, this).strip()

	def s_trim_start(ctx, this, args):
		return _s(ctx, this).lstrip()

	def s_trim_end(ctx, this, args):
		return _s(ctx, this).rstrip()

	def s_to_upper(ctx, this, args):
		return _s(ctx, this).upper()

	def s_to_lower(ctx, this, args):
		return _s(ctx, this).lower()

	def s_repeat(ctx, this, args):
		text = _s(ctx, this)
		count = _int_arg(ctx, _arg(args, 0), 0)
		if count < 0 or count > 10000000:
			raise rt.error("RangeError", "Invalid count value")
		return text * count

	def s_pad(ctx, this, args, at_start):
		text = _s(ctx, this)
		target = _int_arg(ctx, _arg(args, 0), 0)
		if target <= len(text):
			return text
		fill_raw = _arg(args, 1)
		fill = " " if fill_raw is UNDEFINED else to_string(ctx, fill_raw)
		if fill == "":
			return text
		needed = target - len(text)
		padding = (fill * (needed // len(fill) + 1))[:needed]
		return padding + text if at_start else text + padding

	def s_concat(ctx, this, args):
		return _s(ctx, this) + "".join(to_string(ctx, arg) for arg in args)

	def s_locale_compare(ctx, this, args):
		text = _s(ctx, this)
		other = to_string(ctx, _arg(args, 0))
		return -1 if text < other else (1 if text > other else 0)

	def s_value_of(ctx, this, args):
		if isinstance(this, str):
			return this
		if this is rt.string_proto:
			return ""
		if isinstance(this, JSPrimitiveWrapper) and isinstance(this.primitive, str):
			return this.primitive
		raise rt.error("TypeError", "String.prototype.valueOf requires that 'this' be a String")

	def s_to_string(ctx, this, args):
		if isinstance(this, str):
			return this
		if this is rt.string_proto:
			return ""
		if isinstance(this, JSPrimitiveWrapper) and isinstance(this.primitive, str):
			return this.primitive
		raise rt.error("TypeError", "String.prototype.toString requires that 'this' be a String")

	def s_normalize(ctx, this, args):
		import unicodedata
		text = _s(ctx, this)
		form = "NFC" if _arg(args, 0) is UNDEFINED else to_string(ctx, args[0])
		if form not in ("NFC", "NFD", "NFKC", "NFKD"):
			raise rt.error("RangeError", "The normalization form should be one of NFC, NFD, NFKC, NFKD.")
		return unicodedata.normalize(form, text)

	_method(rt, rt.string_proto, "charAt", s_char_at, 1)
	_method(rt, rt.string_proto, "charCodeAt", s_char_code_at, 1)
	_method(rt, rt.string_proto, "codePointAt", s_code_point_at, 1)
	_method(rt, rt.string_proto, "at", s_at, 1)
	_method(rt, rt.string_proto, "indexOf", s_index_of, 1)
	_method(rt, rt.string_proto, "lastIndexOf", s_last_index_of, 1)
	_method(rt, rt.string_proto, "includes", s_includes, 1)
	_method(rt, rt.string_proto, "startsWith", s_starts_with, 1)
	_method(rt, rt.string_proto, "endsWith", s_ends_with, 1)
	_method(rt, rt.string_proto, "slice", s_slice, 2)
	_method(rt, rt.string_proto, "substring", s_substring, 2)
	_method(rt, rt.string_proto, "substr", s_substr, 2)
	_method(rt, rt.string_proto, "split", s_split, 2)
	_method(rt, rt.string_proto, "replace", s_replace_fn, 2)
	_method(rt, rt.string_proto, "replaceAll", s_replace_all_fn, 2)
	_method(rt, rt.string_proto, "match", s_match, 1)
	_method(rt, rt.string_proto, "matchAll", s_match_all, 1)
	_method(rt, rt.string_proto, "search", s_search, 1)
	_method(rt, rt.string_proto, "trim", s_trim, 0)
	_method(rt, rt.string_proto, "trimStart", s_trim_start, 0)
	_method(rt, rt.string_proto, "trimLeft", s_trim_start, 0)
	_method(rt, rt.string_proto, "trimEnd", s_trim_end, 0)
	_method(rt, rt.string_proto, "trimRight", s_trim_end, 0)
	_method(rt, rt.string_proto, "toUpperCase", s_to_upper, 0)
	_method(rt, rt.string_proto, "toLowerCase", s_to_lower, 0)
	_method(rt, rt.string_proto, "repeat", s_repeat, 1)
	_method(rt, rt.string_proto, "padStart", lambda ctx, this, args: s_pad(ctx, this, args, True), 1)
	_method(rt, rt.string_proto, "padEnd", lambda ctx, this, args: s_pad(ctx, this, args, False), 1)
	_method(rt, rt.string_proto, "concat", s_concat, 1)
	_method(rt, rt.string_proto, "localeCompare", s_locale_compare, 1)
	_method(rt, rt.string_proto, "valueOf", s_value_of, 0)
	_method(rt, rt.string_proto, "toString", s_to_string, 0)
	_method(rt, rt.string_proto, "normalize", s_normalize, 0)
	rt.string_proto.props["@@iterator"] = _native(rt, "@@iterator", lambda ctx, this, args: _iterator_object(rt, list(_s(ctx, this))), 0)

	# ---------------- Number ----------------
	def number_call(ctx, this, args):
		if not args:
			return 0
		return to_number(ctx, args[0])

	def number_construct(ctx, args):
		value = 0 if not args else to_number(ctx, args[0])
		return JSPrimitiveWrapper(rt, rt.number_proto, value, "Number")

	Number = _native(rt, "Number", number_call, 1, number_construct)
	Number.props["prototype"] = rt.number_proto
	rt.number_proto.props["constructor"] = Number
	rt.global_object.props["Number"] = Number
	Number.props.update({
		"MAX_VALUE": 1.7976931348623157e308,
		"MIN_VALUE": 5e-324,
		"NaN": float("nan"),
		"NEGATIVE_INFINITY": float("-inf"),
		"POSITIVE_INFINITY": float("inf"),
		"EPSILON": 2.220446049250313e-16,
		"MAX_SAFE_INTEGER": 9007199254740991,
		"MIN_SAFE_INTEGER": -9007199254740991,
	})

	def global_parse_int(ctx, this, args):
		text = to_string(ctx, _arg(args, 0)).lstrip()
		radix = _int_arg(ctx, _arg(args, 1), 0)
		sign = 1
		if text[:1] in "+-":
			if text[0] == "-":
				sign = -1
			text = text[1:]
		strip_prefix = True
		if radix != 0:
			if radix < 2 or radix > 36:
				return float("nan")
			if radix != 16:
				strip_prefix = False
		else:
			radix = 10
		if strip_prefix and text[:2].lower() == "0x":
			text = text[2:]
			radix = 16
		digits = "0123456789abcdefghijklmnopqrstuvwxyz"[:radix]
		value = 0
		count = 0
		for ch in text.lower():
			index = digits.find(ch)
			if index == -1:
				break
			value = value * radix + index
			count += 1
			if count > 310:
				break
		if count == 0:
			return float("nan")
		if value > 2 ** 53:
			return sign * float(value)
		return sign * value

	_parse_int_native = _native(rt, "parseInt", global_parse_int, 2)
	rt.global_object.props["parseInt"] = _parse_int_native
	Number.props["parseInt"] = _parse_int_native

	def global_parse_float(ctx, this, args):
		text = to_string(ctx, _arg(args, 0)).lstrip()
		match = re.match(r"[+-]?(?:Infinity|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)", text)
		if not match:
			return float("nan")
		piece = match.group(0)
		if piece in ("Infinity", "+Infinity"):
			return float("inf")
		if piece == "-Infinity":
			return float("-inf")
		try:
			value = float(piece)
		except ValueError:
			return float("nan")
		if value.is_integer() and "e" not in piece.lower() and "." not in piece and abs(value) < 1e20:
			return int(value)
		return value

	_parse_float_native = _native(rt, "parseFloat", global_parse_float, 1)
	rt.global_object.props["parseFloat"] = _parse_float_native
	Number.props["parseFloat"] = _parse_float_native

	Number.props["isNaN"] = _native(rt, "isNaN", lambda ctx, this, args: is_number(_arg(args, 0)) and math.isnan(float(_arg(args, 0))), 1)
	Number.props["isFinite"] = _native(rt, "isFinite", lambda ctx, this, args: is_number(_arg(args, 0)) and math.isfinite(float(_arg(args, 0))), 1)
	Number.props["isInteger"] = _native(rt, "isInteger", lambda ctx, this, args: is_number(_arg(args, 0)) and math.isfinite(float(_arg(args, 0))) and float(_arg(args, 0)).is_integer(), 1)
	Number.props["isSafeInteger"] = _native(rt, "isSafeInteger", lambda ctx, this, args: is_number(_arg(args, 0)) and math.isfinite(float(_arg(args, 0))) and float(_arg(args, 0)).is_integer() and abs(float(_arg(args, 0))) <= 9007199254740991, 1)

	rt.global_object.props["isNaN"] = _native(rt, "isNaN", lambda ctx, this, args: math.isnan(float(to_number(ctx, _arg(args, 0)))), 1)
	rt.global_object.props["isFinite"] = _native(rt, "isFinite", lambda ctx, this, args: math.isfinite(float(to_number(ctx, _arg(args, 0)))), 1)

	def _this_number_value(ctx, this):
		if is_number(this):
			return this
		if this is rt.number_proto:
			return 0
		if isinstance(this, JSPrimitiveWrapper) and is_number(this.primitive):
			return this.primitive
		raise rt.error("TypeError", "Number.prototype method requires that 'this' be a Number")

	def n_to_fixed(ctx, this, args):
		value = float(_this_number_value(ctx, this))
		digits = _int_arg(ctx, _arg(args, 0), 0)
		if digits < 0 or digits > 100:
			raise rt.error("RangeError", "toFixed() digits argument must be between 0 and 100")
		if math.isnan(value) or math.isinf(value) or abs(value) >= 1e21:
			return js_number_to_string(value)
		if value == 0:
			value = 0.0
		return "%.*f" % (digits, value)

	def n_to_precision(ctx, this, args):
		value = float(_this_number_value(ctx, this))
		precision_raw = _arg(args, 0)
		if precision_raw is UNDEFINED:
			return js_number_to_string(value)
		precision = _int_arg(ctx, precision_raw, 0)
		if math.isnan(value) or math.isinf(value):
			return js_number_to_string(value)
		if precision < 1 or precision > 100:
			raise rt.error("RangeError", "toPrecision() argument must be between 1 and 100")
		text = "%.*g" % (precision, value)
		if "e" in text:
			mantissa, exponent = text.split("e")
			sign = exponent[0]
			digits = exponent[1:].lstrip("0") or "0"
			text = mantissa + "e" + sign + digits
		return text

	def n_to_exponential(ctx, this, args):
		value = float(_this_number_value(ctx, this))
		digits_raw = _arg(args, 0)
		if math.isnan(value) or math.isinf(value):
			return js_number_to_string(value)
		if digits_raw is UNDEFINED:
			text = "%.15e" % value
			mantissa, exponent = text.split("e")
			mantissa = mantissa.rstrip("0").rstrip(".")
		else:
			digits = _int_arg(ctx, digits_raw, 0)
			if digits < 0 or digits > 100:
				raise rt.error("RangeError", "toExponential() argument must be between 0 and 100")
			mantissa, exponent = ("%.*e" % (digits, value)).split("e")
		sign = exponent[0]
		exp_digits = exponent[1:].lstrip("0") or "0"
		return mantissa + "e" + sign + exp_digits

	def _number_to_radix(value, radix):
		if math.isnan(value):
			return "NaN"
		if math.isinf(value):
			return "Infinity" if value > 0 else "-Infinity"
		if value == 0:
			return "0"
		digits = "0123456789abcdefghijklmnopqrstuvwxyz"
		sign = "-" if value < 0 else ""
		value = abs(float(value))
		integer = int(value)
		frac = value - integer
		if integer == 0:
			out = "0"
		else:
			parts = []
			while integer > 0:
				integer, rem = divmod(integer, radix)
				parts.append(digits[rem])
			out = "".join(reversed(parts))
		if frac > 0:
			out += "."
			count = 0
			while frac > 1e-12 and count < 24:
				frac *= radix
				digit = int(frac)
				out += digits[digit]
				frac -= digit
				count += 1
		return sign + out

	def n_to_string(ctx, this, args):
		value = _this_number_value(ctx, this)
		radix_raw = _arg(args, 0)
		if radix_raw is UNDEFINED:
			return js_number_to_string(value)
		radix = _int_arg(ctx, radix_raw, 10)
		if radix < 2 or radix > 36:
			raise rt.error("RangeError", "toString() radix argument must be between 2 and 36")
		return _number_to_radix(float(value), radix)

	def n_value_of(ctx, this, args):
		return _this_number_value(ctx, this)

	_method(rt, rt.number_proto, "toFixed", n_to_fixed, 1)
	_method(rt, rt.number_proto, "toPrecision", n_to_precision, 1)
	_method(rt, rt.number_proto, "toExponential", n_to_exponential, 1)
	_method(rt, rt.number_proto, "toString", n_to_string, 1)
	_method(rt, rt.number_proto, "toLocaleString", lambda ctx, this, args: js_number_to_string(_this_number_value(ctx, this)), 0)
	_method(rt, rt.number_proto, "valueOf", n_value_of, 0)

	# ---------------- Boolean ----------------
	def boolean_call(ctx, this, args):
		return to_boolean(_arg(args, 0))

	def boolean_construct(ctx, args):
		value = to_boolean(_arg(args, 0))
		return JSPrimitiveWrapper(rt, rt.boolean_proto, value, "Boolean")

	Boolean = _native(rt, "Boolean", boolean_call, 1, boolean_construct)
	Boolean.props["prototype"] = rt.boolean_proto
	rt.boolean_proto.props["constructor"] = Boolean
	rt.global_object.props["Boolean"] = Boolean

	def _this_boolean(ctx, this):
		if isinstance(this, bool):
			return this
		if this is rt.boolean_proto:
			return False
		if isinstance(this, JSPrimitiveWrapper) and isinstance(this.primitive, bool):
			return this.primitive
		raise rt.error("TypeError", "Boolean.prototype method requires that 'this' be a Boolean")

	_method(rt, rt.boolean_proto, "toString", lambda ctx, this, args: "true" if _this_boolean(ctx, this) else "false", 0)
	_method(rt, rt.boolean_proto, "valueOf", lambda ctx, this, args: _this_boolean(ctx, this), 0)

	# ---------------- Math ----------------
	Math = JSObject(rt.object_proto, "Math")
	rt.global_object.props["Math"] = Math
	Math.props.update({
		"E": math.e, "LN10": math.log(10), "LN2": math.log(2),
		"LOG10E": math.log10(math.e), "LOG2E": math.log2(math.e),
		"PI": math.pi, "SQRT1_2": math.sqrt(0.5), "SQRT2": math.sqrt(2),
	})

	def _unary_math(func, integer_result=False):
		def method(ctx, this, args):
			value = to_number(ctx, _arg(args, 0))
			number = float(value)
			if math.isnan(number):
				return float("nan")
			try:
				result = func(number)
			except (ValueError, OverflowError):
				return float("nan")
			if integer_result and math.isfinite(result):
				return int(result)
			if isinstance(result, float) and result.is_integer() and abs(result) < 1e20 and not math.isinf(result):
				# Keep doubles where JS would (e.g. Math.sqrt(4) is 2, still a number).
				return int(result) if func in (math.ceil, math.floor, math.trunc) else result
			return result
		return method

	def m_round(ctx, this, args):
		value = float(to_number(ctx, _arg(args, 0)))
		if math.isnan(value) or math.isinf(value) or value == 0:
			return value
		return int(math.floor(value + 0.5))

	def m_sign(ctx, this, args):
		value = float(to_number(ctx, _arg(args, 0)))
		if math.isnan(value) or value == 0:
			return value
		return 1 if value > 0 else -1

	def m_max(ctx, this, args):
		values = [float(to_number(ctx, arg)) for arg in args]
		if not values:
			return float("-inf")
		if any(math.isnan(v) for v in values):
			return float("nan")
		best = max(values)
		if all(is_number(arg) and isinstance(arg, int) for arg in args):
			return int(best)
		return best

	def m_min(ctx, this, args):
		values = [float(to_number(ctx, arg)) for arg in args]
		if not values:
			return float("inf")
		if any(math.isnan(v) for v in values):
			return float("nan")
		best = min(values)
		if all(is_number(arg) and isinstance(arg, int) for arg in args):
			return int(best)
		return best

	def m_pow(ctx, this, args):
		base = float(to_number(ctx, _arg(args, 0)))
		exponent = float(to_number(ctx, _arg(args, 1)))
		if math.isnan(base) or math.isnan(exponent):
			return float("nan")
		if abs(base) == 1.0 and math.isinf(exponent):
			return float("nan")
		try:
			result = base ** exponent
		except ZeroDivisionError:
			return float("inf")
		except OverflowError:
			if base < 0 and not float(exponent).is_integer():
				return float("nan")
			return float("inf") if exponent > 0 else 0.0
		if isinstance(result, complex):
			return float("nan")
		return result

	def m_atan2(ctx, this, args):
		y = float(to_number(ctx, _arg(args, 0)))
		x = float(to_number(ctx, _arg(args, 1)))
		return math.atan2(y, x)

	def m_hypot(ctx, this, args):
		values = [float(to_number(ctx, arg)) for arg in args]
		if any(math.isinf(v) for v in values):
			return float("inf")
		if any(math.isnan(v) for v in values):
			return float("nan")
		return math.hypot(*values) if values else 0

	def m_random(ctx, this, args):
		return random.random()

	def m_fround(ctx, this, args):
		import struct
		value = float(to_number(ctx, _arg(args, 0)))
		if math.isnan(value) or math.isinf(value):
			return value
		try:
			return struct.unpack("<f", struct.pack("<f", value))[0]
		except (OverflowError, struct.error):
			return float("inf") if value > 0 else float("-inf")

	def m_clz32(ctx, this, args):
		value = to_uint32(ctx, _arg(args, 0))
		if value == 0:
			return 32
		return 32 - value.bit_length()

	def m_imul(ctx, this, args):
		a = to_int32(ctx, _arg(args, 0))
		b = to_int32(ctx, _arg(args, 1))
		return to_int32(ctx, a * b)

	def m_abs(ctx, this, args):
		value = to_number(ctx, _arg(args, 0))
		if isinstance(value, int):
			return abs(value)
		return abs(float(value))

	def m_trunc(ctx, this, args):
		value = float(to_number(ctx, _arg(args, 0)))
		if math.isnan(value) or math.isinf(value):
			return value
		return int(math.trunc(value))

	def m_ceil(ctx, this, args):
		value = float(to_number(ctx, _arg(args, 0)))
		if math.isnan(value) or math.isinf(value):
			return value
		return int(math.ceil(value))

	def m_floor(ctx, this, args):
		value = float(to_number(ctx, _arg(args, 0)))
		if math.isnan(value) or math.isinf(value):
			return value
		return int(math.floor(value))

	def m_cbrt(ctx, this, args):
		value = float(to_number(ctx, _arg(args, 0)))
		if math.isnan(value) or math.isinf(value):
			return value
		if value < 0:
			return -((-value) ** (1.0 / 3.0))
		return value ** (1.0 / 3.0)

	def _log_math(func):
		def method(ctx, this, args):
			value = float(to_number(ctx, _arg(args, 0)))
			if math.isnan(value):
				return float("nan")
			try:
				return func(value)
			except (ValueError, OverflowError):
				return float("-inf") if value == 0 else float("nan")
		return method

	def _exp_math(func):
		def method(ctx, this, args):
			value = float(to_number(ctx, _arg(args, 0)))
			if math.isnan(value):
				return value
			try:
				return func(value)
			except OverflowError:
				return float("-inf") if func is math.expm1 and value < 0 else float("inf")
		return method

	def _hyperbolic_math(func):
		def method(ctx, this, args):
			value = float(to_number(ctx, _arg(args, 0)))
			if math.isnan(value) or math.isinf(value):
				if func is math.tanh:
					return math.copysign(1.0, value) if math.isinf(value) else value
				if func is math.sinh:
					return value
				return float("inf")
			try:
				return func(value)
			except OverflowError:
				return math.copysign(float("inf"), value) if func is math.sinh else float("inf")
		return method

	for name, fn in (
		("abs", m_abs), ("ceil", m_ceil), ("floor", m_floor), ("round", m_round),
		("trunc", m_trunc), ("sign", m_sign), ("sqrt", lambda ctx, this, args: math.sqrt(float(to_number(ctx, _arg(args, 0)))) if to_number(ctx, _arg(args, 0)) >= 0 else float("nan")),
		("cbrt", m_cbrt), ("exp", _exp_math(math.exp)),
		("expm1", _exp_math(math.expm1)),
		("log", _log_math(math.log)), ("log10", _log_math(math.log10)), ("log2", _log_math(math.log2)),
		("log1p", lambda ctx, this, args: math.log1p(float(to_number(ctx, _arg(args, 0)))) if float(to_number(ctx, _arg(args, 0))) > -1 else (float("-inf") if float(to_number(ctx, _arg(args, 0))) == -1 else float("nan"))),
		("sin", lambda ctx, this, args: math.sin(float(to_number(ctx, _arg(args, 0))))),
		("cos", lambda ctx, this, args: math.cos(float(to_number(ctx, _arg(args, 0))))),
		("tan", lambda ctx, this, args: math.tan(float(to_number(ctx, _arg(args, 0))))),
		("asin", lambda ctx, this, args: math.asin(float(to_number(ctx, _arg(args, 0)))) if -1 <= float(to_number(ctx, _arg(args, 0))) <= 1 else float("nan")),
		("acos", lambda ctx, this, args: math.acos(float(to_number(ctx, _arg(args, 0)))) if -1 <= float(to_number(ctx, _arg(args, 0))) <= 1 else float("nan")),
		("atan", lambda ctx, this, args: math.atan(float(to_number(ctx, _arg(args, 0))))),
		("sinh", _hyperbolic_math(math.sinh)),
		("cosh", _hyperbolic_math(math.cosh)),
		("tanh", _hyperbolic_math(math.tanh)),
		("asinh", lambda ctx, this, args: math.asinh(float(to_number(ctx, _arg(args, 0))))),
		("acosh", lambda ctx, this, args: math.acosh(float(to_number(ctx, _arg(args, 0)))) if float(to_number(ctx, _arg(args, 0))) >= 1 else float("nan")),
		("atanh", lambda ctx, this, args: math.atanh(float(to_number(ctx, _arg(args, 0)))) if -1 < float(to_number(ctx, _arg(args, 0))) < 1 else float("nan")),
	):
		Math.props[name] = _native(rt, name, fn, 1)
	for name, fn in (
		("max", m_max), ("min", m_min), ("pow", m_pow), ("atan2", m_atan2),
		("hypot", m_hypot), ("random", m_random), ("fround", m_fround), ("clz32", m_clz32), ("imul", m_imul),
	):
		Math.props[name] = _native(rt, name, fn, 2 if name in ("pow", "atan2", "imul") else 1)


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------

def _json_stringify(rt, ctx, root_value, replacer, space_text):
	stack = set()

	def serialize(key, holder, depth):
		value = rt.get_prop(ctx, holder, key)
		if isinstance(value, JSObject):
			to_json = rt.get_prop(ctx, value, "toJSON")
			if is_callable(to_json):
				value = rt.call(ctx, to_json, value, [key])
		if replacer is not None and is_callable(replacer):
			value = rt.call(ctx, replacer, holder, [key, value])
		if isinstance(value, JSPrimitiveWrapper):
			value = to_primitive(ctx, value, "default")
		if value is UNDEFINED or is_callable(value):
			return None
		if value is None:
			return "null"
		if isinstance(value, bool):
			return "true" if value else "false"
		if is_number(value):
			if math.isnan(float(value)) or math.isinf(float(value)):
				return "null"
			if isinstance(value, float) and value.is_integer() and abs(value) < 1e21:
				return str(int(value))
			return js_number_to_string(value)
		if isinstance(value, str):
			return json.dumps(value, ensure_ascii=False)
		if isinstance(value, JSObject):
			oid = id(value)
			if oid in stack:
				raise rt.error("TypeError", "Converting circular structure to JSON")
			stack.add(oid)
			try:
				if isinstance(value, JSArray):
					items = []
					for index in range(len(value.items)):
						text = serialize(str(index), value, depth + 1)
						items.append("null" if text is None else text)
					if not items:
						return "[]"
					if space_text:
						inner = (",\n" + space_text * (depth + 1)).join(items)
						return "[\n" + space_text * (depth + 1) + inner + "\n" + space_text * depth + "]"
					return "[" + ",".join(items) + "]"
				if replacer_keys is not None:
					keys = [k for k in replacer_keys if rt.has_prop(ctx, value, k)]
				else:
					keys = [k for k in rt.enumerable_own_keys(value) if k not in ("constructor",) or True]
				entries = []
				for prop_key in keys:
					text = serialize(prop_key, value, depth + 1)
					if text is None:
						continue
					entries.append(json.dumps(prop_key, ensure_ascii=False) + (": " if space_text else ":") + text)
				if not entries:
					return "{}"
				if space_text:
					inner = (",\n" + space_text * (depth + 1)).join(entries)
					return "{\n" + space_text * (depth + 1) + inner + "\n" + space_text * depth + "}"
				return "{" + ",".join(entries) + "}"
			finally:
				stack.discard(oid)
		return "null"

	replacer_keys = None
	replacer_fn = None
	if is_callable(replacer):
		replacer_fn = replacer
	elif isinstance(replacer, JSArray):
		replacer_keys = []
		seen = set()
		for item in replacer.values():
			if isinstance(item, str) or is_number(item):
				key = to_string(ctx, item)
				if key not in seen:
					seen.add(key)
					replacer_keys.append(key)
	root = JSObject(rt.object_proto, "Object")
	root.props[""] = root_value
	return serialize("", root, 0)


def _json_py_to_js(rt, value):
	if value is None:
		return None
	if isinstance(value, bool):
		return value
	if isinstance(value, (int, float)):
		return value
	if isinstance(value, str):
		return value
	if isinstance(value, list):
		return JSArray(rt, [_json_py_to_js(rt, item) for item in value])
	if isinstance(value, dict):
		obj = JSObject(rt.object_proto, "Object")
		for key, item in value.items():
			obj.props[str(key)] = _json_py_to_js(rt, item)
		return obj
	return UNDEFINED


# ---------------------------------------------------------------------------
# Date, RegExp, Errors
# ---------------------------------------------------------------------------

def _regexp_match_array(rt, regex, text, match):
	values = [match.group(0)] + [UNDEFINED if group is None else group for group in match.groups()]
	arr = JSArray(rt, values)
	arr.props["index"] = match.start()
	arr.props["input"] = text
	groups = match.groupdict()
	if groups:
		obj = JSObject(rt.object_proto, "Object")
		for key, value in groups.items():
			obj.props[key] = UNDEFINED if value is None else value
		arr.props["groups"] = obj
	else:
		arr.props["groups"] = UNDEFINED
	return arr


def _parse_date_text(text):
	s = str(text).strip()
	if not s:
		return float("nan")
	if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
		try:
			dt = datetime.datetime(int(s[0:4]), int(s[5:7]), int(s[8:10]), tzinfo=datetime.timezone.utc)
			return dt.timestamp() * 1000.0
		except ValueError:
			return float("nan")
	try:
		iso = s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s
		dt = datetime.datetime.fromisoformat(iso)
		if dt.tzinfo is None:
			return dt.timestamp() * 1000.0
		return dt.timestamp() * 1000.0
	except ValueError:
		pass
	for fmt in ("%a, %d %b %Y %H:%M:%S %Z", "%a %b %d %Y %H:%M:%S", "%Y/%m/%d", "%m/%d/%Y", "%B %d, %Y"):
		try:
			dt = datetime.datetime.strptime(s, fmt)
			return dt.timestamp() * 1000.0
		except ValueError:
			continue
	return float("nan")


def _date_parts(ms, utc=False):
	if math.isnan(ms) or math.isinf(ms):
		return None
	try:
		if utc:
			dt = datetime.datetime.fromtimestamp(ms / 1000.0, tz=datetime.timezone.utc)
		else:
			dt = datetime.datetime.fromtimestamp(ms / 1000.0)
	except (OverflowError, OSError, ValueError):
		return None
	milliseconds = int(math.floor(ms)) % 1000
	# Python weekday(): Monday=0; JS getDay(): Sunday=0.
	js_day = (dt.weekday() + 1) % 7
	return {
		"year": dt.year, "month": dt.month - 1, "day": dt.day, "weekday": js_day,
		"hours": dt.hour, "minutes": dt.minute, "seconds": dt.second,
		"ms": milliseconds, "dt": dt,
	}


def _date_from_parts(year, month, day=1, hours=0, minutes=0, seconds=0, ms=0, utc=False, map_two_digit=True):
	try:
		y = float(year); mo = float(month); d = float(day)
		h = float(hours); mi = float(minutes); se = float(seconds); milli = float(ms)
	except (TypeError, ValueError):
		return float("nan")
	for number in (y, mo, d, h, mi, se, milli):
		if math.isnan(number) or math.isinf(number):
			return float("nan")
	iy = int(math.trunc(y)); imo = int(math.trunc(mo)); iday = int(math.trunc(d))
	ih = int(math.trunc(h)); imi = int(math.trunc(mi)); ise = int(math.trunc(se)); ims = int(math.trunc(milli))
	if map_two_digit and 0 <= iy <= 99:
		iy += 1900
	# JS months are zero-based and may overflow into adjacent years.
	iy += imo // 12
	imo = imo % 12 + 1
	if iy < 1 or iy > 9999:
		return float("nan")
	try:
		tz = datetime.timezone.utc if utc else None
		base = datetime.datetime(iy, imo, 1, 0, 0, 0, tzinfo=tz)
		day_offset = iday - 1
		date_part = base + datetime.timedelta(days=day_offset)
		# Time-of-day components can overflow into adjacent days.
		date_part = datetime.datetime(date_part.year, date_part.month, date_part.day, tzinfo=tz)
		date_part = date_part + datetime.timedelta(hours=ih, minutes=imi, seconds=ise, milliseconds=ims)
		return date_part.timestamp() * 1000.0
	except (OverflowError, OSError, ValueError):
		return float("nan")


def _install_json_date_regexp(rt):
	# ---------------- JSON ----------------
	JSON = JSObject(rt.object_proto, "JSON")
	rt.global_object.props["JSON"] = JSON

	def json_parse(ctx, this, args):
		text = to_string(ctx, _arg(args, 0))
		def reject_constant(token):
			raise ValueError("Invalid token " + token)
		try:
			parsed = json.loads(text, parse_constant=reject_constant)
		except (ValueError, json.JSONDecodeError) as err:
			raise rt.error("SyntaxError", str(err) or "Invalid JSON")
		value = _json_py_to_js(rt, parsed)
		reviver = _arg(args, 1)
		if not is_callable(reviver):
			return value
		root = JSObject(rt.object_proto, "Object")
		root.props[""] = value

		def revive(holder, key):
			val = rt.get_prop(ctx, holder, key)
			if isinstance(val, JSObject):
				if isinstance(val, JSArray):
					for index in range(len(val.items)):
						new_val = revive(val, str(index))
						if new_val is UNDEFINED:
							rt.delete_prop(ctx, val, str(index))
						else:
							rt.set_prop(ctx, val, str(index), new_val)
				else:
					for prop_key in list(rt.enumerable_own_keys(val)):
						new_val = revive(val, prop_key)
						if new_val is UNDEFINED:
							rt.delete_prop(ctx, val, prop_key)
						else:
							rt.set_prop(ctx, val, prop_key, new_val)
			return rt.call(ctx, reviver, holder, [key, val])

		return revive(root, "")

	def json_stringify(ctx, this, args):
		value = _arg(args, 0)
		replacer = _arg(args, 1)
		space = _arg(args, 2)
		space_text = ""
		if is_number(space):
			spaces = min(10, max(0, int(to_number(ctx, space))))
			space_text = " " * spaces
		elif isinstance(space, str):
			space_text = space[:10]
		elif isinstance(space, JSPrimitiveWrapper):
			primitive = space.primitive
			if is_number(primitive):
				space_text = " " * min(10, max(0, int(primitive)))
			elif isinstance(primitive, str):
				space_text = primitive[:10]
		result = _json_stringify(rt, ctx, value, replacer, space_text)
		return UNDEFINED if result is None else result

	JSON.props["parse"] = _native(rt, "parse", json_parse, 2)
	JSON.props["stringify"] = _native(rt, "stringify", json_stringify, 3)

	# ---------------- RegExp ----------------
	def validate_regexp_flags(flags):
		seen = set()
		for ch in flags:
			if ch not in "dgimsuvy" or ch in seen:
				raise ValueError("Invalid regular expression flags")
			seen.add(ch)
		if "u" in seen and "v" in seen:
			raise ValueError("Invalid regular expression flags")
		return flags

	def make_regexp(ctx, pattern, flags_raw, allow_existing=True):
		if isinstance(pattern, JSRegExp) and (flags_raw is UNDEFINED or flags_raw is None):
			if allow_existing:
				return pattern
			pattern, flag_text = pattern.pattern, pattern.flags
		else:
			if pattern is UNDEFINED:
				pattern_text = ""
			elif isinstance(pattern, JSRegExp):
				pattern_text = pattern.pattern
			else:
				pattern_text = to_string(ctx, pattern)
			flag_text = "" if flags_raw is UNDEFINED else to_string(ctx, flags_raw)
			pattern = pattern_text
		try:
			flags = validate_regexp_flags(flag_text)
			return JSRegExp(rt, pattern, flags)
		except ValueError as err:
			raise rt.error("SyntaxError", str(err))

	def regexp_call(ctx, this, args):
		pattern = _arg(args, 0)
		flags = _arg(args, 1)
		return make_regexp(ctx, pattern, flags, allow_existing=(flags is UNDEFINED))

	def regexp_construct(ctx, args):
		pattern = _arg(args, 0)
		flags = _arg(args, 1)
		if isinstance(pattern, JSRegExp) and (flags is UNDEFINED or flags is None):
			return JSRegExp(rt, pattern.pattern, pattern.flags)
		return make_regexp(ctx, pattern, flags, allow_existing=False)

	RegExp = _native(rt, "RegExp", regexp_call, 2, regexp_construct)
	RegExp.props["prototype"] = rt.regexp_proto
	rt.regexp_proto.props["constructor"] = RegExp
	rt.global_object.props["RegExp"] = RegExp

	def _this_regexp(ctx, this):
		if isinstance(this, JSRegExp):
			return this
		raise rt.error("TypeError", "Method RegExp.prototype called on incompatible receiver")

	def r_exec(ctx, this, args):
		regex = _this_regexp(ctx, this)
		text = to_string(ctx, _arg(args, 0))
		match = regex.exec_match(text)
		if match is None:
			return None
		return _regexp_match_array(rt, regex, text, match)

	def r_test(ctx, this, args):
		regex = _this_regexp(ctx, this)
		text = to_string(ctx, _arg(args, 0))
		return regex.exec_match(text) is not None

	def r_to_string(ctx, this, args):
		regex = _this_regexp(ctx, this)
		return "/%s/%s" % (regex.pattern or "(?:)", regex.flags)

	def r_compile(ctx, this, args):
		regex = _this_regexp(ctx, this)
		pattern = _arg(args, 0)
		flags = _arg(args, 1)
		new_regex = regexp_construct(ctx, [pattern, flags])
		regex.pattern = new_regex.pattern
		regex.flags = new_regex.flags
		regex.global_flag = new_regex.global_flag
		regex.ignore_case = new_regex.ignore_case
		regex.multiline = new_regex.multiline
		regex.dot_all = new_regex.dot_all
		regex.unicode = new_regex.unicode
		regex.sticky = new_regex.sticky
		regex.last_index = 0
		regex.compiled = new_regex.compiled
		return regex

	_method(rt, rt.regexp_proto, "exec", r_exec, 1)
	_method(rt, rt.regexp_proto, "test", r_test, 1)
	_method(rt, rt.regexp_proto, "toString", r_to_string, 0)
	_method(rt, rt.regexp_proto, "compile", r_compile, 2)

	# ---------------- Date ----------------
	def current_ms():
		return float(int(time.time() * 1000))

	def date_construct(ctx, args):
		if not args:
			return JSDate(rt, current_ms())
		if len(args) == 1:
			value = args[0]
			if isinstance(value, JSDate):
				return JSDate(rt, value.ms)
			if isinstance(value, str):
				return JSDate(rt, _parse_date_text(value))
			if isinstance(value, JSPrimitiveWrapper):
				value = value.primitive
			if isinstance(value, str):
				return JSDate(rt, _parse_date_text(value))
			number = to_number(ctx, value)
			return JSDate(rt, float(number) if not isinstance(number, bool) else float(number))
		values = []
		for index in range(7):
			values.append(to_number(ctx, args[index]) if index < len(args) else (1 if index == 2 else 0))
		return JSDate(rt, _date_from_parts(*values, utc=False))

	def date_call(ctx, this, args):
		return JSDate(rt, current_ms()).to_js_string()

	Date = _native(rt, "Date", date_call, 7, date_construct)
	Date.props["prototype"] = rt.date_proto
	rt.date_proto.props["constructor"] = Date
	rt.global_object.props["Date"] = Date

	Date.props["now"] = _native(rt, "now", lambda ctx, this, args: current_ms(), 0)
	Date.props["parse"] = _native(rt, "parse", lambda ctx, this, args: _parse_date_text(to_string(ctx, _arg(args, 0))), 1)

	def date_utc(ctx, this, args):
		values = []
		for index in range(7):
			if index < len(args):
				values.append(to_number(ctx, args[index]))
			else:
				values.append(1 if index == 2 else 0)
		if len(args) == 1:
			# Date.UTC(2020) => 2020-01-01T00:00:00Z
			values = [values[0], 0, 1, 0, 0, 0, 0]
		elif len(args) == 0:
			return float("nan")
		elif len(args) == 2:
			values[2] = 1
		return _date_from_parts(*values, utc=True)

	Date.props["UTC"] = _native(rt, "UTC", date_utc, 7)

	def _this_date(ctx, this):
		if isinstance(this, JSDate):
			return this
		raise rt.error("TypeError", "this is not a Date object.")

	def _date_get(part, utc=False):
		def method(ctx, this, args):
			date = _this_date(ctx, this)
			parts = _date_parts(date.ms, utc)
			if parts is None:
				return float("nan")
			return parts[part]
		return method

	for js_name, part in (
		("FullYear", "year"), ("Month", "month"), ("Date", "day"), ("Day", "weekday"),
		("Hours", "hours"), ("Minutes", "minutes"), ("Seconds", "seconds"), ("Milliseconds", "ms"),
	):
		_method(rt, rt.date_proto, "get" + js_name, _date_get(part, False))
		_method(rt, rt.date_proto, "getUTC" + js_name, _date_get(part, True))

	def d_get_time(ctx, this, args):
		return _this_date(ctx, this).ms

	def d_get_timezone_offset(ctx, this, args):
		date = _this_date(ctx, this)
		if math.isnan(date.ms) or math.isinf(date.ms):
			return float("nan")
		try:
			local = datetime.datetime.fromtimestamp(date.ms / 1000.0)
			offset = local.astimezone().utcoffset()
			if offset is None:
				return 0
			return -offset.total_seconds() / 60.0
		except (OverflowError, OSError, ValueError):
			return float("nan")

	_method(rt, rt.date_proto, "getTime", d_get_time, 0)
	_method(rt, rt.date_proto, "valueOf", d_get_time, 0)
	_method(rt, rt.date_proto, "getTimezoneOffset", d_get_timezone_offset, 0)

	def d_get_year(ctx, this, args):
		parts = _date_parts(_this_date(ctx, this).ms, False)
		return float("nan") if parts is None else parts["year"] - 1900

	_method(rt, rt.date_proto, "getYear", d_get_year, 0)

	def _date_set_generic(parts_to_read, utc, map_two_digit=False):
		def method(ctx, this, args):
			date = _this_date(ctx, this)
			parts = _date_parts(date.ms, utc)
			if parts is None:
				parts = {"year": float("nan"), "month": 0, "day": 1, "hours": 0, "minutes": 0, "seconds": 0, "ms": 0}
			values = {
				"year": parts["year"], "month": parts["month"], "day": parts["day"],
				"hours": parts["hours"], "minutes": parts["minutes"], "seconds": parts["seconds"], "ms": parts["ms"],
			}
			for index, name in enumerate(parts_to_read):
				if index < len(args):
					value = to_number(ctx, args[index])
					values[name] = value
				elif index == 0:
					return float("nan")
			if parts_to_read == ["year"] and len(args) < 2:
				values["month"] = parts["month"]
				values["day"] = parts["day"]
			date.ms = _date_from_parts(values["year"], values["month"], values["day"], values["hours"], values["minutes"], values["seconds"], values["ms"], utc=utc, map_two_digit=map_two_digit)
			return date.ms
		return method

	def d_set_time(ctx, this, args):
		date = _this_date(ctx, this)
		date.ms = float(to_number(ctx, _arg(args, 0)))
		return date.ms

	_method(rt, rt.date_proto, "setTime", d_set_time, 1)
	for method_name, names, utc in (
		("setMilliseconds", ["ms"], False), ("setUTCMilliseconds", ["ms"], True),
		("setSeconds", ["seconds", "ms"], False), ("setUTCSeconds", ["seconds", "ms"], True),
		("setMinutes", ["minutes", "seconds", "ms"], False), ("setUTCMinutes", ["minutes", "seconds", "ms"], True),
		("setHours", ["hours", "minutes", "seconds", "ms"], False), ("setUTCHours", ["hours", "minutes", "seconds", "ms"], True),
		("setDate", ["day"], False), ("setUTCDate", ["day"], True),
		("setMonth", ["month", "day"], False), ("setUTCMonth", ["month", "day"], True),
		("setFullYear", ["year", "month", "day"], False), ("setUTCFullYear", ["year", "month", "day"], True),
	):
		_method(rt, rt.date_proto, method_name, _date_set_generic(names, utc, map_two_digit=False))

	def d_to_string(ctx, this, args):
		return _this_date(ctx, this).to_js_string()

	def d_to_date_string(ctx, this, args):
		parts = _date_parts(_this_date(ctx, this).ms, False)
		if parts is None:
			return "Invalid Date"
		dt = parts["dt"]
		return dt.strftime("%a %b %d %Y")

	def d_to_time_string(ctx, this, args):
		parts = _date_parts(_this_date(ctx, this).ms, False)
		if parts is None:
			return "Invalid Date"
		dt = parts["dt"]
		return dt.strftime("%H:%M:%S GMT%z")

	def d_to_utc_string(ctx, this, args):
		parts = _date_parts(_this_date(ctx, this).ms, True)
		if parts is None:
			return "Invalid Date"
		dt = parts["dt"]
		return dt.strftime("%a, %d %b %Y %H:%M:%S GMT")

	def d_to_iso(ctx, this, args):
		date = _this_date(ctx, this)
		try:
			return date.to_iso_string()
		except ValueError:
			raise rt.error("RangeError", "Invalid time value")

	def d_to_json(ctx, this, args):
		date = _this_date(ctx, this)
		if math.isnan(date.ms) or math.isinf(date.ms):
			return None
		try:
			return date.to_iso_string()
		except ValueError:
			raise rt.error("RangeError", "Invalid time value")

	def d_to_locale_string(ctx, this, args):
		date = _this_date(ctx, this)
		parts = _date_parts(date.ms, False)
		if parts is None:
			return "Invalid Date"
		dt = parts["dt"]
		return dt.strftime("%m/%d/%Y, %H:%M:%S")

	def d_to_locale_date(ctx, this, args):
		parts = _date_parts(_this_date(ctx, this).ms, False)
		if parts is None:
			return "Invalid Date"
		return parts["dt"].strftime("%m/%d/%Y")

	def d_to_locale_time(ctx, this, args):
		parts = _date_parts(_this_date(ctx, this).ms, False)
		if parts is None:
			return "Invalid Date"
		return parts["dt"].strftime("%H:%M:%S")

	_method(rt, rt.date_proto, "toString", d_to_string, 0)
	_method(rt, rt.date_proto, "toDateString", d_to_date_string, 0)
	_method(rt, rt.date_proto, "toTimeString", d_to_time_string, 0)
	_method(rt, rt.date_proto, "toGMTString", d_to_utc_string, 0)
	_method(rt, rt.date_proto, "toUTCString", d_to_utc_string, 0)
	_method(rt, rt.date_proto, "toISOString", d_to_iso, 0)
	_method(rt, rt.date_proto, "toJSON", d_to_json, 1)
	_method(rt, rt.date_proto, "toLocaleString", d_to_locale_string, 0)
	_method(rt, rt.date_proto, "toLocaleDateString", d_to_locale_date, 0)
	_method(rt, rt.date_proto, "toLocaleTimeString", d_to_locale_time, 0)

	# ---------------- Error types ----------------
	rt.error_proto.props["name"] = "Error"
	rt.error_proto.props["message"] = ""

	def error_to_string(ctx, this, args):
		if not isinstance(this, JSObject):
			raise rt.error("TypeError", "Error.prototype.toString called on non-object")
		name = rt.get_prop(ctx, this, "name")
		name_text = "Error" if name is UNDEFINED else to_string(ctx, name)
		message = rt.get_prop(ctx, this, "message")
		message_text = "" if message is UNDEFINED else to_string(ctx, message)
		if not name_text:
			return message_text
		if not message_text:
			return name_text
		return name_text + ": " + message_text

	_method(rt, rt.error_proto, "toString", error_to_string, 0)

	def error_construct(ctx, args):
		message_raw = _arg(args, 0)
		message = "" if message_raw is UNDEFINED else to_string(ctx, message_raw)
		return JSErrorObject(rt, "Error", message)

	def error_call(ctx, this, args):
		return error_construct(ctx, args)

	Error = _native(rt, "Error", error_call, 1, error_construct)
	Error.props["prototype"] = rt.error_proto
	rt.error_proto.props["constructor"] = Error
	rt.global_object.props["Error"] = Error

	def install_error_type(name):
		def construct(ctx, args):
			message_raw = _arg(args, 0)
			message = "" if message_raw is UNDEFINED else to_string(ctx, message_raw)
			error = JSErrorObject(rt, name, message)
			error.proto = proto
			return error

		def call(ctx, this, args):
			return construct(ctx, args)

		proto = JSObject(rt.error_proto, "Object")
		proto.props["name"] = name
		proto.props["message"] = ""
		ctor = _native(rt, name, call, 1, construct)
		ctor.props["prototype"] = proto
		proto.props["constructor"] = ctor
		rt.global_object.props[name] = ctor
		return ctor, proto

	for error_name in ("TypeError", "RangeError", "ReferenceError", "SyntaxError", "URIError", "EvalError"):
		install_error_type(error_name)

	def aggregate_construct(ctx, args):
		errors_arg = _arg(args, 0)
		try:
			values = rt.iterate_values(ctx, errors_arg)
		except ThrowSignal:
			values = []
		message_raw = _arg(args, 1)
		message = "" if message_raw is UNDEFINED else to_string(ctx, message_raw)
		error = JSErrorObject(rt, "AggregateError", message)
		error.proto = proto
		error.props["errors"] = JSArray(rt, values)
		return error

	def aggregate_call(ctx, this, args):
		return aggregate_construct(ctx, args)

	proto = JSObject(rt.error_proto, "Object")
	proto.props["name"] = "AggregateError"
	proto.props["message"] = ""
	AggregateError = _native(rt, "AggregateError", aggregate_call, 2, aggregate_construct)
	AggregateError.props["prototype"] = proto
	proto.props["constructor"] = AggregateError
	rt.global_object.props["AggregateError"] = AggregateError


# ---------------------------------------------------------------------------
# Collections, Promise, Symbol and utility globals
# ---------------------------------------------------------------------------

def _install_collections_promises(rt):
	# ---------------- Map ----------------
	def map_construct(ctx, args):
		result = JSMap(rt)
		iterable = _arg(args, 0)
		if iterable is not UNDEFINED and iterable is not None:
			for entry in rt.iterate_values(ctx, iterable):
				if entry is UNDEFINED or entry is None:
					raise rt.error("TypeError", "Iterator value is not an entry object")
				key = rt.get_prop(ctx, entry, "0")
				value = rt.get_prop(ctx, entry, "1")
				result.set(key, value)
		return result

	def map_call(ctx, this, args):
		raise rt.error("TypeError", "Constructor Map requires 'new'")

	Map = _native(rt, "Map", map_call, 0, map_construct)
	Map.props["prototype"] = rt.map_proto
	rt.map_proto.props["constructor"] = Map
	rt.global_object.props["Map"] = Map

	def _this_map(ctx, this):
		if isinstance(this, JSMap):
			return this
		raise rt.error("TypeError", "Method Map.prototype called on incompatible receiver")

	def map_get(ctx, this, args):
		return _this_map(ctx, this).get(_arg(args, 0))

	def map_set(ctx, this, args):
		m = _this_map(ctx, this)
		m.set(_arg(args, 0), _arg(args, 1))
		return m

	def map_has(ctx, this, args):
		return _this_map(ctx, this).has(_arg(args, 0))

	def map_delete(ctx, this, args):
		return _this_map(ctx, this).delete(_arg(args, 0))

	def map_clear(ctx, this, args):
		_this_map(ctx, this).clear()
		return UNDEFINED

	def map_for_each(ctx, this, args):
		m = _this_map(ctx, this)
		callback = _arg(args, 0)
		this_arg = _arg(args, 1)
		if not is_callable(callback):
			raise rt.error("TypeError", "%s is not a function" % rt.inspect(ctx, callback))
		for key, value in list(m.entries):
			rt.call(ctx, callback, this_arg, [value, key, m])
		return UNDEFINED

	def map_keys(ctx, this, args):
		m = _this_map(ctx, this)
		return _iterator_object(rt, [key for key, _value in m.entries])

	def map_values(ctx, this, args):
		m = _this_map(ctx, this)
		return _iterator_object(rt, [value for _key, value in m.entries])

	def map_entries(ctx, this, args):
		m = _this_map(ctx, this)
		return _iterator_object(rt, [JSArray(rt, [key, value]) for key, value in m.entries])

	_method(rt, rt.map_proto, "get", map_get, 1)
	_method(rt, rt.map_proto, "set", map_set, 2)
	_method(rt, rt.map_proto, "has", map_has, 1)
	_method(rt, rt.map_proto, "delete", map_delete, 1)
	_method(rt, rt.map_proto, "clear", map_clear, 0)
	_method(rt, rt.map_proto, "forEach", map_for_each, 1)
	_method(rt, rt.map_proto, "keys", map_keys, 0)
	_method(rt, rt.map_proto, "values", map_values, 0)
	_method(rt, rt.map_proto, "entries", map_entries, 0)
	rt.map_proto.props["@@iterator"] = rt.map_proto.props["entries"]

	# ---------------- Set ----------------
	def set_construct(ctx, args):
		result = JSSet(rt)
		iterable = _arg(args, 0)
		if iterable is not UNDEFINED and iterable is not None:
			for value in rt.iterate_values(ctx, iterable):
				result.add(value)
		return result

	def set_call(ctx, this, args):
		raise rt.error("TypeError", "Constructor Set requires 'new'")

	Set = _native(rt, "Set", set_call, 0, set_construct)
	Set.props["prototype"] = rt.set_proto
	rt.set_proto.props["constructor"] = Set
	rt.global_object.props["Set"] = Set

	def _this_set(ctx, this):
		if isinstance(this, JSSet):
			return this
		raise rt.error("TypeError", "Method Set.prototype called on incompatible receiver")

	def set_add(ctx, this, args):
		s = _this_set(ctx, this)
		s.add(_arg(args, 0))
		return s

	def set_has(ctx, this, args):
		return _this_set(ctx, this).has(_arg(args, 0))

	def set_delete(ctx, this, args):
		return _this_set(ctx, this).delete(_arg(args, 0))

	def set_clear(ctx, this, args):
		_this_set(ctx, this).clear()
		return UNDEFINED

	def set_for_each(ctx, this, args):
		s = _this_set(ctx, this)
		callback = _arg(args, 0)
		this_arg = _arg(args, 1)
		if not is_callable(callback):
			raise rt.error("TypeError", "%s is not a function" % rt.inspect(ctx, callback))
		for value in list(s.values):
			rt.call(ctx, callback, this_arg, [value, value, s])
		return UNDEFINED

	def set_values(ctx, this, args):
		s = _this_set(ctx, this)
		return _iterator_object(rt, list(s.values))

	def set_entries(ctx, this, args):
		s = _this_set(ctx, this)
		return _iterator_object(rt, [JSArray(rt, [value, value]) for value in s.values])

	_method(rt, rt.set_proto, "add", set_add, 1)
	_method(rt, rt.set_proto, "has", set_has, 1)
	_method(rt, rt.set_proto, "delete", set_delete, 1)
	_method(rt, rt.set_proto, "clear", set_clear, 0)
	_method(rt, rt.set_proto, "forEach", set_for_each, 1)
	_method(rt, rt.set_proto, "values", set_values, 0)
	_method(rt, rt.set_proto, "keys", set_values, 0)
	_method(rt, rt.set_proto, "entries", set_entries, 0)
	rt.set_proto.props["@@iterator"] = rt.set_proto.props["values"]

	# ---------------- Promise ----------------
	def _reaction(result_promise, handler, fulfilled):
		def reaction(value):
			ctx = rt.current_ctx()
			if not is_callable(handler):
				if fulfilled:
					result_promise.resolve(value)
				else:
					result_promise.reject(value)
				return
			try:
				returned = rt.call(ctx, handler, UNDEFINED, [value])
			except ThrowSignal as thrown:
				result_promise.reject(thrown.value)
				return
			result_promise.resolve(returned)
		return reaction

	def promise_then_impl(ctx, promise, on_fulfilled, on_rejected):
		result = JSPromise(rt)
		promise.then_internal(_reaction(result, on_fulfilled, True), _reaction(result, on_rejected, False))
		return result

	def promise_construct(ctx, args):
		executor = _arg(args, 0)
		if not is_callable(executor):
			raise rt.error("TypeError", "Promise resolver %s is not a function" % rt.inspect(ctx, executor))
		promise = JSPromise(rt)
		settled = [False]

		def resolve_fn(c, this, args):
			if not settled[0]:
				settled[0] = True
				promise.resolve(_arg(args, 0))
			return UNDEFINED

		def reject_fn(c, this, args):
			if not settled[0]:
				settled[0] = True
				promise.reject(_arg(args, 0))
			return UNDEFINED

		resolve_native = _native(rt, "resolve", resolve_fn, 1)
		reject_native = _native(rt, "reject", reject_fn, 1)
		try:
			rt.call(ctx, executor, UNDEFINED, [resolve_native, reject_native])
		except ThrowSignal as thrown:
			if not settled[0]:
				settled[0] = True
				promise.reject(thrown.value)
		return promise

	def promise_call(ctx, this, args):
		raise rt.error("TypeError", "Promise constructor cannot be invoked without 'new'")

	Promise = _native(rt, "Promise", promise_call, 1, promise_construct)
	Promise.props["prototype"] = rt.promise_proto
	rt.promise_proto.props["constructor"] = Promise
	rt.global_object.props["Promise"] = Promise

	def promise_then(ctx, this, args):
		if not isinstance(this, JSPromise):
			raise rt.error("TypeError", "Method Promise.prototype.then called on incompatible receiver")
		return promise_then_impl(ctx, this, _arg(args, 0), _arg(args, 1))

	def promise_catch(ctx, this, args):
		if not isinstance(this, JSPromise):
			raise rt.error("TypeError", "Method Promise.prototype.catch called on incompatible receiver")
		return promise_then_impl(ctx, this, UNDEFINED, _arg(args, 0))

	def promise_finally(ctx, this, args):
		if not isinstance(this, JSPromise):
			raise rt.error("TypeError", "Method Promise.prototype.finally called on incompatible receiver")
		on_finally = _arg(args, 0)
		if not is_callable(on_finally):
			return promise_then_impl(ctx, this, on_finally, on_finally)
		result = JSPromise(rt)

		def after_ok(value):
			c = rt.current_ctx()
			try:
				outcome = rt.call(c, on_finally, UNDEFINED, [])
			except ThrowSignal as thrown:
				result.reject(thrown.value)
				return
			waited = rt.promise_of(outcome)
			waited.then_internal(lambda _v: result.resolve(value), result.reject)

		def after_err(reason):
			c = rt.current_ctx()
			try:
				outcome = rt.call(c, on_finally, UNDEFINED, [])
			except ThrowSignal as thrown:
				result.reject(thrown.value)
				return
			waited = rt.promise_of(outcome)
			waited.then_internal(lambda _v: result.reject(reason), result.reject)

		this.then_internal(after_ok, after_err)
		return result

	_method(rt, rt.promise_proto, "then", promise_then, 2)
	_method(rt, rt.promise_proto, "catch", promise_catch, 1)
	_method(rt, rt.promise_proto, "finally", promise_finally, 1)

	def promise_resolve_static(ctx, this, args):
		return rt.promise_of(_arg(args, 0))

	def promise_reject_static(ctx, this, args):
		promise = JSPromise(rt)
		promise.reject(_arg(args, 0))
		return promise

	Promise.props["resolve"] = _native(rt, "resolve", promise_resolve_static, 1)
	Promise.props["reject"] = _native(rt, "reject", promise_reject_static, 1)

	def _collect_input(ctx, args, result):
		try:
			return rt.iterate_values(ctx, _arg(args, 0)), None
		except ThrowSignal as thrown:
			result.reject(thrown.value)
			return None, thrown

	def promise_all(ctx, this, args):
		result = JSPromise(rt)
		items, _err = _collect_input(ctx, args, result)
		if items is None:
			return result
		if not items:
			result.resolve(JSArray(rt, []))
			return result
		results = [UNDEFINED] * len(items)
		remaining = [len(items)]
		settled = [False]

		def make_ok(index):
			def on_ok(value):
				if settled[0]:
					return
				results[index] = value
				remaining[0] -= 1
				if remaining[0] == 0:
					settled[0] = True
					result.resolve(JSArray(rt, results))
			return on_ok

		def on_err(reason):
			if not settled[0]:
				settled[0] = True
				result.reject(reason)

		for index, item in enumerate(items):
			rt.promise_of(item).then_internal(make_ok(index), on_err)
		return result

	Promise.props["all"] = _native(rt, "all", promise_all, 1)

	def promise_all_settled(ctx, this, args):
		result = JSPromise(rt)
		items, _err = _collect_input(ctx, args, result)
		if items is None:
			return result
		if not items:
			result.resolve(JSArray(rt, []))
			return result
		results = [UNDEFINED] * len(items)
		remaining = [len(items)]
		settled = [False]

		def make_ok(index):
			def on_ok(value):
				if settled[0]:
					return
				entry = JSObject(rt.object_proto, "Object")
				entry.props["status"] = "fulfilled"
				entry.props["value"] = value
				results[index] = entry
				remaining[0] -= 1
				if remaining[0] == 0:
					settled[0] = True
					result.resolve(JSArray(rt, results))
			return on_ok

		def make_err(index):
			def on_err(reason):
				if settled[0]:
					return
				entry = JSObject(rt.object_proto, "Object")
				entry.props["status"] = "rejected"
				entry.props["reason"] = reason
				results[index] = entry
				remaining[0] -= 1
				if remaining[0] == 0:
					settled[0] = True
					result.resolve(JSArray(rt, results))
			return on_err

		for index, item in enumerate(items):
			rt.promise_of(item).then_internal(make_ok(index), make_err(index))
		return result

	Promise.props["allSettled"] = _native(rt, "allSettled", promise_all_settled, 1)

	def promise_race(ctx, this, args):
		result = JSPromise(rt)
		items, _err = _collect_input(ctx, args, result)
		if items is None:
			return result
		settled = [False]

		def on_ok(value):
			if not settled[0]:
				settled[0] = True
				result.resolve(value)

		def on_err(reason):
			if not settled[0]:
				settled[0] = True
				result.reject(reason)

		for item in items:
			rt.promise_of(item).then_internal(on_ok, on_err)
		return result

	Promise.props["race"] = _native(rt, "race", promise_race, 1)

	def promise_any(ctx, this, args):
		result = JSPromise(rt)
		items, _err = _collect_input(ctx, args, result)
		if items is None:
			return result
		if not items:
			error = rt.make_error("AggregateError", "All promises were rejected")
			error.props["errors"] = JSArray(rt, [])
			result.reject(error)
			return result
		reasons = [UNDEFINED] * len(items)
		remaining = [len(items)]
		settled = [False]

		def make_err(index):
			def on_err(reason):
				if settled[0]:
					return
				reasons[index] = reason
				remaining[0] -= 1
				if remaining[0] == 0:
					settled[0] = True
					error = rt.make_error("AggregateError", "All promises were rejected")
					error.props["errors"] = JSArray(rt, reasons)
					result.reject(error)
			return on_err

		def on_ok(value):
			if not settled[0]:
				settled[0] = True
				result.resolve(value)

		for index, item in enumerate(items):
			rt.promise_of(item).then_internal(on_ok, make_err(index))
		return result

	Promise.props["any"] = _native(rt, "any", promise_any, 1)

	def promise_with_resolvers(ctx, this, args):
		promise = JSPromise(rt)
		settled = [False]

		def resolve_fn(c, this_arg, args):
			if not settled[0]:
				settled[0] = True
				promise.resolve(_arg(args, 0))
			return UNDEFINED

		def reject_fn(c, this_arg, args):
			if not settled[0]:
				settled[0] = True
				promise.reject(_arg(args, 0))
			return UNDEFINED

		obj = JSObject(rt.object_proto, "Object")
		obj.props["promise"] = promise
		obj.props["resolve"] = _native(rt, "resolve", resolve_fn, 1)
		obj.props["reject"] = _native(rt, "reject", reject_fn, 1)
		return obj

	Promise.props["withResolvers"] = _native(rt, "withResolvers", promise_with_resolvers, 0)

	# ---------------- Symbol (minimal, string-backed) ----------------
	symbol_registry = {}

	def symbol_call(ctx, this, args):
		description = "" if _arg(args, 0) is UNDEFINED else to_string(ctx, args[0])
		rt.symbol_counter += 1
		return "@@sym:%d:%s" % (rt.symbol_counter, description)

	Symbol = _native(rt, "Symbol", symbol_call, 0)
	rt.global_object.props["Symbol"] = Symbol
	Symbol.props.update({
		"iterator": "@@iterator",
		"asyncIterator": "@@asyncIterator",
		"toStringTag": "@@toStringTag",
		"hasInstance": "@@hasInstance",
		"toPrimitive": "@@toPrimitive",
		"species": "@@species",
		"isConcatSpreadable": "@@isConcatSpreadable",
		"unscopables": "@@unscopables",
		"match": "@@match",
		"matchAll": "@@matchAll",
		"replace": "@@replace",
		"search": "@@search",
		"split": "@@split",
	})

	def symbol_for(ctx, this, args):
		key = to_string(ctx, _arg(args, 0))
		if key in symbol_registry:
			return symbol_registry[key]
		rt.symbol_counter += 1
		sym = "@@sym:%d:%s" % (rt.symbol_counter, key)
		symbol_registry[key] = sym
		return sym

	def symbol_key_for(ctx, this, args):
		target = _arg(args, 0)
		for key, sym in symbol_registry.items():
			if sym == target:
				return key
		return UNDEFINED

	Symbol.props["for"] = _native(rt, "for", symbol_for, 1)
	Symbol.props["keyFor"] = _native(rt, "keyFor", symbol_key_for, 1)

	# ---------------- URI, Base64, structuredClone, eval, queueMicrotask ----------------
	def _uri_encode(ctx, text, safe):
		return urllib.parse.quote(text, safe=safe)

	def encode_uri_component(ctx, this, args):
		return _uri_encode(ctx, to_string(ctx, _arg(args, 0)), "-_.!~*'()")

	def encode_uri(ctx, this, args):
		return _uri_encode(ctx, to_string(ctx, _arg(args, 0)), "-_.!~*'();/?:@&=+$,#")

	def _validate_percent(text):
		index = 0
		length = len(text)
		while index < length:
			if text[index] == "%":
				if index + 2 >= length:
					raise ValueError("URI malformed")
				try:
					int(text[index + 1:index + 3], 16)
				except ValueError:
					raise ValueError("URI malformed")
				index += 3
			else:
				index += 1

	def decode_uri_component(ctx, this, args):
		text = to_string(ctx, _arg(args, 0))
		try:
			_validate_percent(text)
			decoded = urllib.parse.unquote(text, errors="strict")
		except (ValueError, UnicodeDecodeError):
			raise rt.error("URIError", "URI malformed")
		return decoded

	def decode_uri(ctx, this, args):
		text = to_string(ctx, _arg(args, 0))
		reserved = ";/?:@&=+$,#"
		try:
			_validate_percent(text)
			decoded = urllib.parse.unquote(text, errors="strict")
		except (ValueError, UnicodeDecodeError):
			raise rt.error("URIError", "URI malformed")
		# Reserved characters that were themselves escaped must stay escaped.
		out = []
		source = text
		for ch in decoded:
			if ch in reserved and ch not in source:
				for byte in ch.encode("utf-8"):
					out.append("%%%02X" % byte)
			else:
				out.append(ch)
		return "".join(out)

	def escape_fn(ctx, this, args):
		text = to_string(ctx, _arg(args, 0))
		safe = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789@*_+-./"
		out = []
		for ch in text:
			if ch in safe:
				out.append(ch)
			else:
				code = ord(ch)
				if code < 256:
					out.append("%%%02X" % code)
				else:
					out.append("%%u%04X" % code)
		return "".join(out)

	def unescape_fn(ctx, this, args):
		text = to_string(ctx, _arg(args, 0))
		return re.sub(r"%u([0-9a-fA-F]{4})|%([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)) if m.group(1) else chr(int(m.group(2), 16)), text)

	def btoa_fn(ctx, this, args):
		import base64
		text = to_string(ctx, _arg(args, 0))
		try:
			raw = bytes(ord(ch) for ch in text)
		except ValueError:
			raise rt.error("InvalidCharacterError", "The string to be encoded contains characters outside of the Latin1 range.")
		return base64.b64encode(raw).decode("ascii")

	def atob_fn(ctx, this, args):
		import base64
		text = to_string(ctx, _arg(args, 0))
		cleaned = re.sub(r"[\t\n\f\r ]", "", text)
		try:
			raw = base64.b64decode(cleaned, validate=True)
		except Exception:
			raise rt.error("InvalidCharacterError", "The string to be decoded is not correctly encoded.")
		return "".join(chr(byte) for byte in raw)

	def structured_clone(ctx, this, args):
		memo = {}

		def clone(value):
			if not isinstance(value, JSObject):
				return value
			if isinstance(value, (JSFunction, JSNative, JSPromise)):
				raise rt.error("DataCloneError", "Value could not be cloned")
			oid = id(value)
			if oid in memo:
				return memo[oid]
			if isinstance(value, JSDate):
				copied = JSDate(rt, value.ms)
			elif isinstance(value, JSRegExp):
				copied = JSRegExp(rt, value.pattern, value.flags)
			elif isinstance(value, JSArray):
				copied = JSArray(rt, [])
				memo[oid] = copied
				copied.items = [HOLE if item is HOLE else clone(item) for item in value.items]
				for key, item in value.props.items():
					copied.props[key] = clone(item)
				return copied
			elif isinstance(value, JSMap):
				copied = JSMap(rt)
				memo[oid] = copied
				copied.entries = [[clone(key), clone(item)] for key, item in value.entries]
				return copied
			elif isinstance(value, JSSet):
				copied = JSSet(rt)
				memo[oid] = copied
				for item in value.values:
					copied.add(clone(item))
				return copied
			elif isinstance(value, JSPrimitiveWrapper):
				copied = JSPrimitiveWrapper(rt, value.proto, value.primitive, value.class_name)
			else:
				copied = JSObject(value.proto, value.class_name)
			memo[oid] = copied
			for key, item in value.props.items():
				copied.props[key] = clone(item)
			return copied

		cloned = clone(_arg(args, 0))
		result = JSObject(rt.object_proto, "Object")
		if cloned is UNDEFINED or cloned is None or not isinstance(cloned, JSObject):
			return cloned
		return cloned

	def queue_microtask(ctx, this, args):
		callback = _arg(args, 0)
		if not is_callable(callback):
			raise rt.error("TypeError", "queueMicrotask callback must be a function")
		holder = JSPromise(rt)
		holder.resolve(UNDEFINED)

		def run(_value):
			c = rt.current_ctx()
			rt.call(c, callback, UNDEFINED, [])

		rt._queue_promise_job(holder, (run, None))
		return UNDEFINED

	def global_eval(ctx, this, args):
		value = _arg(args, 0)
		if not isinstance(value, str):
			return value
		try:
			return rt.eval_code(ctx, value, ctx.env)
		except JSSyntaxError as err:
			raise rt.error("SyntaxError", str(err))

	for name, fn, length in (
		("encodeURIComponent", encode_uri_component, 1), ("encodeURI", encode_uri, 1),
		("decodeURIComponent", decode_uri_component, 1), ("decodeURI", decode_uri, 1),
		("escape", escape_fn, 1), ("unescape", unescape_fn, 1),
		("btoa", btoa_fn, 1), ("atob", atob_fn, 1),
		("structuredClone", structured_clone, 1), ("queueMicrotask", queue_microtask, 1),
		("eval", global_eval, 1),
	):
		rt.global_object.props[name] = _native(rt, name, fn, length)


# ---------------------------------------------------------------------------
# Console, timers, dialogs and misc globals
# ---------------------------------------------------------------------------

def _install_console_timers_globals(rt):
	rt._start_time = time.monotonic()

	def _console_method(level):
		def method(ctx, this, args):
			rt._console_write(level, args)
			return UNDEFINED
		return method

	console = JSObject(rt.object_proto, "Console")
	rt.global_object.props["console"] = console
	for name, level in (("log", "log"), ("info", "info"), ("warn", "warn"), ("error", "error"), ("debug", "debug"), ("trace", "log")):
		console.props[name] = _native(rt, name, _console_method(level), 0)

	def console_assert(ctx, this, args):
		condition = _arg(args, 0)
		if not to_boolean(condition):
			rt._console_write("error", ["Assertion failed"] + list(args[1:]))
		return UNDEFINED

	def console_dir(ctx, this, args):
		rt._console_write("log", args[:1])
		return UNDEFINED

	def console_table(ctx, this, args):
		rt._console_write("log", args[:1])
		return UNDEFINED

	def console_count(ctx, this, args):
		label = "default" if _arg(args, 0) is UNDEFINED else to_string(ctx, args[0])
		counts = getattr(rt, "_console_counts", None)
		if counts is None:
			counts = {}
			rt._console_counts = counts
		counts[label] = counts.get(label, 0) + 1
		rt._console_write("log", ["%s: %d" % (label, counts[label])])
		return UNDEFINED

	def console_time(ctx, this, args):
		label = "default" if _arg(args, 0) is UNDEFINED else to_string(ctx, args[0])
		timers = getattr(rt, "_console_timers", None)
		if timers is None:
			timers = {}
			rt._console_timers = timers
		timers[label] = time.monotonic()
		return UNDEFINED

	def console_time_end(ctx, this, args):
		label = "default" if _arg(args, 0) is UNDEFINED else to_string(ctx, args[0])
		timers = getattr(rt, "_console_timers", None) or {}
		start = timers.pop(label, None)
		if start is None:
			rt._console_write("warn", ["Timer '%s' does not exist" % label])
		else:
			elapsed = (time.monotonic() - start) * 1000.0
			rt._console_write("log", ["%s: %.2fms" % (label, elapsed)])
		return UNDEFINED

	def console_noop(ctx, this, args):
		return UNDEFINED

	console.props["assert"] = _native(rt, "assert", console_assert, 1)
	console.props["dir"] = _native(rt, "dir", console_dir, 1)
	console.props["table"] = _native(rt, "table", console_table, 1)
	console.props["count"] = _native(rt, "count", console_count, 0)
	console.props["time"] = _native(rt, "time", console_time, 1)
	console.props["timeEnd"] = _native(rt, "timeEnd", console_time_end, 1)
	for name in ("group", "groupCollapsed", "groupEnd", "clear", "timeLog"):
		console.props[name] = _native(rt, name, console_noop, 0)

	# Timers
	def set_timeout(ctx, this, args):
		callback = _arg(args, 0)
		delay = _arg(args, 1)
		return rt.set_timer(callback, delay, list(args[2:]), False)

	def set_interval(ctx, this, args):
		callback = _arg(args, 0)
		delay = _arg(args, 1)
		return rt.set_timer(callback, delay, list(args[2:]), True)

	def clear_timer(ctx, this, args):
		rt.clear_timer(_arg(args, 0))
		return UNDEFINED

	rt.global_object.props["setTimeout"] = _native(rt, "setTimeout", set_timeout, 1)
	rt.global_object.props["setInterval"] = _native(rt, "setInterval", set_interval, 1)
	rt.global_object.props["clearTimeout"] = _native(rt, "clearTimeout", clear_timer, 1)
	rt.global_object.props["clearInterval"] = _native(rt, "clearInterval", clear_timer, 1)

	def request_animation_frame(ctx, this, args):
		callback = _arg(args, 0)
		if not is_callable(callback):
			raise rt.error("TypeError", "requestAnimationFrame callback must be a function")
		timestamp = (time.monotonic() - rt._start_time) * 1000.0
		return rt.set_timer(callback, 16, [timestamp], False)

	def cancel_animation_frame(ctx, this, args):
		rt.clear_timer(_arg(args, 0))
		return UNDEFINED

	if "requestAnimationFrame" not in rt.global_object.props:
		rt.global_object.props["requestAnimationFrame"] = _native(rt, "requestAnimationFrame", request_animation_frame, 1)
		rt.global_object.props["cancelAnimationFrame"] = _native(rt, "cancelAnimationFrame", cancel_animation_frame, 1)

	# performance
	performance = JSObject(rt.object_proto, "Performance")
	performance.props["now"] = _native(rt, "now", lambda ctx, this, args: (time.monotonic() - rt._start_time) * 1000.0, 0)
	performance.props["timeOrigin"] = time.time() * 1000.0
	rt.global_object.props["performance"] = performance

	# Dialog defaults (hosts such as the Browser replace these hooks)
	def host_dialog(name, default_value):
		handler = getattr(rt.host, "js_" + name, None)
		if handler is None:
			handler = getattr(rt.host, name, None)
		return handler if callable(handler) else None

	def alert_fn(ctx, this, args):
		message = "" if not args else to_string(ctx, args[0])
		handler = host_dialog("alert", None)
		if handler is not None:
			handler(message)
		else:
			rt._console_write("log", ["[alert] " + message])
		return UNDEFINED

	def confirm_fn(ctx, this, args):
		message = "" if not args else to_string(ctx, args[0])
		handler = host_dialog("confirm", None)
		if handler is not None:
			try:
				return True if handler(message) else False
			except Exception:
				return False
		return False

	def prompt_fn(ctx, this, args):
		message = "" if not args else to_string(ctx, args[0])
		default = "" if len(args) < 2 or args[1] is UNDEFINED else to_string(ctx, args[1])
		handler = host_dialog("prompt", None)
		if handler is not None:
			result = handler(message, default)
			if result is None:
				return None
			return to_string(ctx, result)
		return None

	rt.global_object.props["alert"] = _native(rt, "alert", alert_fn, 0)
	rt.global_object.props["confirm"] = _native(rt, "confirm", confirm_fn, 0)
	rt.global_object.props["prompt"] = _native(rt, "prompt", prompt_fn, 0)

	# Minimal Intl helpers so date/number formatting calls do not crash pages.
	intl = JSObject(rt.object_proto, "Intl")
	rt.global_object.props["Intl"] = intl

	def intl_number_format_ctor(ctx, args):
		obj = JSObject(rt.object_proto, "Object")
		options = _arg(args, 1)

		def format_method(c, this, fargs):
			value = float(to_number(c, _arg(fargs, 0)))
			if math.isnan(value) or math.isinf(value):
				return js_number_to_string(value)
			if isinstance(options, JSObject):
				style = to_string(c, rt.get_prop(c, options, "style"))
				if style == "percent":
					return js_number_to_string(value * 100) + "%"
				currency = rt.get_prop(c, options, "currency")
				if style == "currency" and currency is not UNDEFINED:
					cur = to_string(c, currency)
					symbols = {"USD": "$", "EUR": "\\u20ac", "GBP": "\\u00a3", "JPY": "\\u00a5"}
					sym = symbols.get(cur, cur + " ")
					return sym + ("%.2f" % value)
			return js_number_to_string(value)

		obj.props["format"] = _native(rt, "format", format_method, 1)
		return obj

	def intl_date_format_ctor(ctx, args):
		obj = JSObject(rt.object_proto, "Object")

		def format_method(c, this, fargs):
			raw = _arg(fargs, 0)
			ms = raw.ms if isinstance(raw, JSDate) else float(to_number(c, raw))
			date = JSDate(rt, ms)
			return date.to_js_string() if not (math.isnan(ms) or math.isinf(ms)) else "Invalid Date"

		obj.props["format"] = _native(rt, "format", format_method, 1)
		return obj

	for name, ctor in (("NumberFormat", intl_number_format_ctor), ("DateTimeFormat", intl_date_format_ctor)):
		IntlCtor = JSNative(rt, name, lambda ctx, this, args, f=ctor: f(ctx, args), 1, lambda ctx, args, f=ctor: f(ctx, args))
		intl.props[name] = IntlCtor

	# window/self aliases should always include the newly installed globals because
	# they all share the same global object.
	rt.global_object.props["window"] = rt.global_object
	rt.global_object.props["self"] = rt.global_object
	rt.global_object.props["globalThis"] = rt.global_object


# === BUILTINS-MORE ===
