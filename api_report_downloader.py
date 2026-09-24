"""Run one reporting-portal report for the current month through the portal's
web-interface API and save the result as Excel.

Experimental: this was the most complete API-first attempt. It was superseded by
the browser-automation approach in https://github.com/Ark310/report-downloader.
"""
import os
import re
import time
from datetime import datetime, timedelta

import requests

# ============================================================
# CONFIGURATION: set these (or the matching environment variables) before running
# ============================================================
BASE_URL = os.environ.get("REPORT_PORTAL_URL", "YOUR_REPORTING_SERVER_URL/")  # must end with /

USERNAME = os.environ.get("REPORT_PORTAL_USER", "YOUR_USERNAME_HERE")
PASSWORD = os.environ.get("REPORT_PORTAL_PASSWORD", "samplepassword")

REPORT_PATH = os.environ.get("REPORT_PATH", "Monthly Tickets.srex")  # report path inside the portal repository
OUTPUT_FILE = "report_output.xlsx"


def get_month_dates():
    today     = datetime.today()
    first_day = today.replace(day=1)
    last_day  = (first_day + timedelta(days=32)).replace(day=1) - timedelta(days=1)

    # M/D/YYYY without zero padding ("%-m" is not supported by strftime on Windows)
    start = f"{first_day.month}/{first_day.day}/{first_day.year}"
    end   = f"{last_day.month}/{last_day.day}/{last_day.year}"

    return start, end


def extract_guid(text):
    match = re.search(r'[0-9a-fA-F\-]{36}', text)
    if match:
        return match.group(0)
    raise RuntimeError("Execution GUID not found in response")


def main():

    session = requests.Session()

    print("Step 1: Opening site...")
    session.get(BASE_URL)

    print("Step 2: Logging in...")
    r = session.post(
        BASE_URL + "SWILogin",
        data={
            "user":     USERNAME,
            "password": PASSWORD
        }
    )

    if r.status_code != 200:
        raise Exception("Login failed")

    print("Step 3: Starting report...")

    r = session.post(
        BASE_URL + "SWExecuteReport",
        data={
            "path":   REPORT_PATH,
            "render": "true"
        }
    )

    execution_guid = extract_guid(r.text)

    print("Execution GUID:", execution_guid)

    start_date, end_date = get_month_dates()

    print("Running report for:", start_date, "to", end_date)

    print("Step 4: Sending parameters...")

    payload = {
        "execution_guid": execution_guid,
        "1_Operator":     "Between",
        "1_Value_1":      start_date,
        "1_Value_2":      end_date,
    }

    session.post(BASE_URL + "ActionExecuteReport", data=payload)

    print("Step 5: Waiting for report to finish...")

    for i in range(60):

        r = session.post(
            BASE_URL + "ActionRefreshReport",
            data={"execution_guid": execution_guid}
        )

        data     = r.json()
        progress = data.get("progression", 0)
        message  = data.get("progression_message", "")

        print("Progress:", progress, message)

        if progress >= 100:
            break

        time.sleep(3)

    print("Step 6: Downloading Excel...")

    r = session.post(
        BASE_URL + "Result",
        data={"execution_guid": execution_guid}
    )

    with open(OUTPUT_FILE, "wb") as f:
        f.write(r.content)

    print("Report saved as", OUTPUT_FILE)


if __name__ == "__main__":
    main()
