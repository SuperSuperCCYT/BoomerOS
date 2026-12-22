"""Lexer and parser for the small JavaScript interpreter used by BoomerOS.

The grammar covers modern everyday JavaScript: declarations, functions and
arrows, classes, destructuring, spread, template strings, regular expression
literals, loops, exceptions and the usual expression operators.  The runtime
that evaluates the resulting tuples lives in ``jsengine.py``.
"""


class JSSyntaxError(Exception):
	def __init__(self, message, line=None):
		super().__init__(message)
		self.message = message
		self.line = line


KEYWORDS = {
	"break", "case", "catch", "class", "const", "continue", "debugger",
	"default", "delete", "do", "else", "export", "extends", "false",
	"finally", "for", "function", "if", "import", "in", "instanceof", "new",
	"null", "return", "super", "switch", "this", "throw", "true", "try",
	"typeof", "var", "void", "while", "with", "let",
}

REGEX_AFTER_WORDS = {
	"return", "throw", "case", "delete", "void", "typeof", "new", "in", "of",
	"instanceof", "do", "else", "yield", "await",
}

PUNCTUATORS = (
	">>>=", "===", "!==", ">>>", "**=", "<<=", ">>=", "&&=", "||=", "??=",
	"...", "=>", "==", "!=", "<=", ">=", "&&", "||", "??", "?.", "++", "--",
	"+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "<<", ">>", "**",
)


class Token:
	__slots__ = ("kind", "value", "line", "pos", "newline")

	def __init__(self, kind, value, line, pos, newline=False):
		self.kind = kind
		self.value = value
		self.line = line
		self.pos = pos
		self.newline = newline

	def __repr__(self):
		return "Token(%r, %r, line=%r)" % (self.kind, self.value, self.line)


class Lexer:
	def __init__(self, source):
		self.source = str(source or "")
		self.length = len(self.source)
		self.index = 0
		self.line = 1
		self.regex_allowed = True

	def _error(self, message):
		raise JSSyntaxError(message, self.line)

	def _peek(self, offset=0):
		pos = self.index + offset
		return self.source[pos] if pos < self.length else ""

	def _escape(self):
		# The backslash has already been consumed.
		ch = self._peek()
		if not ch:
			self._error("Unterminated escape sequence")
		self.index += 1
		simple = {
			"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "v": "\v",
			"0": "\0", "\\": "\\", "'": "'", '"': '"', "`": "`", "$": "$",
		}
		if ch == "\n":
			self.line += 1
			return ""
		if ch == "\r":
			if self._peek() == "\n":
				self.index += 1
			self.line += 1
			return ""
		if ch in simple:
			if ch == "0" and self._peek().isdigit():
				return "\0"
			return simple[ch]
		if ch == "x":
			digits = self.source[self.index:self.index + 2]
			if len(digits) == 2:
				try:
					self.index += 2
					return chr(int(digits, 16))
				except ValueError:
					pass
			return "x"
		if ch == "u":
			if self._peek() == "{":
				end = self.source.find("}", self.index + 1)
				if end != -1:
					digits = self.source[self.index + 1:end]
					try:
						code = int(digits, 16)
						if 0 <= code <= 0x10FFFF:
							self.index = end + 1
							return chr(code)
					except ValueError:
						pass
			digits = self.source[self.index:self.index + 4]
			if len(digits) == 4:
				try:
					code = int(digits, 16)
					self.index += 4
					return chr(code)
				except ValueError:
					pass
			return "u"
		return ch

	def _read_string(self, quote):
		start_line = self.line
		self.index += 1
		out = []
		while self.index < self.length:
			ch = self.source[self.index]
			self.index += 1
			if ch == quote:
				return "".join(out)
			if ch == "\\":
				out.append(self._escape())
				continue
			if ch in "\r\n":
				self._error("Unterminated string literal")
			out.append(ch)
		self.line = start_line
		self._error("Unterminated string literal")

	def _skip_string_in_template(self):
		quote = self.source[self.index]
		self.index += 1
		while self.index < self.length:
			ch = self.source[self.index]
			self.index += 1
			if ch == "\\":
				if self.index < self.length:
					if self.source[self.index] == "\n":
						self.line += 1
					self.index += 1
			elif ch == quote:
				return
			elif ch == "\n":
				self.line += 1

	def _skip_template_in_template(self):
		self.index += 1
		while self.index < self.length:
			ch = self.source[self.index]
			self.index += 1
			if ch == "\\":
				if self.index < self.length:
					if self.source[self.index] == "\n":
						self.line += 1
					self.index += 1
			elif ch == "`":
				return
			elif ch == "$" and self._peek() == "{":
				self.index += 1
				self._skip_template_expr()

	def _skip_template_expr(self):
		depth = 1
		prev = "{"
		while self.index < self.length:
			ch = self.source[self.index]
			if ch in "'\"":
				self._skip_string_in_template()
				prev = "x"
				continue
			if ch == "`":
				self._skip_template_in_template()
				prev = "x"
				continue
			if ch == "/" and self._peek(1) == "/":
				end = self.source.find("\n", self.index)
				self.index = self.length if end == -1 else end + 1
				self.line += 1
				continue
			if ch == "/" and self._peek(1) == "*":
				end = self.source.find("*/", self.index + 2)
				if end == -1:
					self._error("Unterminated comment")
				self.line += self.source.count("\n", self.index, end + 2)
				self.index = end + 2
				continue
			if ch == "/" and prev in "([{,;:=!?&|+-*%^~<>":
				self.index += 1
				in_class = False
				while self.index < self.length:
					c = self.source[self.index]
					self.index += 1
					if c == "\\":
						self.index += 1
					elif c == "[":
						in_class = True
					elif c == "]":
						in_class = False
					elif c == "/" and not in_class:
						break
					elif c == "\n":
						self.line += 1
						break
				prev = "x"
				continue
			if ch == "{":
				depth += 1
			elif ch == "}":
				depth -= 1
				if depth == 0:
					self.index += 1
					return
			if ch == "\n":
				self.line += 1
			if not ch.isspace():
				prev = ch
			self.index += 1
		self._error("Unterminated template expression")

	def _read_template(self):
		start_line = self.line
		self.index += 1
		strings = []
		exprs = []
		buf = []
		while self.index < self.length:
			ch = self.source[self.index]
			self.index += 1
			if ch == "`":
				strings.append("".join(buf))
				return strings, exprs
			if ch == "\\":
				buf.append(self._escape())
				continue
			if ch == "$" and self._peek() == "{":
				self.index += 1
				strings.append("".join(buf))
				buf = []
				start = self.index
				self._skip_template_expr()
				exprs.append(self.source[start:self.index - 1])
				continue
			if ch == "\r":
				if self._peek() == "\n":
					self.index += 1
				ch = "\n"
			if ch == "\n":
				self.line += 1
			buf.append(ch)
		self.line = start_line
		self._error("Unterminated template literal")

	def _read_regex(self):
		self.index += 1
		out = []
		in_class = False
		while self.index < self.length:
			ch = self.source[self.index]
			self.index += 1
			if ch == "\\":
				if self.index >= self.length:
					break
				out.append(ch)
				out.append(self.source[self.index])
				self.index += 1
				continue
			if ch == "[":
				in_class = True
			elif ch == "]":
				in_class = False
			elif ch == "/" and not in_class:
				flags = []
				while self.index < self.length and self.source[self.index].isalpha():
					flags.append(self.source[self.index])
					self.index += 1
				return "".join(out), "".join(flags)
			elif ch in "\r\n":
				self._error("Unterminated regular expression")
			out.append(ch)
		self._error("Unterminated regular expression")

	def _read_number(self):
		start = self.index
		source = self.source
		if source[self.index] == "0" and self._peek(1) in "xXbBoO":
			prefix = self._peek(1).lower()
			self.index += 2
			digits_start = self.index
			allowed = "0123456789abcdefABCDEF_" if prefix == "x" else ("01_" if prefix == "b" else "01234567_")
			while self.index < self.length and source[self.index] in allowed:
				self.index += 1
			digits = source[digits_start:self.index].replace("_", "")
			base = {"x": 16, "b": 2, "o": 8}[prefix]
			if not digits:
				self._error("Invalid number")
			return int(digits, base)
		while self.index < self.length and (source[self.index].isdigit() or source[self.index] == "_"):
			self.index += 1
		is_float = False
		if self._peek() == "." and self._peek(1) != ".":
			is_float = True
			self.index += 1
			while self.index < self.length and (source[self.index].isdigit() or source[self.index] == "_"):
				self.index += 1
		if self._peek() in "eE":
			save = self.index
			self.index += 1
			if self._peek() in "+-":
				self.index += 1
			if self._peek().isdigit():
				is_float = True
				while self.index < self.length and (source[self.index].isdigit() or source[self.index] == "_"):
					self.index += 1
			else:
				self.index = save
		text = source[start:self.index].replace("_", "")
		try:
			return float(text) if is_float else int(text)
		except ValueError:
			self._error("Invalid number")

	def next_token(self):
		source = self.source
		length = self.length
		saw_newline = False
		while self.index < length:
			ch = source[self.index]
			if ch in " \t\f\v\ufeff\u00a0":
				self.index += 1
				continue
			if ch == "\r":
				self.index += 1
				if self._peek() == "\n":
					self.index += 1
				self.line += 1
				saw_newline = True
				continue
			if ch == "\n":
				self.index += 1
				self.line += 1
				saw_newline = True
				continue
			if ch == "/" and self._peek(1) == "/":
				self.index += 2
				while self.index < length and source[self.index] not in "\r\n":
					self.index += 1
				continue
			if ch == "/" and self._peek(1) == "*":
				end = source.find("*/", self.index + 2)
				if end == -1:
					self._error("Unterminated comment")
				self.line += source.count("\n", self.index, end + 2)
				self.index = end + 2
				continue
			break
		pos = self.index
		line = self.line
		if self.index >= length:
			return Token("eof", "", line, pos, saw_newline)
		ch = source[self.index]
		# Identifiers and keywords.
		if ch.isalpha() or ch in "_$" or ord(ch) > 127 and ch.isidentifier():
			start = self.index
			self.index += 1
			while self.index < length:
				c = source[self.index]
				if c.isalnum() or c in "_$" or ord(c) > 127 and ("a" + c).isidentifier():
					self.index += 1
				else:
					break
			word = source[start:self.index]
			kind = "kw" if word in KEYWORDS else "id"
			self.regex_allowed = (word in REGEX_AFTER_WORDS) if (kind == "kw" or word in ("of", "await", "yield")) else False
			return Token(kind, word, line, pos, saw_newline)
		if ch.isdigit() or (ch == "." and self._peek(1).isdigit()):
			value = self._read_number()
			tok = Token("num", value, line, pos, saw_newline)
			self.regex_allowed = False
			return tok
		if ch in "'\"":
			value = self._read_string(ch)
			tok = Token("str", value, line, pos, saw_newline)
			self.regex_allowed = False
			return tok
		if ch == "`":
			strings, exprs = self._read_template()
			tok = Token("template", (strings, exprs), line, pos, saw_newline)
			self.regex_allowed = False
			return tok
		if ch == "/" and self.regex_allowed and self._peek(1) not in "/*=":
			pattern, flags = self._read_regex()
			tok = Token("regex", (pattern, flags), line, pos, saw_newline)
			self.regex_allowed = False
			return tok
		for op in PUNCTUATORS:
			if source.startswith(op, self.index):
				self.index += len(op)
				self.regex_allowed = op not in ("++", "--", ".", "?.")
				return Token("op", op, line, pos, saw_newline)
		if ch in "{}()[];,.:?~+-*/%<>=!&|^":
			self.index += 1
			self.regex_allowed = ch not in (")", "]", ".")
			if ch == "}":
				self.regex_allowed = True
			return Token("op", ch, line, pos, saw_newline)
		self._error("Unexpected character %r" % ch)

	def tokenize(self):
		tokens = []
		while True:
			tok = self.next_token()
			tokens.append(tok)
			if tok.kind == "eof":
				return tokens


class Parser:
	def __init__(self, source):
		self.source = str(source or "")
		self.tokens = Lexer(self.source).tokenize()
		self.index = 0
		self._allow_in = True

	def current(self):
		return self.tokens[self.index]

	def peek(self, offset=1):
		pos = self.index + offset
		if pos >= len(self.tokens):
			return self.tokens[-1]
		return self.tokens[pos]

	def error(self, message, token=None):
		tok = token or self.current()
		raise JSSyntaxError(message, tok.line)

	def at(self, value, offset=0):
		tok = self.tokens[min(self.index + offset, len(self.tokens) - 1)]
		return tok.kind in ("op", "kw") and tok.value == value

	def at_id(self, name=None, offset=0):
		tok = self.tokens[min(self.index + offset, len(self.tokens) - 1)]
		return tok.kind == "id" and (name is None or tok.value == name)

	def at_any_id(self):
		tok = self.current()
		return tok.kind in ("id", "kw")

	def consume(self, value=None):
		tok = self.current()
		if value is not None and not (tok.kind in ("op", "kw") and tok.value == value):
			self.error("Expected %r but found %r" % (value, tok.value or tok.kind), tok)
		self.index += 1
		return tok

	def match(self, value):
		if self.at(value):
			return self.consume()
		return None

	def expect_id(self):
		tok = self.current()
		if tok.kind != "id":
			self.error("Expected an identifier", tok)
		self.index += 1
		return tok.value

	def consume_semicolon(self):
		if self.at(";"):
			self.index += 1
			return
		tok = self.current()
		if tok.kind == "eof" or self.at("}") or tok.newline:
			return
		self.error("Expected ';' before %r" % (tok.value,), tok)

	def parse_program(self):
		statements = []
		while self.current().kind != "eof":
			statements.append(self.parse_statement())
		return ("program", statements)

	# ------------------------------------------------------------------
	# Statements
	# ------------------------------------------------------------------

	def parse_statement(self):
		tok = self.current()
		if tok.kind == "op":
			if tok.value == "{":
				return self.parse_block()
			if tok.value == ";":
				self.index += 1
				return ("empty",)
		if tok.kind == "kw":
			word = tok.value
			if word in ("var", "let", "const"):
				return self.parse_var_statement()
			if word == "function":
				return self.parse_function(declaration=True)
			if word == "class":
				return self.parse_class(declaration=True)
			if word == "if":
				return self.parse_if()
			if word == "while":
				self.consume("while")
				self.consume("(")
				test = self.parse_expression()
				self.consume(")")
				body = self.parse_statement()
				return ("while", test, body)
			if word == "do":
				self.consume("do")
				body = self.parse_statement()
				self.consume("while")
				self.consume("(")
				test = self.parse_expression()
				self.consume(")")
				self.match(";")
				return ("do", body, test)
			if word == "for":
				return self.parse_for()
			if word == "switch":
				return self.parse_switch()
			if word == "try":
				return self.parse_try()
			if word == "throw":
				self.consume("throw")
				if self.current().newline:
					self.error("Illegal newline after throw")
				value = self.parse_expression()
				self.consume_semicolon()
				return ("throw", value)
			if word == "return":
				self.consume("return")
				if self.current().newline or self.at(";") or self.at("}") or self.current().kind == "eof":
					self.match(";")
					return ("return", None)
				value = self.parse_expression()
				self.consume_semicolon()
				return ("return", value)
			if word in ("break", "continue"):
				self.index += 1
				label = None
				if not self.current().newline and self.at_id():
					label = self.consume().value
				self.consume_semicolon()
				return (word, label)
			if word == "debugger":
				self.index += 1
				self.consume_semicolon()
				return ("empty",)
			if word == "with":
				self.consume("with")
				self.consume("(")
				obj = self.parse_expression()
				self.consume(")")
				body = self.parse_statement()
				return ("with", obj, body)
			if word == "export":
				return self.parse_export()
			if word == "import":
				return self.parse_import()
		if tok.kind == "id":
			if self.at(":", 1) and not tok.newline:
				label = self.consume().value
				self.consume(":")
				return ("label", label, self.parse_statement())
			if tok.value == "async" and self.at("function", 1) and not self.peek(1).newline:
				self.index += 1
				return self.parse_function(declaration=True, is_async=True)
		expr = self.parse_expression()
		self.consume_semicolon()
		return ("expr", expr)

	def parse_block(self):
		self.consume("{")
		statements = []
		while not self.at("}"):
			if self.current().kind == "eof":
				self.error("Unterminated block")
			statements.append(self.parse_statement())
		self.consume("}")
		return ("block", statements)

	def parse_var_statement(self, consume_semi=True):
		kind = self.consume().value
		decls = []
		while True:
			pattern = self.parse_pattern()
			init = None
			if self.match("="):
				init = self.parse_assignment()
			decls.append((pattern, init))
			if not self.match(","):
				break
		if consume_semi:
			self.consume_semicolon()
		return (kind, decls)

	def parse_if(self):
		self.consume("if")
		self.consume("(")
		test = self.parse_expression()
		self.consume(")")
		consequent = self.parse_statement()
		alternate = None
		if self.match("else"):
			alternate = self.parse_statement()
		return ("if", test, consequent, alternate)

	def parse_for(self):
		self.consume("for")
		self.match("await") if self.at_id("await") else None
		self.consume("(")
		init = None
		if self.at(";"):
			self.index += 1
		elif self.at("var") or self.at("let") or self.at("const"):
			kind = self.current().value
			init = self.parse_var_statement(consume_semi=False)
			if self.at("in") or self.at_id("of"):
				op = self.consume().value
				if len(init[1]) != 1:
					self.error("Invalid for-%s declaration" % op)
				right = self.parse_expression()
				self.consume(")")
				body = self.parse_statement()
				return ("for" + op, kind, init[1][0][0], init[1][0][1], right, body)
			self.consume(";")
		else:
			self._allow_in = False
			try:
				init_expr = self.parse_expression()
			finally:
				self._allow_in = True
			if self.at("in") or self.at_id("of"):
				op = self.consume().value
				right = self.parse_expression()
				self.consume(")")
				body = self.parse_statement()
				return ("for" + op, None, self.to_pattern(init_expr), None, right, body)
			init = ("expr", init_expr)
			self.consume(";")
		test = None
		if not self.at(";"):
			test = self.parse_expression()
		self.consume(";")
		update = None
		if not self.at(")"):
			update = self.parse_expression()
		self.consume(")")
		body = self.parse_statement()
		return ("for", init, test, update, body)

	def parse_switch(self):
		self.consume("switch")
		self.consume("(")
		disc = self.parse_expression()
		self.consume(")")
		self.consume("{")
		cases = []
		while not self.at("}"):
			if self.current().kind == "eof":
				self.error("Unterminated switch")
			if self.match("case"):
				test = self.parse_expression()
				self.consume(":")
				cases.append((test, []))
			elif self.match("default"):
				self.consume(":")
				cases.append((None, []))
			else:
				self.error("Expected case or default")
			while not self.at("case") and not self.at("default") and not self.at("}"):
				cases[-1][1].append(self.parse_statement())
		self.consume("}")
		return ("switch", disc, cases)

	def parse_try(self):
		self.consume("try")
		block = self.parse_block()
		param = None
		handler = None
		finalizer = None
		if self.match("catch"):
			if self.match("("):
				param = self.parse_pattern()
				self.consume(")")
			handler = self.parse_block()
		if self.match("finally"):
			finalizer = self.parse_block()
		if handler is None and finalizer is None:
			self.error("Missing catch or finally after try")
		return ("try", block, param, handler, finalizer)

	def parse_export(self):
		self.consume("export")
		if self.at_id("default"):
			self.index += 1
			expr = self.parse_expression()
			self.consume_semicolon()
			return ("expr", expr)
		if self.at("{"):
			# export { a, b as c } [from ...]
			self.index += 1
			while not self.at("}"):
				self.index += 1
				if self.at_id("as"):
					self.index += 1
					self.index += 1
				if not self.match(","):
					break
			self.consume("}")
			if self.at_id("from"):
				self.index += 1
				self.consume()
			self.consume_semicolon()
			return ("empty",)
		return self.parse_statement()

	def parse_import(self):
		# A minimal module import parser: names are skipped and the side-effect
		# import simply evaluates to nothing.
		self.consume("import")
		if self.current().kind == "str":
			self.index += 1
			self.consume_semicolon()
			return ("empty",)
		while not self.at_id("from") and self.current().kind != "eof":
			self.index += 1
		if self.at_id("from"):
			self.index += 1
			if self.current().kind == "str":
				self.index += 1
		self.consume_semicolon()
		return ("empty",)

	# ------------------------------------------------------------------
	# Functions and classes
	# ------------------------------------------------------------------

	def parse_params(self):
		params = []
		self.consume("(")
		while not self.at(")"):
			rest = bool(self.match("..."))
			pattern = self.parse_pattern()
			if not rest and self.match("="):
				default = self.parse_assignment()
				pattern = ("assign_pat", pattern, default)
			params.append(("rest", pattern) if rest else ("param", pattern))
			if rest:
				break
			if not self.match(","):
				break
		self.consume(")")
		return params

	def parse_function(self, declaration=False, is_async=False):
		self.consume("function")
		generator = bool(self.match("*"))
		name = None
		if self.at_id():
			name = self.consume().value
		elif declaration:
			self.error("Function declarations need a name")
		params = self.parse_params()
		body = self.parse_block()
		if declaration and name is None:
			self.error("Function declarations need a name")
		return ("func_decl" if declaration else "func", name, params, body, {
			"async": is_async, "arrow": False, "generator": generator,
		})

	def parse_class(self, declaration=False):
		self.consume("class")
		name = None
		if self.at_id():
			name = self.consume().value
		elif declaration:
			self.error("Class declarations need a name")
		parent = None
		if self.match("extends"):
			parent = self.parse_assignment()
		self.consume("{")
		members = []
		while not self.at("}"):
			if self.current().kind == "eof":
				self.error("Unterminated class body")
			if self.match(";"):
				continue
			is_static = False
			if self.at_id("static") and not self.at("(", 1) and not self.at("=", 1):
				is_static = True
				self.index += 1
			kind = "method"
			is_async = False
			if self.at_id("get") and not self.at("(", 1) and not self.at("=", 1) and not self.at(";", 1) and not self.at("}", 1):
				kind = "get"
				self.index += 1
			elif self.at_id("set") and not self.at("(", 1) and not self.at("=", 1) and not self.at(";", 1) and not self.at("}", 1):
				kind = "set"
				self.index += 1
			elif self.at_id("async") and not self.at("(", 1) and not self.at("=", 1) and not self.at(";", 1) and not self.at("}", 1):
				is_async = True
				self.index += 1
			if self.match("*"):
				pass
			computed = False
			key = None
			if self.match("["):
				computed = True
				key = self.parse_assignment()
				self.consume("]")
			elif self.at("(") or self.at("=") or self.at(";") or self.at("}"):
				self.error("Expected a class member name")
			else:
				key = self.parse_property_name()
			if self.at("("):
				params = self.parse_params()
				body = self.parse_block()
				func = ("func", str(key) if not computed else None, params, body, {
					"async": is_async, "arrow": False, "generator": False,
				})
				members.append(("method", key, computed, func, is_static, kind))
			else:
				init = None
				if self.match("="):
					init = self.parse_assignment()
				self.consume_semicolon()
				members.append(("field", key, computed, init, is_static, None))
		self.consume("}")
		return ("class_decl" if declaration else "class", name, parent, members)

	def parse_property_name(self):
		tok = self.current()
		if tok.kind in ("id", "kw"):
			self.index += 1
			return tok.value
		if tok.kind == "str" or tok.kind == "num":
			self.index += 1
			return tok.value
		self.error("Expected a property name", tok)

	# ------------------------------------------------------------------
	# Patterns
	# ------------------------------------------------------------------

	def parse_pattern(self):
		if self.at("["):
			self.index += 1
			items = []
			while not self.at("]"):
				if self.match(","):
					items.append(None)
					continue
				if self.match("..."):
					items.append(("rest", self.parse_pattern()))
					break
				pattern = self.parse_pattern()
				if self.match("="):
					pattern = ("assign_pat", pattern, self.parse_assignment())
				items.append(pattern)
				if not self.match(","):
					break
			self.consume("]")
			return ("array_pat", items)
		if self.at("{"):
			self.index += 1
			entries = []
			rest = None
			while not self.at("}"):
				if self.match("..."):
					rest = self.parse_pattern()
					break
				computed = False
				if self.match("["):
					key = self.parse_assignment()
					computed = True
					self.consume("]")
					self.consume(":")
					pattern = self.parse_pattern()
				else:
					tok = self.current()
					if tok.kind not in ("id", "kw", "str", "num"):
						self.error("Expected a property pattern", tok)
					self.index += 1
					key = tok.value
					if self.match(":"):
						pattern = self.parse_pattern()
					else:
						pattern = ("id", str(key))
				if self.match("="):
					pattern = ("assign_pat", pattern, self.parse_assignment())
				entries.append((key, computed, pattern))
				if not self.match(","):
					break
			self.consume("}")
			return ("object_pat", entries, rest)
		name = self.expect_id()
		return ("id", name)

	def to_pattern(self, expr):
		kind = expr[0]
		if kind == "id":
			return expr
		if kind == "member":
			return expr
		if kind == "array":
			items = []
			for item in expr[1]:
				if item is None:
					items.append(None)
				elif item[0] == "spread":
					items.append(("rest", self.to_pattern(item[1])))
				elif item[0] == "assign_pat":
					items.append(item)
				else:
					items.append(self.to_pattern(item))
			return ("array_pat", items)
		if kind == "object":
			entries = []
			rest = None
			for prop in expr[1]:
				if prop[0] == "spread":
					rest = self.to_pattern(prop[1])
				elif prop[0] == "prop":
					if prop[3] != "init":
						self.error("Invalid destructuring target")
					entries.append((prop[1], prop[2] is not None, self.to_pattern(prop[4])))
				else:
					self.error("Invalid destructuring target")
			return ("object_pat", entries, rest)
		if kind == "assign":
			# Used for defaults inside shorthand patterns.
			if expr[1] != "=":
				self.error("Invalid destructuring target")
			return ("assign_pat", self.to_pattern(expr[2]), expr[3])
		if kind == "assign_pat":
			return expr
		self.error("Invalid assignment target")

	# ------------------------------------------------------------------
	# Expressions
	# ------------------------------------------------------------------

	def parse_expression(self):
		expr = self.parse_assignment()
		if not self.at(","):
			return expr
		exprs = [expr]
		while self.match(","):
			exprs.append(self.parse_assignment())
		return ("seq", exprs)

	def _paren_followed_by_arrow(self):
		if not self.at("("):
			return False
		depth = 0
		for pos in range(self.index, len(self.tokens)):
			tok = self.tokens[pos]
			if tok.kind == "eof":
				return False
			if tok.kind == "op" and tok.value == "(":
				depth += 1
			elif tok.kind == "op" and tok.value == ")":
				depth -= 1
				if depth == 0:
					nxt = self.tokens[min(pos + 1, len(self.tokens) - 1)]
					return nxt.kind == "op" and nxt.value == "=>"
		return False

	def _parse_arrow_body(self):
		if self.at("{"):
			return self.parse_block()
		expr = self.parse_assignment()
		return ("block", [("return", expr)])

	def parse_assignment(self):
		# Arrow functions: x => ..., (a, b) => ..., async x => ...
		if self.at_id("async") and not self.peek().newline:
			if self.peek().kind == "id" and self.at("=>", 2):
				self.consume()
				name = self.consume().value
				self.consume("=>")
				body = self._parse_arrow_body()
				return ("func", None, [("param", ("id", name))], body, {
					"async": True, "arrow": True, "generator": False,
				})
			if self.at("(", 1) and self._paren_followed_by_arrow_at(self.index + 1):
				self.consume()
				params = self.parse_params()
				self.consume("=>")
				body = self._parse_arrow_body()
				return ("func", None, params, body, {
					"async": True, "arrow": True, "generator": False,
				})
		if self.at_id() and self.at("=>", 1) and not self.peek().newline:
			name = self.consume().value
			self.consume("=>")
			body = self._parse_arrow_body()
			return ("func", None, [("param", ("id", name))], body, {
				"async": False, "arrow": True, "generator": False,
			})
		if self.at("(") and self._paren_followed_by_arrow():
			params = self.parse_params()
			self.consume("=>")
			body = self._parse_arrow_body()
			return ("func", None, params, body, {
				"async": False, "arrow": True, "generator": False,
			})
		left = self.parse_conditional()
		assign_ops = ("=", "+=", "-=", "*=", "/=", "%=", "**=", "<<=", ">>=", ">>>=", "&=", "|=", "^=", "&&=", "||=", "??=")
		if self.current().kind == "op" and self.current().value in assign_ops:
			op = self.consume().value
			if op == "=":
				target = self.to_pattern(left)
			else:
				if left[0] not in ("id", "member"):
					self.error("Invalid assignment target")
				target = left
			right = self.parse_assignment()
			return ("assign", op, target, right)
		return left

	def _paren_followed_by_arrow_at(self, start):
		depth = 0
		for pos in range(start, len(self.tokens)):
			tok = self.tokens[pos]
			if tok.kind == "eof":
				return False
			if tok.kind == "op" and tok.value == "(":
				depth += 1
			elif tok.kind == "op" and tok.value == ")":
				depth -= 1
				if depth == 0:
					nxt = self.tokens[min(pos + 1, len(self.tokens) - 1)]
					return nxt.kind == "op" and nxt.value == "=>"
		return False

	def parse_conditional(self):
		test = self.parse_binary(1)
		if self.match("?"):
			consequent = self.parse_assignment()
			self.consume(":")
			alternate = self.parse_assignment()
			return ("cond", test, consequent, alternate)
		return test

	BINARY_PRECEDENCE = {
		"??": 1, "||": 2, "&&": 3, "|": 4, "^": 5, "&": 6,
		"==": 7, "!=": 7, "===": 7, "!==": 7,
		"<": 8, ">": 8, "<=": 8, ">=": 8, "in": 8, "instanceof": 8,
		"<<": 9, ">>": 9, ">>>": 9,
		"+": 10, "-": 10,
		"*": 11, "/": 11, "%": 11,
		"**": 12,
	}
	LOGICAL_OPS = ("&&", "||", "??")

	def _binary_op(self):
		tok = self.current()
		if tok.kind == "op" or (tok.kind == "kw" and tok.value in ("in", "instanceof")):
			return tok.value
		return None

	def parse_binary(self, min_prec):
		left = self.parse_unary()
		while True:
			op = self._binary_op()
			if op is None:
				break
			prec = self.BINARY_PRECEDENCE.get(op)
			if prec is None or prec < min_prec:
				break
			if op == "in" and not self._allow_in:
				break
			self.index += 1
			next_min = prec if op == "**" else prec + 1
			right = self.parse_binary(next_min)
			if op in self.LOGICAL_OPS:
				left = ("logical", op, left, right)
			else:
				left = ("binary", op, left, right)
		return left

	def parse_unary(self):
		tok = self.current()
		if tok.kind == "op" and tok.value in ("!", "~", "+", "-", "++", "--"):
			self.index += 1
			arg = self.parse_unary()
			if tok.value in ("++", "--"):
				if arg[0] not in ("id", "member"):
					self.error("Invalid update target", tok)
				return ("update", tok.value, True, arg)
			return ("unary", tok.value, arg)
		if tok.kind == "kw" and tok.value in ("delete", "void", "typeof"):
			self.index += 1
			return ("unary", tok.value, self.parse_unary())
		if tok.kind == "id" and tok.value == "await":
			self.index += 1
			return ("unary", "await", self.parse_unary())
		return self.parse_postfix()

	def parse_postfix(self):
		expr = self.parse_lhs()
		while not self.current().newline and self.current().kind == "op" and self.current().value in ("++", "--"):
			op = self.consume().value
			if expr[0] not in ("id", "member"):
				self.error("Invalid update target")
			expr = ("update", op, False, expr)
		return expr

	def parse_member_name(self):
		tok = self.current()
		if tok.kind in ("id", "kw"):
			self.index += 1
			return tok.value
		self.error("Expected a property name after '.'", tok)

	def parse_arguments(self):
		self.consume("(")
		args = []
		while not self.at(")"):
			if self.match("..."):
				args.append(("spread", self.parse_assignment()))
			else:
				args.append(self.parse_assignment())
			if not self.match(","):
				break
		self.consume(")")
		return args

	def _new_expression(self):
		self.consume("new")
		if self.match("."):
			name = self.parse_member_name()
			expr = ("new_target", name)
			return expr
		callee = self.parse_member_no_call()
		args = self.parse_arguments() if self.at("(") else []
		return ("new", callee, args)

	def parse_member_no_call(self):
		if self.at("new"):
			expr = self._new_expression()
		else:
			expr = self.parse_primary()
		while True:
			if self.match("."):
				name = self.parse_member_name()
				expr = ("member", expr, ("lit", name), False)
			elif self.match("["):
				key = self.parse_expression()
				self.consume("]")
				expr = ("member", expr, key, True)
			else:
				break
		return expr

	def parse_lhs(self):
		if self.at("new"):
			expr = self._new_expression()
		else:
			expr = self.parse_primary()
		ops = None
		while True:
			if self.match("."):
				name = self.parse_member_name()
				if ops is not None:
					ops.append(("m", ("lit", name), False, False))
				else:
					expr = ("member", expr, ("lit", name), False)
			elif self.match("["):
				key = self.parse_expression()
				self.consume("]")
				if ops is not None:
					ops.append(("m", key, True, False))
				else:
					expr = ("member", expr, key, True)
			elif self.match("("):
				self.index -= 1
				args = self.parse_arguments()
				if ops is not None:
					ops.append(("c", args, False))
				else:
					expr = ("call", expr, args)
			elif self.at("?."):
				self.consume()
				if ops is None:
					ops = []
				if self.match("("):
					self.index -= 1
					args = self.parse_arguments()
					ops.append(("c", args, True))
				elif self.match("["):
					key = self.parse_expression()
					self.consume("]")
					ops.append(("m", key, True, True))
				else:
					name = self.parse_member_name()
					ops.append(("m", ("lit", name), False, True))
			else:
				break
		if ops is not None:
			return ("chain", expr, ops)
		return expr

	def _parse_template_expression(self, source):
		parser = Parser(source)
		expr = parser.parse_expression()
		if parser.current().kind != "eof":
			parser.error("Unexpected token in template expression")
		return expr

	def parse_primary(self):
		tok = self.current()
		if tok.kind == "num":
			self.index += 1
			return ("lit", tok.value)
		if tok.kind == "str":
			self.index += 1
			return ("lit", tok.value)
		if tok.kind == "regex":
			self.index += 1
			return ("regex", tok.value[0], tok.value[1])
		if tok.kind == "template":
			self.index += 1
			strings, exprs = tok.value
			parsed = [self._parse_template_expression(src) for src in exprs]
			return ("template", strings, parsed)
		if tok.kind == "kw":
			word = tok.value
			if word == "true":
				self.index += 1
				return ("lit", True)
			if word == "false":
				self.index += 1
				return ("lit", False)
			if word == "null":
				self.index += 1
				return ("lit", None)
			if word == "this":
				self.index += 1
				return ("this",)
			if word == "super":
				self.index += 1
				return ("super",)
			if word == "function":
				return self.parse_function(declaration=False)
			if word == "class":
				return self.parse_class(declaration=False)
		if tok.kind == "id":
			self.index += 1
			if tok.value == "async" and self.at("function") and not self.current().newline:
				return self.parse_function(declaration=False, is_async=True)
			return ("id", tok.value)
		if self.match("("):
			expr = self.parse_expression()
			self.consume(")")
			return expr
		if self.at("["):
			return self.parse_array_literal()
		if self.at("{"):
			return self.parse_object_literal()
		self.error("Unexpected token %r" % (tok.value or tok.kind,), tok)

	def parse_array_literal(self):
		self.consume("[")
		items = []
		while not self.at("]"):
			if self.match(","):
				items.append(None)
				continue
			if self.match("..."):
				items.append(("spread", self.parse_assignment()))
			else:
				items.append(self.parse_assignment())
			if not self.match(","):
				break
		self.consume("]")
		return ("array", items)

	def parse_object_literal(self):
		self.consume("{")
		props = []
		while not self.at("}"):
			if self.current().kind == "eof":
				self.error("Unterminated object literal")
			if self.match("..."):
				props.append(("spread", self.parse_assignment()))
				if not self.match(","):
					break
				continue
			kind = "init"
			is_async = False
			modifier = None
			if self.at_id() and self.current().value in ("get", "set", "async"):
				nxt = self.peek()
				if not (nxt.kind == "op" and nxt.value in (":", ",", "}", "(", "=")):
					modifier = self.consume().value
					if modifier == "async":
						is_async = True
						self.match("*")
					else:
						kind = modifier
			computed = None
			if self.match("["):
				computed = self.parse_assignment()
				self.consume("]")
				key = None
			else:
				key = self.parse_property_name()
			if self.at("("):
				params = self.parse_params()
				body = self.parse_block()
				func = ("func", str(key) if computed is None else None, params, body, {
					"async": is_async, "arrow": False, "generator": False,
				})
				props.append(("prop", key, computed, kind, func))
			elif self.match(":"):
				value = self.parse_assignment()
				props.append(("prop", key, computed, "init", value))
			else:
				if modifier is not None or computed is not None or not isinstance(key, str):
					self.error("Expected ':' in object literal")
				value = ("id", key)
				if self.match("="):
					value = ("assign_pat", value, self.parse_assignment())
				props.append(("prop", key, None, "init", value))
			if not self.match(","):
				break
		self.consume("}")
		return ("object", props)


def parse_script(source):
	return Parser(source).parse_program()
