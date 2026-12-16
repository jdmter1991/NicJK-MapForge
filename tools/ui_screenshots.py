"""The README pictures: opens the running tool's interface in a headless Edge and saves screenshots of it.
  python tools/ui_screenshots.py [job id to show]      (the tool must be running: MapForge.bat)
Writes docs/screenshots/{queue_done,new_map,settings}.png."""
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mapforge import cdp, config, procs  # noqa: E402

OUT = os.path.join(config.ROOT, "docs", "screenshots")
EDGE = next(p for p in (r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", r"C:\Program Files\Microsoft\Edge\Application\msedge.exe") if os.path.isfile(p))
PORT = 9333
URL = "http://127.0.0.1:%d/" % int(config.load().get("port") or 8765)


class Page:
    def __init__(self):
        t = json.loads(urllib.request.urlopen("http://127.0.0.1:%d/json" % PORT).read())
        p = next(x for x in t if x["type"] == "page" and x["url"].startswith(URL))
        self.ws = cdp._WS(p["webSocketDebuggerUrl"], 60)
        self.n = 0

    def send(self, method, **params):
        self.n += 1
        self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        while True:
            m = json.loads(self.ws.recv())
            if m.get("id") == self.n:
                return m.get("result", {})

    def js(self, expr):
        return self.send("Runtime.evaluate", expression=expr, awaitPromise=True, returnByValue=True)

    def wait(self, expr, timeout=60):
        """until the JS expression is true"""
        end = time.time() + timeout
        while time.time() < end:
            v = self.js(expr).get("result", {}).get("value")
            if v:
                return v
            time.sleep(0.5)
        print("(timed out waiting for %s)" % expr)

    def shot(self, name):
        r = self.send("Page.captureScreenshot", format="png")
        with open(os.path.join(OUT, name), "wb") as f:
            f.write(base64.b64decode(r["data"]))
        print("saved", name)


def main():
    os.makedirs(OUT, exist_ok=True)
    prof = tempfile.mkdtemp(prefix="mf_shots_")
    edge = subprocess.Popen([EDGE, "--headless=new", "--remote-debugging-port=%d" % PORT, "--remote-allow-origins=*",
                             "--user-data-dir=" + prof, "--window-size=1500,1000", "--hide-scrollbars", URL])
    try:
        for _ in range(40):
            try:
                urllib.request.urlopen("http://127.0.0.1:%d/json" % PORT, timeout=1)
                break
            except OSError:
                time.sleep(0.5)
        time.sleep(3)
        pg = Page()
        pg.send("Emulation.setDeviceMetricsOverride", width=1500, height=1000, deviceScaleFactor=1, mobile=False)
        pg.send("Page.reload", ignoreCache=True)
        time.sleep(3)
        job = sys.argv[1] if len(sys.argv) > 1 else None
        pg.wait("!!document.querySelector('.job') && !/not running|\.\.\./.test(document.querySelector('#wowPill').textContent)")
        sel = '.job[data-id="%s"]' % job if job else '.job'
        pg.js("document.querySelector('%s')?.click()" % sel.replace("'", "\'"))
        pg.wait("!document.querySelector('#detail').classList.contains('hidden') && [...document.querySelectorAll('#dResults img')].every(i => i.complete)")
        time.sleep(1)
        pg.shot("queue_done.png")
        # the new-map form with a map picked and its tiles
        pg.js("""(async () => { document.querySelector('#mapsLoad').click(); for (let i = 0; i < 60 && !document.querySelector('#mapList .m'); i++) await new Promise(r => setTimeout(r, 500));
            const s = document.querySelector('#mapSearch'); s.value = 'pantheon'; s.oninput();
            document.querySelector('#mapList .m')?.click(); document.querySelector('#fName').value = 'wow_seatofpantheon';
            document.querySelector('#tilesLoad').click(); })()""")
        pg.wait("!document.querySelector('#tilePicker').classList.contains('hidden')", 90)
        pg.js("document.querySelector('#tilesAll').click(); document.querySelector('#tilePicker').scrollIntoView()")
        time.sleep(1)
        pg.shot("new_map.png")
        pg.js("document.querySelector('#settingsBtn').click()")
        time.sleep(2)
        # no user names in published pictures
        pg.js(r"document.querySelectorAll('#setFields input').forEach(i => i.value = i.value.replace(/([A-Za-z]:[\\/]Users[\\/])[^\\/]+/i, '$1you'))")
        pg.shot("settings.png")
        # the DevoGI prebake tab with a few stock maps ticked
        pg.js("document.querySelector('#setCancel').click(); document.querySelector('#newTabs button[data-tab=\"prebake\"]').click()")
        pg.wait("!!document.querySelector('#pbList label.pb')", 120)
        pg.js("""const f = document.querySelector('#pbFilter'); f.value = 'mp/'; f.oninput();
            [...document.querySelectorAll('#pbList input[data-p]')].filter(i => /duel[1-3]$|ffa5$/.test(i.dataset.p)).forEach(i => i.click());""")
        time.sleep(1)
        pg.shot("prebake.png")
        # the Blender map tab (Naboo Theed recipe) with the finished Naboo job selected
        pg.js("document.querySelector('#newTabs button[data-tab=\"blend\"]').click()")
        pg.wait("!!document.querySelector('#rcName option')", 30)
        pg.js("const j = [...document.querySelectorAll('.job')].find(e => e.textContent.includes('Naboo')); j?.click(); j?.scrollIntoView()")
        pg.wait("[...document.querySelectorAll('#dResults img')].every(i => i.complete)")
        time.sleep(1)
        pg.shot("blend.png")
    finally:
        try:  # close the whole headless browser (ending the launcher alone leaves it running on the port)
            v = json.loads(urllib.request.urlopen("http://127.0.0.1:%d/json/version" % PORT, timeout=3).read())
            ws = cdp._WS(v["webSocketDebuggerUrl"], 10)
            ws.send(json.dumps({"id": 1, "method": "Browser.close"}))
            ws.close()
        except Exception:
            pass
        procs.kill_tree(edge.pid)


if __name__ == "__main__":
    main()
