"""A small Chrome DevTools Protocol client (standard library only) for driving a running wow.export (NW.js) build:
the same thing the batch scripts did with tools/cdp.js. Each call opens its own connection."""
import base64
import json
import os
import socket
import struct
import urllib.request

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "wowexport_scripts")


class CDPError(Exception):
    pass


def targets(port, timeout=2.0):
    with urllib.request.urlopen("http://127.0.0.1:%d/json" % port, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def page(port):
    t = targets(port)
    for x in t:
        if x.get("type") == "page" and x.get("url", "").endswith("src/index.html"):
            return x
    raise CDPError("wow.export's page is not open on port %d" % port)


class _WS:
    def __init__(self, url, timeout):
        assert url.startswith("ws://")
        hostport, _, path = url[5:].partition("/")
        host, _, prt = hostport.partition(":")
        self.s = socket.create_connection((host, int(prt or 80)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = ("GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n") % (path, hostport, key)
        self.s.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            c = self.s.recv(4096)
            if not c:
                raise CDPError("websocket handshake failed")
            head += c
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise CDPError("websocket handshake refused: " + head.split(b"\r\n")[0].decode(errors="replace"))
        self.buf = head.split(b"\r\n\r\n", 1)[1]

    def _read(self, n):
        while len(self.buf) < n:
            c = self.s.recv(1 << 20)
            if not c:
                raise CDPError("connection closed")
            self.buf += c
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, text):
        data = text.encode("utf-8")
        hdr = bytearray([0x81])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126); hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | 127); hdr += struct.pack(">Q", n)
        mask = os.urandom(4)
        hdr += mask
        self.s.sendall(bytes(hdr) + bytes(b ^ mask[i & 3] for i, b in enumerate(data)))

    def recv(self):
        msg = b""
        while True:
            b0, b1 = self._read(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            if b1 & 0x80:
                mask = self._read(4)
                payload = bytes(b ^ mask[i & 3] for i, b in enumerate(self._read(n)))
            else:
                payload = self._read(n)
            op = b0 & 0x0F
            if op == 8:
                raise CDPError("connection closed by wow.export")
            if op in (9, 10):
                continue
            msg += payload
            if b0 & 0x80:
                return msg.decode("utf-8")

    def close(self):
        try:
            self.s.close()
        except OSError:
            pass


def evaluate(port, body, timeout=60.0):
    """Run JS (the body of an async function; 'return x' gives the result) in wow.export's page."""
    p = page(port)
    ws = _WS(p["webSocketDebuggerUrl"], timeout)
    try:
        ws.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {
            "expression": "(async () => { %s })()" % body, "awaitPromise": True, "returnByValue": True}}))
        while True:
            m = json.loads(ws.recv())
            if m.get("id") == 1:
                break
    finally:
        ws.close()
    if "error" in m:
        raise CDPError(m["error"].get("message", str(m["error"])))
    r = m.get("result", {})
    if "exceptionDetails" in r:
        d = r["exceptionDetails"]
        raise CDPError((d.get("exception") or {}).get("description") or d.get("text") or "exception")
    return (r.get("result") or {}).get("value")


def script(port, name, args=None, timeout=60.0):
    """Run wowexport_scripts/<name>.js with 'const A = <args as JSON>;' in front."""
    with open(os.path.join(SCRIPTS, name + ".js"), encoding="utf-8") as f:
        body = f.read()
    v = evaluate(port, "const A = %s;\n%s" % (json.dumps(args or {}), body), timeout)
    if isinstance(v, str) and v[:1] in "{[":
        try:
            return json.loads(v)
        except ValueError:
            pass
    return v
