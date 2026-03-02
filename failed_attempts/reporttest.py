import requests
import urllib3
import os
import json

# -------------------------------
# 🔹 CONFIGURATION (EDIT THESE)
# -------------------------------

BASE_URL = "YOUR_REPORTING_SERVER_URL/(YOUR_SESSION_TOKEN)/"
USERNAME = "YOUR_USERNAME_HERE"
PASSWORD = "samplepassword"

TIMEOUT = 30

REPORT_FOLDER = "Reports"
REPORT_NAME = "Monthly Tickets"
REPORT_PARAMETERS = {}

OUTPUT_PDF_PATH = r"Monthly_Report.pdf"

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

session = requests.Session()
session.verify = False

# -------------------------------
# 🔹 LOGIN FUNCTION
# -------------------------------

def login():
    url = BASE_URL + "SWILogin"
    payload = {"user": USERNAME, "password": PASSWORD}

    print(f"Calling Login URL: {url}")

    try:
        response = session.post(url, data=payload, timeout=TIMEOUT)
    except Exception as e:
        print("❌ Connection Error:", e)
        return False

    print("Login Status Code:", response.status_code)

    try:
        data = response.json()
    except Exception:
        print("❌ Response was not valid JSON.")
        print("Raw Response:", response.text)
        return False

    if data.get("error"):
        print("❌ Login Failed:", data["error"])
        return False

    print("✅ Login Successful")
    print("User:", data.get("name"))
    return True

# -------------------------------
# 🔹 GET ROOT FOLDERS
# -------------------------------

def get_root_folders():
    url = BASE_URL + "SWIGetRootFolders"
    print(f"\nCalling Root Folder URL: {url}")

    response = session.post(url, timeout=TIMEOUT)

    print("Root Folder Status Code:", response.status_code)

    try:
        data = response.json()
    except Exception:
        print("❌ Root folder response not JSON.")
        print(response.text)
        return []

    if isinstance(data, list):
        print("✅ Root Folders Retrieved:")
        for folder in data:
            print(" -", folder.get("name"))
        return data
    else:
        print("Unexpected Response:", data)
        return []

# -------------------------------
# 🔹 GET REPORT GUID FROM FOLDER
# -------------------------------

def get_report_guid():
    url = BASE_URL + "SWIGetFolderDetail"

    payload = {
        "path": REPORT_FOLDER
    }

    print(f"\nCalling Folder Detail for: {REPORT_FOLDER}")

    response = session.post(url, json=payload, timeout=TIMEOUT)

    print("Folder Detail Status:", response.status_code)

    try:
        data = response.json()
    except Exception:
        print("❌ Folder detail not JSON")
        print(response.text)
        return None

    files = data.get("files", [])

    for item in files:
        if item.get("name") == REPORT_NAME:
            guid = item.get("guid")
            print("✅ Found report")
            print("Report GUID:", guid)
            return guid

    print("❌ Report not found in folder")
    return None

# -------------------------------
# 🔹 RUN REPORT USING GUID
# -------------------------------

def run_report_with_guid(report_guid):
    url = BASE_URL + "SWIRunReport"

    payload = {
        "reportGuid": report_guid,
        "outputType": "PDF",
        "parameters": REPORT_PARAMETERS
    }

    print("\nRunning report via GUID...")
    print("Payload:", json.dumps(payload, indent=2))

    response = session.post(url, json=payload, timeout=TIMEOUT)

    print("Response Status:", response.status_code)
    print("Content-Type:", response.headers.get("Content-Type"))

    if response.status_code != 200:
        print("❌ Report run failed")
        print(response.text)
        return

    if "application/pdf" not in response.headers.get("Content-Type", ""):
        print("❌ Response was not PDF")
        print(response.text)
        return

    with open(OUTPUT_PDF_PATH, "wb") as f:
        f.write(response.content)

    print(f"✅ Report saved as PDF: {OUTPUT_PDF_PATH}")

# -------------------------------
# 🔹 MAIN EXECUTION
# -------------------------------

if __name__ == "__main__":
    print("Starting Reporting Portal Test...\n")

    if login():
        folders = get_root_folders()
        if not folders:
            print("❌ No folders retrieved. Cannot proceed.")
        else:
            report_guid = get_report_guid()
            if not report_guid:
                print("❌ Cannot run report. GUID not found.")
            else:
                run_report_with_guid(report_guid)
    else:
        print("❌ Login failed.")