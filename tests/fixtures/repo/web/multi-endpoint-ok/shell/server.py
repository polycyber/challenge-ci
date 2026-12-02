import os, socketserver

class H(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(os.environ["FLAG"].encode() + b"\n")

class S(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

S(("0.0.0.0", 1337), H).serve_forever()
