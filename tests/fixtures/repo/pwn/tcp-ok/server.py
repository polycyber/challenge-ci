import socketserver

class H(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b"magic word? ")
        if self.rfile.readline().strip() == b"please":
            self.wfile.write(b"ctf{tcp_ok}\n")
        else:
            self.wfile.write(b"no\n")

socketserver.ThreadingTCPServer.allow_reuse_address = True
socketserver.ThreadingTCPServer(("0.0.0.0", 1337), H).serve_forever()
