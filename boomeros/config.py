import os
from dataclasses import dataclass
from pathlib import Path

from . import VERSION

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BASE_DIR / ".env"


def load_env_file(path=ENV_FILE):
	if not path.is_file():
		return

	try:
		lines = path.read_text(encoding="utf-8").splitlines()
	except OSError:
		return

	for raw_line in lines:
		line = raw_line.strip()

		if not line or line.startswith("#"):
			continue

		if line.startswith("export "):
			line = line[7:].strip()

		if "=" not in line:
			continue

		key, value = line.split("=", 1)
		key = key.strip()
		value = value.strip()

		if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
			value = value[1:-1]

		if key:
			os.environ.setdefault(key, value)


@dataclass(frozen=True)
class Settings:
	version: str
	github_owner: str
	github_repo: str
	github_branch: str
	github_token: str
	user_agent: str = f"BoomerOS-Updater/{VERSION}"
	max_update_size: int = 5_000_000
	bit_ai_url: str = "https://bit-ai.bitai.workers.dev"
	app_store_url: str = ""
	app_store_owner: str = ""
	app_store_repo: str = ""
	app_store_branch: str = "appstore-data"

	@property
	def update_api_url(self):
		return f"https://api.github.com/repos/{self.github_owner}/{self.github_repo}/zipball/{self.github_branch}"


def load_settings():
	load_env_file()

	return Settings(
		version=os.environ.get("BOOMEROS_VERSION", VERSION),
		github_owner=os.environ.get("GITHUB_OWNER", "SuperSuperCCYT"),
		github_repo=os.environ.get("GITHUB_REPO", "BoomerOS"),
		github_branch=os.environ.get("GITHUB_BRANCH", "main"),
		github_token=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN", ""),
		bit_ai_url=os.environ.get("BIT_AI_URL", "https://bit-ai.bitai.workers.dev").rstrip("/"),
		app_store_url=(os.environ.get("APP_STORE_URL") or "").rstrip("/"),
		app_store_owner=os.environ.get("APP_STORE_OWNER") or os.environ.get("GITHUB_OWNER", "SuperSuperCCYT"),
		app_store_repo=os.environ.get("APP_STORE_REPO") or os.environ.get("GITHUB_REPO", "BoomerOS"),
		app_store_branch=os.environ.get("APP_STORE_BRANCH") or "appstore-data",
	)
