import requests
import re
import time
from datetime import datetime, timedelta

BASE = "YOUR_REPORTING_SERVER_URL/"

USERNAME = "YOUR_USERNAME_HERE"
PASSWORD = "samplepassword"

REPORT_PATH = "Monthly Tickets.srex"


def get_month_dates():
    today = datetime.today()
    first_day = today.replace(day=1)
    last_day = (first_day + timedelta(days=32)).replace(day=1) - timedelta(days=1)

    start = first_day.strftime("%-m/%-d/%Y")
    end = last_day.strftime("%-m/%-d/%Y")

    return start, end


def extract_guid(text):
    match = re.search(r'[0-9a-fA-F\-]{36}', text)
    if match:
        return match.group(0)
    raise RuntimeError("Execution GUID not found in response")


def main():

    session = requests.Session()

    print("Step 1: Opening site...")
    session.get(BASE)

    print("Step 2: Logging in...")
    r = session.post(
        BASE + "SWILogin",
        data={
            "user": USERNAME,
            "password": PASSWORD
        }
    )

    if r.status_code != 200:
        raise Exception("Login failed")

    print("Step 3: Starting report...")

    r = session.post(
        BASE + "SWExecuteReport",
        data={
            "path": REPORT_PATH,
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
        "1_Operator": "Between",
        "1_Value_1": start_date,
        "1_Value_2": end_date,
    }

    session.post(BASE + "ActionExecuteReport", data=payload)

    print("Step 5: Waiting for report to finish...")

    for i in range(60):

        r = session.post(
            BASE + "ActionRefreshReport",
            data={"execution_guid": execution_guid}
        )

        data = r.json()

        progress = data.get("progression", 0)
        message = data.get("progression_message", "")

        print("Progress:", progress, message)

        if progress >= 100:
            break

        time.sleep(3)

    print("Step 6: Downloading Excel...")

    r = session.post(
        BASE + "Result",
        data={"execution_guid": execution_guid}
    )

    with open("Monthly_Tickets_Report.xlsx", "wb") as f:
        f.write(r.content)

    print("Report saved as Monthly_Tickets_Report.xlsx")


if __name__ == "__main__":
    main()