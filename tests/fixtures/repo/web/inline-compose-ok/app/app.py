import http.server, os

class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(os.environ.get("FLAG", "no flag").encode())

http.server.ThreadingHTTPServer(("0.0.0.0", 8000), H).serve_forever()
