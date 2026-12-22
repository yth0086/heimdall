"""Heimdall v2.0 configuration loader (local-first, .env aware, zero hardcoded secrets)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(env_path: Path) -> None:
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


PROJECT_ROOT = Path(__file__).resolve().parent.parent
_load_dotenv(PROJECT_ROOT / ".env")


def _parse_windows(raw: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for part in raw.split(","):
        p = part.strip()
        if "-" not in p:
            continue
        s, e = p.split("-", 1)
        out.append((s.strip(), e.strip()))
    return out or [("13:30", "13:45"), ("21:00", "21:30")]


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    hub_dir: Path
    db_path: Path
    attachments_dir: Path
    inbox_file: Path
    inbox_drop_dir: Path
    digest_file: Path
    spec_file: Path
    bifrost_state_file: Path
    ollama_base_url: str
    ollama_model: str
    gravity_api_url: str
    gemini_windows: list[tuple[str, str]]
    gemini_daily_limit: int
    mihomo_api_url: str
    mihomo_unix_sock: str
    mihomo_secret: str
    bark_url: str
    ntfy_url: str
    onebot_http_url: str
    onebot_access_token: str
    enable_macos_nc_listener: bool
    enable_attachments_watcher: bool
    enable_auto_drafts: bool
    access_token: str
    gemini_api_key: str


def get_settings() -> Settings:
    hub = Path(os.environ.get("HEIMDALL_HUB_DIR", "~/Hub")).expanduser().resolve()
    data_dir = PROJECT_ROOT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (hub / "attachments").mkdir(parents=True, exist_ok=True)
    (hub / "inbox").mkdir(parents=True, exist_ok=True)

    return Settings(
        host=os.environ.get("HEIMDALL_HOST", "0.0.0.0"),
        port=int(os.environ.get("HEIMDALL_PORT", "8787")),
        hub_dir=hub,
        db_path=Path(os.environ.get("HEIMDALL_DB_PATH", str(data_dir / "heimdall.db"))),
        attachments_dir=hub / "attachments",
        inbox_file=hub / "00_inbox.md",
        inbox_drop_dir=hub / "inbox",
        digest_file=hub / "digest.md",
        spec_file=hub / "SPEC.md",
        bifrost_state_file=hub / ".bifrost_state.json",
        ollama_base_url=os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/"),
        ollama_model=os.environ.get("OLLAMA_MODEL", "qwen3.5:9b"),
        gravity_api_url=os.environ.get("GRAVITY_API_URL", "http://127.0.0.1:18790/api/status"),
        gemini_windows=_parse_windows(os.environ.get("GEMINI_WINDOWS", "13:30-13:45,21:00-21:30")),
        gemini_daily_limit=int(os.environ.get("GEMINI_DAILY_LIMIT", "20")),
        mihomo_api_url=os.environ.get("MIHOMO_API_URL", "http://127.0.0.1:9097").rstrip("/"),
        mihomo_unix_sock=os.environ.get("MIHOMO_UNIX_SOCK", ""),
        mihomo_secret=os.environ.get("MIHOMO_SECRET", ""),
        bark_url=os.environ.get("BARK_URL", "").strip(),
        ntfy_url=os.environ.get("NTFY_URL", "").strip(),
        onebot_http_url=os.environ.get("ONEBOT_HTTP_URL", "http://127.0.0.1:3000").rstrip("/"),
        onebot_access_token=os.environ.get("ONEBOT_ACCESS_TOKEN", "").strip(),
        enable_macos_nc_listener=os.environ.get("ENABLE_MACOS_NC_LISTENER", "true").lower() == "true",
        enable_attachments_watcher=os.environ.get("ENABLE_ATTACHMENTS_WATCHER", "true").lower() == "true",
        enable_auto_drafts=os.environ.get("ENABLE_AUTO_DRAFTS", "false").lower() == "true",
        access_token=os.environ.get("HEIMDALL_ACCESS_TOKEN", "").strip(),
        gemini_api_key=os.environ.get("GEMINI_API_KEY", "").strip(),
    )
