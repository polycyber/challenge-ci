import socketserver
socketserver.TCPServer(("127.0.0.1", 1337), socketserver.StreamRequestHandler).serve_forever()
