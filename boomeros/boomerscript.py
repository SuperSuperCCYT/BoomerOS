"""BoomerScript: a tiny built-in scripting language for BoomerOS apps.

BoomerScript is small but real: variables, strings and numbers, arithmetic,
if/elif/else, while and repeat loops, input() and print. It runs in-process,
so BoomerScript apps work everywhere without installing a runtime.
"""

MAX_STEPS = 250_000


class BoomerScriptError(Exception):
	pass


class BoomerScriptStopped(Exception):
	pass


class _Break(Exception):
	pass


class _Continue(Exception):
	pass


class _Stop(Exception):
	pass


_TWO_CHAR_OPS = ("==", "!=", "<=", ">=", "+=", "-=", "*=", "/=")
_ONE_CHAR_OPS = "+-*/%=<>(),:"
_ASSIGN_OPS = ("=", "+=", "-=", "*=", "/=")
_KEYWORDS = {
	"if", "elif", "else", "while", "repeat", "print", "break", "continue",
	"stop", "exit", "pass", "and", "or", "not",
}


def _error(line, message):
	return BoomerScriptError(f"Line {line}: {message}")


def _leading_indent(raw):
	col = 0
	index = 0
	while index < len(raw) and raw[index] in " \t":
		if raw[index] == "\t":
			col += 4 - (col % 4)
		else:
			col += 1
		index += 1
	return col, raw[index:]


def _tokenize(text, lineno):
	tokens = []
	i = 0
	n = len(text)
	while i < n:
		ch = text[i]
		if ch in " \t":
			i += 1
			continue
		if ch == "#":
			break
		if ch in "'\"":
			quote = ch
			i += 1
			chars = []
			closed = False
			while i < n:
				c = text[i]
				if c == "\\":
					i += 1
					if i >= n:
						raise _error(lineno, "Unterminated string")
					esc = text[i]
					chars.append({"n": "\n", "t": "\t", "r": "\r", "\\": "\\", "'": "'", '"': '"'}.get(esc, esc))
					i += 1
					continue
				if c == quote:
					closed = True
					i += 1
					break
				chars.append(c)
				i += 1
			if not closed:
				raise _error(lineno, "Unterminated string")
			tokens.append(("STRING", "".join(chars)))
			continue
		if ch.isdigit() or (ch == "." and i + 1 < n and text[i + 1].isdigit()):
			start = i
			dots = 0
			while i < n and (text[i].isdigit() or (text[i] == "." and dots == 0)):
				if text[i] == ".":
					dots += 1
				i += 1
			raw = text[start:i]
			try:
				value = float(raw) if "." in raw else int(raw)
			except ValueError:
				raise _error(lineno, f"Bad number '{raw}'")
			tokens.append(("NUMBER", value))
			continue
		if ch.isalpha() or ch == "_":
			start = i
			while i < n and (text[i].isalnum() or text[i] == "_"):
				i += 1
			tokens.append(("NAME", text[start:i]))
			continue
		two = text[i:i + 2]
		if two in _TWO_CHAR_OPS:
			tokens.append(("OP", two))
			i += 2
			continue
		if ch in _ONE_CHAR_OPS:
			tokens.append(("OP", ch))
			i += 1
			continue
		raise _error(lineno, f"Unexpected character '{ch}'")
	return tokens


def _logical_lines(source):
	text = str(source).replace("\r\n", "\n").replace("\r", "\n")
	if text.startswith("\ufeff"):
		text = text[1:]
	lines = []
	for number, raw in enumerate(text.split("\n"), 1):
		indent, rest = _leading_indent(raw)
		stripped = rest.strip()
		if not stripped or stripped.startswith("#"):
			continue
		tokens = _tokenize(stripped, number)
		if tokens:
			lines.append((indent, tokens, number))
	return lines


class _Parser:
	def __init__(self, lines):
		self.lines = lines
		self.pos = 0

	def parse(self):
		if not self.lines:
			return []
		if self.lines[0][0] != 0:
			raise _error(self.lines[0][2], "Unexpected indentation")
		body = self._block(0)
		if self.pos < len(self.lines):
			raise _error(self.lines[self.pos][2], "Unexpected indentation")
		return body

	def _block(self, indent):
		statements = []
		while self.pos < len(self.lines):
			line_indent, tokens, lineno = self.lines[self.pos]
			if line_indent < indent:
				break
			if line_indent > indent:
				raise _error(lineno, "Unexpected indentation")
			statements.append(self._statement(indent))
		return statements

	def _suite(self, indent, header_line):
		if self.pos >= len(self.lines) or self.lines[self.pos][0] <= indent:
			raise _error(header_line, "Expected an indented block after this line")
		return self._block(self.lines[self.pos][0])

	def _statement(self, indent):
		line_indent, tokens, lineno = self.lines[self.pos]
		first = tokens[0]
		word = first[1] if first[0] == "NAME" else ""
		if word == "if":
			return self._if(indent, tokens, lineno)
		if word == "while":
			self.pos += 1
			header = self._header(tokens, lineno)
			cond = _ExprParser(header, lineno).parse()
			return ("while", lineno, cond, self._suite(indent, lineno))
		if word == "repeat":
			self.pos += 1
			header = self._header(tokens, lineno)
			count = _ExprParser(header, lineno).parse()
			return ("repeat", lineno, count, self._suite(indent, lineno))
		if word in ("elif", "else"):
			raise _error(lineno, f"Unexpected '{word}'")
		self.pos += 1
		if word in ("break", "continue", "pass", "stop", "exit"):
			if len(tokens) != 1:
				raise _error(lineno, f"Unexpected text after '{word}'")
			kind = "pass" if word == "pass" else ("stop" if word in ("stop", "exit") else word)
			return (kind, lineno)
		if word == "print":
			args = self._expr_list(tokens[1:], lineno, allow_empty=True, strip_parens=True)
			return ("print", lineno, args)
		if first[0] == "NAME" and first[1] not in _KEYWORDS and len(tokens) > 1:
			if tokens[1][0] == "OP" and tokens[1][1] in _ASSIGN_OPS:
				if first[1] in ("and", "or", "not") or first[1] in ("true", "false", "none", "True", "False", "None"):
					raise _error(lineno, f"Cannot assign to '{first[1]}'")
				value = _ExprParser(tokens[2:], lineno).parse()
				return ("assign", lineno, first[1], tokens[1][1], value)
		expr = _ExprParser(tokens, lineno).parse()
		return ("expr", lineno, expr)

	@staticmethod
	def _header(tokens, lineno):
		if len(tokens) < 2 or tokens[-1] != ("OP", ":"):
			raise _error(lineno, "Expected ':' at the end of the line")
		if len(tokens) < 3:
			raise _error(lineno, "Expected a condition")
		return tokens[1:-1]

	def _if(self, indent, tokens, lineno):
		self.pos += 1
		cond = _ExprParser(self._header(tokens, lineno), lineno).parse()
		clauses = [(cond, self._suite(indent, lineno))]
		else_body = []
		while self.pos < len(self.lines):
			next_indent, next_tokens, next_line = self.lines[self.pos]
			if next_indent != indent or next_tokens[0][0] != "NAME":
				break
			word = next_tokens[0][1]
			if word == "elif":
				self.pos += 1
				next_cond = _ExprParser(self._header(next_tokens, next_line), next_line).parse()
				clauses.append((next_cond, self._suite(indent, next_line)))
			elif word == "else":
				if len(next_tokens) != 2 or next_tokens[1] != ("OP", ":"):
					raise _error(next_line, "Unexpected text after 'else'")
				self.pos += 1
				else_body = self._suite(indent, next_line)
				break
			else:
				break
		return ("if", lineno, clauses, else_body)

	@staticmethod
	def _expr_list(tokens, lineno, allow_empty=False, strip_parens=False):
		if not tokens:
			if allow_empty:
				return []
			raise _error(lineno, "Expected a value")
		if strip_parens and tokens[0] == ("OP", "(") and tokens[-1] == ("OP", ")"):
			depth = 0
			closes_at_end = True
			for i, tok in enumerate(tokens):
				if tok == ("OP", "("):
					depth += 1
				elif tok == ("OP", ")"):
					depth -= 1
					if depth == 0 and i != len(tokens) - 1:
						closes_at_end = False
						break
			if closes_at_end and depth == 0:
				tokens = tokens[1:-1]
				if not tokens:
					return []
		parts = []
		depth = 0
		current = []
		for tok in tokens:
			if tok == ("OP", "("):
				depth += 1
			elif tok == ("OP", ")"):
				depth -= 1
			if tok == ("OP", ",") and depth == 0:
				parts.append(current)
				current = []
			else:
				current.append(tok)
		parts.append(current)
		return [_ExprParser(part, lineno).parse() for part in parts]


class _ExprParser:
	def __init__(self, tokens, lineno):
		self.tokens = tokens
		self.lineno = lineno
		self.pos = 0

	def parse(self):
		if not self.tokens:
			raise _error(self.lineno, "Expected a value")
		expr = self._or()
		if self.pos < len(self.tokens):
			raise _error(self.lineno, f"Unexpected '{self.tokens[self.pos][1]}'")
		return expr

	def _peek(self):
		return self.tokens[self.pos] if self.pos < len(self.tokens) else None

	def _match(self, kind, value=None):
		tok = self._peek()
		if tok is not None and tok[0] == kind and (value is None or tok[1] == value):
			self.pos += 1
			return tok
		return None

	def _or(self):
		left = self._and()
		while self._match("NAME", "or"):
			left = ("or", self.lineno, left, self._and())
		return left

	def _and(self):
		left = self._not()
		while self._match("NAME", "and"):
			left = ("and", self.lineno, left, self._not())
		return left

	def _not(self):
		if self._match("NAME", "not"):
			return ("not", self.lineno, self._not())
		return self._comparison()

	def _comparison(self):
		left = self._add()
		tok = self._peek()
		if tok and tok[0] == "OP" and tok[1] in ("==", "!=", "<", ">", "<=", ">="):
			self.pos += 1
			right = self._add()
			return ("compare", self.lineno, tok[1], left, right)
		return left

	def _add(self):
		left = self._mul()
		while True:
			tok = self._peek()
			if tok and tok[0] == "OP" and tok[1] in ("+", "-"):
				self.pos += 1
				left = ("binary", self.lineno, tok[1], left, self._mul())
			else:
				return left

	def _mul(self):
		left = self._unary()
		while True:
			tok = self._peek()
			if tok and tok[0] == "OP" and tok[1] in ("*", "/", "%"):
				self.pos += 1
				left = ("binary", self.lineno, tok[1], left, self._unary())
			else:
				return left

	def _unary(self):
		tok = self._peek()
		if tok and tok[0] == "OP" and tok[1] in ("+", "-"):
			self.pos += 1
			return ("unary", self.lineno, tok[1], self._unary())
		return self._primary()

	def _primary(self):
		tok = self._peek()
		if tok is None:
			raise _error(self.lineno, "Expected a value")
		self.pos += 1
		if tok[0] in ("NUMBER", "STRING"):
			return ("lit", self.lineno, tok[1])
		if tok[0] == "NAME":
			name = tok[1]
			if name in ("true", "True"):
				return ("lit", self.lineno, True)
			if name in ("false", "False"):
				return ("lit", self.lineno, False)
			if name in ("none", "None", "null"):
				return ("lit", self.lineno, None)
			if name in _KEYWORDS and name not in ("and", "or", "not"):
				raise _error(self.lineno, f"Unexpected '{name}'")
			if self._match("OP", "("):
				args = []
				if not self._match("OP", ")"):
					while True:
						args.append(self._or())
						if self._match("OP", ")"):
							break
						if not self._match("OP", ","):
							raise _error(self.lineno, "Expected ',' or ')'")
				return ("call", self.lineno, name, args)
			return ("var", self.lineno, name)
		if tok == ("OP", "("):
			expr = self._or()
			if not self._match("OP", ")"):
				raise _error(self.lineno, "Expected ')'")
			return expr
		raise _error(self.lineno, f"Unexpected '{tok[1]}'")


# --- interpreter ---

import random as _random  # noqa: E402
import sys  # noqa: E402


def _is_num(value):
	return isinstance(value, (int, float)) and not isinstance(value, bool)


def _type_name(value):
	if value is None:
		return "nothing"
	if isinstance(value, bool):
		return "true/false"
	if _is_num(value):
		return "number"
	if isinstance(value, str):
		return "text"
	return type(value).__name__


def to_text(value):
	if value is None:
		return ""
	if value is True:
		return "true"
	if value is False:
		return "false"
	if isinstance(value, float) and value.is_integer():
		return str(int(value))
	if isinstance(value, float):
		return f"{value:g}"
	return str(value)


class _Interpreter:
	def __init__(self, stdin, stdout, stop_event):
		self.stdin = stdin
		self.stdout = stdout
		self.stop_event = stop_event
		self.env = {}
		self.steps = 0
		self.loop_depth = 0

	def tick(self, line):
		self.steps += 1
		if self.stop_event is not None and self.stop_event.is_set():
			raise BoomerScriptStopped()
		if self.steps > MAX_STEPS:
			raise _error(line, "Program took too many steps (possible endless loop)")

	def exec_block(self, statements):
		for statement in statements:
			self.exec_stmt(statement)

	def exec_stmt(self, stmt):
		kind = stmt[0]
		line = stmt[1]
		self.tick(line)
		if kind == "pass":
			return
		if kind == "stop":
			raise _Stop()
		if kind == "break":
			if self.loop_depth <= 0:
				raise _error(line, "'break' outside a loop")
			raise _Break()
		if kind == "continue":
			if self.loop_depth <= 0:
				raise _error(line, "'continue' outside a loop")
			raise _Continue()
		if kind == "print":
			values = [self.eval(expr) for expr in stmt[2]]
			self.stdout(" ".join(to_text(value) for value in values) + "\n")
			return
		if kind == "assign":
			_, _, name, op, expr = stmt
			value = self.eval(expr)
			if op != "=":
				if name not in self.env:
					raise _error(line, f"Unknown variable '{name}'")
				value = self.binary(line, op[0], self.env[name], value)
			self.env[name] = value
			return
		if kind == "expr":
			self.eval(stmt[2])
			return
		if kind == "if":
			_, _, clauses, else_body = stmt
			for cond, body in clauses:
				if self.truthy(self.eval(cond)):
					self.exec_block(body)
					return
			self.exec_block(else_body)
			return
		if kind == "while":
			_, _, cond, body = stmt
			while True:
				self.tick(line)
				if not self.truthy(self.eval(cond)):
					break
				if not self.run_loop_body(body):
					break
			return
		if kind == "repeat":
			_, _, count_expr, body = stmt
			count = self.eval(count_expr)
			if not _is_num(count):
				raise _error(line, "repeat needs a number")
			count = int(count)
			if count < 0:
				raise _error(line, "repeat count cannot be negative")
			for _ in range(count):
				self.tick(line)
				if not self.run_loop_body(body):
					break
			return
		raise _error(line, f"Unknown statement '{kind}'")

	def run_loop_body(self, body):
		self.loop_depth += 1
		try:
			try:
				self.exec_block(body)
			except _Continue:
				return True
			except _Break:
				return False
			return True
		finally:
			self.loop_depth -= 1

	@staticmethod
	def truthy(value):
		return bool(value)

	def eval(self, node):
		kind = node[0]
		line = node[1]
		self.tick(line)
		if kind == "lit":
			return node[2]
		if kind == "var":
			name = node[2]
			if name in self.env:
				return self.env[name]
			raise _error(line, f"Unknown variable '{name}'")
		if kind == "unary":
			value = self.eval(node[3])
			if not _is_num(value):
				raise _error(line, f"Operator '{node[2]}' needs a number")
			return -value if node[2] == "-" else value
		if kind == "not":
			return not self.truthy(self.eval(node[2]))
		if kind == "and":
			if not self.truthy(self.eval(node[2])):
				return False
			return self.truthy(self.eval(node[3]))
		if kind == "or":
			if self.truthy(self.eval(node[2])):
				return True
			return self.truthy(self.eval(node[3]))
		if kind == "binary":
			return self.binary(line, node[2], self.eval(node[3]), self.eval(node[4]))
		if kind == "compare":
			return self.compare(line, node[2], self.eval(node[3]), self.eval(node[4]))
		if kind == "call":
			args = [self.eval(arg) for arg in node[3]]
			return self.call(line, node[2], args)
		raise _error(line, f"Unknown expression '{kind}'")

	def binary(self, line, op, left, right):
		if op == "+":
			if _is_num(left) and _is_num(right):
				return left + right
			if isinstance(left, str) or isinstance(right, str):
				return to_text(left) + to_text(right)
			raise _error(line, f"Cannot add {_type_name(left)} and {_type_name(right)}")
		if not _is_num(left) or not _is_num(right):
			raise _error(line, f"Operator '{op}' needs numbers")
		if op == "-":
			return left - right
		if op == "*":
			return left * right
		if right == 0 and op in ("/", "%"):
			raise _error(line, "Division by zero")
		if op == "/":
			return left / right
		if op == "%":
			return left % right
		raise _error(line, f"Unknown operator '{op}'")

	def compare(self, line, op, left, right):
		if op == "==":
			return left == right
		if op == "!=":
			return left != right
		try:
			if op == "<":
				return left < right
			if op == ">":
				return left > right
			if op == "<=":
				return left <= right
			return left >= right
		except TypeError:
			raise _error(line, f"Cannot compare {_type_name(left)} and {_type_name(right)}")

	def call(self, line, name, args):
		if name == "input":
			if len(args) > 1:
				raise _error(line, "input() takes at most one argument")
			prompt = to_text(args[0]) if args else ""
			if prompt:
				self.stdout(prompt)
			if self.stdin is None:
				return ""
			answer = self.stdin(prompt)
			if answer is None:
				return ""
			return str(answer).rstrip("\r\n")
		if name == "len":
			if len(args) != 1 or not isinstance(args[0], str):
				raise _error(line, "len() needs one text value")
			return len(args[0])
		if name == "upper":
			if len(args) != 1 or not isinstance(args[0], str):
				raise _error(line, "upper() needs one text value")
			return args[0].upper()
		if name == "lower":
			if len(args) != 1 or not isinstance(args[0], str):
				raise _error(line, "lower() needs one text value")
			return args[0].lower()
		if name == "str":
			if len(args) != 1:
				raise _error(line, "str() needs one value")
			return to_text(args[0])
		if name in ("int", "float"):
			if len(args) != 1:
				raise _error(line, f"{name}() needs one value")
			value = args[0]
			if isinstance(value, bool):
				return int(value) if name == "int" else float(int(value))
			if isinstance(value, str):
				try:
					return int(value.strip()) if name == "int" else float(value.strip())
				except ValueError:
					raise _error(line, f"Could not convert '{value}' to a {name}")
			if _is_num(value):
				return int(value) if name == "int" else float(value)
			raise _error(line, f"Could not convert {_type_name(value)} to a {name}")
		if name == "abs":
			if len(args) != 1 or not _is_num(args[0]):
				raise _error(line, "abs() needs one number")
			return abs(args[0])
		if name == "round":
			if len(args) not in (1, 2) or not _is_num(args[0]):
				raise _error(line, "round() needs a number and optional digits")
			if len(args) == 2:
				if not _is_num(args[1]):
					raise _error(line, "round() digits must be a number")
				return round(args[0], int(args[1]))
			return round(args[0])
		if name in ("min", "max"):
			if not args:
				raise _error(line, f"{name}() needs at least one value")
			try:
				return min(args) if name == "min" else max(args)
			except TypeError:
				raise _error(line, f"{name}() values must be comparable")
		if name == "random":
			if not args:
				return _random.random()
			if len(args) == 2 and _is_num(args[0]) and _is_num(args[1]):
				if isinstance(args[0], int) and isinstance(args[1], int):
					return _random.randint(args[0], args[1])
				return _random.uniform(args[0], args[1])
			raise _error(line, "random() takes zero numbers, or two numbers (low, high)")
		raise _error(line, f"Unknown function '{name}'")


def run(source, stdin=None, stdout=None, stop_event=None):
	"""Run BoomerScript source and return 0. Raises BoomerScriptError."""
	if stdout is None:
		stdout = sys.stdout.write
	if stdin is None:
		stdin = lambda prompt="": ""
	lines = _logical_lines(source)
	statements = _Parser(lines).parse()
	interp = _Interpreter(stdin, stdout, stop_event)
	try:
		interp.exec_block(statements)
	except _Stop:
		return 0
	except (_Break, _Continue):
		raise BoomerScriptError("'break' or 'continue' outside a loop")
	return 0


def main(argv=None):
	argv = list(sys.argv[1:] if argv is None else argv)
	if argv:
		try:
			with open(argv[0], "r", encoding="utf-8") as handle:
				source = handle.read()
		except OSError as error:
			print(f"boomerscript: {error}", file=sys.stderr)
			return 2
	else:
		source = sys.stdin.read()
	try:
		run(source, stdin=lambda prompt="": sys.stdin.readline(), stdout=sys.stdout.write)
	except (BoomerScriptError, BoomerScriptStopped) as error:
		print(f"BoomerScript error: {error}", file=sys.stderr)
		return 1
	return 0


if __name__ == "__main__":
	sys.exit(main())
