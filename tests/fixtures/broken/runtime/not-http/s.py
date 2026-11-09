import socketserver
class H(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b"welcome to the shell\n> ")
        self.rfile.readline()
socketserver.ThreadingTCPServer(("0.0.0.0", 1337), H).serve_forever()
