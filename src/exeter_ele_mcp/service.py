"""What each MCP tool does, written against the Moodle and Panopto clients (no MCP types here, so it is
easy to unit-test and to reuse behind a different front end).

Outputs are compact JSON-able dicts: times in Europe/London with a "days_left" hint, HTML reduced to text,
and every file carrying the URL that `read_file` accepts.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

import httpx

from . import descriptor, documents, study_guide, timetable
from .config import Settings
from .moodle import MoodleClient, MoodleError
from .panopto import PanoptoClient, PanoptoError, session_summary, srt_to_text


def _cmid_from_url(url: str | None) -> int | None:
    """Course-module id from an activity URL such as .../mod/assign/view.php?id=123."""
    qs = parse_qs(urlparse(url or "").query)
    value = (qs.get("id") or [""])[0]
    return int(value) if value.isdigit() else None


OVERDUE_LOOKBACK_DAYS = 28
RECENT_DAYS = 60  # how far back "recently due" (already handed in) work is listed
DEADLINE_EVENT_TYPES = {"due", "close", "expectcompletionon"}
IMAGE_FORMATS = {"image/png": "png", "image/jpeg": "jpeg", "image/gif": "gif", "image/webp": "webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024


class ToolError(Exception):
    """A problem to report to the assistant in plain words."""


class Service:
    def __init__(
        self,
        settings: Settings,
        moodle: MoodleClient,
        panopto: PanoptoClient | None = None,
        *,
        http: httpx.AsyncClient | None = None,
        timetable_ics_url: str | None = None,
    ):
        self.s = settings
        self.moodle = moodle
        self.panopto = panopto
        self.http = http  # for the public module descriptor and the timetable feed
        self.timetable_ics_url = timetable_ics_url
        self.tz = ZoneInfo(settings.timezone)

    def today(self):
        return datetime.now(self.tz).date()

    # --- helpers ---------------------------------------------------------------------------------

    def when(self, ts: int | None) -> dict | None:
        if not ts:
            return None
        dt = datetime.fromtimestamp(int(ts), self.tz)
        days = (int(ts) - time.time()) / 86400
        return {"local": dt.strftime("%a %d %b %Y, %H:%M"), "iso": dt.isoformat(), "days_left": round(days, 1)}

    @staticmethod
    def text(html: str | None, limit: int = 4000) -> str:
        if not html:
            return ""
        t = documents.html_to_text(html)
        return t if len(t) <= limit else t[:limit] + " [...]"

    @staticmethod
    def file_entry(f: dict) -> dict:
        return {
            "name": f.get("filename"),
            "url": f.get("fileurl"),
            "type": f.get("mimetype"),
            "size_kb": round((f.get("filesize") or 0) / 1024),
        }

    async def resolve_course(self, course: str | int) -> dict:
        """Accept a course id, a module code (ECM1414), a shortname or part of the full name."""
        courses = await self.moodle.courses()
        q = str(course).strip().lower()
        if q.isdigit():
            for c in courses:
                if c["id"] == int(q):
                    return c
        exact = [c for c in courses if (c.get("shortname") or "").lower() == q]
        if exact:
            return exact[0]
        hits = [c for c in courses if q in (c.get("shortname") or "").lower() or q in (c.get("fullname") or "").lower()]
        if len(hits) > 1:
            now = time.time()
            current = [c for c in hits if not c.get("enddate") or c["enddate"] > now]
            hits = current or hits
        if len(hits) == 1:
            return hits[0]
        if not hits:
            raise ToolError(f"No enrolled course matches '{course}'. Use list_courses to see them.")
        names = "; ".join(f"{c['shortname']} ({c['id']})" for c in hits[:10])
        raise ToolError(f"'{course}' matches several courses: {names}. Ask which one, or pass the id.")

    # --- courses ---------------------------------------------------------------------------------

    async def list_courses(self, include_past: bool = False) -> dict:
        courses = await self.moodle.courses()
        now = time.time()
        out = []
        for c in courses:
            ended = bool(c.get("enddate")) and c["enddate"] < now
            if ended and not include_past:
                continue
            out.append(
                {
                    "id": c["id"],
                    "code": c.get("shortname"),
                    "name": c.get("fullname"),
                    "progress_pct": c.get("progress"),
                    "ended": ended,
                    "url": f"{self.moodle.base_url}/course/view.php?id={c['id']}",
                }
            )
        return {"courses": out, "hidden_past_courses": len(courses) - len(out)}

    async def get_course_contents(self, course: str | int, section: str | None = None) -> dict:
        c = await self.resolve_course(course)
        sections = await self.moodle.course_contents(c["id"])
        out = []
        for sec in sections:
            if section and section.lower() not in (sec.get("name") or "").lower():
                continue
            mods = []
            for m in sec.get("modules", []):
                if not m.get("uservisible", True):
                    continue
                item: dict[str, Any] = {
                    "cmid": m.get("id"),
                    "type": m.get("modname"),
                    "name": m.get("name"),
                    "url": m.get("url"),
                }
                if m.get("description"):
                    item["description"] = self.text(m["description"], 600)
                files = [self.file_entry(f) for f in m.get("contents") or [] if f.get("type") == "file"]
                if files:
                    item["files"] = files
                for d in m.get("dates") or []:
                    item.setdefault("dates", {})[d.get("label", "date")] = self.when(d.get("timestamp"))
                mods.append(item)
            if mods or sec.get("summary"):
                out.append({"section": sec.get("name"), "summary": self.text(sec.get("summary"), 800), "items": mods})
        return {"course": c.get("fullname"), "course_id": c["id"], "sections": out}

    # --- deadlines and assignments ---------------------------------------------------------------

    async def get_deadlines(self, days_ahead: int = 30, course: str | int | None = None) -> dict:
        now = int(time.time())
        # Two sources: the action list (work still to do, overdue work included until it's done) and the
        # calendar (every dated activity, so work already handed in still shows, plus what was due recently).
        todo, calendar = await asyncio.gather(
            self.moodle.action_events(now - OVERDUE_LOOKBACK_DAYS * 86400, now + days_ahead * 86400, limit=50),
            self.moodle.calendar_events(now - RECENT_DAYS * 86400, now + days_ahead * 86400),
            return_exceptions=True,
        )
        if isinstance(todo, Exception):
            raise todo
        if isinstance(calendar, Exception):  # a service without the calendar function: to-do list only
            calendar = []
        course_id = (await self.resolve_course(course))["id"] if course else None
        shortnames = {c["id"]: c.get("shortname") for c in await self.moodle.courses()} if calendar else {}

        upcoming, recent, seen = [], [], set()
        for e in todo:
            cid = (e.get("course") or {}).get("id")
            if course_id and cid != course_id:
                continue
            seen.add((e.get("modulename"), e.get("instance")))
            action = e.get("action") or {}
            upcoming.append(
                {
                    "name": e.get("activityname") or e.get("name"),
                    "type": e.get("modulename"),
                    "course": (e.get("course") or {}).get("shortname"),
                    "due": self.when(e.get("timesort")),
                    "overdue": bool(e.get("overdue")) or (e.get("timesort") or 0) < now,
                    "to_do": action.get("name"),
                    "cmid": _cmid_from_url(e.get("url")),
                    "url": e.get("url"),
                }
            )
        for e in calendar:
            if e.get("eventtype") not in DEADLINE_EVENT_TYPES or not e.get("modulename"):
                continue
            if (e.get("modulename"), e.get("instance")) in seen or (course_id and e.get("courseid") != course_id):
                continue
            entry = {
                "name": e.get("name"),
                "type": e.get("modulename"),
                "course": shortnames.get(e.get("courseid")),
                "due": self.when(e.get("timestart")),
                "to_do": None,
                "status": "nothing left to do (handed in, or no submission needed)",
            }
            (upcoming if (e.get("timestart") or 0) >= now else recent).append(entry)
        upcoming.sort(key=lambda x: (x["due"] or {}).get("iso", ""))
        recent.sort(key=lambda x: (x["due"] or {}).get("iso", ""))
        return {
            "deadlines": upcoming,
            "recently_due": recent[-5:],
            "window_days": days_ahead,
            "note": "deadlines: work still to do (to_do set, overdue included) and upcoming work that needs nothing "
            "more. recently_due: the last few deadlines before today.",
        }

    async def _find_assignment(self, assignment: str | int, course: str | int | None) -> dict:
        course_ids = [(await self.resolve_course(course))["id"]] if course else None
        items = await self.moodle.assignments(course_ids)
        q = str(assignment).strip().lower()
        if q.isdigit():
            for a in items:
                if str(a.get("cmid")) == q or str(a.get("id")) == q:
                    return a
        hits = [a for a in items if q in (a.get("name") or "").lower()]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            raise ToolError(f"No assignment matches '{assignment}'. Try get_deadlines or name the course.")
        names = "; ".join(f"{a['name']} [{a['_course']['shortname']}] (cmid {a['cmid']})" for a in hits[:10])
        raise ToolError(f"Several assignments match: {names}. Pass the cmid.")

    async def get_assignment(
        self, assignment: str | int, course: str | int | None = None, read_brief: bool = True
    ) -> dict:
        a = await self._find_assignment(assignment, course)
        status, grades = await asyncio.gather(
            self.moodle.submission_status(a["id"]),
            self._grade_item_for(a["_course"]["id"], a["cmid"]),
            return_exceptions=True,
        )
        brief_files = [self.file_entry(f) for f in a.get("introattachments") or []]
        out: dict[str, Any] = {
            "name": a.get("name"),
            "cmid": a.get("cmid"),
            "course": a["_course"]["shortname"],
            "url": f"{self.moodle.base_url}/mod/assign/view.php?id={a['cmid']}",
            "opens": self.when(a.get("allowsubmissionsfromdate")),
            "due": self.when(a.get("duedate")),
            "cut_off": self.when(a.get("cutoffdate")),
            "max_grade": a.get("grade"),
            "brief": self.text(a.get("intro")),
            "brief_files": brief_files,
        }
        if isinstance(status, dict):
            out.update(self._submission(status))
        if isinstance(grades, dict):
            out["gradebook"] = grades
        if read_brief and brief_files:
            out["brief_file_text"] = await self._read_first(brief_files)
        return out

    def _submission(self, st: dict) -> dict:
        last = st.get("lastattempt") or {}
        sub = last.get("submission") or last.get("teamsubmission") or {}
        out: dict[str, Any] = {
            "submission": {
                "status": sub.get("status", "nosubmission"),
                "last_modified": self.when(sub.get("timemodified")),
                "grading_status": last.get("gradingstatus"),
                "extension_due": self.when(last.get("extensionduedate")),
                "files": [
                    self.file_entry(f)
                    for p in sub.get("plugins") or []
                    for fa in p.get("fileareas") or []
                    for f in fa.get("files") or []
                ],
            }
        }
        fb = st.get("feedback")
        if fb:
            comments, files = [], []
            for p in fb.get("plugins") or []:
                for ef in p.get("editorfields") or []:
                    if ef.get("text"):
                        comments.append(self.text(ef["text"], 6000))
                for fa in p.get("fileareas") or []:
                    files.extend(self.file_entry(f) for f in fa.get("files") or [])
            out["feedback"] = {
                "grade": self.text(fb.get("gradefordisplay"), 200) or (fb.get("grade") or {}).get("grade"),
                "graded_on": self.when(fb.get("gradeddate")),
                "comments": comments,
                "feedback_files": files,  # annotated PDFs, marking rubrics: pass to read_file
            }
        return out

    async def _read_first(self, files: list[dict], max_chars: int = 15_000) -> list[dict]:
        out = []
        budget = max_chars
        for f in files[:3]:
            if budget <= 0:
                break
            try:
                r = await self.read_file(f["url"], max_chars=budget)
                out.append({"file": f["name"], **r})
                budget -= len(r.get("text", ""))
            except ToolError as exc:
                out.append({"file": f["name"], "error": str(exc)})
        return out

    # --- grades ----------------------------------------------------------------------------------

    def _grade_row(self, g: dict) -> dict:
        row = {
            "item": g.get("itemname") or ("Course total" if g.get("itemtype") == "course" else g.get("itemtype")),
            "type": g.get("itemmodule") or g.get("itemtype"),
            "cmid": g.get("cmid"),
            "grade": g.get("gradeformatted") or None,
            "out_of": g.get("grademax"),
            "percentage": g.get("percentageformatted") or None,
            "weight": g.get("weightformatted") or None,
            "contribution_to_total": g.get("contributiontocoursetotal") or None,
            "letter": g.get("lettergradeformatted") or None,
            "feedback": self.text(g.get("feedback"), 1500) or None,
        }
        if g.get("gradeishidden"):
            row["grade"] = "hidden (not yet released)"
        return {k: v for k, v in row.items() if v not in (None, "", "-")}

    async def _grade_item_for(self, course_id: int, cmid: int) -> dict | None:
        for ug in await self.moodle.grade_items(course_id):
            for g in ug.get("gradeitems", []):
                if g.get("cmid") == cmid:
                    return self._grade_row(g)
        return None

    async def get_grades(self, course: str | int | None = None) -> dict:
        if course is None:
            totals = await self.moodle.course_grades()
            by_id = {c["id"]: c for c in await self.moodle.courses()}
            return {
                "course_totals": [
                    {
                        "course": (by_id.get(g["courseid"]) or {}).get("shortname", g["courseid"]),
                        "course_id": g["courseid"],
                        "grade": g.get("grade"),
                        "raw": g.get("rawgrade"),
                    }
                    for g in totals
                ]
            }
        c = await self.resolve_course(course)
        rows = [self._grade_row(g) for ug in await self.moodle.grade_items(c["id"]) for g in ug.get("gradeitems", [])]
        return {
            "course": c.get("fullname"),
            "items": rows,
            "note": "Weights come from the ELE gradebook. If an item has no weight here, the module "
            "handbook or assessment brief is the authority.",
        }

    async def get_module_assessment(self, course: str | int) -> dict:
        """How a module is assessed (each part's % of the module): Study Guide first, then older pages."""
        if not (self.s.study_guide_url or self.s.module_descriptor_url) or self.http is None:
            raise ToolError("Module information is not connected on this server.")
        code = descriptor.module_code(str(course))
        if not code:
            code = descriptor.module_code((await self.resolve_course(course)).get("shortname"))
        if not code:
            raise ToolError(f"Could not tell the module code for '{course}'. Pass it, e.g. ECM2414.")
        if self.s.study_guide_url:
            found = await study_guide.module_assessment(self.http, self.s.study_guide_url, code, self.today())
            if found:
                return found
        if not self.s.module_descriptor_url:
            raise ToolError(f"Study Guide has no assessment details for {code}.")
        try:
            return await descriptor.module_assessment(self.http, self.s.module_descriptor_url, code, self.today())
        except descriptor.DescriptorError as exc:
            raise ToolError(str(exc)) from exc

    # --- timetable (personal iCal feed) ----------------------------------------------------------

    async def _timetable(self, start: str | None, days: int) -> list[dict]:
        if not self.timetable_ics_url or self.http is None:
            raise ToolError("The student's timetable is not connected on this server.")
        try:
            first, last = timetable.window(start, days, self.today())
            return await timetable.events(self.http, self.timetable_ics_url, first, last, self.tz)
        except timetable.TimetableError as exc:
            raise ToolError(str(exc)) from exc

    async def get_timetable(self, start_date: str | None = None, days: int = 7, event_type: str | None = None) -> dict:
        events = await self._timetable(start_date, days)
        if event_type:
            events = [e for e in events if (e["type"] or "").lower() == event_type.lower()]
        return {"days": days, "timezone": self.s.timezone, "events": events}

    async def get_exams(self) -> dict:
        exams = [e for e in await self._timetable(None, 270) if (e["type"] or "").lower() == "exam"]
        return {
            "exams": exams,
            "note": "From the student's timetable feed. Rooms and times can change: "
            "check the timetable before the day.",
        }

    # --- quizzes, announcements, pages, search ---------------------------------------------------

    async def get_quiz_results(self, course: str | int) -> dict:
        c = await self.resolve_course(course)
        quizzes = await self.moodle.quizzes([c["id"]])
        attempts = await asyncio.gather(*(self.moodle.quiz_attempts(q["id"]) for q in quizzes), return_exceptions=True)
        out = []
        for q, atts in zip(quizzes, attempts, strict=True):
            out.append(
                {
                    "quiz": q.get("name"),
                    "cmid": q.get("coursemodule"),
                    "closes": self.when(q.get("timeclose")),
                    "max_grade": q.get("grade"),
                    "attempts": []
                    if isinstance(atts, Exception)
                    else [
                        {
                            "attempt": t.get("attempt"),
                            "state": t.get("state"),
                            "finished": self.when(t.get("timefinish")),
                            "marks": t.get("sumgrades"),
                        }
                        for t in atts
                    ],
                }
            )
        return {"course": c.get("fullname"), "quizzes": out}

    async def get_announcements(self, course: str | int | None = None, limit: int = 5) -> dict:
        course_ids = (
            [(await self.resolve_course(course))["id"]]
            if course
            else [c["id"] for c in (await self.list_courses())["courses"]]
        )
        forums = [f for f in await self.moodle.forums(course_ids) if f.get("type") == "news"]
        discussions = await asyncio.gather(
            *(self.moodle.forum_discussions(f["id"], limit) for f in forums), return_exceptions=True
        )
        out = []
        for f, ds in zip(forums, discussions, strict=True):
            if isinstance(ds, Exception):
                continue
            for d in ds:
                out.append(
                    {
                        "course_id": f.get("course"),
                        "subject": d.get("subject") or d.get("name"),
                        "posted": self.when(d.get("created") or d.get("timemodified")),
                        "author": d.get("userfullname"),
                        "message": self.text(d.get("message"), 2000),
                        "attachments": [self.file_entry(a) for a in d.get("attachments") or []],
                    }
                )
        out.sort(key=lambda x: (x["posted"] or {}).get("iso", ""), reverse=True)
        return {"announcements": out[:limit]}

    async def search_materials(self, query: str, course: str | int | None = None) -> dict:
        course_ids = [(await self.resolve_course(course))["id"]] if course else None
        try:  # Moodle Global Search indexes file contents too, when the site has it enabled.
            res = await self.moodle.global_search(query, course_ids)
            hits = [
                {
                    "title": self.text(r.get("title"), 200),
                    "course": r.get("coursefullname"),
                    "snippet": self.text(r.get("content"), 400),
                    "url": r.get("docurl") or r.get("contexturl"),
                    "type": r.get("componentname"),
                }
                for r in res.get("results", [])
            ]
            return {"engine": "moodle_global_search", "results": hits}
        except MoodleError:
            pass
        # Fallback: match names and descriptions across the student's course pages.
        ids = course_ids or [c["id"] for c in (await self.list_courses())["courses"]]
        terms = [t for t in query.lower().split() if len(t) > 2] or [query.lower()]
        contents = await asyncio.gather(*(self.get_course_contents(i) for i in ids), return_exceptions=True)
        hits = []
        for cc in contents:
            if isinstance(cc, Exception):
                continue
            for sec in cc["sections"]:
                for item in sec["items"]:
                    hay = " ".join(
                        [
                            item.get("name") or "",
                            item.get("description") or "",
                            sec["section"] or "",
                            *[f["name"] or "" for f in item.get("files", [])],
                        ]
                    ).lower()
                    score = sum(t in hay for t in terms)
                    if score:
                        hits.append((score, {"course": cc["course"], "section": sec["section"], **item}))
        hits.sort(key=lambda h: -h[0])
        return {
            "engine": "title_match",
            "note": "Matched on titles and descriptions only. Use read_file on a result to read it.",
            "results": [h[1] for h in hits[:25]],
        }

    # --- files -----------------------------------------------------------------------------------

    async def read_file(self, url: str, start: int = 1, max_chars: int | None = None) -> dict:
        max_chars = min(max_chars or self.s.max_chars, self.s.max_chars)
        try:
            data, ctype = await self.moodle.download(url, max_bytes=self.s.max_file_bytes)
        except MoodleError as exc:
            raise ToolError(str(exc)) from exc
        filename = url.split("?")[0].rsplit("/", 1)[-1]
        image = IMAGE_FORMATS.get((ctype or "").split(";")[0].strip().lower())
        if image:  # rubrics, diagrams and screenshots: the assistant looks at the picture itself
            if len(data) > MAX_IMAGE_BYTES:
                raise ToolError(f"{filename} is an image over {MAX_IMAGE_BYTES // 1_048_576} MB.")
            return {"file": filename, "url": url, "kind": "image", "image": data, "image_format": image}
        try:
            doc = await asyncio.to_thread(documents.extract, data, filename=filename, mimetype=ctype)
        except documents.UnsupportedDocument as exc:
            raise ToolError(str(exc)) from exc
        except Exception as exc:  # corrupt or unusual file
            raise ToolError(f"Could not read {filename}: {type(exc).__name__}") from exc
        return {"file": filename, "url": url, **doc.render(start=max(1, start), max_chars=max_chars)}

    # --- Panopto ---------------------------------------------------------------------------------

    def _need_panopto(self) -> PanoptoClient:
        if self.panopto is None:
            raise ToolError("Lecture recordings are not connected on this server.")
        return self.panopto

    async def list_lectures(self, course: str | int | None = None, query: str | None = None, limit: int = 20) -> dict:
        p = self._need_panopto()
        try:
            if course:
                c = await self.resolve_course(course)
                # Panopto folders created by the Moodle integration are named after the module, and ELE
                # shortnames look like ECM1414_A_2_202526: search by the module code part.
                code = (c.get("shortname") or "").split("_")[0] or c.get("fullname")
                folders = await p.search_folders(code)
                sessions = []
                for f in folders[:3]:
                    sessions += await p.folder_sessions(f["Id"])
                if query:
                    sessions = [s for s in sessions if query.lower() in (s.get("Name") or "").lower()]
            else:
                sessions = await p.search_sessions(query or "")
        except PanoptoError as exc:
            raise ToolError(str(exc)) from exc
        out = [session_summary(s) for s in sessions]
        out.sort(key=lambda s: s.get("start_utc") or "", reverse=True)
        return {"lectures": out[:limit]}

    async def get_lecture_transcript(self, lecture_id: str, start: int = 1) -> dict:
        p = self._need_panopto()
        try:
            session = await p.session(lecture_id)
            srt = await p.transcript_srt(session)
        except PanoptoError as exc:
            raise ToolError(str(exc)) from exc
        if not srt:
            return {**session_summary(session), "transcript": None, "note": "This recording has no captions available."}
        doc = documents.paged_text(documents.TEXT, srt_to_text(srt))
        return {**session_summary(session), **doc.render(start=start, max_chars=self.s.max_chars)}
