"""Settings, read from the environment (and a local .env file when present)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from . import descriptor, study_guide


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, no override of variables already set."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    ele_base_url: str
    ele_token: str | None
    panopto_base_url: str | None
    panopto_token: str | None
    timezone: str
    max_file_bytes: int
    max_chars: int
    # Per-student timetable feed (local testing; a deployment resolves it per user), and the two public sites used
    # for assessment weights: Study Guide (this year), then the older module descriptors. Empty turns one off.
    timetable_ics_url: str | None = None
    module_descriptor_url: str | None = None
    study_guide_url: str | None = None


def load_settings(env_file: Path | None = None) -> Settings:
    _load_dotenv(env_file or Path.cwd() / ".env")
    env = os.environ.get
    return Settings(
        ele_base_url=env("ELE_BASE_URL", "https://ele.exeter.ac.uk").rstrip("/"),
        ele_token=env("ELE_TOKEN") or None,
        panopto_base_url=(env("PANOPTO_BASE_URL") or "").rstrip("/") or None,
        panopto_token=env("PANOPTO_TOKEN") or None,
        timezone=env("ELE_MCP_TIMEZONE", "Europe/London"),
        max_file_bytes=int(float(env("ELE_MCP_MAX_FILE_MB", "40")) * 1024 * 1024),
        max_chars=int(env("ELE_MCP_MAX_CHARS", "60000")),
        timetable_ics_url=env("TIMETABLE_ICS_URL") or None,
        module_descriptor_url=env("MODULE_DESCRIPTOR_URL", descriptor.DEFAULT_URL) or None,
        study_guide_url=env("STUDY_GUIDE_URL", study_guide.DEFAULT_URL) or None,
    )
