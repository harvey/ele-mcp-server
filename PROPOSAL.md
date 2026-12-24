# Proposal: an ELE + Panopto MCP server for the Exeter AI Assistant

> **Read [the recommended setup](docs/RECOMMENDED_SETUP.md) first.** This page is the full design of this server. It was written
> before Panopto had its own MCP server, which is now the better choice for lectures.

## The gap

The Exeter AI Assistant (the Amazon Quick space) can only search approved public Exeter sources: the AI
policy, the AI tools catalogue, general ELE help pages. It cannot answer the questions students actually
bring to it:

- When is my coursework due? Have I submitted it?
- What did I get, how much is that assignment worth, and what was the feedback?
- What does the assignment brief ask for?
- What was in this week's slides or lecture?

The answers are already in ELE and Panopto, and both have official APIs. What's missing is a safe,
per-student connector between the assistant and those APIs. This repository is a working framework for
that connector, built as a [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server. MCP is
the open standard Amazon Quick, Microsoft Copilot Studio, Claude, ChatGPT and others use to connect
assistants to tools.

## Can the existing Amazon Quick assistant use it?

Yes. Amazon Quick supports MCP through its Actions integrations, and this server was built to its
constraints:

| Amazon Quick requires | This server |
|---|---|
| A remote server over Streamable HTTP (local stdio servers are not supported) | `exeter-ele-mcp --http` serves Streamable HTTP at `/mcp` |
| OAuth when Quick acts for each user ("three-legged OAuth", authorization code flow) | Designed for per-user sign-in with Microsoft Entra ID (see Authentication) |
| Every tool call finishes within 60 seconds | 20-second upstream timeouts; long files and transcripts come back in pages |
| A fixed tool list (Quick reads it once when the integration is set up) | Fixed set of 14 tools |

Setting it up in Quick: an author creates an MCP Actions integration, enters the server URL and the OAuth
client details from the Entra app registration, and adds the integration to the Exeter AI Assistant space.
Each student then signs in once with their university account when the assistant first uses it. Quick's
documentation lists a Professional or Enterprise subscription and Author access as prerequisites; check
these against the university's licence.

The same server works unchanged with Copilot Studio or any other MCP client the university adopts later.

## How it works

```
 Student ──> Amazon Quick (Exeter AI Assistant)
                 │  MCP over HTTPS, bearer token from the student's Entra sign-in
                 ▼
          ELE MCP server (stateless container)
                 │  1. verify the Entra token -> student's username
                 │  2. get that student's own Moodle / Panopto token
                 ├──> ELE  /webservice/rest/server.php   (14 read-only functions)
                 ├──> ELE  /webservice/pluginfile.php    (files: PDF, PPTX, DOCX, XLSX ...)
                 ├──> Panopto /Panopto/api/v1            (recordings, captions)
                 ├──> the student's timetable feed       (classes, exams)
                 └──> public Study Guide                 (assessment weights)
```

**Every request runs as the student.** No admin or service account reads student data. Moodle's and
Panopto's own permission checks decide what is visible, so a student can only ever see their own grades,
submissions and enrolled modules. The server is read-only: it calls only "get" functions and has no tool
that submits, posts or changes anything.

## What hosting needs

Hosting is meant to be small:

- **One small stateless container.** 0.25–0.5 vCPU and 512 MB–1 GB RAM covers it, since reading a large
  PDF or slide deck is the heaviest work. There is no database, no disk and no queue, so it scales by
  running more copies. A `Dockerfile` is included.
- **Where:** any container host. Because Quick is already in AWS, AWS App Runner, ECS Fargate or Bedrock
  AgentCore Runtime are the obvious choices; AWS publishes a guide for connecting an AgentCore-hosted MCP
  server to Quick. Azure Container Apps works just as well.
- **Network:** inbound HTTPS from Amazon Quick, and outbound HTTPS to `ele.exeter.ac.uk` and
  `recapexeter.cloud.panopto.eu`.
- **Configuration:** environment variables only (`.env.example`): the ELE URL, the Panopto URL, the Entra
  tenant and app IDs, and one broker secret (below).

## Authentication: the one piece only the university can build

The server needs each student's own Moodle token without asking the student for one. The simplest design
that needs no extra database:

1. **Entra ID app registration** for the MCP server. Quick runs the OAuth authorization code flow against
   it, using the Entra client ID, secret and token URL. Quick does not need Dynamic Client Registration.
   Allow-list Quick's redirect URI for the region in use.
2. **The server verifies the Entra JWT** (signature, audience, expiry) and reads the student's UPN. The MCP
   Python SDK provides the `TokenVerifier` hook for this.
3. **A tiny Moodle local plugin** (`local_aimcp`) exposes one web-service function,
   `local_aimcp_get_user_token(username)`. It returns the student's token for a dedicated read-only
   external service, creating the token if needed. Only the MCP server's broker token may call it,
   restricted by IP. Moodle stores the tokens itself, so the MCP server stays stateless.
4. `auth.py` → `SsoTokenResolver.resolve()` ties steps 2 and 3 together. It is stubbed and documented
   in the code.

Untested sketch of the plugin's function; check it against ELE's Moodle version:

```php
// local/aimcp/classes/external/get_user_token.php
public static function execute(string $username): array {
    global $DB;
    ['username' => $username] = self::validate_parameters(self::execute_parameters(), ['username' => $username]);
    $context = \context_system::instance();
    self::validate_context($context);
    require_capability('local/aimcp:brokertokens', $context);       // granted only to the broker account
    $user = \core_user::get_user_by_username($username, '*', null, MUST_EXIST);
    $service = $DB->get_record('external_services', ['shortname' => 'ai_assistant_readonly'], '*', MUST_EXIST);
    $token = $DB->get_record('external_tokens', ['userid' => $user->id, 'externalserviceid' => $service->id,
                                                 'tokentype' => EXTERNAL_TOKEN_PERMANENT]);
    if (!$token || ($token->validuntil && $token->validuntil < time())) {
        $value = \core_external\util::generate_token(EXTERNAL_TOKEN_PERMANENT, $service, $user->id,
                                                     $context, time() + DAYSECS);
    } else {
        $value = $token->token;
    }
    return ['token' => $value];
}
```

**Panopto** (phase 2; the ELE tools work without it): Panopto's REST API uses OAuth2 API clients created
under *System → API Clients*. For a per-student token without a second sign-in, Panopto's options with the
Moodle identity provider are worth confirming with Panopto support. Until then the lecture tools stay off
(they report "not connected" rather than failing).

**Staying signed in without a token store.** Panopto's refresh token has to live somewhere between questions, and it
should not be here. The server can hand it to the assistant sealed inside the assistant's own refresh token:

1. The student signs in once. The server encrypts the Panopto refresh token with a key only the server has, and
   returns that as (part of) the refresh token it issues to the assistant.
2. The assistant already keeps its refresh token for the student. It can't read what is inside.
3. When the assistant refreshes, the server opens it, gets a new Panopto token, seals the new refresh token and
   returns it, then forgets both.

So nobody signs in again and the server still stores nothing. The cost: one student can't be signed out from this
server alone (that is done in Entra ID or Panopto), and changing the server's key signs everyone out.

## Moodle configuration

1. *Site administration → Server → Web services*: enable web services and the REST protocol. These are
   likely already on for the Moodle mobile app.
2. Create an external service, e.g. `ai_assistant_readonly`, with exactly these read-only functions
   (`moodle.REQUIRED_FUNCTIONS`):

   ```
   core_webservice_get_site_info              core_enrol_get_users_courses
   core_course_get_contents                   core_calendar_get_action_events_by_timesort
   core_calendar_get_calendar_events          mod_assign_get_assignments
   mod_assign_get_submission_status
   gradereport_user_get_grade_items           gradereport_overview_get_course_grades
   mod_quiz_get_quizzes_by_courses            mod_quiz_get_user_attempts
   mod_forum_get_forums_by_courses            mod_forum_get_forum_discussions
   core_search_get_results
   ```

   Tick "Can download files" so `read_file` can fetch PDFs and slides.
3. **Weightings:** `get_grades` returns weights and contributions only where the gradebook user report
   shows them (*Grades → Report settings → User report*: "Show weightings", "Show contribution to course
   total"). On ELE today these columns are often hidden, so `get_module_assessment` reads each module's
   weights for this year from the public Study Guide instead. Study Guide has no documented API, so this uses the
   request its own page makes; an official feed (from Study Guide or the student record system) would be better.
   If a module isn't there it falls back to the older module pages and says which year it used.
4. **Optional:** with Moodle Global Search enabled (Solr or Elasticsearch), `search_materials` searches
   inside files too. Without it, it matches titles and descriptions.

## Security and privacy

- **Least privilege:** per-student tokens on a dedicated service limited to the 14 read-only functions
  above.
- **Stores nothing.** No database, no disk, no cache. A student's data is in memory only while their question is
  being answered, then it is gone. The server never keeps grades, files, transcripts, passwords or sign-in tokens,
  and its logs hold no names, tokens, questions or results. A test fails if any tool writes a file or logs student
  data. What it does hold is its own settings: site addresses and its own keys. (The assistant keeps its chat
  history under its own policy; this server can't see or change that.)
- **Files:** `read_file` only fetches URLs on the ELE host (no server-side request forgery). Downloads are
  capped at 40 MB and output is paged. Documents are parsed as data; macros and embedded objects are never
  run.
- **Prompt injection:** course content is written by other people. The server's instructions tell the
  assistant to treat it as data, and no tool can take an action, which limits what an injected instruction
  could do.
- **Data protection:** student data flows to the assistant platform the university has already approved
  (Amazon Quick). The data-flow change belongs in a DPIA update.

## What is left to build

| Item | Effort (rough) |
|---|---|
| Moodle `local_aimcp` plugin (one function + capability) | 1–2 days |
| Entra app registration + JWT verification in `SsoTokenResolver` | 1–2 days |
| Run against ELE's real web services with a test student; adjust field mappings | 1–2 days |
| Container deployment + Quick Actions integration in a test space | 1–2 days |
| Panopto per-user sign-in, only if Panopto's own MCP server isn't used | depends on Panopto's options |
| Optional: LibreOffice conversion for old `.ppt`/`.doc`, OCR for scanned PDFs | 1 day each |

### Next integrations worth connecting

- **Timetable and exams.** ELE doesn't hold the exam timetable, so "when are my exams?" needs MyTimetable.
  The server already reads a personal iCal feed (`get_exams`, `get_timetable`); a deployment would resolve
  each student's feed server-side (MyTimetable's API, or the feed link sealed with the student's sign-in)
  rather than asking students for it.
- **Past exam papers.** The library's past paper archive (library.exeter.ac.uk/exampapers) is the most
  useful revision source but sits behind its own sign-in with no API. A read-only endpoint (search by
  module code, fetch a paper) would let the assistant answer "what does this exam usually look like?".
- **Web services on ELE.** ELE's public mobile configuration reports `enablemobilewebservice: 0`, so
  students can't get a token for themselves today; the dedicated read-only service above is the way in.

## What exists today

- 14 tools, read-only, in `src/exeter_ele_mcp/server.py`.
- Readers for PDF (by page), PowerPoint (by slide, with speaker notes and tables), Word, Excel, HTML and
  text.
- 24 tests against a fake ELE and Panopto that speak the real HTTP protocols, using generated PDF, PPTX
  and DOCX files, plus a fake timetable feed, Study Guide and module page.
- The assessment-weight and timetable readers have also been checked against the real Study Guide and module
  pages and a real MyTimetable feed.
- The lecture tools have been run against Exeter's real Panopto with one student's own sign-in.
- Panopto details already handled for Exeter's tenant: session `StartTime` is UK wall-clock time labelled
  as UTC, and captions come from `CaptionDownloadUrl` with a `GenerateSRT` fallback.
