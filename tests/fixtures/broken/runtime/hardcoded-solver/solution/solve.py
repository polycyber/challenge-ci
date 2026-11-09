import requests
print(requests.get("http://localhost:8000/flag", timeout=5).text)
