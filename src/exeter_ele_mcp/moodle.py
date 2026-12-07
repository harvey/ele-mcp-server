"""Thin async client for Moodle's official Web Services REST API (ELE is Moodle 4.x).

Every call is made with the *student's own* token, so Moodle's normal capability checks decide what is
visible: a student only ever sees their own grades, their own submissions and the courses they are
enrolled on. This module never uses an admin or service-account token.

Only read functions are called. The full list is `REQUIRED_FUNCTIONS`, which is what an administrator
adds to a dedicated external service (see PROPOSAL.md).
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import httpx

# Every Moodle web-service function this server uses. All are read-only.
REQUIRED_FUNCTIONS: tuple[str, ...] = (
    "core_webservice_get_site_info",
    "core_enrol_get_users_courses",
    "core_course_get_contents",
    "core_calendar_get_action_events_by_timesort",
    "core_calendar_get_calendar_events",
    "mod_assign_get_assignments",
    "mod_assign_get_submission_status",
    "gradereport_user_get_grade_items",
    "gradereport_overview_get_course_grades",
    "mod_quiz_get_quizzes_by_courses",
    "mod_quiz_get_user_attempts",
    "mod_forum_get_forums_by_courses",
    "mod_forum_get_forum_discussions",
    "core_search_get_results",
)


class MoodleError(Exception):
    """A web-service call failed; the message is safe to show to the model."""

    def __init__(self, message: str, *, errorcode: str | None = None):
        super().__init__(message)
        self.errorcode = errorcode


def flatten_params(params: dict[str, Any], prefix: str = "") -> dict[str, str]:
    """Encode nested params the way Moodle's REST protocol expects: courseids[0]=5, options[0][name]=x."""
    flat: dict[str, str] = {}
    for key, value in params.items():
        name = f"{prefix}[{key}]" if prefix else str(key)
        if isinstance(value, dict):
            flat.update(flatten_params(value, name))
        elif isinstance(value, (list, tuple)):
            flat.update(flatten_params(dict(enumerate(value)), name))
        elif isinstance(value, bool):
            flat[name] = "1" if value else "0"
        elif value is not None:
            flat[name] = str(value)
    return flat


class MoodleClient:
    def __init__(self, base_url: str, token: str, *, http: httpx.AsyncClient | None = None, timeout: float = 30.0):
        self.base_url = base_url.rstrip("/")
        self._token = token
        self._http = http or httpx.AsyncClient(timeout=timeout, follow_redirects=True)
        self._site_info: dict | None = None

    async def aclose(self) -> None:
        await self._http.aclose()

    # --- transport -------------------------------------------------------------------------------

    async def call(self, function: str, **params: Any) -> Any:
        data = {
            "wstoken": self._token,
            "wsfunction": function,
            "moodlewsrestformat": "json",
            **flatten_params(params),
        }
        try:
            resp = await self._http.post(f"{self.base_url}/webservice/rest/server.php", data=data)
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise MoodleError(f"ELE could not be reached ({type(exc).__name__}).") from exc
        try:
            body = resp.json()
        except ValueError as exc:
            raise MoodleError("ELE returned a non-JSON response.") from exc
        if isinstance(body, dict) and "exception" in body:
            code = body.get("errorcode")
            if code in ("invalidtoken", "accessexception"):
                raise MoodleError("Your ELE session has expired or lacks access; sign in again.", errorcode=code)
            raise MoodleError(f"ELE refused {function}: {body.get('message', code)}", errorcode=code)
        return body

    def is_moodle_file_url(self, url: str) -> bool:
        """True only for files served by this Moodle site, so read_file can never be pointed elsewhere."""
        try:
            u, base = urlparse(url), urlparse(self.base_url)
        except ValueError:
            return False
        return (
            u.scheme == "https"
            and u.netloc == base.netloc
            and ("/pluginfile.php/" in u.path or "/webservice/pluginfile.php/" in u.path)
        )

    async def download(self, url: str, *, max_bytes: int) -> tuple[bytes, str | None]:
        """Download a pluginfile URL with the student's token. Returns (bytes, content-type)."""
        if not self.is_moodle_file_url(url):
            raise MoodleError("Only files hosted on ELE can be read.")
        # Token holders fetch files from /webservice/pluginfile.php; the plain path needs a browser session.
        if "/webservice/pluginfile.php/" not in url:
            url = url.replace("/pluginfile.php/", "/webservice/pluginfile.php/", 1)
        async with self._http.stream("GET", url, params={"token": self._token}) as resp:
            if resp.status_code != 200:
                raise MoodleError(f"ELE returned HTTP {resp.status_code} for that file.")
            declared = int(resp.headers.get("content-length") or 0)
            if declared > max_bytes:
                raise MoodleError(f"File is {declared // 1_048_576} MB; the limit is {max_bytes // 1_048_576} MB.")
            chunks, size = [], 0
            async for chunk in resp.aiter_bytes():
                size += len(chunk)
                if size > max_bytes:
                    raise MoodleError(f"File is larger than the {max_bytes // 1_048_576} MB limit.")
                chunks.append(chunk)
            data, ctype = b"".join(chunks), resp.headers.get("content-type")
            if ctype and ctype.startswith("application/json") and b'"errorcode"' in data[:2000]:
                # Moodle reports token/access problems on file downloads as a JSON error body.
                raise MoodleError("ELE did not return the file (no access or session expired).")
            return data, ctype

    # --- reads -----------------------------------------------------------------------------------

    async def site_info(self) -> dict:
        if self._site_info is None:
            self._site_info = await self.call("core_webservice_get_site_info")
        return self._site_info

    async def user_id(self) -> int:
        return int((await self.site_info())["userid"])

    async def courses(self) -> list[dict]:
        return await self.call("core_enrol_get_users_courses", userid=await self.user_id())

    async def course_contents(self, course_id: int) -> list[dict]:
        return await self.call("core_course_get_contents", courseid=course_id)

    async def action_events(self, time_from: int, time_to: int | None, limit: int = 50) -> list[dict]:
        params: dict[str, Any] = {"timesortfrom": time_from, "limitnum": limit}
        if time_to:
            params["timesortto"] = time_to
        body = await self.call("core_calendar_get_action_events_by_timesort", **params)
        return body.get("events", [])

    async def calendar_events(self, time_from: int, time_to: int) -> list[dict]:
        """Every dated event in the student's courses in a window, including work already handed in (the
        action-events list drops anything that's done)."""
        body = await self.call(
            "core_calendar_get_calendar_events",
            options={"userevents": 0, "siteevents": 0, "timestart": time_from, "timeend": time_to},
        )
        return body.get("events", [])

    async def assignments(self, course_ids: list[int] | None = None) -> list[dict]:
        params = {"courseids": course_ids} if course_ids else {}
        body = await self.call("mod_assign_get_assignments", **params)
        out = []
        for course in body.get("courses", []):
            for a in course.get("assignments", []):
                out.append(
                    {
                        **a,
                        "_course": {
                            "id": course.get("id"),
                            "shortname": course.get("shortname"),
                            "fullname": course.get("fullname"),
                        },
                    }
                )
        return out

    async def submission_status(self, assign_id: int) -> dict:
        return await self.call("mod_assign_get_submission_status", assignid=assign_id)

    async def grade_items(self, course_id: int) -> list[dict]:
        body = await self.call("gradereport_user_get_grade_items", courseid=course_id, userid=await self.user_id())
        return body.get("usergrades", [])

    async def course_grades(self) -> list[dict]:
        body = await self.call("gradereport_overview_get_course_grades")
        return body.get("grades", [])

    async def quizzes(self, course_ids: list[int]) -> list[dict]:
        body = await self.call("mod_quiz_get_quizzes_by_courses", courseids=course_ids)
        return body.get("quizzes", [])

    async def quiz_attempts(self, quiz_id: int) -> list[dict]:
        body = await self.call("mod_quiz_get_user_attempts", quizid=quiz_id, status="all")
        return body.get("attempts", [])

    async def forums(self, course_ids: list[int]) -> list[dict]:
        return await self.call("mod_forum_get_forums_by_courses", courseids=course_ids)

    async def forum_discussions(self, forum_id: int, per_page: int = 10) -> list[dict]:
        body = await self.call(
            "mod_forum_get_forum_discussions", forumid=forum_id, sortorder=1, page=0, perpage=per_page
        )  # 1 = newest first
        return body.get("discussions", [])

    async def global_search(self, query: str, course_ids: list[int] | None = None, page: int = 0) -> dict:
        """Moodle's own Global Search. Needs Global Search enabled on the site (Solr/Elastic engine)."""
        filters: dict[str, Any] = {}
        if course_ids:
            filters["courseids"] = course_ids
        return await self.call("core_search_get_results", query=query, filters=filters, page=page)
