import http.client
import io
import os
import shutil
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from .config import BASE_DIR
from .runtime import restart
from .ui import clear

IGNORED_NAMES = {".env", ".git", ".backup", "__pycache__"}
IGNORED_SUFFIXES = {".pyc", ".pyo", ".bak", ".tmp"}


def normalize_source(data):
	if data.startswith(b"\xef\xbb\xbf"):
		data = data[3:]
	return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n").rstrip(b"\n")


def is_ignored(relative):
	parts = PurePosixPath(relative).parts

	if any(part in IGNORED_NAMES or part.endswith(".egg-info") for part in parts):
		return True

	return PurePosixPath(relative).suffix in IGNORED_SUFFIXES


def safe_relative_path(name):
	posix = PurePosixPath(name.replace("\\", "/"))

	if not posix.parts or posix.is_absolute() or any(part in ("", ".", "..") for part in posix.parts):
		raise ValueError(f"Unsafe path in archive: {name}")

	return PurePosixPath(*posix.parts)


class Updater:
	def __init__(self, settings, project_dir=BASE_DIR):
		self.settings = settings
		self.project_dir = Path(project_dir).resolve()

	def build_headers(self, with_token=True):
		headers = {
			"User-Agent": self.settings.user_agent,
			"Accept": "application/vnd.github+json",
			"X-GitHub-Api-Version": "2022-11-28",
		}

		if with_token and self.settings.github_token:
			headers["Authorization"] = f"Bearer {self.settings.github_token}"

		return headers

	def _download(self, with_token):
		request = urllib.request.Request(
			self.settings.update_api_url,
			headers=self.build_headers(with_token)
		)

		with urllib.request.urlopen(request, timeout=30) as response:
			content_length = response.headers.get("Content-Length")
			if content_length and content_length.isdigit() and int(content_length) > self.settings.max_update_size:
				raise ValueError("Downloaded archive is too large.")

			data = response.read(self.settings.max_update_size + 1)

		if len(data) > self.settings.max_update_size:
			raise ValueError("Downloaded archive is too large.")

		if not data:
			raise ValueError("Downloaded archive is empty.")

		return data

	def download_archive(self):
		if self.settings.github_token:
			try:
				return self._download(with_token=True)
			except urllib.error.HTTPError as error:
				# A bad or expired token should not block updates from a public repo.
				if error.code not in (401, 403):
					raise

		return self._download(with_token=False)

	def extract_archive(self, data):
		files = {}

		with zipfile.ZipFile(io.BytesIO(data)) as archive:
			for info in archive.infolist():
				if info.is_dir():
					continue

				parts = PurePosixPath(info.filename.replace("\\", "/")).parts
				if len(parts) < 2:
					continue

				relative = safe_relative_path(str(PurePosixPath(*parts[1:])))
				if is_ignored(str(relative)):
					continue

				if info.file_size > self.settings.max_update_size:
					raise ValueError(f"Archive member is too large: {relative}")

				files[str(relative)] = archive.read(info)

		if not files:
			raise ValueError("Archive contains no files.")

		return files

	def validate_files(self, files):
		if "BoomerOS.py" not in files or "boomeros/__init__.py" not in files:
			raise ValueError("Archive is missing project files.")

		for relative, content in files.items():
			if relative.endswith(".py"):
				compile(content, str(self.project_dir / relative), "exec")

	def plan_changes(self, files):
		changes = {}

		for relative, content in files.items():
			destination = self.project_dir / relative

			if destination.is_file():
				current = destination.read_bytes()

				if relative.endswith(".py"):
					if normalize_source(current) == normalize_source(content):
						continue
				elif current == content:
					continue

			changes[relative] = content

		return changes

	def apply_changes(self, changes):
		for relative, content in changes.items():
			destination = self.project_dir / relative
			destination.parent.mkdir(parents=True, exist_ok=True)

			temp = None
			try:
				fd, temp_name = tempfile.mkstemp(
					dir=str(destination.parent),
					prefix=destination.name + ".",
					suffix=".tmp"
				)
				temp = Path(temp_name)

				with os.fdopen(fd, "wb") as handle:
					handle.write(content)
					handle.flush()
					os.fsync(handle.fileno())

				if destination.is_file():
					shutil.copymode(destination, temp)

					backup = destination.with_name(destination.name + ".bak")
					if backup.exists():
						try:
							backup.chmod(stat.S_IWRITE | stat.S_IREAD)
						except OSError:
							pass

					shutil.copy2(destination, backup)

				os.replace(temp, destination)
				temp = None
			finally:
				if temp is not None:
					try:
						temp.unlink()
					except OSError:
						pass

	def run(self):
		clear()
		print("Checking for updates...")

		if getattr(sys, "frozen", False):
			print("Updates are not supported in this build.")
			time.sleep(3)
			return

		restart_needed = False

		try:
			data = self.download_archive()
			files = self.extract_archive(data)
			self.validate_files(files)

			changes = self.plan_changes(files)
			if not changes:
				print("No updates available.")
				time.sleep(3)
				return

			self.apply_changes(changes)
			restart_needed = True

		except urllib.error.HTTPError as error:
			print("GitHub download failed:", error.code, error.reason)

			if error.code in (403, 429):
				print("GitHub API rate limit may be reached. Try again later or set GITHUB_TOKEN in .env.")
			elif error.code == 404 and not self.settings.github_token:
				print("The repository may be private. Set GITHUB_TOKEN in .env to update from a private repo.")

			time.sleep(3)

		except (OSError, http.client.HTTPException, zipfile.BadZipFile, SyntaxError, ValueError) as error:
			print("Update failed:", error)
			time.sleep(3)

		if restart_needed:
			print("Update installed! Restarting...")
			time.sleep(3)
			restart()
