"""Run every check in data/sources.toml and write data/status.json. Python 3.11+ and curl, nothing else.

Usage: python scripts/check.py [source_id ...]    (no ids = check everything; --help lists the options)

Each check is one fixed HTTP request with a hard time limit. All run in parallel, except those that share a queue. Those that fail are
tried once more, with a longer limit, so one dropped connection is not reported as an outage.
The scheduled Action also repeats the failures from two other servers, because some servers cannot reach some sites."""
import argparse, concurrent.futures as cf, datetime as dt, json, os, pathlib, re, subprocess, tempfile, threading, time, tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCES, STATUS = ROOT/"data"/"sources.toml", ROOT/"data"/"status.json"
HISTORY, KEEP_RUNS = ROOT/"data"/"history.json", 1460   # a year at 4 runs a day
AGENT = "astro-health/1.0 (availability check; +https://github.com/guillochon/astro-health)"
OUTSIDE_HOURS = 9   # a result from another machine is ignored when older than this
WORKERS, FIRST, RETRY, PAUSE = 40, (7, 12), (10, 20), 3   # (connect, total) seconds
KEEP = 200_000   # bytes of the reply that are searched
# Pages that say "we are down" but answer 200
DOWN_TEXT = re.compile(r"(?i)\b(offline|down|closed)\s+for\s+(scheduled\s+|planned\s+)?maintenance|<title>[^<]*(downtime|maintenance|unavailable)")
CURL_ERR = {6: "Host name not found", 7: "Connection refused", 28: "Timed out", 35: "Secure connection failed",
            52: "Empty reply", 56: "Connection dropped", 60: "Bad security certificate"}

def quote(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'

def fill(text, env):
    return re.sub(r"\{([A-Z][A-Z0-9_]+)\}", lambda m: env[m[1]].strip(), text)

def request(c, limits, env, insecure=False):
    """Return (curl exit code, HTTP code, seconds, body). Secrets go to curl on stdin, never in arguments."""
    fd, name = tempfile.mkstemp(); os.close(fd)
    conf = [f"url = {quote(c['u'])}", f"output = {quote(name)}", 'write-out = "%{http_code}"', "silent", "location", "globoff", "compressed",
            "max-redirs = 6", f"connect-timeout = {limits[0]}", f"max-time = {limits[1]}", f"user-agent = {quote(AGENT)}"]
    for field, option in (("header", "header"), ("user", "user"), ("data", "data-raw"), ("method", "request")):
        if field in c: conf.append(f"{option} = {quote(fill(c[field], env))}")
    if insecure: conf.append("insecure")
    if "from" in c: conf.append("ipv4")   # the service knows that machine by its IPv4 address
    start = time.monotonic()
    try:
        p = subprocess.run([os.environ.get("CURL", "curl"), "-q", "-K", "-"], input="\n".join(conf).encode(), capture_output=True, timeout=limits[1]+5)
        code, http = p.returncode, int(p.stdout.decode() or 0)
    except subprocess.TimeoutExpired: code, http = 28, 0
    seconds = round(time.monotonic()-start, 1)
    try:
        with open(name, "rb") as f: body = f.read(KEEP).decode("utf-8", "replace")
    except OSError: body = ""
    try: os.unlink(name)
    except OSError: pass
    return code, http, seconds, body

def elsewhere(c):
    return dict(state="refused", note=f"Checked only from {c['from']}, which has sent no recent result", seconds=None)

def judge(c, code, http, body):
    """Turn a reply into (state, note). States: up, down, refused, key_needed."""
    found = re.search(c["x"], body)
    if http == 200 and found and not DOWN_TEXT.search(body): return "up", ""   # also when a long download was cut off
    if code in (7, 28) and c.get("blocked"): return "refused", "Does not answer GitHub's servers, though it has worked from elsewhere"
    if code: return "down", CURL_ERR.get(code, f"Connection failed (curl {code})")
    if http != 200 and re.search(r"(?i)temporarily unavailable", body): return "down", f"Says it is temporarily unavailable (HTTP {http})"
    if http in (401, 403) and c.get("keys"): return "refused", f"Key was refused (HTTP {http})"
    if http in (401, 403, 429): return "refused", f"Answers, but refuses this checker (HTTP {http})"
    if http != 200: return "down", f"HTTP {http}"
    if DOWN_TEXT.search(body): return "down", "Shows a maintenance or outage page"
    return "down", "Answers, but not with the expected content"

def run(c, limits, env, place=None):
    if c.get("from") != place: return elsewhere(c)
    if any(not env.get(k, "").strip() for k in c.get("keys", [])): return dict(state="key_needed", note="No key set, so not checked", seconds=None)
    code, http, seconds, body = request(c, limits, env)
    state, note = judge(c, code, http, body)
    if code == 60 and not c.get("keys"):   # bad certificate: is the service itself working? Never done with a key.
        code, http, seconds, body = request(c, limits, env, insecure=True)
        if judge(c, code, http, body)[0] == "up": state, note = "up", "Works, but its security certificate fails the usual test, so scripts may refuse it"
    return dict(state=state, note=note, seconds=seconds)

def overall(checks, results):
    """One word for a source: up, partial, mirror (only a mirror or copy works), down, refused or key_needed."""
    pairs = [(c.get("role", "main"), r["state"]) for c, r in zip(checks, results) if r["state"] != "key_needed"]
    if not pairs: return "key_needed"
    states = [s for _, s in pairs]; main = [s for role, s in pairs if role == "main"] or states
    if "down" not in states: return "up" if "up" in states else "refused"
    if "up" in main: return "partial"
    if "up" in states: return "mirror"
    return "refused" if "refused" in states else "down"

def load():
    return tomllib.loads(SOURCES.read_text("utf8"))["source"]

def record(when, results):
    """Add one letter per check for this run: U up, D down, - not known."""
    h = json.loads(HISTORY.read_text("utf8")) if HISTORY.exists() else {"runs": [], "checks": {}}
    n = len(h["runs"])
    out = {k: (h["checks"].get(k, "").rjust(n, "-")+dict(up="U", down="D").get(st, "-"))[-KEEP_RUNS:] for k, st in results.items()}
    HISTORY.write_text(json.dumps(dict(runs=(h["runs"]+[when])[-KEEP_RUNS:], checks=out), ensure_ascii=False, indent=1)+"\n", encoding="utf8", newline="\n")

def check_all(sources, only=None, place=None):
    """Run the checks in parallel and return {"source/check": result}. only = keys to run, default all.
    place = the machine this is, for the checks that name one in "from"; those run nowhere else."""
    jobs = [(f"{s['id']}/{c['n']}", c) for s in sources for c in s["checks"] if (only is None or f"{s['id']}/{c['n']}" in only) and (place is None or c.get("from") == place)]
    res, start = {}, time.monotonic()
    locks = {c["queue"]: threading.Lock() for _, c in jobs if "queue" in c}; last = {}
    def turn(c, limits):   # checks that share a queue run one at a time, "gap" seconds apart
        if "queue" not in c: return run(c, limits, os.environ, place)
        with locks[c["queue"]]:
            if c["queue"] in last: time.sleep(max(0, last[c["queue"]]+c.get("gap", 0)-time.monotonic()))
            try: return run(c, limits, os.environ, place)
            finally: last[c["queue"]] = time.monotonic()
    def batch(todo, limits):
        with cf.ThreadPoolExecutor(WORKERS) as pool:
            for (k, _), r in zip(todo, pool.map(lambda j: turn(j[1], limits), todo)): res[k] = r
    batch(jobs, FIRST)
    again = [j for j in jobs if res[j[0]]["state"] == "down"]
    if again: time.sleep(PAUSE); batch(again, RETRY)
    print(f"{len(jobs)} checks, {len(again)} tried twice, {time.monotonic()-start:.0f} s")
    return res

def combine(runs):
    """Merge results from several servers. Working from any one of them counts as up."""
    rank = dict(up=0, refused=1, down=2, key_needed=3); out = dict(runs[0])
    for more in runs[1:]:
        for k, r in more.items():
            if k in out and rank[r["state"]] < rank[out[k]["state"]]: out[k] = r
    return out

def outside(res, sources, text, now=None):
    """Fill in the checks that run on another machine, from the file it publishes. Anything missing, old or odd stays "refused"."""
    now = now or dt.datetime.now(dt.timezone.utc); out = dict(res)
    try:
        d = json.loads(text); age = now-dt.datetime.strptime(d["checked"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=dt.timezone.utc)
        if not dt.timedelta(minutes=-10) < age < dt.timedelta(hours=OUTSIDE_HOURS): return out
        for s in sources:
            for c in s["checks"]:
                r = d["results"].get(f"{s['id']}/{c['n']}")
                if "from" in c and d["from"] == c["from"] and r and r["state"] in ("up", "down", "refused", "key_needed"):
                    out[f"{s['id']}/{c['n']}"] = dict(state=r["state"], note=str(r["note"])[:200], seconds=r["seconds"] if isinstance(r["seconds"], (int, float)) else None)
    except (ValueError, KeyError, TypeError, AttributeError) as e: print(f"Outside results not usable: {type(e).__name__}")
    return out

def save(res, sources, partial, keep_history):
    """Write status.json (with the time each check entered its present state) and, if asked, the log."""
    old = json.loads(STATUS.read_text("utf8")) if STATUS.exists() else {"sources": {}}
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"); out = dict(old["sources"]) if partial else {}
    for s in sources:
        before = {c["name"]: c for c in old["sources"].get(s["id"], {}).get("checks", [])}; rows = []
        for c in s["checks"]:
            r = res[f"{s['id']}/{c['n']}"]; b = before.get(c["n"])
            rows.append(dict(name=c["n"], role=c.get("role", "main"), **r, since=b["since"] if b and b["state"] == r["state"] else now))
        out[s["id"]] = dict(state=overall(s["checks"], rows), checks=rows)
    STATUS.write_text(json.dumps(dict(checked=now, sources=out), ensure_ascii=False, indent=1)+"\n", encoding="utf8", newline="\n")
    if keep_history: record(now, {k: r["state"] for k, r in res.items()})
    for k, r in res.items():
        if r["state"] != "up": print(f"{r['state']:10} {k:42} {r['note']}")

def main():
    p = argparse.ArgumentParser(description="Check the services in data/sources.toml.")
    p.add_argument("ids", nargs="*", help="only these source ids (default: all)")
    p.add_argument("--raw", metavar="FILE", help="write bare results here and leave data/ alone")
    p.add_argument("--failed-in", metavar="FILE", help="with --raw: run only the checks that were not up in this file")
    p.add_argument("--combine", metavar="FILE", nargs="+", help="contact nothing: merge these bare results into data/")
    p.add_argument("--outside", metavar="FILE", help="with --combine: results published by the machine that runs the \"from\" checks")
    p.add_argument("--here", metavar="NAME", help="with --raw: run only the checks marked from = NAME, and add the time")
    p.add_argument("--record", action="store_true", help="add this run to data/history.json")
    a = p.parse_args(); read = lambda f: json.loads(pathlib.Path(f).read_text("utf8"))
    sources = [s for s in load() if not a.ids or s["id"] in a.ids]
    if a.combine:
        res = combine([read(f) for f in a.combine]); f = pathlib.Path(a.outside or "none")
        return save(outside(res, sources, f.read_text("utf8") if f.is_file() else ""), sources, False, a.record)
    only = {k for k, r in read(a.failed_in).items() if r["state"] in ("down", "refused")} if a.failed_in else None
    res = check_all(sources, only, a.here)
    if a.here: res = {"from": a.here, "checked": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "results": res}
    if a.raw: pathlib.Path(a.raw).write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf8")
    else: save(res, sources, bool(a.ids), a.record and not a.ids)

if __name__ == "__main__": main()
