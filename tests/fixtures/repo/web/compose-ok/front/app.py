import http.server, urllib.request

class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = urllib.request.urlopen("http://back:9000/").read() if self.path == "/flag" else b"hello"
        self.send_response(200); self.end_headers(); self.wfile.write(body)

http.server.ThreadingHTTPServer(("0.0.0.0", 8080), H).serve_forever()
