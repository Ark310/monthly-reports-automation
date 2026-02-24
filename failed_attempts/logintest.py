import requests

# 🔹 REPLACE THIS with your correct reporting portal base URL
# It MUST end with a trailing slash /
BASE_URL = "YOUR_REPORTING_SERVER_URL/(YOUR_SESSION_TOKEN)/"

# 🔹 REPLACE THESE with real credentials
USERNAME = "YOUR_USERNAME_HERE"
PASSWORD = "samplepassword"


def test_login():
    url = BASE_URL + "SWILogin"

    payload = {
        "user": USERNAME,
        "password": PASSWORD
    }

    try:
        response = requests.post(url, data=payload, timeout=15)

        print("Status Code:", response.status_code)

        # Try parsing JSON
        try:
            data = response.json()
        except:
            print("❌ Response is not valid JSON:")
            print(response.text)
            return

        if data.get("error"):
            print("❌ Login Failed:")
            print("Error:", data["error"])
        else:
            print("✅ Login Successful!")
            print("User:", data.get("name"))
            print("Session ID:", data.get("sessionId"))

    except Exception as e:
        print("❌ Connection Failed:")
        print(e)


if __name__ == "__main__":
    test_login()