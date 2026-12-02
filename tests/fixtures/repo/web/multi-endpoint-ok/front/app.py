import http.server

class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"the flag is on the tcp service")

http.server.ThreadingHTTPServer(("0.0.0.0", 8080), H).serve_forever()
