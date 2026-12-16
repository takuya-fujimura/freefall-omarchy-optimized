import csv
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch
from round1 import Replay, allowed, verdict, STAGES, URL, VIEW


class Smoke(unittest.TestCase):
    def test_approvals(self):
        v = dict(boxes={"amber": [5, 5, 35, 35]}, focus="search", query="")
        for x, y, ok in [(110, -10, True), (105, -10, False), (0, 0, False)]:
            self.assertEqual(allowed("amber", f"click 1 2 → desktop ({x}, {y})", v, (100, -20)), ok)
        self.assertTrue(allowed("type Birch", "type Birch", v, (0, 0)))
        self.assertFalse(allowed("type Birch", "type Birch! ", v, (0, 0)))
        self.assertFalse(allowed("type sample", "type sample", v, (0, 0)))
        for n in (4, 7, 9, 10):
            self.assertEqual(STAGES[n - 1], [])

    def test_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            r = Replay(Path(d) / "run")
            r.n = 2
            with patch(
                "urllib.request.urlopen",
                side_effect=urllib.error.HTTPError("", 409, "busy", {}, io.BytesIO(b'{"error":"busy"}')),
            ):
                with self.assertRaises(urllib.error.HTTPError):
                    r.api("/confirm", id="secret", approved=False)
            r.save()
            with (r.out / "results.csv").open() as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 10)
            self.assertEqual(rows[1]["http"], "409")
            log = (r.out / "events.jsonl").read_text()
            self.assertNotIn("secret", log)
            self.assertEqual(json.loads(log)["status"], 409)

    def test_effects(self):
        self.assertFalse(verdict(7, dict(overflow=0, y=0, events=["wheel"]), {}))
        self.assertTrue(verdict(7, dict(overflow=90, y=40, events=["wheel"]), {}))
        self.assertFalse(verdict(10, dict(events=["keydown"]), dict(active=False, phase="idle")))
        self.assertFalse(verdict(4, dict(events=["pointerdown"]), {}))

    def test_fixture(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            b = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True)
            page = b.new_page(viewport={"width": 1600, "height": 1400})
            page.goto(URL)
            with tempfile.TemporaryDirectory() as d:
                r = Replay(Path(d) / "run")
                pos = {}

                def fake_run(args, **kw):
                    import re

                    x, y = map(int, re.findall(r"\d+", args[-1]))
                    pos.update(x=x, y=y)
                    page.mouse.move(x, y)

                def read(name):
                    return pos.copy() if name == "cursorpos" else dict(pid=1, address="a", at=[0, 0], size=[1600, 1400])

                with patch("round1.hypr", read), patch("round1.subprocess.run", fake_run), patch("round1.time.sleep"):
                    r.setup(page, 1)
                self.assertEqual(r.offset, (0, 0))
            page.evaluate("window.observed=[]")
            for n, steps in enumerate(STAGES, 1):
                page.reload()
                page.evaluate("window.observed=[]")
                for action in steps:
                    view = page.evaluate(VIEW)
                    if action.startswith("type"):
                        self.assertTrue(allowed(action, action, view, (0, 0)))
                        page.keyboard.type(action.split()[1])
                    else:
                        l, t, r, d = view["boxes"][action]
                        x, y = round((l + r) / 2), round((t + d) / 2)
                        self.assertTrue(allowed(action, f"click 2 2 → desktop ({x}, {y})", view, (0, 0)))
                        page.mouse.click(x, y)
                if steps:
                    self.assertTrue(verdict(n, page.evaluate(VIEW), {}), n)
            b.close()
