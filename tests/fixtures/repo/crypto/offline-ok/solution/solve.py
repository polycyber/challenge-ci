import base64
import os

with open(os.path.join(os.environ["CHALLENGE_DIR"], "handout", "cipher.txt")) as fh:
    print(base64.b64decode(fh.read()).decode())
