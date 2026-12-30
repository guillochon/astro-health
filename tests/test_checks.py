"""Offline tests: the data files are well formed and replies are judged correctly. Run: python -m unittest discover tests"""
import datetime as dt, json, pathlib, re, sys, tempfile, unittest
from urllib.parse import urlparse
ROOT = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT/"scripts"))
import check, build
TODAY = dt.date.today()+dt.timedelta(days=1)   # a day of slack for time zones

class Data(unittest.TestCase):
    def test_sources(self):
        src = check.load(); self.assertEqual(len(src), len({s["id"] for s in src}))
        for s in src:
            with self.subTest(s["id"]):
                for k in ("name", "group", "holds", "url", "tips"): self.assertTrue(s[k])
                self.assertEqual("limit" in s, "limit_url" in s); self.assertEqual("agents" in s, "agents_url" in s)
                self.assertTrue("agents_read" in s or "agents_unread" in s and "agents" not in s)   # every service has been looked at, or says it could not be
                if "agents_read" in s: self.assertIs(type(s["agents_read"]), dt.date); self.assertLessEqual(s["agents_read"], TODAY)
                hosts = {urlparse(u).hostname for u in [s["url"], s.get("agents_url", s["url"])]+[c["u"] for c in s["checks"]]}
                self.assertLessEqual(set(s.get("agents_unread", [])), hosts)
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
            with self.subTest(r["name"]): self.assertIn(r["access"], build.ACCESS); self.assertTrue(r["source"] == "" or r["source"] in ids); self.assertTrue(r["url"].startswith("http")); self.assertEqual(bool(r["agents"]), bool(r["agents_url"])); self.assertTrue(r["agents_read"] or not r["agents"]); self.assertTrue(not r["agents_read"] or dt.date.fromisoformat(r["agents_read"]) <= TODAY)
    def test_pages_build(self):
        checked, src, sv = build.gather(); text, page = build.llms(checked, src, sv), build.page(checked, src, sv)
        for s in src.values(): self.assertIn(f"#### {s['name']}\n", text); self.assertIn(f'id="{s["id"]}"', page)
        self.assertEqual(text.count("own notice for agents, in our words:")+text.count("own notice for agents: "), len(src))
    def test_workflow_passes_every_key(self):
        text = (ROOT/".github/workflows/health.yml").read_text("utf8")
        for s in check.load():
            for c in s["checks"]:
                for k in c.get("keys", []): (self.assertNotIn if "from" in c else self.assertIn)(f"{k}: ${{{{ secrets.{k} }}}}", text)

class Outside(unittest.TestCase):
    def test_other_machine(self):
        c = dict(n="API", u="https://x.org", x="ok", **{"from": "there"}); src = [dict(id="a", checks=[c, dict(n="Web", u="https://x.org", x="ok")])]
        self.assertEqual(check.run(c, (1, 1), {})["state"], "refused")   # never contacted from here
        base = {"a/API": check.elsewhere(c), "a/Web": dict(state="down", note="", seconds=1)}; now = check.dt.datetime(2027, 1, 1, 12, tzinfo=check.dt.timezone.utc)
        def got(when="2027-01-01T11:00Z", place="there", state="up"):
            r = dict(state=state, note="", seconds=1)
            return check.outside(base, src, json.dumps({"from": place, "checked": when, "results": {"a/API": r, "a/Web": r}}), now)
        self.assertEqual((got()["a/API"]["state"], got()["a/Web"]["state"]), ("up", "down"))   # only its own checks are taken
        for bad in (got("2027-01-01T01:00Z"), got("2027-01-02T01:00Z"), got(place="other"), got(state="<b>"), check.outside(base, src, "", now), check.outside(base, src, "[]", now)): self.assertEqual(bad, base)

class Reliability(unittest.TestCase):
    def test_score(self):
        U = "U"
        for logs, band, score, events in [([U*55], "unknown", None, 0), ([U*56], "steady", 100, 0), ([U*70+"D"*10+U*20], "fragile", 90, 1), ([U*98+"DD"], "mostly steady", 98, 1), (["D"*60], "fragile", 0, 1),
                                          ([U*300+"DU"*5+U*50], "fragile", 98.6, 5), ([U*30+"-"*3+U*30], "steady", 100, 0), ([U*100+"D-D"+U*200], "steady", 99.3, 1), (["D"*500+U*360], "steady", 100, 0),
                                          ([U*60, "D"*60], "fragile", 50, 1), (["-"*60], "unknown", None, 0), ([], "unknown", None, 0)]:
            with self.subTest(logs=logs): r = build.reliability(logs); self.assertEqual((r["band"], r["score"], r["down_events"]), (band, score, events))
    def test_record(self):
        old = check.HISTORY
        with tempfile.TemporaryDirectory() as d:
            check.HISTORY = pathlib.Path(d)/"h.json"
            try:
                check.record("t1", {"a/x": "up"}); check.record("t2", {"a/x": "down", "b/y": "up"}); check.record("t3", {"a/x": "up", "b/y": "key_needed"})
                h = json.loads(check.HISTORY.read_text("utf8")); self.assertEqual(h, {"runs": ["t1", "t2", "t3"], "checks": {"a/x": "UDU", "b/y": "-U-"}})
            finally: check.HISTORY = old

class Judge(unittest.TestCase):
    c = dict(n="t", u="https://x.org", x="hello"); k = dict(c, keys=["K_X"])
    def test_states(self):
        for want, args in [("up", (self.c, 0, 200, "say hello")), ("up", (self.c, 28, 200, "hello, then cut off")), ("down", (self.c, 0, 200, "nothing")), ("down", (self.c, 28, 0, "")), ("down", (self.c, 0, 503, "hello")),
                           ("down", (self.c, 0, 200, "<title>LTA down for maintenance</title> hello")), ("down", (self.c, 0, 200, "hello, currently offline for maintenance")),
                           ("up", (self.c, 0, 200, "hello. Another service is currently unavailable")), ("refused", (self.c, 0, 403, "")), ("refused", (self.c, 0, 429, "")), ("down", (self.c, 0, 403, "archive is temporarily unavailable")), ("refused", (self.k, 0, 401, "")), ("refused", (dict(self.c, blocked=True), 28, 0, "")), ("down", (dict(self.c, blocked=True), 0, 500, ""))]:
            with self.subTest(args=args[1:]): self.assertEqual(check.judge(*args)[0], want)
    def test_no_key(self): self.assertEqual(check.run(self.k, (1, 1), {"K_X": " "})["state"], "key_needed")
    def test_overall(self):
        m, r = {}, dict(role="mirror")
        for want, cs, st in [("up", [m, r], ["up", "up"]), ("mirror", [m, r], ["down", "up"]), ("partial", [m, r], ["up", "down"]), ("down", [m, r], ["down", "down"]), ("up", [m, m], ["up", "key_needed"]),
                             ("key_needed", [m], ["key_needed"]), ("refused", [m], ["refused"]), ("partial", [r, r], ["down", "up"]), ("down", [m, m], ["down", "key_needed"])]:
            with self.subTest(want=want, st=st): self.assertEqual(check.overall(cs, [dict(state=s) for s in st]), want)
    def test_combine(self):
        r = lambda s: dict(state=s); first = {"a": r("down"), "b": r("up"), "c": r("refused"), "d": r("key_needed"), "e": r("down")}
        got = check.combine([first, {"a": r("up"), "c": r("down"), "e": r("down")}, {"a": r("down"), "e": r("refused")}])
        self.assertEqual({k: v["state"] for k, v in got.items()}, dict(a="up", b="up", c="refused", d="key_needed", e="refused"))
    def test_queue(self):   # checks that share a queue never overlap and keep their distance
        import time; spans, real = [], check.run
        def fake(c, *_): t = time.monotonic(); time.sleep(0.05); spans.append((t, time.monotonic())); return dict(state="up", note="", seconds=0)
        check.run = fake
        try: res = check.check_all([dict(id="a", checks=[dict(n=str(i), queue="q", gap=0.05) for i in range(4)])])
        finally: check.run = real
        spans.sort(); self.assertEqual(len(res), 4)
        for (_, end), (begin, _) in zip(spans, spans[1:]): self.assertGreaterEqual(begin-end, 0.045)
    def test_quote(self): self.assertEqual(check.quote('a"b\\c'), '"a\\"b\\\\c"')

if __name__ == "__main__": unittest.main()
