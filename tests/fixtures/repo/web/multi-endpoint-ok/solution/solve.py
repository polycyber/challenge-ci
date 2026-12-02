#!/usr/bin/env python3
"""Needs both endpoints in the connection info: the website, then the tcp port (show_tcp_ports)."""
import os, socket, urllib.request

lines = os.environ["CONNECTION_INFO"].split()
web = next(l for l in lines if l.startswith("http"))
tcp = next(l for l in lines if l.startswith("tcp://"))
assert b"tcp service" in urllib.request.urlopen(web, timeout=10).read()
host, port = tcp[len("tcp://"):].rsplit(":", 1)
with socket.create_connection((host, int(port)), timeout=10) as s:
    print(s.recv(200).decode().strip())
