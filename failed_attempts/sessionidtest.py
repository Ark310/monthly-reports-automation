import requests
import urllib3

# -------------------------------
# 🔹 CONFIGURATION (EDIT THESE)
# -------------------------------

# IMPORTANT:
# Use the CLEAN base URL exactly as it appears before login.
# It MUST end with a forward slash /
BASE_URL = "YOUR_REPORTING_SERVER_URL/(YOUR_SESSION_TOKEN)/"

USERNAME = "YOUR_USERNAME_HERE"
PASSWORD = "samplepassword"

# Increase timeout for stability
TIMEOUT = 30

# Disable SSL warnings (ONLY for internal testing)
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# Create persistent session
session = requests.Session()
session.verify = False  # ⚠ Internal testing only


# -------------------------------
# 🔹 LOGIN FUNCTION
# -------------------------------

def login():
    url = BASE_URL + "SWILogin"

    payload = {
        "user": USERNAME,
        "password": PASSWORD
    }

    print(f"Calling Login URL: {url}")

    try:
        response = session.post(url, data=payload, timeout=TIMEOUT)
    except Exception as e:
        print("❌ Connection Error:", e)
        return False

    print("Login Status Code:", response.status_code)

    if response.status_code != 200:
        print("❌ Login endpoint not found or server error.")
        print("Response Text:")
        print(response.text)
        return False

    # Safely attempt JSON parse
    try:
        data = response.json()
    except Exception:
        print("❌ Response was not valid JSON.")
        print("Raw Response:")
        print(response.text)
        return False

    if data.get("error"):
        print("❌ Login Failed:", data["error"])
        return False

    print("✅ Login Successful")
    print("User:", data.get("name"))
    return True


# -------------------------------
# 🔹 GET ROOT FOLDERS TEST
# -------------------------------

def get_root_folders():
    url = BASE_URL + "SWIGetRootFolders"

    print(f"\nCalling Root Folder URL: {url}")

    try:
        response = session.post(url, timeout=TIMEOUT)
    except Exception as e:
        print("❌ Connection Error:", e)
        return

    print("Root Folder Status Code:", response.status_code)

    if response.status_code != 200:
        print("❌ Failed to retrieve root folders.")
        print(response.text)
        return

    try:
        data = response.json()
    except Exception:
        print("❌ Root folder response not JSON.")
        print(response.text)
        return

    # The portal typically returns a LIST here
    if isinstance(data, list):
        print("✅ Root Folders Retrieved:")
        for folder in data:
            print(" -", folder.get("name"))
    else:
        print("Unexpected Response:")
        print(data)


# -------------------------------
# 🔹 MAIN EXECUTION
# -------------------------------

if __name__ == "__main__":
    print("Starting Reporting Portal Session Test...\n")

    if login():
        get_root_folders()
    else:
        print("\nLogin failed. Root folder test skipped.")