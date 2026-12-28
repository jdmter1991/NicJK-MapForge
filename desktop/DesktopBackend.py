"""MapForge desktop bridge. The host writes a line or closes stdin on exit."""
import sys
import threading
import time

from mapforge import config, server

port = int(config.load().get("port") or 8765)
url = "http://127.0.0.1:%d/" % port
if server.running_server(url):
    print("REUSE", flush=True)
    sys.exit(0)


class LocalHandler(server.Handler):
    def parse_request(self):
        if not super().parse_request():
            return False
        if self.headers.get("Host") != "127.0.0.1:%d" % port:
            self.send_error(403)
            return False
        if self.command == "POST" and self.headers.get("Origin") != url.rstrip("/"):
            self.send_error(403)
            return False
        return True


def close_when_idle():
    sys.stdin.readline()
    while True:
        app = server.APP
        with app.store.lock:
            busy = app.runner.active or app.runner.sleep_at or any(
                j["state"] in ("running", "paused") or
                (j["state"] == "queued" and app.store.queue_running)
                for j in app.store.jobs.values()
            )
        if not busy:
            httpd.shutdown()
            return
        time.sleep(2)


with server._Server(("127.0.0.1", port), LocalHandler) as httpd:
    server.APP = server.App()
    print("READY", flush=True)
    threading.Thread(target=close_when_idle, daemon=True).start()
    httpd.serve_forever()
