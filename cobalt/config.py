"""Central configuration, loaded from the environment / .env file."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # python-dotenv is optional at import time
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parent.parent


def _b(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _i(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


@dataclass
class Settings:
    # --- LLM ---
    provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "mock").strip().lower())
    groq_api_key: str = field(default_factory=lambda: os.getenv("GROQ_API_KEY", "").strip())
    # Groq no longer serves a Llama chat model on this account; qwen3.8 is the
    # one non-OpenAI model there that supports tool calling.
    groq_model: str = field(
        default_factory=lambda: os.getenv("GROQ_MODEL", "qwen/qwen3.8-27b").strip()
    )
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", "").strip())
    gemini_model: str = field(
        default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite").strip()
    )
    temperature: float = field(default_factory=lambda: _f("LLM_TEMPERATURE", 0.0))

    # --- agent loop ---
    max_tool_iterations: int = field(default_factory=lambda: _i("MAX_TOOL_ITERATIONS", 6))
    require_confirmation: bool = field(default_factory=lambda: _b("REQUIRE_CONFIRMATION", True))

    # --- storage ---
    db_path: str = field(default_factory=lambda: os.getenv("DB_PATH", "cobalt_creek.db"))

    # --- identity ---
    session_member_id: str = field(
        default_factory=lambda: os.getenv("SESSION_MEMBER_ID", "M001").strip().upper()
    )

    # --- mail ---
    mail_mode: str = field(default_factory=lambda: os.getenv("MAIL_MODE", "mock").strip().lower())
    mail_from: str = field(
        default_factory=lambda: os.getenv("MAIL_FROM", "frontdesk@cobaltcreek.example")
    )
    outbox_dir: str = field(default_factory=lambda: os.getenv("OUTBOX_DIR", "outbox"))
    smtp_host: str = field(default_factory=lambda: os.getenv("SMTP_HOST", ""))
    smtp_port: int = field(default_factory=lambda: _i("SMTP_PORT", 587))
    smtp_user: str = field(default_factory=lambda: os.getenv("SMTP_USER", ""))
    smtp_password: str = field(default_factory=lambda: os.getenv("SMTP_PASSWORD", ""))
    resend_api_key: str = field(default_factory=lambda: os.getenv("RESEND_API_KEY", ""))

    # --- business rules ---
    currency: str = field(default_factory=lambda: os.getenv("CURRENCY", "INR").strip().upper())
    open_hour: str = field(default_factory=lambda: os.getenv("OPEN_HOUR", "07:00"))
    close_hour: str = field(default_factory=lambda: os.getenv("CLOSE_HOUR", "22:00"))

    # booking rules
    slot_minutes: int = 15          # bookings must align to this grid
    min_minutes: int = 30
    max_minutes: int = 480
    max_advance_days: int = 90

    # refund tiers: (hours_before_start, refund_fraction)
    refund_tiers: tuple = ((24, 1.0), (2, 0.5), (0, 0.0))

    @property
    def db_file(self) -> Path:
        p = Path(self.db_path)
        return p if p.is_absolute() else ROOT / p

    @property
    def outbox_path(self) -> Path:
        p = Path(self.outbox_dir)
        return p if p.is_absolute() else ROOT / p

    @property
    def currency_symbol(self) -> str:
        return {"INR": "₹", "USD": "$", "EUR": "€", "GBP": "£"}.get(
            self.currency, self.currency + " "
        )

    def money(self, amount: float) -> str:
        return f"{self.currency_symbol}{amount:,.2f}"

    def active_model(self, provider: str | None = None) -> str:
        """The model for `provider`, defaulting to the configured one.

        The eval harness passes --provider explicitly, so this must not fall
        back to LLM_PROVIDER: a report that says "mock-agent-v1" while testing
        Gemini is a mislabelled result.
        """
        provider = (provider or self.provider).lower()
        return {"groq": self.groq_model,
                "gemini": self.gemini_model}.get(provider, "mock-agent-v1")

    def api_key_for(self, provider: str | None = None) -> str:
        provider = (provider or self.provider).lower()
        return {"groq": self.groq_api_key, "gemini": self.gemini_api_key}.get(provider, "")


settings = Settings()


def reload_settings() -> Settings:
    """Re-read the environment (used by the UI after the user edits a field)."""
    global settings
    settings = Settings()
    return settings
