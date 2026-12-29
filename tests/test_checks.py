"""Offline tests: the data files are well formed and replies are judged correctly. Run: python -m unittest discover tests"""
import csv, pathlib, re, sys, unittest
from urllib.parse import urlparse
ROOT = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT/"scripts"))
import check, build

class Data(unittest.TestCase):
    def test_sources(self):
        src = check.load(); self.assertEqual(len(src), len({s["id"] for s in src}))
        for s in src:
            with self.subTest(s["id"]):
                for k in ("name", "group", "holds", "url", "tips"): self.assertTrue(s[k])
                self.assertEqual("limit" in s, "limit_url" in s)
                self.assertEqual(any("keys" in c for c in s["checks"]), "key_help" in s)
                self.assertEqual(len(s["checks"]), len({c["n"] for c in s["checks"]}))
                for c in s["checks"]:
                    self.assertTrue(urlparse(c["u"]).hostname); re.compile(c["x"]); self.assertIn(c.get("role", "main"), ("main", "mirror", "copy"))
                    used = set(re.findall(r"\{([A-Z][A-Z0-9_]+)\}", " ".join(c.get(k, "") for k in ("header", "user", "data"))))
                    self.assertEqual(used, set(c.get("keys", []))); self.assertNotIn("{", c["u"])
    def test_groups_are_contiguous(self):
        g = [s["group"] for s in check.load()]; self.assertEqual(len(set(g)), 1+sum(a != b for a, b in zip(g, g[1:])))
    def test_surveys(self):
        ids = {s["id"] for s in check.load()}; rows = build.surveys(); self.assertEqual(len(rows), len({r["name"].lower() for r in rows}))
        for r in rows:
            with self.subTest(r["name"]): self.assertIn(r["access"], build.ACCESS); self.assertTrue(r["source"] == "" or r["source"] in ids); self.assertTrue(r["url"].startswith("http"))
    def test_workflow_passes_every_key(self):
        text = (ROOT/".github/workflows/health.yml").read_text("utf8")
        for k in {k for s in check.load() for c in s["checks"] for k in c.get("keys", [])}: self.assertIn(f"{k}: ${{{{ secrets.{k} }}}}", text)

class Judge(unittest.TestCase):
    c = dict(n="t", u="https://x.org", x="hello"); k = dict(c, keys=["K_X"])
    def test_states(self):
        for want, args in [("up", (self.c, 0, 200, "say hello")), ("up", (self.c, 28, 200, "hello, then cut off")), ("down", (self.c, 0, 200, "nothing")), ("down", (self.c, 28, 0, "")), ("down", (self.c, 0, 503, "hello")),
                           ("down", (self.c, 0, 200, "<title>LTA down for maintenance</title> hello")), ("down", (self.c, 0, 200, "hello, currently offline for maintenance")),
                           ("up", (self.c, 0, 200, "hello. Another service is currently unavailable")), ("refused", (self.c, 0, 403, "")), ("refused", (self.c, 0, 429, "")), ("down", (self.c, 0, 403, "archive is temporarily unavailable")), ("refused", (self.k, 0, 401, ""))]:
            with self.subTest(args=args[1:]): self.assertEqual(check.judge(*args)[0], want)
    def test_no_key(self): self.assertEqual(check.run(self.k, (1, 1), {"K_X": " "})["state"], "key_needed")
    def test_overall(self):
        m, r = {}, dict(role="mirror")
        for want, cs, st in [("up", [m, r], ["up", "up"]), ("mirror", [m, r], ["down", "up"]), ("partial", [m, r], ["up", "down"]), ("down", [m, r], ["down", "down"]), ("up", [m, m], ["up", "key_needed"]),
                             ("key_needed", [m], ["key_needed"]), ("refused", [m], ["refused"]), ("partial", [r, r], ["down", "up"]), ("down", [m, m], ["down", "key_needed"])]:
            with self.subTest(want=want, st=st): self.assertEqual(check.overall(cs, [dict(state=s) for s in st]), want)
    def test_quote(self): self.assertEqual(check.quote('a"b\\c'), '"a\\"b\\\\c"')

if __name__ == "__main__": unittest.main()
