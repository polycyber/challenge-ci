import os, threading, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"POST /report url=...")

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        url = urllib.parse.parse_qs(self.rfile.read(n).decode()).get("url", [""])[0]
        sep = "&" if "?" in url else "?"
        # the "bot": visits the reported URL with the flag
        threading.Thread(target=lambda: urllib.request.urlopen(f"{url}{sep}flag={os.environ['FLAG']}", timeout=10)).start()
        self.send_response(202); self.end_headers()

ThreadingHTTPServer(("0.0.0.0", 5000), H).serve_forever()
