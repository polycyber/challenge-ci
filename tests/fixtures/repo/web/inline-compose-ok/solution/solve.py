import os, urllib.request
print(urllib.request.urlopen(os.environ["CHALLENGE_URL"], timeout=10).read().decode())
