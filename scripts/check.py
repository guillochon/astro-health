"""Run every check in data/sources.toml and write data/status.json. Python 3.11+ and curl, nothing else.

Usage: python scripts/check.py [source_id ...]    (no ids = check everything)
       python scripts/check.py --record           (check everything and add today to data/history.json)

Each check is one fixed HTTP request with a hard time limit. All run in parallel. Those that fail are
tried once more, with a longer limit, so one dropped connection is not reported as an outage."""
import concurrent.futures as cf, datetime as dt, json, os, pathlib, re, subprocess, sys, tempfile, time, tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCES, STATUS = ROOT/"data"/"sources.toml", ROOT/"data"/"status.json"
HISTORY, KEEP_DAYS = ROOT/"data"/"history.json", 730
AGENT = "astro-health/1.0 (daily availability check)"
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

def judge(c, code, http, body):
    """Turn a reply into (state, note). States: up, down, refused, key_needed."""
    found = re.search(c["x"], body)
    if http == 200 and found and not DOWN_TEXT.search(body): return "up", ""   # also when a long download was cut off
    if code: return "down", CURL_ERR.get(code, f"Connection failed (curl {code})")
    if http != 200 and re.search(r"(?i)temporarily unavailable", body): return "down", f"Says it is temporarily unavailable (HTTP {http})"
    if http in (401, 403) and c.get("keys"): return "refused", f"Key was refused (HTTP {http})"
    if http in (401, 403, 429): return "refused", f"Answers, but refuses this checker (HTTP {http})"
    if http != 200: return "down", f"HTTP {http}"
    if DOWN_TEXT.search(body): return "down", "Shows a maintenance or outage page"
    return "down", "Answers, but not with the expected content"

def run(c, limits, env):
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

def record(day, results):
    """Add one letter per check for this day: U up, D down, - not known. A second run on the same day replaces the first."""
    h = json.loads(HISTORY.read_text("utf8")) if HISTORY.exists() else {"days": [], "checks": {}}
    again = bool(h["days"]) and h["days"][-1] == day; before = len(h["days"])-again
    out = {k: (h["checks"].get(k, "")[:before].rjust(before, "-")+dict(up="U", down="D").get(st, "-"))[-KEEP_DAYS:] for k, st in results.items()}
    days = (h["days"][:before]+[day])[-KEEP_DAYS:]
    HISTORY.write_text(json.dumps(dict(days=days, checks=out), ensure_ascii=False, indent=1)+"\n", encoding="utf8", newline="\n")

def main(args):
    ids = [a for a in args if a != "--record"]
    os.environ.setdefault("LC_ALL", "C.UTF-8")
    sources = [s for s in load() if not ids or s["id"] in ids]
    jobs = [(s["id"], c) for s in sources for c in s["checks"]]
    old = json.loads(STATUS.read_text("utf8")) if STATUS.exists() else {"sources": {}}
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"); start = time.monotonic(); res = {}
    def batch(todo, limits, workers):
        with cf.ThreadPoolExecutor(workers) as pool:
            for (sid, c), r in zip(todo, pool.map(lambda j: run(j[1], limits, os.environ), todo)): res[sid, c["n"]] = r
    batch(jobs, FIRST, WORKERS)
    again = [(sid, c) for sid, c in jobs if res[sid, c["n"]]["state"] == "down"]
    if again: time.sleep(PAUSE); batch(again, RETRY, WORKERS)
    out = dict(old["sources"]) if ids else {}
    for s in sources:
        before = {c["name"]: c for c in old["sources"].get(s["id"], {}).get("checks", [])}; rows = []
        for c in s["checks"]:
            r = res[s["id"], c["n"]]; b = before.get(c["n"])
            since = b["since"] if b and b["state"] == r["state"] else now
            rows.append(dict(name=c["n"], role=c.get("role", "main"), **r, since=since))
        out[s["id"]] = dict(state=overall(s["checks"], [res[s["id"], c["n"]] for c in s["checks"]]), checks=rows)
    STATUS.write_text(json.dumps(dict(checked=now, sources=out), ensure_ascii=False, indent=1)+"\n", encoding="utf8", newline="\n")
    if "--record" in args and not ids: record(now[:10], {f"{sid}/{c['n']}": res[sid, c["n"]]["state"] for sid, c in jobs})
    print(f"{len(jobs)} checks, {len(again)} tried twice, {time.monotonic()-start:.0f} s")
    for sid, c in jobs:
        r = res[sid, c["n"]]
        if r["state"] != "up": print(f"{r['state']:10} {sid:12} {c['n']:28} {r['note']}")

if __name__ == "__main__": main(sys.argv[1:])
