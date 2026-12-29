"""Settings. None of these are secrets: every key lives in a Sprites connector."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Settings:
    home: Path  # recordings and the database, on the Sprite's own disk
    guest: bool  # sample household, no sign-in, nothing of yours to see
    public_url: str
    timezone: str
    gateway: str
    workos_client_id: str
    workos_org_id: str
    model: str  # any OpenRouter model that takes tools and a JSON schema
    voice: str
    web: Path

    @classmethod
    def load(cls) -> Settings:
        home = Path(os.environ.get("CAPY_HOME", "~/.capy")).expanduser()
        _read_file(home / "settings.env")
        env = os.environ.get
        return cls(
            home=home,
            guest=env("CAPY_GUEST", "") == "1",
            public_url=env("CAPY_PUBLIC_URL", "http://localhost:8080").rstrip("/"),
            timezone=env("CAPY_TIMEZONE", "America/New_York"),
            gateway=env("CAPY_GATEWAY", "http://sprite.internal/v1/gateway").rstrip("/"),
            workos_client_id=env("WORKOS_CLIENT_ID", ""),
            workos_org_id=env("WORKOS_ORG_ID", ""),
            model=env("CAPY_MODEL", "qwen/qwen4-max"),
            voice=env("CAPY_VOICE", "flux-sienna-en"),
            web=Path(env("CAPY_WEB", str(Path(__file__).resolve().parents[2] / "web" / "dist"))),
        )

    def now(self) -> datetime:
        return datetime.now(ZoneInfo(self.timezone))

    def today(self) -> date:
        return self.now().date()


def _read_file(path: Path) -> None:
    """The web service and the morning job both start from this file. Real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        key, found, value = line.strip().partition("=")
        if found and not key.startswith("#"):
            os.environ.setdefault(key.strip(), value.strip())
