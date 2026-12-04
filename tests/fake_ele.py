"""A fake ELE + Panopto behind httpx.MockTransport, so tests exercise the real HTTP client code."""

from __future__ import annotations

import io
import json
import time
from urllib.parse import parse_qs

import httpx

BASE = "https://ele.example.ac.uk"
PANOPTO = "https://panopto.example.ac.uk"
TOKEN = "student-token"
NOW = int(time.time())
DAY = 86400


def make_pdf(pages: list[str]) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    for text in pages:
        doc.new_page().insert_text((72, 72), text)
    data = doc.tobytes()
    doc.close()
    return data


def make_pptx() -> bytes:
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "Big-O notation"
    s.placeholders[1].text_frame.text = "O(n log n) for merge sort"
    s.notes_slide.notes_text_frame.text = "Mention the master theorem"
    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    s2.shapes.title.text = "Comparison"
    table = s2.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
    table.cell(0, 0).text, table.cell(0, 1).text = "Algorithm", "Worst case"
    table.cell(1, 0).text, table.cell(1, 1).text = "Quicksort", "O(n^2)"
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def make_docx() -> bytes:
    import docx

    d = docx.Document()
    d.add_heading("Coursework 1", 1)
    d.add_paragraph("Implement a priority queue.")
    t = d.add_table(rows=1, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Criterion", "Marks"
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


FILES = {
    "/webservice/pluginfile.php/1/mod_assign/introattachment/0/brief.pdf": (
        make_pdf(["Coursework 1 brief", "Submit a 2000 word report. Worth 40% of the module."]),
        "application/pdf",
    ),
    "/webservice/pluginfile.php/2/mod_resource/content/1/week1.pptx": (
        make_pptx(),
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ),
    "/webservice/pluginfile.php/3/mod_resource/content/1/spec.docx": (
        make_docx(),
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ),
    "/webservice/pluginfile.php/5/mod_resource/content/1/notes.html": (
        b"<html><body><h1>Revision notes</h1><p>Heaps are <b>complete</b> binary trees.</p></body></html>",
        "text/html",
    ),
    "/webservice/pluginfile.php/6/mod_resource/content/1/locked.pdf": (
        b'{"error":"Access denied","errorcode":"accessexception"}',
        "application/json",
    ),
    "/webservice/pluginfile.php/4/assignfeedback_editpdf/download/0/feedback.pdf": (
        make_pdf(["Good structure. Expand the evaluation."]),
        "application/pdf",
    ),
}

COURSES = [
    {
        "id": 10,
        "shortname": "ECM1414_A_2_202526",
        "fullname": "Data Structures and Algorithms",
        "progress": 40,
        "enddate": NOW + 90 * DAY,
    },
    {
        "id": 11,
        "shortname": "ECM1400_A_1_202425",
        "fullname": "Programming",
        "progress": 100,
        "enddate": NOW - 200 * DAY,
    },
    {
        "id": 12,
        "shortname": "ECM1415_A_2_202526",
        "fullname": "Discrete Mathematics",
        "progress": 10,
        "enddate": NOW + 90 * DAY,
    },
]

ASSIGN = {
    "id": 501,
    "cmid": 9001,
    "name": "Coursework 1: Priority queues",
    "duedate": NOW + 8 * DAY,
    "cutoffdate": NOW + 10 * DAY,
    "allowsubmissionsfromdate": NOW - 20 * DAY,
    "grade": 100,
    "intro": "<p>Read the <b>brief</b>.</p>",
    "introattachments": [
        {
            "filename": "brief.pdf",
            "mimetype": "application/pdf",
            "filesize": 2048,
            "fileurl": BASE + "/webservice/pluginfile.php/1/mod_assign/introattachment/0/brief.pdf",
        }
    ],
}


def ws(function: str, params: dict) -> object:
    if function == "core_webservice_get_site_info":
        return {"userid": 77, "fullname": "Test Student"}
    if function == "core_enrol_get_users_courses":
        assert params["userid"] == ["77"]
        return COURSES
    if function == "core_course_get_contents":
        return [
            {
                "name": "Week 1",
                "summary": "<p>Intro week</p>",
                "modules": [
                    {
                        "id": 9100,
                        "modname": "resource",
                        "name": "Lecture 1 slides",
                        "url": BASE + "/mod/resource/view.php?id=9100",
                        "contents": [
                            {
                                "type": "file",
                                "filename": "week1.pptx",
                                "filesize": 30000,
                                "mimetype": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                                "fileurl": BASE + "/webservice/pluginfile.php/2/mod_resource/content/1/week1.pptx",
                            }
                        ],
                    },
                    {
                        "id": 9001,
                        "modname": "assign",
                        "name": "Coursework 1: Priority queues",
                        "url": BASE + "/mod/assign/view.php?id=9001",
                        "dates": [{"label": "Due:", "timestamp": NOW + 8 * DAY}],
                    },
                ],
            }
        ]
    if function == "core_calendar_get_action_events_by_timesort":
        since = int(params["timesortfrom"][0])
        return {
            "events": [
                e
                for e in [
                    {
                        "name": "Lab 4 is due",
                        "activityname": "Lab 4",
                        "modulename": "assign",
                        "course": {"id": 10, "shortname": "ECM1414_A_2_202526"},
                        "timesort": NOW - 5 * DAY,
                        "overdue": True,
                        "url": BASE + "/mod/assign/view.php?id=9004",
                        "action": {"name": "Add submission"},
                    },
                    {
                        "name": "Coursework 1 is due",
                        "activityname": "Coursework 1: Priority queues",
                        "modulename": "assign",
                        "course": {"id": 10, "shortname": "ECM1414_A_2_202526"},
                        "timesort": NOW + 8 * DAY,
                        "url": BASE + "/mod/assign/view.php?id=9001",
                        "action": {"name": "Add submission"},
                    },
                    {
                        "name": "Quiz 2 closes",
                        "activityname": "Quiz 2",
                        "modulename": "quiz",
                        "course": {"id": 11, "shortname": "ECM1400_A_1_202425"},
                        "timesort": NOW + 2 * DAY,
                        "url": BASE + "/mod/quiz/view.php?id=9500",
                        "action": {"name": "Attempt quiz"},
                    },
                ]
                if e["timesort"] >= since
            ]
        }
    if function == "mod_assign_get_assignments":
        return {"courses": [{"id": 10, "shortname": "ECM1414_A_2_202526", "fullname": "DSA", "assignments": [ASSIGN]}]}
    if function == "mod_assign_get_submission_status":
        return {
            "lastattempt": {
                "submission": {"status": "submitted", "timemodified": NOW - DAY, "plugins": []},
                "gradingstatus": "graded",
            },
            "feedback": {
                "gradefordisplay": "<b>68.00</b> / 100.00",
                "gradeddate": NOW - 3600,
                "plugins": [
                    {"type": "comments", "editorfields": [{"text": "<p>Solid work.</p>"}]},
                    {
                        "type": "editpdf",
                        "fileareas": [
                            {
                                "files": [
                                    {
                                        "filename": "feedback.pdf",
                                        "mimetype": "application/pdf",
                                        "filesize": 900,
                                        "fileurl": BASE
                                        + "/webservice/pluginfile.php/4/assignfeedback_editpdf/download/0/feedback.pdf",
                                    }
                                ]
                            }
                        ],
                    },
                ],
            },
        }
    if function == "gradereport_user_get_grade_items":
        return {
            "usergrades": [
                {
                    "gradeitems": [
                        {
                            "itemname": "Coursework 1: Priority queues",
                            "itemtype": "mod",
                            "itemmodule": "assign",
                            "cmid": 9001,
                            "gradeformatted": "68.00",
                            "grademax": 100,
                            "percentageformatted": "68.00 %",
                            "weightformatted": "40.00 %",
                            "contributiontocoursetotal": "27.20 %",
                            "feedback": "<p>Solid work.</p>",
                        },
                        {
                            "itemname": "Exam",
                            "itemtype": "mod",
                            "itemmodule": "quiz",
                            "cmid": 9600,
                            "gradeformatted": "-",
                            "grademax": 100,
                            "weightformatted": "60.00 %",
                            "gradeishidden": True,
                        },
                        {"itemname": None, "itemtype": "course", "gradeformatted": "27.20", "grademax": 100},
                    ]
                }
            ]
        }
    if function == "gradereport_overview_get_course_grades":
        return {"grades": [{"courseid": 10, "grade": "27.20", "rawgrade": "27.2"}]}
    if function == "core_search_get_results":
        return {"exception": "moodle_exception", "errorcode": "disabled", "message": "Global search is disabled"}
    if function == "mod_forum_get_forums_by_courses":
        return [{"id": 3, "course": 10, "type": "news", "name": "Announcements"}]
    if function == "mod_forum_get_forum_discussions":
        return {
            "discussions": [
                {
                    "subject": "Room change",
                    "message": "<p>Now in Harrison 101</p>",
                    "created": NOW - DAY,
                    "userfullname": "Dr Lecturer",
                }
            ]
        }
    return {"exception": "moodle_exception", "errorcode": "accessexception", "message": "no"}


def handler(request: httpx.Request) -> httpx.Response:
    url = request.url
    if url.host == "ele.example.ac.uk" and url.path == "/webservice/rest/server.php":
        form = parse_qs(request.content.decode())
        if form.get("wstoken") != [TOKEN]:
            return httpx.Response(200, json={"exception": "x", "errorcode": "invalidtoken", "message": "bad"})
        return httpx.Response(200, content=json.dumps(ws(form["wsfunction"][0], form)))
    if url.host == "ele.example.ac.uk" and url.path in FILES:
        if url.params.get("token") != TOKEN:
            return httpx.Response(403)
        data, ctype = FILES[url.path]
        return httpx.Response(200, content=data, headers={"content-type": ctype})
    if url.host == "panopto.example.ac.uk":
        if url.path == "/Panopto/api/v1/folders/search":
            return httpx.Response(200, json={"Results": [{"Id": "f1", "Name": "ECM1414 DSA"}]})
        if url.path == "/Panopto/api/v1/folders/f1/sessions":
            return httpx.Response(
                200,
                json={
                    "Results": [
                        {
                            "Id": "s1",
                            "Name": "Lecture 3: Heaps",
                            "StartTime": "2026-10-14T09:30:00Z",
                            "Duration": 2950,
                            "Urls": {"ViewerUrl": PANOPTO + "/v?id=s1", "CaptionDownloadUrl": "/Panopto/caps/s1.srt"},
                        }
                    ]
                },
            )
        if url.path == "/Panopto/api/v1/sessions/s1":
            return httpx.Response(
                200,
                json={
                    "Id": "s1",
                    "Name": "Lecture 3: Heaps",
                    "StartTime": "2026-10-14T09:30:00Z",
                    "Urls": {"CaptionDownloadUrl": "/Panopto/caps/s1.srt"},
                },
            )
        if url.path == "/Panopto/caps/s1.srt":
            return httpx.Response(
                200,
                text="1\n00:00:01,000 --> 00:00:04,000\nToday: binary heaps.\n\n"
                "2\n00:01:05,000 --> 00:01:09,000\nSift down is O(log n).\n",
            )
    return httpx.Response(404)


transport = httpx.MockTransport(handler)
