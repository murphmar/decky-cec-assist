"""Sends one Chrome DevTools command to a Steam CEF page over the local debugger.

Standard library only. Used to take the README's screenshots on the Steam Machine.

Usage:
  python3 cef_cdp.py <page title> eval '<expression>'
  python3 cef_cdp.py <page title> shot <out.png>
"""

import base64
import json
import os
import socket
import struct
import sys
import urllib.request

title, mode, arg = sys.argv[1:4]
targets = json.load(urllib.request.urlopen("http://127.0.0.1:8080/json", timeout=5))
url = next(t["webSocketDebuggerUrl"] for t in targets if t["title"] == title)
path = url.split("127.0.0.1:8080", 1)[1]

sock = socket.create_connection(("127.0.0.1", 8080), timeout=15)
key = base64.b64encode(os.urandom(16)).decode()
sock.sendall(
    (
        f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:8080\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
    ).encode()
)
resp = b""
while b"\r\n\r\n" not in resp:
    resp += sock.recv(4096)
assert b" 101 " in resp.split(b"\r\n", 1)[0], resp[:200]
buf = resp.split(b"\r\n\r\n", 1)[1]


def send(obj):
    data = json.dumps(obj).encode()
    mask = os.urandom(4)
    header = bytes([0x81])
    n = len(data)
    if n < 126:
        header += bytes([0x80 | n])
    elif n < 65536:
        header += bytes([0x80 | 126]) + struct.pack(">H", n)
    else:
        header += bytes([0x80 | 127]) + struct.pack(">Q", n)
    sock.sendall(header + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))


def recv_exact(n):
    global buf
    while len(buf) < n:
        chunk = sock.recv(65536)
        if not chunk:
            raise EOFError
        buf += chunk
    out, buf = buf[:n], buf[n:]
    return out


def recv():
    b1, b2 = recv_exact(2)
    n = b2 & 0x7F
    if n == 126:
        n = struct.unpack(">H", recv_exact(2))[0]
    elif n == 127:
        n = struct.unpack(">Q", recv_exact(8))[0]
    return json.loads(recv_exact(n))


if mode == "eval":
    method = "Runtime.evaluate"
    params = {"expression": arg, "awaitPromise": True, "returnByValue": True}
else:
    method, params = "Page.captureScreenshot", {"format": "png"}
send({"id": 1, "method": method, "params": params})
while True:
    msg = recv()
    if msg.get("id") == 1:
        if mode == "eval":
            print(json.dumps(msg.get("result"), indent=1)[:4000])
        else:
            with open(arg, "wb") as f:
                f.write(base64.b64decode(msg["result"]["data"]))
            print("saved", arg)
        break
sock.close()
