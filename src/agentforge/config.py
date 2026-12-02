"""Runtime configuration loaded from environment variables or .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    llm_provider: str
    anthropic_api_key: str
    anthropic_model: str
    openai_api_key: str
    openai_model: str
    state_backend: str
    sqlite_path: Path
    database_url: str
    queue_backend: str
    redis_url: str
    sandbox_mode: str
    sandbox_image: str
    host: str
    port: int
    sample_repo_dir: Path
    web_dir: Path
    slack_webhook_url: str
    github_token: str
    claude_cli_bin: str = "claude"
    claude_cli_model: str = ""
    gemini_cli_bin: str = "gemini"
    gemini_cli_model: str = "gemini-3.5-flash-lite"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"

    @classmethod
    def from_env(cls, root: Path | None = None) -> "Settings":
        base = root or PROJECT_ROOT
        _load_dotenv(base / ".env")
        sqlite_raw = os.getenv("AGENTFORGE_SQLITE_PATH", str(base / "data" / "agentforge.db"))
        sqlite_path = Path(sqlite_raw)
        if not sqlite_path.is_absolute():
            sqlite_path = base / sqlite_path
        return cls(
            llm_provider=os.getenv("AGENTFORGE_LLM_PROVIDER", "mock").lower(),
            anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
            anthropic_model=os.getenv("ANTHROPIC_MODEL", "claude-3-7-sonnet-latest"),
            openai_api_key=os.getenv("OPENAI_API_KEY", ""),
            openai_model=os.getenv("OPENAI_MODEL", "gpt-4o"),
            state_backend=os.getenv("AGENTFORGE_STATE_BACKEND", "sqlite").lower(),
            sqlite_path=sqlite_path,
            database_url=os.getenv("DATABASE_URL", ""),
            queue_backend=os.getenv("AGENTFORGE_QUEUE_BACKEND", "local").lower(),
            redis_url=os.getenv("REDIS_URL", "redis://localhost:6379/0"),
            sandbox_mode=os.getenv("AGENTFORGE_SANDBOX_MODE", "subprocess").lower(),
            sandbox_image=os.getenv("AGENTFORGE_SANDBOX_IMAGE", "python:3.12-slim"),
            host=os.getenv("AGENTFORGE_HOST", "127.0.0.1"),
            port=int(os.getenv("AGENTFORGE_PORT", "8080")),
            sample_repo_dir=base / "sample_repo",
            web_dir=base / "web",
            slack_webhook_url=os.getenv("SLACK_WEBHOOK_URL", ""),
            github_token=os.getenv("GITHUB_TOKEN", ""),
            claude_cli_bin=os.getenv("CLAUDE_CLI_BIN", "claude"),
            claude_cli_model=os.getenv("CLAUDE_CLI_MODEL", ""),
            gemini_cli_bin=os.getenv("GEMINI_CLI_BIN", "gemini"),
            gemini_cli_model=os.getenv("GEMINI_CLI_MODEL", "gemini-3.5-flash-lite"),
            gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        )
