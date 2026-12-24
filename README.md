# ELE MCP Server

[![CI](https://github.com/harvey/ele-mcp-server/actions/workflows/ci.yml/badge.svg)](https://github.com/harvey/ele-mcp-server/actions/workflows/ci.yml)

**Let an AI assistant answer students' questions from their own ELE (Moodle) and Panopto data:** deadlines,
grades and weightings, assignment briefs, feedback, lecture slides and lecture transcripts, plus exams and
classes from their personal timetable.

> A student-built proposal for the University of Exeter. Not an official University project.
> For the university's developers, [PROPOSAL.md](PROPOSAL.md) covers how this plugs into the existing
> assistant, what hosting it needs, and what is left to build.

> **Recommended setup (December 2026):** Panopto now has its own MCP server and there is a free MCP plugin for Moodle.
> [Use those two, plus a small Exeter connector](docs/RECOMMENDED_SETUP.md) for weightings, timetables and exams. This
> repository is the working prototype behind that recommendation.

![How it fits together](docs/images/architecture.png)

## Why

The current Exeter AI Assistant can only search public university pages: the AI policy, the AI tools
catalogue, general help pages. It can't see a student's own modules, so it can't say when their
coursework is due or what they got.

<p align="center">
  <img src="docs/images/current-assistant.webp" width="720" alt="The Exeter AI Assistant home screen">
</p>
<p align="center">
  <img src="docs/images/current-assistant-sources.png" width="520" alt="The assistant's sources: public catalogue and help pages only">
  <br><em>Asked a question, it reads public catalogue and help pages.</em>
</p>

This prototype shows how to fill that gap. It connects any MCP-capable assistant (Amazon Quick, which runs the current
assistant, Copilot Studio, Claude, ...) to ELE and Panopto through their official APIs. It acts strictly as
the signed-in student, so nobody sees anything they couldn't already see in a browser. It is read-only.

**It stores nothing.** No database, no cache, no files. A student's data is in memory only while a question is being
answered, and it is never logged.

## What the prototype returns

These images show real output from **this prototype**, run against the made-up demo data in `tests/`. They are not output
from the Moodle plugin or Panopto's MCP server: those have their own tools and formats, which haven't been tested with
ELE yet. They show the kind of question a student should be able to ask, whichever connector answers it.

**"What have I got due?"**

![get_deadlines output](docs/images/demo-deadlines.png)

**"What did I get for Coursework 1, and how much is it worth?"** Grade, weighting, contribution to the
module total, marker comments, feedback files, and the text of the PDF brief, all from one call:

![get_assignment output](docs/images/demo-grade.png)

**"Go through the week 1 slides with me."** PowerPoint is read slide by slide, including tables and
speaker notes:

![read_file output for a PowerPoint](docs/images/demo-slides.png)

## The prototype's tools

| Tool | What it answers |
|---|---|
| `list_courses` | Enrolled modules, codes, progress |
| `get_deadlines` | Everything still to do, soonest first (assignments, quizzes, ...), plus upcoming work already handed in and the most recent deadlines |
| `get_assignment` | One assignment: brief + brief files' text, dates, extension, submission, grade, weighting, feedback (comments and annotated feedback PDFs) |
| `get_grades` | Gradebook per module: mark, %, weighting, contribution to total, feedback; or all module totals |
| `get_module_assessment` | How a module is assessed: each assessment's % of the module, from the University's public Study Guide (for when the gradebook shows no weightings) |
| `get_quiz_results` | Quizzes, close dates, attempts and marks |
| `get_announcements` | Recent module announcements |
| `get_course_contents` | Course page: sections, activities and files |
| `search_materials` | ELE Global Search when enabled (searches file contents), otherwise titles and descriptions |
| `read_file` | Any ELE file as text: **PDF** (by page), **PowerPoint** (by slide, with speaker notes and tables), **Word**, **Excel**, HTML, text and code; **images** (rubrics, diagrams) as pictures. Long files are read in parts |
| `get_exams` | Upcoming exams with time and room, from the student's timetable feed |
| `get_timetable` | Classes and exams for a date range |
| `list_lectures` | Panopto recordings for a module |
| `get_lecture_transcript` | A recording's captions with timestamps |

All tools are marked `readOnlyHint`. There are no tools that submit, post or change anything.

## Run it locally (one student, for testing)

Requires Python 3.12+.

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows; on macOS/Linux: source .venv/bin/activate
pip install -e . pytest pytest-asyncio
cp .env.example .env            # then fill in ELE_TOKEN (and PANOPTO_TOKEN if you have one)
pytest                          # 22 tests against a fake ELE; no network needed
```

Add it to an MCP client such as Claude Desktop or Claude Code (stdio):

```json
{
  "mcpServers": {
    "ele": { "command": "exeter-ele-mcp", "env": { "ELE_TOKEN": "..." } }
  }
}
```

Or serve it over HTTP, which is what Amazon Quick and other hosted assistants need:

```bash
exeter-ele-mcp --http --host 0.0.0.0 --port 8000      # endpoint: http://host:8000/mcp
docker build -t ele-mcp . && docker run -p 8000:8000 --env-file .env ele-mcp
```

### Getting a token for local testing

`ELE_TOKEN` is a Moodle web-service token for your own account. If ELE's *Preferences → Security keys*
page lists one for "Moodle mobile web service", use that. Otherwise ask an ELE administrator. In the
proposed university deployment, students never handle tokens: they sign in with their normal university
account.

## Layout

```
src/exeter_ele_mcp/
  server.py      MCP tool definitions; stdio or Streamable HTTP
  service.py     what each tool does (Moodle/Panopto calls -> compact answers)
  moodle.py      Moodle Web Services client + REQUIRED_FUNCTIONS (the 14 read-only functions used)
  panopto.py     Panopto REST v1 client, SRT -> text, StartTime fix
  study_guide.py assessment weights for this year from the public Study Guide
  descriptor.py  the fallback: weights from the older public module pages
  timetable.py   personal timetable feed (iCalendar) -> classes and exams
  documents.py   PDF / PPTX / DOCX / XLSX / HTML / text -> paged text
  auth.py        per-user token resolution (env for local use; SSO hook for the university)
  config.py      environment settings
tests/           fake ELE + Panopto over httpx.MockTransport, with generated PDF/PPTX/DOCX files
```

## Status

A working framework, tested against a faithful fake of the Moodle and Panopto APIs. It has not yet been
run against the live ELE web-service endpoint, because that needs a token for a web service the
university enables. The parts that don't need ELE have been run against the real services: the lecture
tools against Exeter's Panopto with one student's own sign-in, the assessment
weights against Exeter's public Study Guide and module pages, and the timetable reader against a real
MyTimetable feed. The remaining work is in PROPOSAL.md under "What is left to build".
