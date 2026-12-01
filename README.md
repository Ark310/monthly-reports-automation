# Monthly Reports Automation (API-first experiment)

An API-first attempt to pull monthly reports out of a reporting portal with plain HTTP calls, kept as an engineering log of what worked, what didn't, and why the project moved to browser automation.

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![requests](https://img.shields.io/badge/requests-HTTP-2C5BB4)
![Status](https://img.shields.io/badge/status-superseded-lightgrey)
![License](https://img.shields.io/badge/license-MIT-green)
![Built with Claude Code](https://img.shields.io/badge/Built%20with-Claude%20Code-D97757)

> **Status: Experimental / Superseded.** The production solution is
> [**report-downloader**](https://github.com/Ark310/report-downloader), which drives the portal's UI
> with Playwright instead of calling its API. This repo is kept for the engineering notes.

<!-- showcase:banner:start -->
> 🧭 Part of **Abdul Raqeeb Khatri's portfolio**: [📂 Hub](https://github.com/Ark310/portfolio) · [🌐 Site](https://portfolio.khatris.ca) · [💼 Experience](https://github.com/Ark310/experience)
<!-- showcase:banner:end -->

## Overview

Every month the support team had to open a reporting portal, pick a report, set the date range for the
previous month, and export the result one report and one client at a time. The idea here was to skip the
browser completely: log in to the portal's built-in web-interface API, start the report with a date-range
restriction, poll until rendering finishes, and download the file, all from a short Python script.
A later attempt (`attempt5_settings_gui/`) wrapped the same idea in a desktop tool for bulk generation.

The portal ran Seal Report, an open-source .NET reporting server whose "SWI" (Seal Web Interface)
endpoints (`SWILogin`, `SWExecuteReport`, `ActionRefreshReport`, `Result`, …) the scripts call.

<!-- showcase:why-impact:start -->
## 💡 Why I Built It

The first idea for month-end reports was to skip the browser and call the reporting portal's web API directly.

## 📈 Impact

- Proved why the API route failed (HTML returned instead of JSON, cookieless sessions), which led straight to the browser-automation design that shipped as Report Downloader.
- Lessons carried forward: check that an API returns data early, and test against a known-good public instance.

`25 tests` · `5 attempts`
<!-- showcase:why-impact:end -->

## Features

**`api_report_downloader.py` (March script)**

- **Session-based login**: one `requests.Session` carries the ASP.NET session cookie across calls.
- **Report execution by path**: starts a report and extracts the execution GUID from the response.
- **Month date range**: builds a `Between` restriction for the first and last day of the current month.
- **Progress polling**: polls the render progress (up to 60 × 3 s) before downloading.
- **Excel download**: saves the rendered result to `report_output.xlsx`.
- **Engineering notes in code**: every earlier probe is kept in `failed_attempts/` with its own commit.

**`attempt5_settings_gui/` (May, built with Codex)**

- **Settings and connection-test tab**: base URL, API-key / basic / no auth, and request/response panes for API tests.
- **Encrypted secrets**: API key, username and password are stored with Windows DPAPI for the current user.
- **Bulk generator tabs**: loads reports, parameters and values from the server; multi-select values; one file per value or one per combination; queue preview before running.
- **Filename templates**: `{reportName}_{filterSummary}_{date}` and similar tokens, with sanitizing and duplicate suffixes.
- **Mock API mode**: simulates auth failure, expired sessions, empty files and failed generation, so the UI can be tested without credentials.
- **HTML detection**: reports clearly when an "API" call returned the web UI instead of JSON, and never saves HTML as `.pdf`.
- **Smoke test**: generates exactly one report from saved settings or environment variables.
- **25 unit tests** (`unittest`), all passing.

## Tech Stack

- **Language:** Python 3.10+
- **HTTP:** [`requests`](https://requests.readthedocs.io/) (no browser)
- **GUI (attempt 5):** Tkinter, Windows DPAPI via `ctypes` for secret storage
- **Tests:** `unittest` (25 tests, attempt 5)
- **Target:** reporting portal web-interface API (Seal Report SWI, ASP.NET)

## Architecture

```mermaid
sequenceDiagram
    participant S as api_report_downloader.py
    participant P as Reporting portal
    S->>P: GET /  (ASP.NET session cookie)
    S->>P: POST SWILogin (user, password)
    S->>P: POST SWExecuteReport (report path)
    P-->>S: page containing execution GUID
    S->>P: POST ActionExecuteReport (GUID + month date range)
    loop until progression = 100
        S->>P: POST ActionRefreshReport (GUID)
    end
    S->>P: POST Result (GUID)
    P-->>S: report_output.xlsx
```

## Getting Started

```bash
git clone https://github.com/Ark310/monthly-reports-automation.git
cd monthly-reports-automation
python -m venv venv
venv\Scripts\activate          # Windows  (source venv/bin/activate on macOS/Linux)
pip install -r requirements.txt
python api_report_downloader.py

# attempt 5 desktop tool (Windows), its tests and syntax check
cd attempt5_settings_gui
python seal_reports_api_settings_gui.py
python -m unittest discover -s tests
```

`attempt5_settings_gui/README.md` covers that tool's setup, mock mode, bulk modes and smoke test.

## Configuration

Set environment variables (or edit the placeholders at the top of `api_report_downloader.py`):

| Variable | Placeholder | Meaning |
|----------|-------------|---------|
| `REPORT_PORTAL_URL` | `YOUR_REPORTING_SERVER_URL/` | Portal base URL, trailing slash required |
| `REPORT_PORTAL_USER` | `YOUR_USERNAME_HERE` | Portal login |
| `REPORT_PORTAL_PASSWORD` | `samplepassword` | Portal password |
| `REPORT_PATH` | `Monthly Tickets.srex` | Report path inside the portal repository |

The scripts in `failed_attempts/` have their own placeholder blocks and are kept as written.
The attempt 5 tool keeps its settings in the GUI, with secrets DPAPI-encrypted and saved to a file in
your user profile (never in the repo). Its smoke test also reads `SEAL_BASE_URL`, `SEAL_AUTH_MODE`,
`SEAL_API_KEY`, `SEAL_USERNAME`, `SEAL_PASSWORD` and `SEAL_SMOKE_REPORT_ID`.

## Project Structure

```
api_report_downloader.py      most complete attempt: login -> execute -> poll -> download
failed_attempts/
  initialtest.py              version call, just to see if the API answers
  logintest.py                form login against SWILogin
  sessionidtest.py            persistent session + root-folder listing
  reporttest.py               folder lookup -> report GUID -> SWIRunReport as PDF
  reporttest - Copy.py        same flow, bootstrapping the cookie session without a login call
attempt5_settings_gui/        May 2026 desktop tool (Codex-assisted)
  seal_reports_api_settings_gui.py   Tkinter app: settings, API tests, bulk tabs, history
  seal_reports_bulk.py               mock + real API clients, queue building, file naming
  seal_reports_smoke_test.py         one-report end-to-end check
  tests/                             25 unittest tests
requirements.txt
```

## Project Journey

| When | Step | Outcome |
|------|------|---------|
| 2026-02-24 | `initialtest.py`, `logintest.py`, `sessionidtest.py` | The API answered, but the server used cookieless ASP.NET sessions (a session token embedded in the URL) and often replied with HTML instead of JSON. |
| 2026-03-02 | `reporttest.py` and a cookie-session variant | Folder lookup and GUID-based `SWIRunReport` never returned a PDF; responses came back as web pages. |
| 2026-03-06 | `api_report_downloader.py` | Switched to the execute / poll / result flow with a month date range. Most complete version, but still not reliable against the production portal. |
| 2026-03-16 | (manual) | February's reports were re-run and exported by hand while the automation was stalled. |
| 2026-05-07 → 05-08 | `attempt5_settings_gui/` with Codex | Tests first (mock client, bulk queue, dynamic loading), then the Tkinter settings / bulk-generator GUI, then a real client with web-interface fallback. The smoke test produced a valid PDF against the public Seal Report demo server. Against the company portal, the API endpoints still returned the normal web UI HTML, and the output format turned out to be case-sensitive (`PDF`, not `pdf`). |
| 2026-05-21 | Pivot to [report-downloader](https://github.com/Ark310/report-downloader) | Drove the portal UI with Playwright instead. This version shipped and replaced the API approach. |

**Lessons carried forward**
- Check early that an "API" endpoint returns JSON and not the web front end. Every failure here was a page of HTML being parsed as data.
- A portal that works in the browser but hides or restricts its API is often faster to automate through the UI.
- Test against a known-good public instance (the vendor demo) to separate "my code is wrong" from "this server is configured differently".
- `strftime("%-m")` does not work on Windows. The 2026-09 refactor replaced it with portable formatting.

History was reconstructed from the original files' modification timestamps: 11 dated commits,
6 from February–March and 5 from May. Only each file's last saved version survived, so the May
commits aren't runnable on their own until the last one. The final commits (2026-09) add configuration,
docs, licence and `.gitignore`.

## 🤖 Built with AI

- **Codex (GPT-5, VS Code extension):** 1 session over 2 days (2026-05-07 → 05-08) for
  `attempt5_settings_gui/`: 11 prompts, 146 events logged against that folder, 139 shell/tool calls and
  67 applied patches. It wrote the GUI (about 94 KB), the API client module, the smoke test and the 25 tests,
  and diagnosed the HTML-instead-of-JSON root cause.
- **Claude Code:** used in 2026-09 to rebuild this repository: reconstruct the dated history,
  sanitize hosts, credentials and session tokens, make the downloader configurable, fix the
  Windows date bug, and write these docs. Every commit carries a Claude co-author trailer.
- No Claude Code or Codex session logs exist for the February–March scripts.
- **Tests:** `attempt5_settings_gui`: 25 `unittest` tests pass (Python 3.12). The March scripts have no
  tests; all files pass `python -m py_compile`.

## License

MIT, see [LICENSE](LICENSE).

<!-- showcase:footer:start -->
---

<p align="center"><a href="https://github.com/Ark310/portfolio">← Back to the portfolio hub</a> · <a href="https://portfolio.khatris.ca">Interactive site</a> · <a href="https://github.com/Ark310/experience">Experience</a></p>
<!-- showcase:footer:end -->

## Author

**Abdul Raqeeb Khatri** · [GitHub @Ark310](https://github.com/Ark310)
