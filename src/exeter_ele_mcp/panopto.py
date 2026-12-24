"""Thin async client for Panopto's public REST API (v1), called with the student's own OAuth token.

Panopto's own permissions apply: a student sees the recordings their Moodle enrolments give them.

Three behaviours found while building against Exeter's Panopto (recapexeter.cloud.panopto.eu):
  * A session's `StartTime` is UK *wall-clock* time labelled 'Z'. `start_time_utc` corrects it.
  * Captions are served as SRT from the session's `Urls.CaptionDownloadUrl`; older sessions without one
    fall back to Pages/Transcription/GenerateSRT.ashx.
  * One session asked for on its own has an empty `StartTime`; the same session in its folder's list has it.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx

LONDON = ZoneInfo("Europe/London")


class PanoptoError(Exception):
    pass


def start_time_utc(value: str | None) -> str | None:
    """Panopto REST StartTime -> real UTC ISO string (see module docstring)."""
    if not value:
        return None
    s = value.strip()
    has_real_offset = re.search(r"[+-]\d\d:?\d\d$", s) and not s.endswith(("+00:00", "+0000"))
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if not has_real_offset:
        dt = dt.replace(tzinfo=None).replace(tzinfo=LONDON, fold=0)
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


_SRT_TIME = re.compile(r"^\d\d:\d\d:\d\d[,.]\d{3}\s*-->")


def srt_to_text(srt: str, *, with_timestamps: bool = True) -> str:
    """Collapse an SRT file into readable lines, optionally keeping [mm:ss] markers."""
    lines, stamp = [], None
    for raw in srt.splitlines():
        line = raw.strip().lstrip("\ufeff")
        if not line or line.isdigit():
            continue
        if _SRT_TIME.match(line):
            h, m, s = line[:8].split(":")
            stamp = f"[{int(h) * 60 + int(m):02d}:{s}]"
            continue
        if with_timestamps and stamp:
            lines.append(f"{stamp} {line}")
            stamp = None
        else:
            lines.append(line)
    return "\n".join(lines)


class PanoptoClient:
    def __init__(self, base_url: str, token: str, *, http: httpx.AsyncClient | None = None, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self._http = http or httpx.AsyncClient(timeout=timeout, follow_redirects=True)
        self._headers = {"Authorization": f"Bearer {token}"}

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, **params: Any) -> Any:
        try:
            resp = await self._http.get(f"{self.base_url}/Panopto/api/v1{path}", params=params, headers=self._headers)
        except httpx.HTTPError as exc:
            raise PanoptoError(f"Panopto could not be reached ({type(exc).__name__}).") from exc
        if resp.status_code in (401, 403):
            raise PanoptoError("Your Panopto session has expired or lacks access; sign in again.")
        if resp.status_code == 404:
            raise PanoptoError("Panopto has no such recording or folder.")
        if resp.status_code >= 400:
            raise PanoptoError(f"Panopto returned HTTP {resp.status_code}.")
        return resp.json()

    async def search_folders(self, query: str) -> list[dict]:
        return (await self._get("/folders/search", searchQuery=query)).get("Results", [])

    async def folder_sessions(self, folder_id: str, page: int = 0) -> list[dict]:
        body = await self._get(
            f"/folders/{folder_id}/sessions", sortField="CreatedDate", sortOrder="Desc", pageNumber=page
        )
        return body.get("Results", [])

    async def search_sessions(self, query: str, page: int = 0) -> list[dict]:
        return (await self._get("/sessions/search", searchQuery=query, pageNumber=page)).get("Results", [])

    async def session(self, session_id: str) -> dict:
        session = await self._get(f"/sessions/{session_id}")
        folder = session.get("Folder") or (session.get("FolderDetails") or {}).get("Id")
        for page in range(4) if folder and not session.get("StartTime") else ():
            listed = await self.folder_sessions(folder, page)
            match = next((s for s in listed if s.get("Id") == session_id), None)
            if match or not listed:
                session["StartTime"] = (match or {}).get("StartTime")
                break
        return session

    async def transcript_srt(self, session: dict) -> str | None:
        url = (session.get("Urls") or {}).get("CaptionDownloadUrl")
        if url and url.startswith("/"):
            url = self.base_url + url
        if not url or urlparse(url).netloc != urlparse(self.base_url).netloc:
            url = (
                f"{self.base_url}/Panopto/Pages/Transcription/GenerateSRT.ashx"
                f"?id={session['Id']}&language=1"
            )  # language=1: English captions
        try:
            resp = await self._http.get(url, headers=self._headers)
        except httpx.HTTPError as exc:
            raise PanoptoError(f"Panopto could not be reached ({type(exc).__name__}).") from exc
        if resp.status_code != 200 or "-->" not in resp.text:
            return None
        return resp.text


def session_summary(s: dict) -> dict:
    urls = s.get("Urls") or {}
    folder = s.get("FolderDetails") or {}
    return {
        "id": s.get("Id"),
        "title": s.get("Name"),
        "start_utc": start_time_utc(s.get("StartTime")),
        "duration_min": round((s.get("Duration") or 0) / 60),
        "folder": folder.get("Name"),
        "url": urls.get("ViewerUrl"),
    }
