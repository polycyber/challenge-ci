import http.server, os

class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(os.environ["FLAG"].encode())

http.server.ThreadingHTTPServer(("0.0.0.0", 9000), H).serve_forever()
