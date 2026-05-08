# Seal Reports API GUI

Tkinter desktop utility for testing a Seal Reports API connection and generating report outputs in bulk.

## Run The App

```powershell
python seal_reports_api_settings_gui.py
```

Install the optional API dependency if real HTTP calls are needed:

```powershell
pip install requests
```

## Configure Connection

Open the **Settings / Connection Test** tab.

- Set the Seal Reports base URL.
- Choose API key, basic auth, or no auth.
- Save settings. API key, username, and password are encrypted for the current Windows user with DPAPI.
- Use **Send API Request / Run Test** to confirm the existing connection flow still works.

Use **Use mock Seal Reports API mode** to test the UI and bulk generation without real credentials.

## Configure The Two Reports

Open **Report 1 Bulk Generator** or **Report 2 Bulk Generator**.

For **Report 1 Bulk Generator**, use the dynamic loading flow:

- Click **Connect / Load Reports**.
- Confirm the status says reports were loaded from Seal, or from clearly labeled mock mode.
- Choose a report from the **Dynamic Report** dropdown.
- The app loads that report's parameters and selectable values.
- Use **Reload Reports**, **Load Selected Parameters**, **Reload Values**, or **Reload All Values** whenever the server-side report setup changes.

For **Report 2 Bulk Generator**, you can still set the display name/report ID and click **Load Parameters**.

The app tries to load parameters dynamically from Seal. If the API endpoint is not available, it falls back to the local report configuration in `seal_reports_bulk.py`.

The Report 1 tab also includes diagnostics for:

- Connection
- Dynamic report loading
- Selected report parameter loading
- Parameter value loading
- Queue building
- One-file test generation

Endpoint mappings that may need adjustment live in `SealReportRealClient` inside `seal_reports_bulk.py`:

- `GET /api/reports`
- `GET /api/reports/{report_id}/parameters`
- `GET /api/reports/{report_id}/parameters/{parameter_name}/values`
- `POST /api/reports/{report_id}/generate`
- Seal Web Interface fallback endpoints such as `SWIGetVersions`, `SWILogin`, `SWISearch`, `SWIGetReportDetail`, and `SWExecuteReportToResult`

If a test fails with `text/html` and a normal web page preview, the base URL is reaching the Seal web UI rather than a JSON/API handler. For the public sample server use:

```text
https://sealreport.org/demo
```

## Bulk Generation

For dropdown/list parameters, use the checkbox dropdown to select multiple values.

Modes:

- **One file per selected value**: uses the primary bulk parameter only, creating one file/API call per selected value.
- **One file per combination**: creates one file/API call for every selected value combination.

Click **Preview Queue** before generation. The queue shows every separate output file that will be created. Click **Start Generation** to send one API generation call per queue item.

Default output folder:

```text
%USERPROFILE%\SealReportOutput
```

Default filename pattern:

```text
{reportName}_{filterSummary}_{date}
```

Available filename tokens:

- `{reportName}`
- `{filterName}`
- `{filterValue}`
- `{filterSummary}`
- `{date}`
- `{datetime}`

Filenames are sanitized and duplicate paths get numeric suffixes.

## Generation History

Open **Generation History** to see prior runs, success/failure counts, output folders, and failed item errors.

History is stored locally at:

```text
%USERPROFILE%\.seal_reports_generation_history.json
```

## Tests

Run unit and mock tests:

```powershell
python -m unittest discover -s tests
```

Run the app syntax check:

```powershell
python -m py_compile .\seal_reports_api_settings_gui.py .\seal_reports_bulk.py .\seal_reports_smoke_test.py
```

## Real API Smoke Test

The smoke test performs one safe report generation only. It does not bulk-generate all values.

```powershell
python seal_reports_smoke_test.py
```

It uses saved GUI settings when present, or these environment variables:

```powershell
$env:SEAL_BASE_URL="https://your-seal-server"
$env:SEAL_API_KEY="..."
$env:SEAL_SMOKE_REPORT_ID="your-report-id"
$env:SEAL_SMOKE_OUTPUT_FOLDER="C:\Temp\SealSmoke"
python seal_reports_smoke_test.py
```

To verify against the public Seal sample server with the Overview report:

```powershell
$env:SEAL_BASE_URL="https://sealreport.org/demo"
$env:SEAL_AUTH_MODE="No Authentication"
$env:SEAL_VERIFY_SSL="true"
$env:SEAL_SMOKE_REPORT_ID="\Overview - Sales.srex"
$env:SEAL_SMOKE_FORMAT="PDF"
$env:SEAL_SMOKE_OUTPUT_FOLDER=".test_tmp\smoke_demo"
python seal_reports_smoke_test.py
```

## Mock Mode

Mock mode simulates:

- Successful authentication
- Failed authentication
- Connection failure
- Dynamic report list
- Dynamic report parameters
- Parameter values
- Successful report generation
- Failed report generation
- Empty file responses
- Expired sessions

The mock data includes two reports with different parameter structures so the UI can be tested dynamically without real Seal credentials.
