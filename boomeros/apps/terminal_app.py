import ast
import fnmatch
import operator
import posixpath
import time

from ..preferences import ACCENTS, WALLPAPERS, accent_label, wallpaper_label
from ..terminal import ACCENT, BLACK, BLUE, DARK, DIM, GREEN, MUTED, PANEL, RED, TEXT, WHITE, YELLOW, mix
from ..vfs import VFSError, format_size, format_time
from . import App, fit, wrap_text

BIN_OPS = {
	ast.Add: operator.add,
	ast.Sub: operator.sub,
	ast.Mult: operator.mul,
	ast.Div: operator.truediv,
	ast.FloorDiv: operator.floordiv,
	ast.Mod: operator.mod,
	ast.Pow: operator.pow,
}
UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


class _Result:
	def __init__(self):
		self.out = []
		self.err = []
		self.action = None
		self.status = 0
		self.clear = False
		self.stop = False

	def o(self, text="", fg=TEXT):
		self.out.append((str(text), fg))

	def e(self, text, fg=RED):
		self.err.append((str(text), fg))
		if not self.status:
			self.status = 1


class TerminalApp(App):
	app_id = "terminal"
	title = "Terminal"
	description = "Command line for BoomerOS"
	default_size = (64, 21)
	min_size = (38, 10)
	icon = ["$ _", "###", "   "]
	color = GREEN

	COMMAND_ALIASES = {
		"dir": "ls",
		"type": "cat",
		"more": "cat",
		"less": "cat",
		"cls": "clear",
		"quit": "exit",
		"restart": "reboot",
		"poweroff": "shutdown",
		"minimize": "desktop",
		"?": "help",
		"theme": "accent",
		"themes": "accent",
		"accents": "accent",
		"wallpapers": "wallpaper",
	}

	def __init__(self, desktop):
		super().__init__(desktop)
		self.cwd = "/"
		self._prev_cwd = "/"
		self.input = ""
		self.lines = [
			(f"BoomerOS Terminal {self.desktop.settings.version}", ACCENT),
			("Type 'help' for a list of commands. Try 'neofetch'.", MUTED),
			("", TEXT),
		]
		self.history = []
		self.history_pos = 0
		self.scroll = 0
		self.last_status = 0
		self._env_overrides = {}

	# ---------- identity, environment and paths ----------

	@property
	def vfs(self):
		return self.desktop.vfs

	@property
	def env(self):
		username = self.desktop.prefs.username
		values = {
			"USER": username,
			"LOGNAME": username,
			"HOSTNAME": self.desktop.prefs.hostname,
			"HOME": "/",
			"SHELL": "/bin/boomer-sh",
			"PATH": "/System",
			"TERM": "boomer-256",
			"LANG": "en_US.UTF-8",
			"BOOMER_VERSION": self.desktop.settings.version,
		}
		values.update(self._env_overrides)
		values["PWD"] = self.cwd
		values["OLDPWD"] = self._prev_cwd
		return values

	def prompt_text(self):
		prefs = self.desktop.prefs
		where = "~" if self.cwd == "/" else "~" + self.cwd
		return f"{prefs.username}@{prefs.hostname}:{where}$ "

	def out(self, text="", fg=TEXT):
		self.lines.append((str(text), fg))
		if len(self.lines) > 400:
			self.lines = self.lines[-400:]
		self.scroll = 0

	def _resolve(self, path, cwd=None):
		cwd = self.cwd if cwd is None else cwd
		path = str(path)
		home = self.env.get("HOME", "/") or "/"
		if path == "~":
			path = home
		elif path.startswith("~/"):
			path = home.rstrip("/") + "/" + path[2:]
		if not path.startswith("/"):
			path = posixpath.join(cwd, path)
		return self.vfs.normalize(path)

	def _refresh_files(self):
		refresh = getattr(self.desktop, "_refresh_files_views", None)
		if callable(refresh):
			refresh()

	# ---------- tokenizer and parser ----------

	def _var_value(self, name):
		if name == "?":
			return str(self.last_status)
		if name == "$":
			return "1337"
		return str(self.env.get(name, ""))

	def _tokenize(self, raw):
		"""Split a command line into (kind, value) tokens, handling quotes, $VAR and ~."""
		tokens = []
		buf = []
		in_word = False
		n = len(raw)
		i = 0

		def flush():
			nonlocal buf, in_word
			if in_word:
				tokens.append(("word", "".join(buf)))
			buf = []
			in_word = False

		while i < n:
			ch = raw[i]
			if ch in " \t":
				flush()
				i += 1
				continue
			if ch == "'":
				in_word = True
				j = raw.find("'", i + 1)
				if j < 0:
					raise ValueError("unexpected end of input while looking for matching single quote")
				buf.append(raw[i + 1:j])
				i = j + 1
				continue
			if ch == '"':
				in_word = True
				i += 1
				closed = False
				while i < n:
					c = raw[i]
					if c == '"':
						closed = True
						i += 1
						break
					if c == "\\" and i + 1 < n and raw[i + 1] in '"\\$`':
						buf.append(raw[i + 1])
						i += 2
						continue
					if c == "$":
						i = self._expand_dollar(raw, i, buf)
						continue
					buf.append(c)
					i += 1
				if not closed:
					raise ValueError("unexpected end of input while looking for matching double quote")
				continue
			if ch == "\\":
				in_word = True
				if i + 1 < n:
					buf.append(raw[i + 1])
					i += 2
				else:
					i += 1
				continue
			if ch == "~" and not in_word:
				nxt = raw[i + 1] if i + 1 < n else ""
				if nxt == "" or nxt in " \t|>" or nxt == "/":
					home = (self.env.get("HOME", "/") or "/").rstrip("/") or "/"
					buf.append(home)
					in_word = True
					if nxt == "/":
						if home != "/":
							buf.append("/")
						i += 2
					else:
						i += 1
					continue
			if ch == "$":
				in_word = True
				i = self._expand_dollar(raw, i, buf)
				continue
			if ch in "|>":
				flush()
				if ch == "|":
					tokens.append(("op", "|"))
					i += 1
				elif raw.startswith(">>", i):
					tokens.append(("op", ">>"))
					i += 2
				else:
					tokens.append(("op", ">"))
					i += 1
				continue
			in_word = True
			buf.append(ch)
			i += 1
		flush()
		return tokens

	def _expand_dollar(self, raw, i, buf):
		n = len(raw)
		if i + 1 >= n:
			buf.append("$")
			return i + 1
		nxt = raw[i + 1]
		if nxt == "{":
			end = raw.find("}", i + 2)
			if end < 0:
				buf.append("$")
				return i + 1
			name = raw[i + 2:end]
			buf.append(self._var_value(name))
			return end + 1
		if nxt == "?" or nxt == "$":
			buf.append(self._var_value(nxt))
			return i + 2
		if nxt.isalpha() or nxt == "_":
			j = i + 2
			while j < n and (raw[j].isalnum() or raw[j] == "_"):
				j += 1
			buf.append(self._var_value(raw[i + 1:j]))
			return j
		buf.append("$")
		return i + 1

	def _build_stages(self, tokens):
		stages = []
		words = []
		redirect = None
		i = 0
		while i < len(tokens):
			kind, value = tokens[i]
			if kind == "word":
				words.append(value)
				i += 1
			elif value == "|":
				if not words:
					raise ValueError("syntax error near unexpected token '|'")
				stages.append({"words": words, "redirect": redirect})
				words = []
				redirect = None
				i += 1
				if i >= len(tokens):
					raise ValueError("syntax error near unexpected token '|'")
			else:
				if i + 1 >= len(tokens) or tokens[i + 1][0] != "word":
					raise ValueError("syntax error near unexpected token '%s'" % value)
				if redirect is not None:
					raise ValueError("syntax error near unexpected token '%s'" % value)
				redirect = (value, tokens[i + 1][1])
				i += 2
		if not words:
			if stages:
				raise ValueError("syntax error near unexpected token '|'")
			return []
		stages.append({"words": words, "redirect": redirect})
		return stages

	# ---------- command execution ----------

	def run_command(self, raw):
		self.out(self.prompt_text() + raw, WHITE)
		raw = raw.strip()
		if not raw:
			return None
		try:
			stages = self._build_stages(self._tokenize(raw))
		except ValueError as error:
			self.out("boomer-sh: " + str(error), RED)
			self.out("", TEXT)
			self.last_status = 2
			return None
		if not stages:
			self.out("", TEXT)
			return None

		stdin_text = None
		action = None
		wrote = False
		last_status = 0
		for index, stage in enumerate(stages):
			last = index == len(stages) - 1
			result = self._run_stage(stage["words"], stdin_text)
			for line, fg in result.err:
				self.out(line, fg)
			if result.clear:
				self.lines = []
			plain = "".join(line + "\n" for line, _fg in result.out)
			redirect = stage.get("redirect")
			if redirect is not None:
				op, target = redirect
				path = self._resolve(target)
				if self.vfs.is_dir(path):
					self.out("boomer-sh: %s: Is a directory" % target, RED)
				else:
					try:
						content = plain
						if op == ">>" and self.vfs.is_file(path):
							content = self.vfs.read(path) + plain
						self.vfs.write(path, content)
						wrote = True
					except (VFSError, OSError) as error:
						self.out("boomer-sh: %s: %s" % (target, error), RED)
			elif not last:
				stdin_text = plain
			else:
				for line, fg in result.out:
					self.out(line, fg)
			last_status = result.status or (1 if result.err else 0)
			if result.action:
				action = result.action
				break
			if result.stop:
				break
		self.last_status = last_status
		if wrote:
			self._refresh_files()
		self.out("", TEXT)
		return action

	def _run_stage(self, words, stdin_text):
		result = _Result()
		if not words:
			return result
		original = words[0]
		cmd = self.COMMAND_ALIASES.get(original.lower(), original.lower())
		handler = getattr(self, "_cmd_" + cmd.replace("-", "_"), None)
		if cmd.startswith("_") or not callable(handler):
			result.e(f"{original}: command not found. Type 'help'.")
			result.status = 127
			return result
		try:
			handler(words[1:], stdin_text, result)
		except Exception as error:
			result.e(f"{cmd}: {error or error.__class__.__name__}")
			result.status = 1
		return result

	# ---------- shared helpers ----------

	def _stdin_lines(self, stdin_text):
		if not stdin_text:
			return []
		lines = stdin_text.split("\n")
		if lines and lines[-1] == "":
			lines.pop()
		return lines

	def _file_lines(self, text):
		lines = text.split("\n")
		if lines and lines[-1] == "":
			lines.pop()
		return lines

	def _text_sources(self, files, stdin_text, result, cmd):
		"""Return [(label, text)] for files, or [(None, stdin)] when no files are given."""
		sources = []
		if not files:
			sources.append((None, stdin_text or ""))
			return sources
		for name in files:
			if name == "-":
				sources.append((None, stdin_text or ""))
				continue
			path = self._resolve(name)
			if self.vfs.is_dir(path):
				result.e(f"{cmd}: {name}: Is a directory")
				continue
			if not self.vfs.exists(path):
				result.e(f"{cmd}: {name}: No such file or directory")
				continue
			sources.append((name, self.vfs.read(path)))
		return sources

	def _split_flags(self, args, value_flags=()):
		"""Return (flags, rest) where flags collects -abc style options."""
		flags = set()
		rest = []
		i = 0
		while i < len(args):
			arg = args[i]
			if arg == "--":
				rest.extend(args[i + 1:])
				break
			if arg.startswith("-") and len(arg) > 1 and not arg[1:].isdigit() and arg != "-":
				if arg in value_flags:
					rest.append(arg)
				else:
					flags.update(arg[1:])
			else:
				rest.append(arg)
			i += 1
		return flags, rest

	# ---------- commands: help and text ----------

	def _cmd_help(self, args, stdin_text, result):
		result.o("Built-in commands:", ACCENT)
		sections = [
			("Files", [
				"  ls [-lah] [path]           list files and folders",
				"  cd [path]                  change folder (~ is Home)",
				"  pwd                        show current folder",
				"  cat <file>                 print a text file",
				"  head / tail [-n N] <file>  first or last lines",
				"  grep [-inv] <text> [file]  search lines",
				"  find [path] [-name pat]    find files by name",
				"  tree [path]                draw the folder tree",
				"  mkdir [-p] <dir>           create a folder",
				"  touch <file>               create an empty file",
				"  rm <path>                  move a file or folder to Trash",
				"  mv <src> <dst>             move or rename",
				"  cp <src> <dst>             copy files and folders",
				"  edit <file>                open a file in Notepad",
				"  trash [list|restore <id>|empty]   manage the Trash",
			]),
			("Text, pipes and files", [
				"  echo <text>                print text (use $VAR and ~)",
				"  wc [-lwc] [file]           count lines, words and bytes",
				"  sort [-rnu] [file]         sort lines",
				"  uniq [-c] [file]           remove repeated lines",
				"  tr <from> <to>             change characters (-d deletes)",
				"  cmd1 | cmd2                pipe output into another command",
				"  cmd > file / >> file       write or append output to a file",
			]),
			("System", [
				"  open <app|file>            launch an app or open a file",
				"  apps                       list installed apps",
				"  ps                         list running apps",
				"  neofetch                   show system info",
				"  hostname / uname [-a]      show computer name",
				"  whoami / env / export NAME=value / unset NAME",
				"  date / uptime / df [-h] / du [-h] [path]",
				"  wallpaper [name|next|prev|list]   change wallpaper",
				"  accent [name|next|prev|list]      change accent color",
				"  notify <message>           send a desktop notification",
				"  calc <expression>          do quick maths",
				"  history                    show command history",
				"  clear                      clear the terminal",
				"  desktop                    minimize terminal to the desktop",
				"  exit                       close the terminal window",
				"  reboot / shutdown          restart or power off BoomerOS",
			]),
		]
		for title, lines in sections:
			result.o("")
			result.o(title, BLUE)
			for line in lines:
				result.o(line, TEXT)

	def _cmd_echo(self, args, stdin_text, result):
		result.o(" ".join(args), TEXT)

	def _cmd_cat(self, args, stdin_text, result):
		if not args:
			if stdin_text:
				for line in self._stdin_lines(stdin_text):
					result.o(line, TEXT)
			return
		for name in args:
			if name == "-":
				for line in self._stdin_lines(stdin_text):
					result.o(line, TEXT)
				continue
			path = self._resolve(name)
			if self.vfs.is_dir(path):
				result.e("cat: %s: Is a directory" % name)
				continue
			if not self.vfs.exists(path):
				result.e("cat: no such file: " + name)
				continue
			for line in self.vfs.read(path).split("\n"):
				result.o(line, TEXT)

	def _parse_count(self, args, result, cmd, default=10):
		count = default
		i = 0
		while i < len(args):
			arg = args[i]
			if arg == "-n":
				if i + 1 >= len(args):
					result.e(f"{cmd}: option requires an argument -- 'n'")
					return None, []
				try:
					count = int(args[i + 1])
				except ValueError:
					result.e(f"{cmd}: invalid number of lines: '{args[i + 1]}'")
					return None, []
				i += 2
			elif arg.startswith("-") and len(arg) > 1 and arg[1:].isdigit():
				count = int(arg[1:])
				i += 1
			else:
				break
		return max(0, count), args[i:]

	def _cmd_head(self, args, stdin_text, result):
		count, files = self._parse_count(args, result, "head")
		if count is None:
			return
		sources = self._text_sources(files, stdin_text, result, "head")
		for index, (label, text) in enumerate(sources):
			if len(sources) > 1:
				if index:
					result.o("")
				result.o("==> %s <==" % (label or "standard input"), ACCENT)
			for line in self._file_lines(text)[:count]:
				result.o(line, TEXT)

	def _cmd_tail(self, args, stdin_text, result):
		count, files = self._parse_count(args, result, "tail")
		if count is None:
			return
		sources = self._text_sources(files, stdin_text, result, "tail")
		for index, (label, text) in enumerate(sources):
			if len(sources) > 1:
				if index:
					result.o("")
				result.o("==> %s <==" % (label or "standard input"), ACCENT)
			lines = self._file_lines(text)
			picked = lines[-count:] if count > 0 else []
			for line in picked:
				result.o(line, TEXT)

	def _cmd_grep(self, args, stdin_text, result):
		flags = set()
		rest = []
		i = 0
		while i < len(args):
			arg = args[i]
			if arg == "--":
				rest.extend(args[i + 1:])
				break
			if arg.startswith("-") and len(arg) > 1:
				flags.update(arg[1:])
			else:
				rest.append(arg)
			i += 1
		if not rest:
			result.e("grep: usage: grep [-inv] pattern [file ...]")
			return
		pattern = rest[0]
		files = rest[1:]
		sources = self._text_sources(files, stdin_text, result, "grep")
		ignore_case = "i" in flags
		invert = "v" in flags
		show_number = "n" in flags
		count_only = "c" in flags
		needle = pattern.casefold() if ignore_case else pattern
		matched_any = False
		multi = len(sources) > 1
		for label, text in sources:
			matches = []
			for number, line in enumerate(self._file_lines(text), 1):
				haystack = line.casefold() if ignore_case else line
				hit = (needle not in haystack) if invert else (needle in haystack)
				if hit:
					matched_any = True
					matches.append((number, line))
			if count_only:
				prefix = (label + ":") if (label is not None and multi) else ""
				result.o("%s%d" % (prefix, len(matches)), TEXT)
			else:
				for number, line in matches:
					prefix = ""
					if label is not None and multi:
						prefix += label + ":"
					if show_number:
						prefix += "%d:" % number
					result.o(prefix + line, TEXT if not show_number else mix(TEXT, ACCENT, 0.35))
		if not matched_any:
			result.status = 1

	def _cmd_wc(self, args, stdin_text, result):
		flags, files = self._split_flags(args)
		known = flags & {"l", "w", "c"}
		if not known:
			known = {"l", "w", "c"}
		sources = self._text_sources(files, stdin_text, result, "wc")
		totals = {"l": 0, "w": 0, "c": 0}

		def counts(text):
			return {
				"l": len(text.splitlines()),
				"w": len(text.split()),
				"c": len(text.encode("utf-8")),
			}

		def render(values, label):
			parts = []
			for key in ("l", "w", "c"):
				if key in known:
					parts.append("%d" % values[key] if len(known) == 1 else "%4d" % values[key])
			if label is not None:
				parts.append(label)
			return " ".join(parts)

		for label, text in sources:
			values = counts(text)
			for key in totals:
				totals[key] += values[key]
			result.o(render(values, label), TEXT)
		if len(sources) > 1 and any(label is not None for label, _text in sources):
			result.o(render(totals, "total"), TEXT)

	def _cmd_sort(self, args, stdin_text, result):
		flags, files = self._split_flags(args)
		sources = self._text_sources(files, stdin_text, result, "sort")
		lines = []
		for _label, text in sources:
			lines.extend(self._file_lines(text))
		if "n" in flags:
			def key(line):
				piece = line.strip().split(" ")[0] if line.strip() else ""
				try:
					return float(piece)
				except ValueError:
					return 0.0
		else:
			def key(line):
				return line
		try:
			lines.sort(key=key, reverse="r" in flags)
		except TypeError:
			lines.sort(key=lambda line: str(key(line)), reverse="r" in flags)
		if "u" in flags:
			seen = []
			for line in lines:
				if line not in seen:
					seen.append(line)
			lines = seen
		for line in lines:
			result.o(line, TEXT)

	def _cmd_uniq(self, args, stdin_text, result):
		flags, files = self._split_flags(args)
		if len(files) > 1:
			result.e("uniq: extra operand '%s'" % files[1])
			return
		sources = self._text_sources(files[:1], stdin_text, result, "uniq")
		lines = []
		for _label, text in sources:
			lines.extend(self._file_lines(text))
		groups = []
		for line in lines:
			if groups and groups[-1][0] == line:
				groups[-1][1] += 1
			else:
				groups.append([line, 1])
		for line, count in groups:
			if "c" in flags:
				result.o("%4d %s" % (count, line), TEXT)
			else:
				result.o(line, TEXT)

	def _expand_set(self, text):
		escapes = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", "s": " "}
		chars = []
		i = 0
		while i < len(text):
			ch = text[i]
			if ch == "\\" and i + 1 < len(text):
				chars.append(escapes.get(text[i + 1], text[i + 1]))
				i += 2
				continue
			if i + 2 < len(text) and text[i + 1] == "-" and text[i + 2] != "\\":
				start, end = ord(ch), ord(text[i + 2])
				if start <= end and end - start <= 256:
					chars.extend(chr(code) for code in range(start, end + 1))
					i += 3
					continue
			chars.append(ch)
			i += 1
		return "".join(chars)

	def _cmd_tr(self, args, stdin_text, result):
		delete = False
		squeeze = False
		rest = []
		for arg in args:
			if arg == "-d":
				delete = True
			elif arg == "-s":
				squeeze = True
			elif arg == "-ds" or arg == "-sd":
				delete = True
				squeeze = True
			else:
				rest.append(arg)
		if not rest:
			result.e("tr: missing operand")
			return
		set1 = self._expand_set(rest[0])
		set2 = self._expand_set(rest[1]) if len(rest) > 1 else ""
		if not delete and len(rest) < 2:
			result.e("tr: missing operand after '%s'" % rest[0])
			return
		text = stdin_text or ""
		if len(rest) > 2:
			sources = self._text_sources(rest[2:], stdin_text, result, "tr")
			text = "".join(chunk for _label, chunk in sources)
		table = {}
		if not delete:
			for index, ch in enumerate(set1):
				table[ch] = set2[index] if index < len(set2) else set2[-1] if set2 else ""
		out_chars = []
		for ch in text:
			if ch in table:
				ch = table[ch]
			elif delete and ch in set1:
				continue
			if squeeze and out_chars and ch == out_chars[-1] and (ch in set1 or ch in table.values()):
				continue
			out_chars.append(ch)
		changed = "".join(out_chars)
		if not changed:
			return
		if changed.endswith("\n"):
			changed = changed[:-1]
		for line in changed.split("\n"):
			result.o(line, TEXT)

	def _cmd_calc(self, args, stdin_text, result):
		expression = " ".join(args).strip()
		if not expression:
			result.e("calc: usage: calc <expression>")
			return
		try:
			tree = ast.parse(expression, mode="eval")
			value = self._eval_node(tree)
		except ZeroDivisionError:
			result.e("calc: division by zero")
			return
		except (SyntaxError, ValueError, OverflowError, TypeError):
			result.e("calc: invalid expression: " + expression)
			return
		if isinstance(value, bool):
			result.e("calc: invalid expression: " + expression)
			return
		if isinstance(value, int):
			text = str(value)
		else:
			if value != value or value in (float("inf"), float("-inf")):
				result.e("calc: result is not a finite number")
				return
			text = format(value, ".10g")
		result.o(text, ACCENT)

	def _eval_node(self, node):
		if isinstance(node, ast.Expression):
			return self._eval_node(node.body)
		if isinstance(node, ast.Constant):
			if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
				raise ValueError("bad constant")
			return node.value
		if isinstance(node, ast.BinOp) and type(node.op) in BIN_OPS:
			left = self._eval_node(node.left)
			right = self._eval_node(node.right)
			if isinstance(node.op, ast.Pow) and abs(right) > 1000:
				raise ValueError("exponent too large")
			if isinstance(node.op, ast.Pow) and abs(left) > 1 and right > 0:
				# keep big powers from eating all memory
				if right * (len(str(abs(int(left)))) if left else 1) > 2000:
					raise ValueError("number too large")
			return BIN_OPS[type(node.op)](left, right)
		if isinstance(node, ast.UnaryOp) and type(node.op) in UNARY_OPS:
			return UNARY_OPS[type(node.op)](self._eval_node(node.operand))
		raise ValueError("unsupported expression")

	# ---------- commands: files ----------

	def _ls_long_line(self, path, name, human=False, is_dir=None):
		info = self.vfs.stat(path) or {}
		if is_dir is None:
			is_dir = info.get("kind") == "dir"
		perms = "drwxr-xr-x" if is_dir else "-rw-r--r--"
		size = info.get("size", 0)
		size_text = format_size(size) if human else str(size)
		when = format_time(info.get("modified", 0))
		return "%s  %6s  %s  %s" % (perms, size_text.rjust(6), when, name)

	def _cmd_ls(self, args, stdin_text, result):
		flags, targets = self._split_flags(args)
		if not targets:
			targets = ["."]
		show_all = "a" in flags
		long_format = "l" in flags
		human = "h" in flags
		multiple = len(targets) > 1
		for index, target in enumerate(targets):
			path = self._resolve(target)
			if not self.vfs.exists(path):
				result.e("ls: cannot access '%s': No such file or directory" % target)
				continue
			if multiple:
				if index:
					result.o("")
				result.o(target + ":", ACCENT)
			if self.vfs.is_file(path):
				if long_format:
					result.o(self._ls_long_line(path, target, human, is_dir=False), TEXT)
				else:
					result.o("  " + target, TEXT)
				continue
			entries = self.vfs.list_dir(path)
			if not show_all:
				entries = [entry for entry in entries if not entry[0].startswith(".")]
			if show_all:
				entries = [(".", True, path), ("..", True, self.vfs.parent(path))] + entries
			if long_format:
				if not entries:
					result.o("total 0", DIM)
				for name, is_dir, full in entries:
					fg = BLUE if is_dir else TEXT
					result.o(self._ls_long_line(full, name, human, is_dir=is_dir), fg)
			else:
				for name, is_dir, _full in entries:
					result.o("  " + name + ("/" if is_dir else ""), BLUE if is_dir else TEXT)

	def _cmd_cd(self, args, stdin_text, result):
		if len(args) > 1:
			result.e("cd: too many arguments")
			return
		target = args[0] if args else "~"
		if target == "-":
			target = self._prev_cwd
			show = True
		else:
			show = False
		path = self._resolve(target)
		if self.vfs.is_dir(path):
			old = self.cwd
			self.cwd = path
			if old != path:
				self._prev_cwd = old
			if show:
				result.o(self.cwd, TEXT)
		else:
			result.e("cd: no such folder: " + target)

	def _cmd_pwd(self, args, stdin_text, result):
		result.o(self.cwd, TEXT)

	def _cmd_tree(self, args, stdin_text, result):
		target = args[0] if args else "."
		path = self._resolve(target)
		if not self.vfs.exists(path):
			result.e("tree: %s: No such file or directory" % target)
			return
		if self.vfs.is_file(path):
			result.o(posixpath.basename(path), BLUE)
			return
		counts = {"d": 0, "f": 0}
		result.o(path if path != "/" else "/", ACCENT)
		self._tree_walk(path, "", result, counts)
		result.o("")
		result.o("%d director%s, %d file%s" % (
			counts["d"], "y" if counts["d"] == 1 else "ies",
			counts["f"], "" if counts["f"] == 1 else "s",
		), DIM)

	def _tree_walk(self, path, prefix, result, counts):
		entries = self.vfs.list_dir(path)
		for index, (name, is_dir, full) in enumerate(entries):
			last = index == len(entries) - 1
			branch = "└── " if last else "├── "
			result.o(prefix + branch + name + ("/" if is_dir else ""), BLUE if is_dir else TEXT)
			if is_dir:
				counts["d"] += 1
				self._tree_walk(full, prefix + ("    " if last else "│   "), result, counts)
			else:
				counts["f"] += 1

	def _cmd_find(self, args, stdin_text, result):
		name_pattern = None
		ignore_case = False
		want_type = None
		rest = []
		i = 0
		while i < len(args):
			arg = args[i]
			if arg in ("-name", "-iname"):
				if i + 1 >= len(args):
					result.e("find: missing argument to '%s'" % arg)
					return
				name_pattern = args[i + 1]
				ignore_case = arg == "-iname"
				i += 2
			elif arg == "-type":
				if i + 1 >= len(args):
					result.e("find: missing argument to '-type'")
					return
				want_type = args[i + 1]
				i += 2
			elif arg.startswith("-"):
				result.e("find: unknown option: " + arg)
				return
			else:
				rest.append(arg)
				i += 1
		base = self._resolve(rest[0] if rest else ".")
		if not self.vfs.exists(base):
			result.e("find: '%s': No such file or directory" % (rest[0] if rest else "."))
			return

		def matches(full, is_dir):
			if want_type == "d" and not is_dir:
				return False
			if want_type == "f" and is_dir:
				return False
			if name_pattern is not None:
				name = posixpath.basename(full)
				if ignore_case:
					return fnmatch.fnmatch(name.casefold(), name_pattern.casefold())
				return fnmatch.fnmatchcase(name, name_pattern)
			return True

		if self.vfs.is_file(base):
			if matches(base, False):
				result.o(base, TEXT)
			return
		for full, is_dir in self.vfs.walk(base):
			if matches(full, is_dir):
				result.o(full, BLUE if is_dir else TEXT)

	def _cmd_mkdir(self, args, stdin_text, result):
		flags, dirs = self._split_flags(args)
		parents = "p" in flags
		if not dirs:
			result.e("mkdir: missing operand")
			return
		for name in dirs:
			path = self._resolve(name)
			try:
				self.vfs.mkdir(path, parents=parents)
			except FileExistsError:
				result.e("mkdir: cannot create directory '%s': File exists" % name)
			except FileNotFoundError:
				result.e("mkdir: cannot create directory '%s': No such file or directory" % name)
			except VFSError as error:
				result.e("mkdir: cannot create directory '%s': %s" % (name, error))
		self._refresh_files()

	def _cmd_touch(self, args, stdin_text, result):
		_files, names = self._split_flags(args)
		if not names:
			result.e("touch: missing file operand")
			return
		for name in names:
			path = self._resolve(name)
			if self.vfs.is_dir(path):
				result.e("touch: %s: Is a directory" % name)
				continue
			try:
				self.vfs.touch(path)
			except FileNotFoundError:
				result.e("touch: cannot touch '%s': No such file or directory" % name)
			except VFSError as error:
				result.e("touch: %s: %s" % (name, error))
		self._refresh_files()

	def _cmd_rm(self, args, stdin_text, result):
		flags, names = self._split_flags(args)
		force = "f" in flags
		if not names:
			if not force:
				result.e("rm: missing operand")
			return
		for name in names:
			path = self._resolve(name)
			if not self.vfs.exists(path):
				if not force:
					result.e("rm: cannot remove '%s': No such file or directory" % name)
				continue
			try:
				self.vfs.delete(path)
			except (VFSError, OSError) as error:
				result.e("rm: cannot remove '%s': %s" % (name, error))
		self._refresh_files()

	def _cmd_trash(self, args, stdin_text, result):
		action = args[0].lower() if args else "list"
		if action == "list":
			items = self.vfs.list_trash()
			if not items:
				result.o("Trash is empty.", DIM)
				return
			result.o("Trash:", ACCENT)
			for item in items:
				kind = "folder" if item.get("kind") == "dir" else "file"
				result.o("  %3s  %-6s  %s  (from %s, deleted %s)" % (
					item.get("id"), kind, item.get("name", "?"), item.get("original", "/"),
					format_time(item.get("deleted", 0)),
				), TEXT)
			result.o("Use 'trash restore <id>' or 'trash empty'.", DIM)
		elif action == "empty":
			count = self.vfs.trash_count()
			if not count:
				result.o("Trash is already empty.", DIM)
				return
			self.vfs.empty_trash()
			result.o("Emptied Trash (%d item%s)" % (count, "" if count == 1 else "s"), GREEN)
			self._refresh_files()
		elif action == "restore":
			if len(args) < 2:
				result.e("trash: usage: trash restore <id>")
				return
			try:
				trash_id = int(args[1])
				target = self.vfs.restore(trash_id)
			except ValueError:
				result.e("trash: invalid id: " + args[1])
				return
			except FileNotFoundError:
				result.e("trash: no item with id " + args[1])
				return
			result.o("Restored " + target, GREEN)
			self._refresh_files()
		else:
			result.e("trash: usage: trash [list|restore <id>|empty]")

	def _cmd_mv(self, args, stdin_text, result):
		self._move_or_copy(args, result, "mv")

	def _cmd_cp(self, args, stdin_text, result):
		self._move_or_copy(args, result, "cp")

	def _move_or_copy(self, args, result, cmd):
		flags, rest = self._split_flags(args)
		if len(rest) < 2:
			result.e("%s: missing destination operand" % cmd)
			return
		sources, dest = rest[:-1], rest[-1]
		dest_path = self._resolve(dest)
		dest_is_dir = self.vfs.is_dir(dest_path)
		if len(sources) > 1 and not dest_is_dir:
			result.e("%s: target '%s' is not a directory" % (cmd, dest))
			return
		for name in sources:
			src = self._resolve(name)
			if not self.vfs.exists(src):
				result.e("%s: cannot stat '%s': No such file or directory" % (cmd, name))
				continue
			target = self.vfs.join(dest_path, posixpath.basename(src)) if dest_is_dir else dest_path
			if cmd == "mv":
				if target == src:
					result.e("mv: '%s' and '%s' are the same file" % (name, dest))
					continue
				if self.vfs.is_dir(src) and target.startswith(src + "/"):
					result.e("mv: cannot move '%s' inside itself" % name)
					continue
				try:
					self.vfs.move(src, target)
				except FileExistsError:
					result.e("mv: cannot move '%s' to '%s': File exists" % (name, dest))
				except (VFSError, OSError) as error:
					result.e("mv: cannot move '%s': %s" % (name, error))
			else:
				if self.vfs.is_dir(src) and target.startswith(src + "/"):
					result.e("cp: cannot copy '%s' inside itself" % name)
					continue
				try:
					self.vfs.copy(src, target, overwrite=True)
				except (VFSError, OSError) as error:
					result.e("cp: cannot copy '%s': %s" % (name, error))
		self._refresh_files()

	def _cmd_edit(self, args, stdin_text, result):
		if not args:
			result.e("edit: usage: edit <file>")
			return
		path = self._resolve(args[0])
		if self.vfs.is_dir(path):
			result.e("edit: %s: Is a directory" % args[0])
			return
		if not self.vfs.exists(path):
			if not self.vfs.is_dir(self.vfs.parent(path)):
				result.e("edit: %s: No such file or directory" % args[0])
				return
			try:
				self.vfs.write(path, "")
			except (VFSError, OSError) as error:
				result.e("edit: " + str(error))
				return
		self.desktop.open_document(path)
		result.o("Opening %s in Notepad..." % posixpath.basename(path), GREEN)
		self._refresh_files()

	# ---------- commands: system ----------

	def _cmd_open(self, args, stdin_text, result):
		if not args:
			result.e("open: usage: open <app|file>")
			return
		target = " ".join(args)
		key = target.lower()
		apps = getattr(self.desktop, "apps_by_id", {})
		if key in apps:
			self.desktop.open_app(key)
			result.o("Opening " + key + "...", GREEN)
			return
		path = self._resolve(target)
		if self.vfs.is_file(path):
			self.desktop.open_document(path)
			result.o("Opening %s in Notepad..." % posixpath.basename(path), GREEN)
			return
		if self.vfs.is_dir(path):
			result.e("open: %s is a folder (try 'ls %s')" % (target, target))
			return
		result.e("open: unknown app: " + target)

	def _cmd_apps(self, args, stdin_text, result):
		for cls in self.desktop.registry:
			result.o("  %-12s %s" % (cls.app_id, cls.title), TEXT)

	def _cmd_desktop(self, args, stdin_text, result):
		result.action = "minimize"

	def _cmd_history(self, args, stdin_text, result):
		if not self.history:
			result.o("No commands in history yet.", DIM)
			return
		for index, item in enumerate(self.history, 1):
			result.o("%4d  %s" % (index, item), TEXT)

	def _cmd_date(self, args, stdin_text, result):
		result.o(time.strftime("%A, %B %d, %Y  %H:%M:%S"), TEXT)

	def _cmd_whoami(self, args, stdin_text, result):
		result.o(self.env.get("USER", "guest"), GREEN)

	def _cmd_hostname(self, args, stdin_text, result):
		result.o(self.env.get("HOSTNAME", self.desktop.prefs.hostname), TEXT)

	def _cmd_uname(self, args, stdin_text, result):
		flags, _rest = self._split_flags(args)
		if "a" in flags:
			result.o("BoomerOS %s %s boomer-sh 1.0 BoomerBox" % (
				self.desktop.prefs.hostname, self.desktop.settings.version,
			), TEXT)
		else:
			result.o("BoomerOS", TEXT)

	def _cmd_ver(self, args, stdin_text, result):
		result.o(f"BoomerOS {self.desktop.settings.version}", ACCENT)

	def _cmd_uptime(self, args, stdin_text, result):
		elapsed = int(max(0, time.monotonic() - getattr(self.desktop, "start_time", time.monotonic())))
		hours, rest = divmod(elapsed, 3600)
		minutes, seconds = divmod(rest, 60)
		result.o(" %s up %d:%02d:%02d,  1 user,  load average: 0.12, 0.08, 0.05" % (
			time.strftime("%H:%M:%S"), hours, minutes, seconds,
		), TEXT)

	def _cmd_df(self, args, stdin_text, result):
		flags, _rest = self._split_flags(args)
		human = "h" in flags
		total = 1024 * 1024
		used = self.vfs.total_size()
		avail = max(0, total - used)
		percent = min(100, int(round(used * 100.0 / total)))

		def size(value):
			return format_size(value) if human else str(value)

		result.o("%-10s %9s %9s %9s %4s %s" % ("Filesystem", "Size", "Used", "Avail", "Use%", "Mounted on"), ACCENT)
		result.o("%-10s %9s %9s %9s %3d%% %s" % (
			"boomerfs", size(total), size(used), size(avail), percent, "/",
		), TEXT)

	def _cmd_du(self, args, stdin_text, result):
		flags, targets = self._split_flags(args)
		human = "h" in flags
		if not targets:
			targets = ["."]

		def size(value):
			return format_size(value) if human else str(value)

		for target in targets:
			path = self._resolve(target)
			if not self.vfs.exists(path):
				result.e("du: cannot access '%s': No such file or directory" % target)
				continue
			if self.vfs.is_file(path):
				result.o("%s\t%s" % (size(self.vfs.dir_size(path)), target), TEXT)
				continue
			base = target.rstrip("/") or "/"
			for name, _is_dir, full in self.vfs.list_dir(path):
				shown = (base.rstrip("/") + "/" + name) if base != "/" else "/" + name
				result.o("%s\t%s" % (size(self.vfs.dir_size(full)), shown), TEXT)
			result.o("%s\t%s" % (size(self.vfs.dir_size(path)), target), ACCENT)

	def _cmd_ps(self, args, stdin_text, result):
		result.o("%5s  %-12s %-10s %s" % ("PID", "APP", "STATE", "TITLE"), ACCENT)
		result.o("%5d  %-12s %-10s %s" % (1, "desktop", "running", "BoomerOS Desktop"), TEXT)
		if self not in [win.app for win in self.desktop.windows]:
			pass
		for index, win in enumerate(self.desktop.windows):
			if win is self.desktop.active:
				state = "active"
			elif win.minimized:
				state = "minimized"
			else:
				state = "background"
			result.o("%5d  %-12s %-10s %s" % (
				100 + index, win.app.app_id, state, win.display_title,
			), TEXT)

	def _cmd_env(self, args, stdin_text, result):
		for key in sorted(self.env):
			result.o("%s=%s" % (key, self.env[key]), TEXT)

	def _cmd_export(self, args, stdin_text, result):
		if not args:
			self._cmd_env([], stdin_text, result)
			return
		for item in args:
			if "=" in item:
				name, value = item.split("=", 1)
			else:
				name, value = item, None
			if not name or not (name[0].isalpha() or name[0] == "_") or not all(ch.isalnum() or ch == "_" for ch in name):
				result.e("export: '%s': not a valid identifier" % item)
				continue
			if value is not None:
				self._env_overrides[name] = value

	def _cmd_unset(self, args, stdin_text, result):
		for name in args:
			if not name or not (name[0].isalpha() or name[0] == "_") or not all(ch.isalnum() or ch == "_" for ch in name):
				result.e("unset: '%s': not a valid identifier" % name)
				continue
			self._env_overrides.pop(name, None)

	def _cmd_notify(self, args, stdin_text, result):
		message = " ".join(args).strip()
		if not message:
			result.e("notify: usage: notify <message>")
			return
		self.desktop.notify("Terminal", message, fg=GREEN)
		result.o("Notification sent", DIM)

	def _cmd_wallpaper(self, args, stdin_text, result):
		action = " ".join(args).strip()
		if not action or action.lower() == "list":
			current = self.desktop.prefs.wallpaper
			result.o("Wallpapers:", ACCENT)
			for key, label in WALLPAPERS:
				mark = "*" if key == current else " "
				result.o("  %s %-10s %s" % (mark, key, label), ACCENT if key == current else TEXT)
			return
		lowered = action.lower()
		if lowered in ("next", "prev"):
			name = self.desktop.cycle_wallpaper(1 if lowered == "next" else -1)
			self.desktop.notify("Wallpaper changed", wallpaper_label(name), fg=self.desktop.accent)
			result.o("Wallpaper set to " + wallpaper_label(name), GREEN)
			return
		match = None
		for key, label in WALLPAPERS:
			if lowered in (key.lower(), label.lower()):
				match = key
				break
		if match is None:
			result.e("wallpaper: unknown wallpaper '%s'. Try 'wallpaper list'." % action)
			return
		self.desktop.set_preference("wallpaper", match)
		self.desktop.notify("Wallpaper changed", wallpaper_label(match), fg=self.desktop.accent)
		result.o("Wallpaper set to " + wallpaper_label(match), GREEN)

	def _cmd_accent(self, args, stdin_text, result):
		action = " ".join(args).strip()
		if not action or action.lower() == "list":
			current = self.desktop.prefs.accent_name
			result.o("Accent colors:", ACCENT)
			for key, label, value in ACCENTS:
				mark = "*" if key == current else " "
				result.o("  %s %-8s %s" % (mark, key, label), self.desktop.accent if key == current else TEXT)
			return
		lowered = action.lower()
		if lowered in ("next", "prev"):
			name = self.desktop.cycle_accent(1 if lowered == "next" else -1)
			self.desktop.notify("Accent color changed", accent_label(name), fg=self.desktop.accent)
			result.o("Accent set to " + accent_label(name), GREEN)
			return
		match = None
		for key, label, _value in ACCENTS:
			if lowered in (key.lower(), label.lower()):
				match = key
				break
		if match is None:
			result.e("accent: unknown accent '%s'. Try 'accent list'." % action)
			return
		self.desktop.set_preference("accent", match)
		self.desktop.refresh_registry()
		self.desktop.notify("Accent color changed", accent_label(match), fg=self.desktop.accent)
		result.o("Accent set to " + accent_label(match), GREEN)

	def _cmd_neofetch(self, args, stdin_text, result):
		v = self.desktop.settings.version
		prefs = self.desktop.prefs
		result.o("        ██████╗  ██████╗ ███████╗", ACCENT)
		result.o("        ██╔══██╗██╔═══██╗██╔════╝", ACCENT)
		result.o("        ██████╔╝██║   ██║███████╗", ACCENT)
		result.o("        ██╔══██╗██║   ██║╚════██║", ACCENT)
		result.o("        ██████╔╝╚██████╔╝███████║", ACCENT)
		result.o("        ╚═════╝  ╚═════╝ ╚══════╝", ACCENT)
		result.o(f"  {prefs.username}@{prefs.hostname}  BoomerOS {v}", WHITE)
		result.o("  ------------------------------", DIM)
		result.o(f"  OS:        BoomerOS {v}", TEXT)
		result.o("  Host:      Terminal PC (Floppy Edition)", TEXT)
		result.o("  Kernel:    boomer-kernel " + v, TEXT)
		elapsed = int(max(0, time.monotonic() - getattr(self.desktop, "start_time", time.monotonic())))
		hours, rest = divmod(elapsed, 3600)
		minutes, seconds = divmod(rest, 60)
		result.o(f"  Uptime:    {hours}h {minutes}m {seconds}s", TEXT)
		result.o("  Shell:     boomer-sh 1.0", TEXT)
		result.o(f"  Size:      {getattr(self, '_last_w', 60)}x{getattr(self, '_last_h', 17)} chars", TEXT)
		result.o(f"  Theme:     {accent_label(prefs.accent_name)} / {wallpaper_label(prefs.wallpaper)}", TEXT)
		apps = ", ".join(cls.title for cls in self.desktop.registry)
		result.o("  Apps:      " + apps, TEXT)
		result.o(f"  Files:     {self.vfs.file_count()} files in {self.vfs.dir_count()} folders", TEXT)
		result.o("  Terminal:  " + self.env.get("TERM", "boomer-256"), TEXT)

	def _cmd_clear(self, args, stdin_text, result):
		result.clear = True

	def _cmd_exit(self, args, stdin_text, result):
		result.action = "close"

	def _cmd_reboot(self, args, stdin_text, result):
		self.desktop.request_restart()
		result.stop = True

	def _cmd_shutdown(self, args, stdin_text, result):
		self.desktop.request_shutdown()
		result.stop = True

	# ---------- input and rendering ----------

	def _visual_lines(self, width):
		visual = []
		for text, fg in self.lines:
			if text == "":
				visual.append(("", fg))
				continue
			for part in wrap_text(text, width):
				visual.append((part, fg))
		return visual

	def handle_mouse(self, mouse, x, y, w, h):
		if mouse.kind != "wheel":
			return False
		delta = 3 if mouse.button == "up" else (-3 if mouse.button == "down" else 0)
		if not delta:
			return False
		rows = max(1, h - 1)
		width = max(1, w - 1)
		total = len(self._visual_lines(width))
		max_scroll = max(0, total - rows)
		new_scroll = max(0, min(max_scroll, self.scroll + delta))
		if new_scroll != self.scroll:
			self.scroll = new_scroll
			return True
		return False

	def handle_key(self, key):
		name = key.name
		if name == "pgup":
			self.scroll += max(1, getattr(self, "_last_h", 17) - 2)
			return None
		if name == "pgdn":
			self.scroll = max(0, self.scroll - max(1, getattr(self, "_last_h", 17) - 2))
			return None
		self.scroll = 0
		if name == "char":
			if len(self.input) < 400:
				self.input += key.char
		elif name == "enter":
			command = self.input
			if command.strip():
				self.history.append(command)
				if len(self.history) > 50:
					self.history = self.history[-50:]
			self.history_pos = len(self.history)
			self.input = ""
			action = self.run_command(command)
			return action
		elif name == "backspace":
			self.input = self.input[:-1]
		elif name == "ctrl+u":
			self.input = ""
		elif name == "ctrl+l":
			self.lines = []
		elif name == "ctrl+c":
			self.input = ""
			self.out("^C", DIM)
		elif name == "up":
			if self.history:
				self.history_pos = max(0, self.history_pos - 1)
				self.input = self.history[self.history_pos]
		elif name == "down":
			if self.history:
				self.history_pos = min(len(self.history), self.history_pos + 1)
				self.input = "" if self.history_pos >= len(self.history) else self.history[self.history_pos]
		return None

	def render(self, canvas, x, y, w, h, active):
		if w < 12 or h < 3:
			return
		self._last_w = w
		self._last_h = h
		canvas.fill(x, y, w, h, " ", bg=DARK)
		rows = max(1, h - 1)
		width = max(1, w - 1)
		visual = self._visual_lines(width)
		total = len(visual)
		max_scroll = max(0, total - rows)
		if self.scroll > max_scroll:
			self.scroll = max_scroll
		end = total - self.scroll
		start = max(0, end - rows)
		visible = visual[start:end]
		leading = rows - len(visible)
		for i, (text, fg) in enumerate(visible):
			canvas.text(x, y + leading + i, fit(text, width), fg=fg, bg=DARK)

		prompt_y = y + h - 1
		prefix = self.prompt_text()
		canvas.fill(x, prompt_y, w, 1, " ", bg=PANEL)
		room = max(1, w - len(prefix) - 1)
		shown = self.input[-room:] if len(self.input) > room else self.input
		canvas.text(x, prompt_y, fit(prefix, w), fg=GREEN, bg=PANEL, bold=True)
		input_x = x + len(prefix)
		if input_x < x + w:
			canvas.text(input_x, prompt_y, shown, fg=WHITE, bg=PANEL)
			cursor_x = input_x + len(shown)
			if cursor_x < x + w:
				canvas.put(cursor_x, prompt_y, " ", fg=PANEL, bg=ACCENT, bold=False)
		if self.scroll > 0:
			tag = f" SCROLL +{self.scroll} "
			if len(tag) < w:
				canvas.text(x + w - len(tag), prompt_y, tag, fg=BLACK, bg=YELLOW, bold=True)
