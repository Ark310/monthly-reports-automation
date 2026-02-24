import requests

url = "YOUR_REPORTING_SERVER_URL/(YOUR_SESSION_TOKEN)/SWIGetVersions"

try:
    response = requests.post(url, timeout=10, verify=False)

    print("Status Code:", response.status_code)
    print("Response:", response.text)

except Exception as e:
    print("Connection Failed:")
    print(e)