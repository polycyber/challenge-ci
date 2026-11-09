import os
import requests

url = os.environ["CHALLENGE_URL"].rstrip("/")
print(requests.get(f"{url}/flag", timeout=10).text.strip())
