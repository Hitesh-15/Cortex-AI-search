"""Environment and per-install configuration loader for Cortex Private Assistant."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


REPO_ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(env_path: Path | str | None = None, override: bool = False) -> dict[str, str]:
    """Parse a .env file into os.environ without external dependencies."""
    target = Path(env_path) if env_path else (REPO_ROOT / ".env")
    loaded: dict[str, str] = {}
    if not target.exists():
        return loaded

    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
            val = val[1:-1]
        if key:
            loaded[key] = val
            if override or key not in os.environ:
                os.environ[key] = val
    return loaded


OPENROUTER_DEFAULT_ALLOWLIST: tuple[str, ...] = (
    "openrouter/auto",
    "google/gemini-2.5-flash-lite",
    "openai/gpt-4o-mini",
)


def _parse_allowed_models(raw: str | None) -> tuple[str, ...]:
    if not raw or not raw.strip():
        return OPENROUTER_DEFAULT_ALLOWLIST
    seen: list[str] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if cleaned.lower() == "auto":
            cleaned = "openrouter/auto"
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    return tuple(seen) if seen else OPENROUTER_DEFAULT_ALLOWLIST


def _expand_path(raw: str, base_dir: Path | None = None) -> Path:
    expanded = os.path.expanduser(raw)
    p = Path(expanded)
    if not p.is_absolute():
        p = (base_dir or REPO_ROOT) / p
    return p


def _normalize_tailnet_host(raw: str | None) -> str:
    text = str(raw or "").strip()
    if not text or "*" in text:
        return ""
    if "://" in text:
        host = (urlparse(text).hostname or "").strip().lower()
    else:
        host = text.split("/", 1)[0].split(":", 1)[0].strip().lower()
    if not host or "*" in host:
        return ""
    return host if host.endswith(".ts.net") else ""


@dataclass
class AppConfig:
    """Runtime settings sourced from environment and per-install settings file."""

    host: str = "127.0.0.1"
    port: int = 8080
    tailscale_base_url: str = "http://127.0.0.1:8080"
    db_path: Path = field(default_factory=lambda: REPO_ROOT / "data" / "cortex_private.db")
    install_settings_path: Path = field(default_factory=lambda: REPO_ROOT / "data" / "install_settings.json")
    ollama_base_url: str = "http://localhost:11434"
    ollama_default_model: str = "gpt-oss:20b"
    ollama_embed_model: str = "nomic-embed-text"
    token_encryption_key: str = ""
    firebase_project_id: str = ""
    admin_email: str = ""
    gmail_client_id: str = ""
    gmail_client_secret: str = ""
    gmail_redirect_uri: str = "http://127.0.0.1:8080/api/gmail/callback"
    gmail_sync_interval_minutes: int = 15
    discord_webhook_url: str = ""
    openrouter_api_key: str = ""
    openrouter_default_model: str = "auto"
    openrouter_allowed_models: tuple[str, ...] = OPENROUTER_DEFAULT_ALLOWLIST
    openrouter_monthly_budget_usd: float = 10.0
    openrouter_max_daily_requests: int = 150
    openrouter_max_output_tokens: int = 1400
    openrouter_web_search: bool = True
    openrouter_web_search_max_results: int = 3
    vault_dir: Path = field(default_factory=lambda: Path.home() / "Documents" / "Cortex-Vault")
    advisor_scan_interval_minutes: int = 60
    cloud_calls_enabled: bool = False
    markets_enabled: bool = False
    mcp_enabled: bool = False
    aegis_enabled: bool = False
    proofledger_enabled: bool = False
    intel_desk_enabled: bool = False
    fred_api_key: str = ""
    sec_user_agent_email: str = ""
    markets_watchlist_path: Path = field(default_factory=lambda: REPO_ROOT / "markets_watchlist.json")
    markets_max_alerts_per_day: int = 5
    markets_cooldown_days: int = 7
    markets_max_calls_per_run: int = 40
    markets_max_calls_per_day: int = 300
    allow_unsafe_bind: bool = False
    allow_lan: bool = False
    owner_tailnet_host: str = ""
    owner_api_token: str = ""

    @classmethod
    def from_env(cls, env_path: Path | str | None = None) -> "AppConfig":
        load_dotenv(env_path)
        host = os.environ.get("CORTEX_HOST", "127.0.0.1").strip() or "127.0.0.1"
        port = int(os.environ.get("CORTEX_PORT", "8080") or "8080")
        default_base = f"http://{host}:{port}"
        raw_tailscale = (os.environ.get("CORTEX_TAILSCALE_BASE_URL", "") or "").strip()
        if not raw_tailscale or "100.x.y.z" in raw_tailscale.lower():
            raw_tailscale = default_base
        owner_tailnet_host = _normalize_tailnet_host(os.environ.get("CORTEX_OWNER_TAILNET_HOST", ""))
        if not owner_tailnet_host:
            owner_tailnet_host = _normalize_tailnet_host(raw_tailscale)
        owner_api_token = os.environ.get("CORTEX_OWNER_TOKEN", "").strip()
        db_path = _expand_path(os.environ.get("CORTEX_DB_PATH", "data/cortex_private.db"))
        settings_path = _expand_path(os.environ.get("CORTEX_INSTALL_SETTINGS_PATH", str(db_path.parent / "install_settings.json")))
        cfg = cls(
            host=host,
            port=port,
            tailscale_base_url=raw_tailscale.rstrip("/"),
            db_path=db_path,
            install_settings_path=settings_path,
            ollama_base_url=os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434").strip().rstrip("/"),
            ollama_default_model=os.environ.get("OLLAMA_DEFAULT_MODEL", "gpt-oss:20b").strip() or "gpt-oss:20b",
            ollama_embed_model=os.environ.get("OLLAMA_EMBED_MODEL", "nomic-embed-text").strip() or "nomic-embed-text",
            token_encryption_key=os.environ.get("TOKEN_ENCRYPTION_KEY", "").strip(),
            firebase_project_id=os.environ.get("FIREBASE_PROJECT_ID", "").strip(),
            admin_email=os.environ.get("ADMIN_EMAIL", "").strip().lower(),
            gmail_client_id=os.environ.get("GMAIL_CLIENT_ID", "").strip(),
            gmail_client_secret=os.environ.get("GMAIL_CLIENT_SECRET", "").strip(),
            gmail_redirect_uri=os.environ.get("GMAIL_REDIRECT_URI", f"http://127.0.0.1:{port}/api/gmail/callback").strip(),
            gmail_sync_interval_minutes=max(1, int(os.environ.get("GMAIL_SYNC_INTERVAL_MINUTES", "15") or "15")),
            discord_webhook_url=os.environ.get("DISCORD_WEBHOOK_URL", "").strip(),
            openrouter_api_key=os.environ.get("OPENROUTER_API_KEY", "").strip(),
            openrouter_default_model=os.environ.get("OPENROUTER_DEFAULT_MODEL", "auto").strip() or "auto",
            openrouter_allowed_models=_parse_allowed_models(os.environ.get("OPENROUTER_ALLOWED_MODELS", "")),
            openrouter_monthly_budget_usd=float(os.environ.get("OPENROUTER_MONTHLY_BUDGET_USD", "10.0") or "10.0"),
            openrouter_max_daily_requests=max(1, int(os.environ.get("OPENROUTER_MAX_DAILY_REQUESTS", "150") or "150")),
            openrouter_max_output_tokens=min(2048, max(128, int(os.environ.get("OPENROUTER_MAX_OUTPUT_TOKENS", "1400") or "1400"))),
            openrouter_web_search=os.environ.get("OPENROUTER_WEB_SEARCH", "true").strip().lower() not in ("0", "false", "no", "off"),
            openrouter_web_search_max_results=min(5, max(1, int(os.environ.get("OPENROUTER_WEB_SEARCH_MAX_RESULTS", "3") or "3"))),
            vault_dir=_expand_path(os.environ.get("CORTEX_VAULT_DIR", "~/Documents/Cortex-Vault")),
            advisor_scan_interval_minutes=max(5, int(os.environ.get("ADVISOR_SCAN_INTERVAL_MINUTES", "60") or "60")),
            cloud_calls_enabled=os.environ.get("CLOUD_CALLS_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on"),
            markets_enabled=os.environ.get("MARKETS_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on"),
            mcp_enabled=os.environ.get("MCP_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on"),
            aegis_enabled=os.environ.get("AEGIS_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on"),
            proofledger_enabled=os.environ.get("PROOFLEDGER_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on"),
            intel_desk_enabled=os.environ.get("INTEL_DESK_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on"),
            fred_api_key=os.environ.get("FRED_API_KEY", "").strip(),
            sec_user_agent_email=os.environ.get("SEC_USER_AGENT_EMAIL", "").strip(),
            markets_watchlist_path=_expand_path(os.environ.get("MARKETS_WATCHLIST_PATH", "markets_watchlist.json")),
            markets_max_alerts_per_day=max(1, min(20, int(os.environ.get("MARKETS_MAX_ALERTS_PER_DAY", "5") or "5"))),
            markets_cooldown_days=max(1, int(os.environ.get("MARKETS_COOLDOWN_DAYS", "7") or "7")),
            markets_max_calls_per_run=max(1, int(os.environ.get("MARKETS_MAX_CALLS_PER_RUN", "40") or "40")),
            markets_max_calls_per_day=max(1, int(os.environ.get("MARKETS_MAX_CALLS_PER_DAY", "300") or "300")),
            allow_unsafe_bind=os.environ.get("CORTEX_ALLOW_UNSAFE_BIND", "").strip() in ("1", "true", "yes"),
            allow_lan=os.environ.get("CORTEX_ALLOW_LAN", "").strip() in ("1", "true", "yes"),
            owner_tailnet_host=owner_tailnet_host,
            owner_api_token=owner_api_token,
        )
        install_data = load_install_settings(cfg.install_settings_path)
        if install_data.get("ollama_model"):
            cfg.ollama_default_model = str(install_data["ollama_model"]).strip()
        if install_data.get("ollama_base_url"):
            cfg.ollama_base_url = str(install_data["ollama_base_url"]).strip().rstrip("/")
        return cfg


def load_install_settings(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_install_settings(path: Path, updates: dict[str, Any]) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    current = load_install_settings(path)
    for k, v in updates.items():
        if v is not None:
            current[k] = v
    path.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current
