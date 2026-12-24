import dataclasses
import json

import pytest
from fake_ele import BASE, DESCRIPTOR, PANOPTO, STUDY_GUIDE, TIMETABLE, TOKEN, transport

from exeter_ele_mcp.config import Settings
from exeter_ele_mcp.moodle import flatten_params
from exeter_ele_mcp.panopto import start_time_utc
from exeter_ele_mcp.server import build_server

SETTINGS = Settings(
    ele_base_url=BASE,
    ele_token=TOKEN,
    panopto_base_url=PANOPTO,
    panopto_token="p-token",
    timezone="Europe/London",
    max_file_bytes=10 * 1024 * 1024,
    max_chars=20000,
    timetable_ics_url=TIMETABLE,
    module_descriptor_url=DESCRIPTOR,
    study_guide_url=STUDY_GUIDE,
)


@pytest.fixture
def server():
    return build_server(SETTINGS, transport=transport)


async def call(server, name, **args) -> dict:
    result = await server.call_tool(name, args)
    text = result.content[0].text if result.content else ""
    if result.is_error:
        raise RuntimeError(text)
    if result.structured_content:
        return result.structured_content.get("result", result.structured_content)
    return json.loads(text)


def test_flatten_params():
    assert flatten_params({"courseids": [5, 6], "options": {"x": True}, "skip": None}) == {
        "courseids[0]": "5",
        "courseids[1]": "6",
        "options[x]": "1",
    }


def test_panopto_start_time_is_uk_wall_clock():
    # BST: 09:30 local is 08:30 UTC
    assert start_time_utc("2026-10-14T09:30:00Z") == "2026-10-14T08:30:00Z"
    # GMT: unchanged
    assert start_time_utc("2026-12-01T09:30:00Z") == "2026-12-01T09:30:00Z"
    # A real offset is trusted
    assert start_time_utc("2026-10-14T09:30:00+01:00") == "2026-10-14T08:30:00Z"


async def test_all_tools_listed_and_read_only(server):
    tools = await server.list_tools()
    names = {t.name for t in tools}
    assert names == {
        "list_courses",
        "get_course_contents",
        "get_deadlines",
        "get_assignment",
        "get_grades",
        "get_module_assessment",
        "get_quiz_results",
        "get_announcements",
        "search_materials",
        "read_file",
        "get_exams",
        "get_timetable",
        "list_lectures",
        "get_lecture_transcript",
    }
    assert all(t.annotations.read_only_hint for t in tools)


async def test_list_courses_hides_past(server):
    out = await call(server, "list_courses")
    assert [c["code"] for c in out["courses"]] == ["ECM1414_A_2_202526", "ECM1415_A_2_202526"]
    assert out["hidden_past_courses"] == 1


async def test_deadlines_soonest_first_and_course_filter(server):
    out = await call(server, "get_deadlines")
    assert [d["name"] for d in out["deadlines"]] == [
        "Lab 4",
        "Quiz 2",
        "Essay plan is due",
        "Coursework 1: Priority queues",
    ]
    assert out["deadlines"][0]["overdue"] is True  # five days late: still listed
    assert out["deadlines"][3]["cmid"] == 9001  # listed once, though both the to-do list and calendar have it
    handed_in = out["deadlines"][2]
    assert handed_in["to_do"] is None and handed_in["course"] == "ECM1414_A_2_202526"
    assert [d["name"] for d in out["recently_due"]] == ["Lab 2 is due"]
    out = await call(server, "get_deadlines", course="ECM1415")
    assert out["deadlines"] == [] and out["recently_due"] == []


async def test_assignment_brief_grade_weight_and_feedback(server):
    out = await call(server, "get_assignment", assignment="coursework 1")
    assert out["due"]["days_left"] == pytest.approx(8, abs=0.1)
    assert "Worth 40% of the module" in out["brief_file_text"][0]["text"]
    assert out["submission"]["status"] == "submitted"
    assert out["feedback"]["grade"] == "68.00 / 100.00"
    assert out["feedback"]["comments"] == ["Solid work."]
    assert out["feedback"]["feedback_files"][0]["name"] == "feedback.pdf"
    assert out["gradebook"]["weight"] == "40.00 %"
    assert out["gradebook"]["contribution_to_total"] == "27.20 %"


async def test_grades_with_weights_and_hidden_items(server):
    out = await call(server, "get_grades", course="ECM1414")
    exam = next(i for i in out["items"] if i["item"] == "Exam")
    assert exam["grade"] == "hidden (not yet released)" and exam["weight"] == "60.00 %"
    out = await call(server, "get_grades")
    assert out["course_totals"][0]["course"] == "ECM1414_A_2_202526"


async def test_read_powerpoint_with_notes_and_tables(server):
    contents = await call(server, "get_course_contents", course="ECM1414")
    url = contents["sections"][0]["items"][0]["files"][0]["url"]
    out = await call(server, "read_file", url=url)
    assert out["slides_total"] == 2
    assert "# Big-O notation" in out["text"] and "[Speaker notes] Mention the master theorem" in out["text"]
    assert "Quicksort | O(n^2)" in out["text"]


async def test_read_docx_and_feedback_pdf(server):
    out = await call(server, "read_file", url=BASE + "/pluginfile.php/3/mod_resource/content/1/spec.docx")
    assert "# Coursework 1" in out["text"] and "Criterion | Marks" in out["text"]
    out = await call(
        server, "read_file", url=BASE + "/webservice/pluginfile.php/4/assignfeedback_editpdf/download/0/feedback.pdf"
    )
    assert "Expand the evaluation" in out["text"]


async def test_read_file_paging():
    small = dataclasses.replace(SETTINGS, max_chars=60)
    server = build_server(small, transport=transport)
    out = await call(
        server, "read_file", url=BASE + "/webservice/pluginfile.php/1/mod_assign/introattachment/0/brief.pdf"
    )
    assert out["showing"] == "pages 1-1" and out["continue_with_start"] == 2
    out = await call(
        server, "read_file", start=2, url=BASE + "/webservice/pluginfile.php/1/mod_assign/introattachment/0/brief.pdf"
    )
    assert "2000 word report" in out["text"]


async def test_read_html_file_and_access_error(server):
    out = await call(server, "read_file", url=BASE + "/pluginfile.php/5/mod_resource/content/1/notes.html")
    assert "Heaps are complete binary trees." in out["text"]
    with pytest.raises(Exception, match="no access or session expired"):
        await call(server, "read_file", url=BASE + "/pluginfile.php/6/mod_resource/content/1/locked.pdf")


async def test_read_file_refuses_other_hosts(server):
    with pytest.raises(Exception, match="Only files hosted on ELE"):
        await call(server, "read_file", url="https://evil.example.com/pluginfile.php/1/x.pdf")


async def test_search_falls_back_when_global_search_off(server):
    out = await call(server, "search_materials", query="lecture slides")
    assert out["engine"] == "title_match"
    assert out["results"][0]["name"] == "Lecture 1 slides"


async def test_announcements(server):
    out = await call(server, "get_announcements", course="ECM1414")
    assert out["announcements"][0]["message"] == "Now in Harrison 101"


async def test_lectures_and_transcript(server):
    out = await call(server, "list_lectures", course="ECM1414")
    assert out["lectures"][0]["title"] == "Lecture 3: Heaps"
    assert out["lectures"][0]["start_utc"] == "2026-10-14T08:30:00Z"
    out = await call(server, "get_lecture_transcript", lecture_id="s1")
    assert out["start_utc"] == "2026-10-14T08:30:00Z"
    assert "[00:01] Today: binary heaps." in out["text"]
    assert "[01:05] Sift down is O(log n)." in out["text"]


async def test_bad_token_is_a_clear_error():
    bad = dataclasses.replace(SETTINGS, ele_token="wrong")
    server = build_server(bad, transport=transport)
    with pytest.raises(Exception, match="expired or lacks access"):
        await call(server, "list_courses")


async def test_course_matching(server):
    # ECM140 matches only a finished module: still found
    assert (await call(server, "get_grades", course="ECM1400"))["course"] == "Programming"
    # ECM141 matches two current modules: the assistant is asked to choose
    with pytest.raises(Exception, match="several courses"):
        await call(server, "get_grades", course="ECM141")


async def test_tokens_never_logged(server, caplog):
    import logging

    caplog.set_level(logging.DEBUG)
    await call(server, "read_file", url=BASE + "/webservice/pluginfile.php/3/mod_resource/content/1/spec.docx")
    assert TOKEN not in caplog.text


async def test_module_assessment_from_study_guide(server):
    out = await call(server, "get_module_assessment", course="ECM2433")
    assert out["current_year"] is True and out["title"] == "ECM2433 | The C Family"
    assert out["split"] == {"Coursework": 42.5, "Exam": 57.5}  # practice work doesn't count
    assert out["assessments"] == [
        {"assessment": "Coursework: Portfolio", "percent_of_module": 30, "size": "30 hours"},
        {"assessment": "Coursework", "percent_of_module": 12.5, "size": None},
        {"assessment": "Exam", "percent_of_module": 57.5, "size": "1 hour 30 minutes"},
    ]
    # an answer it can't read is "not there": the older module pages are tried next
    with pytest.raises(Exception, match="No published module descriptor"):
        await call(server, "get_module_assessment", course="ECM2414")


async def test_module_assessment_falls_back_to_last_published_year(server):
    out = await call(server, "get_module_assessment", course="ECM1414")
    assert out["module"] == "ECM1414" and out["current_year"] is False
    assert out["split"] == {"Coursework": 40, "Written Exams": 60, "Practical Exams": 0}
    assert out["assessments"][1] == {
        "assessment": "Coursework 1: Priority queues",
        "percent_of_module": 40,
        "size": "2000 words",
    }
    # a course name works too: its module code comes from the shortname
    out = await call(server, "get_module_assessment", course="Data Structures")
    assert out["module"] == "ECM1414"
    with pytest.raises(Exception, match="No published module descriptor"):
        await call(server, "get_module_assessment", course="ECM1415")


async def test_exams_and_timetable(server):
    out = await call(server, "get_exams")
    assert [(e["title"], e["module"], e["location"]) for e in out["exams"]] == [
        ("Data Structures and Algorithms", "ECM1414", "Sports Hall")
    ]
    out = await call(server, "get_timetable", days=3)
    assert [e["type"] for e in out["events"]] == ["Lecture"]
    assert out["events"][0]["start"]["iso"].endswith(("+00:00", "+01:00"))  # UK time


async def test_timetable_not_connected():
    server = build_server(dataclasses.replace(SETTINGS, timetable_ics_url=None), transport=transport)
    with pytest.raises(Exception, match="timetable is not connected"):
        await call(server, "get_exams")


async def test_read_image_comes_back_as_a_picture(server):
    result = await server.call_tool("read_file", {"url": BASE + "/pluginfile.php/7/mod_resource/content/1/rubric.png"})
    assert not result.is_error
    kinds = [c.type for c in result.content]
    assert kinds == ["text", "image"]
    assert json.loads(result.content[0].text)["file"] == "rubric.png"
    assert result.content[1].mime_type == "image/png"


async def test_stores_nothing(server, caplog, monkeypatch):
    """The policy in PROPOSAL.md: no tool writes anything to disk, and nothing about the student is logged."""
    import builtins
    import logging
    import os
    import sqlite3

    real_open, real_os_open = builtins.open, os.open

    def read_only(file, mode="r", *args, **kwargs):
        assert not set(mode) & set("wax+"), f"wrote to {file}"
        return real_open(file, mode, *args, **kwargs)

    def os_read_only(path, flags, *args, **kwargs):
        assert not flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT), f"wrote to {path}"
        return real_os_open(path, flags, *args, **kwargs)

    def no_database(*args, **kwargs):
        raise AssertionError("opened a database")

    monkeypatch.setattr(builtins, "open", read_only)
    monkeypatch.setattr(os, "open", os_read_only)
    monkeypatch.setattr(sqlite3, "connect", no_database)
    caplog.set_level(logging.DEBUG)
    brief = BASE + "/webservice/pluginfile.php/1/mod_assign/introattachment/0/brief.pdf"
    results = [
        await call(server, "get_grades", course="ECM1414"),
        await call(server, "get_deadlines"),
        await call(server, "read_file", url=brief),
        await call(server, "get_lecture_transcript", lecture_id="s1"),
        await call(server, "get_exams"),
    ]
    assert all(results)
    for secret in (TOKEN, "p-token", "u=secret", "2000 word report", "binary heaps", "Sports Hall"):
        assert secret not in caplog.text, f"logged: {secret}"
