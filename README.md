# ELE MCP Server

[![CI](https://github.com/harvey/ele-mcp-server/actions/workflows/ci.yml/badge.svg)](https://github.com/harvey/ele-mcp-server/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-0B6E5F)
![Read-only](https://img.shields.io/badge/access-read--only-0B6E5F)
[![MIT licence](https://img.shields.io/badge/licence-MIT-0B6E5F)](LICENSE)

**Lets an AI assistant answer students' questions about their own modules:** deadlines, marks, feedback, briefs,
slides, weightings, timetable and exams.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/flow-dark.svg">
  <img src="docs/images/flow-light.svg" width="100%" alt="Animation: a student asks what they got for Coursework 1. The assistant picks the get_assignment tool, the server reads ELE as that student, and the answer comes back: 68 out of 100, worth 40% of the module, with a link to ELE.">
</picture>

> A working prototype and proposal by a student, for the University of Exeter. Not an official University project.

## Why

The Exeter AI Assistant can search public university pages, such as the AI policy and general help. It can't see a
student's own modules, so it can't say when their coursework is due or what they got.

<p align="center">
  <img src="docs/images/current-assistant-sources.png" width="480" alt="The assistant's sources today: public catalogue and help pages only">
  <br><em>What the assistant reads today: public catalogue and help pages.</em>
</p>

The answers are already in ELE, the Study Guide and MyTimetable. This server connects them to the assistant using
[MCP](https://modelcontextprotocol.io), the open standard that lets AI apps use other systems.

## What it can answer

These are drawn from the server's real output, run on the made-up demo data in [`tests/`](tests).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/deadlines-dark.svg">
  <img src="docs/images/deadlines-light.svg" width="100%" alt="What have I got due? get_deadlines lists the work still to do, soonest first, with the date and days left for each.">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/grade-dark.svg">
  <img src="docs/images/grade-light.svg" width="100%" alt="What did I get for Coursework 1, and how much is it worth? get_assignment returns 68 out of 100, 40% of the module, the feedback, and the text of the brief.">
</picture>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/slides-dark.svg">
  <img src="docs/images/slides-light.svg" width="100%" alt="Go through the week 1 slides with me. read_file returns each slide's text, tables and speaker notes.">
</picture>

<details>
<summary><b>What the assistant actually receives</b> (JSON, shortened)</summary>

```jsonc
// get_assignment("coursework 1")
{
  "name": "Coursework 1: Priority queues",
  "url": "https://ele.example.ac.uk/mod/assign/view.php?id=9001",
  "submission": { "status": "submitted", "grading_status": "graded" },
  "feedback": { "grade": "68.00 / 100.00", "comments": ["Solid work."] },
  "gradebook": { "percentage": "68.00 %", "weight": "40.00 %", "contribution_to_total": "27.20 %" },
  "brief_file_text": [
    { "file": "brief.pdf", "text": "... Submit a 2000 word report. Worth 40% of the module." }
  ]
}
```

</details>

## How it fits together

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/setup-dark.svg">
  <img src="docs/images/setup-light.svg" width="100%" alt="The assistant uses two connectors. This server covers ELE, the Study Guide and MyTimetable. Panopto's own MCP server covers lecture recordings.">
</picture>

Two connectors, and the assistant uses each one directly:

- **This server** for ELE, weightings, the timetable and exams.
- **[Panopto's own MCP server](https://mcp.dev.panopto.com/)** for lectures. Panopto makes and hosts it, and the University has to
  switch it on.

[Recommended setup](docs/RECOMMENDED_SETUP.md) explains why, and how this compares with the free Moodle plugin.
[The proposal](PROPOSAL.md) has the full design: sign-in, hosting, security and Moodle settings.

## Safe by design

- **Read-only.** No tool can submit, change or delete anything.
- **Only what the student can already see.** Every request to ELE is made as that student, so Moodle applies their own
  permissions.
- **Stores nothing.** No database, no cache, no files. Data is in memory only while a question is being answered, and it
  is never logged. A test enforces this.
- **Links to the source.** Answers can point back to the page they came from, so students can check.

## Tools

| | Tool | What it answers |
|---|---|---|
| **Work** | `get_deadlines` | Everything still to do, soonest first, plus what has been handed in and recent deadlines |
| | `get_assignment` | One assignment: brief and its files' text, dates, extension, submission, mark, weighting, feedback |
| | `get_quiz_results` | Quizzes, closing dates, attempts and marks |
| **Marks** | `get_grades` | The gradebook for a module, or every module's total |
| | `get_module_assessment` | How much each piece is worth, from the public Study Guide |
| **Course** | `list_courses` | Modules, codes and progress |
| | `get_course_contents` | A course page: sections, activities and files |
| | `get_announcements` | Recent announcements |
| | `search_materials` | Search inside files if ELE's Global Search is on, otherwise titles and descriptions |
| | `read_file` | Any ELE file as text: PDF, PowerPoint with speaker notes, Word, Excel, HTML, code. Images as pictures |
| **Dates** | `get_timetable` | Classes and exams for a date range |
| | `get_exams` | Upcoming exams, with time and room |
| **Lectures** | `list_lectures` | Panopto recordings for a module |
| | `get_lecture_transcript` | A recording's captions with timestamps |

The two lecture tools aren't needed once Panopto's own server is switched on.

## What works, and what's left

| | |
|---|---|
| ✅ | All 14 tools, tested against a fake ELE and Panopto |
| ✅ | Weightings from the real Study Guide |
| ✅ | A real MyTimetable feed |
| ✅ | Lectures from Exeter's real Panopto, with one student's own sign-in |
| ⬜ | **Student sign-in**, so each student is recognised automatically. Designed, not built: it needs an Entra ID app and a small Moodle plugin from the University |
| ⬜ | **A run against the real ELE**, which needs a read-only web service switched on |
| ⬜ | **A run inside the Exeter AI Assistant** |

## Try it yourself

Needs Python 3.12 or later.

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows; on macOS/Linux: source .venv/bin/activate
pip install -e . pytest pytest-asyncio
pytest                          # uses the fake ELE, so no account or network is needed
```

To use it with your own account, copy `.env.example` to `.env`, fill in `ELE_TOKEN`, and add it to an MCP app such as
Claude Desktop or Claude Code:

```json
{
  "mcpServers": {
    "ele": { "command": "exeter-ele-mcp", "env": { "ELE_TOKEN": "..." } }
  }
}
```

`ELE_TOKEN` is a Moodle web-service token for your own account. Students can't create one on ELE today, so this needs an
ELE administrator. Another Moodle site may offer one under *Preferences → Security keys*. In the proposed setup students
never handle tokens: they sign in with their university account.

Hosted assistants such as Amazon Quick need it over HTTP:

```bash
exeter-ele-mcp --http --host 0.0.0.0 --port 8000      # http://host:8000/mcp
docker build -t ele-mcp . && docker run -p 8000:8000 --env-file .env ele-mcp
```

<details>
<summary><b>Where things are</b></summary>

```
src/exeter_ele_mcp/
  server.py       the tools, over stdio or Streamable HTTP
  service.py      what each tool does
  moodle.py       Moodle Web Services client, and the 14 read-only functions it uses
  panopto.py      Panopto recordings and captions
  study_guide.py  weightings from this year's public Study Guide
  descriptor.py   the fallback: weightings from the older public module pages
  timetable.py    personal timetable feed
  documents.py    PDF, PowerPoint, Word, Excel and HTML to text
  auth.py         whose token to use: yours locally, single sign-on for the University
  config.py       settings
tests/            the fake ELE and Panopto, with generated PDF, PowerPoint and Word files
docs/images/      build.py draws the pictures on this page from the server's output
```

</details>
