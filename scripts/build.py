"""Build site/ (index.html, llms.txt, health.json, sources.csv, surveys.csv) from data/. Standard library only, Python 3.11+."""
import csv, datetime as dt, html, io, json, pathlib, sys
from urllib.parse import urlparse
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from check import load, overall
ROOT = pathlib.Path(__file__).resolve().parent.parent
SITE, REPO = "https://guillochon.github.io/astro-health/", "https://github.com/guillochon/astro-health"
e = lambda s: html.escape(str(s), quote=True)
LABEL = dict(up="Up", partial="Partly down", mirror="Mirror only", down="Down", refused="Can't tell", key_needed="Key needed", unchecked="Not checked yet", none="Not checked")
ORDER = ["down", "mirror", "partial", "refused", "key_needed", "unchecked", "up"]
ACCESS = dict(data="Public data", login="Account needed", info="Project page", paper="Paper")
WINDOW, ENOUGH, STEADY, SOME, MANY = 360, 56, 99, 95, 5   # checks scored (90 days at 4 a day), checks needed (14 days), score bands, down events that make a service fragile
RULES = ["If a service's own notice for agents is stricter than these rules, follow the notice.",
 "Look at \"Down now\" before you start. If a service is down, use a mirror that is up or tell the user. Do not keep retrying it.",
 "Send one request at a time to each service, and leave at least one second between requests, unless its entry gives another limit.",
 "Ask for many objects in one request (a list, a table upload or a TAP join). Never loop over single-object queries when a bulk route exists.",
 "Ask for the metadata first, then download only the files you need. Test a query with TOP 1 or a small radius before running it in full.",
 "Save every reply to disk and reuse it. Do not fetch the same thing twice in a session, or again in the next one.",
 "On HTTP 429 or 503, stop. Wait as long as the Retry-After header says, or at least 60 seconds, and double the wait each time. Give up after 3 tries.",
 "Never run parallel agents or threads against the same service. The limits apply to all your processes together.",
 "Use the official client where there is one (astroquery, pyvo, lightkurve, sunpy). Send a User-Agent that names your tool.",
 "Use APIs, not web pages. Do not crawl a site, solve a human check or get around a block.",
 "For bulk data use the cloud copy (S3) or a full download, not the interactive service.",
 "Keep API keys in environment variables. Never put them in code, logs or a URL you share."]

def read_on(x):
    """When the notice for agents was last looked for: 'read December 29, 2026', or that it never could be."""
    return f"read {day(x['agents_read'])}" if x.get("agents_read") else "not read yet: the site did not let us"

def surveys():
    rows = list(csv.DictReader(io.StringIO((ROOT/"data"/"surveys.tsv").read_text("utf8")), delimiter="\t", quoting=csv.QUOTE_NONE))
    return rows

def survey_state(row, src):
    """State of the part of the source that a survey's link uses, or of the whole source if no check shares its host."""
    if not row["source"]: return "none"
    s = src[row["source"]]; host = urlparse(row["url"]).hostname
    same = [(d, c) for d, c in zip(s["checks"], s["results"]) if urlparse(d["u"]).hostname == host and c["state"] != "key_needed"]
    if not same or s["state"] == "unchecked": return s["state"]
    st = overall([d for d, _ in same], [c for _, c in same])
    return "mirror" if st == "down" and s["state"] == "mirror" else st

def reliability(logs):
    """Score a list of logs (U up, D down, - unknown; one letter each 6 hours) over the last 90 days.
    score = percentage of known results that were up. events = times a check went from not down to down."""
    logs = [l[-WINDOW:] for l in logs]; known = sum(len(l)-l.count("-") for l in logs); runs = max([len(l.strip("-")) for l in logs], default=0)
    events = sum(b == "D" and a != "D" for l in logs for a, b in zip("U"+l.replace("-", ""), l.replace("-", "")))
    score = round(100*sum(l.count("U") for l in logs)/known, 1) if known else None
    enough = runs >= ENOUGH and known > 0
    band = "unknown" if not enough else "fragile" if score < SOME or events >= MANY*len(logs) else "steady" if score >= STEADY else "mostly steady"
    return dict(band=band, score=score if enough else None, down_events=events, runs=runs)

def said(r):
    if r["band"] == "unknown": return f"Reliability: not enough data yet ({r['runs']} of {ENOUGH} checks)"
    return f"Reliability {r['score']:g}% ({r['band']}), {r['down_events']} down event{'' if r['down_events'] == 1 else 's'} in {r['runs']} checks"

def gather():
    hist = json.loads((ROOT/"data"/"history.json").read_text("utf8"))["checks"] if (ROOT/"data"/"history.json").exists() else {}
    status = json.loads((ROOT/"data"/"status.json").read_text("utf8")) if (ROOT/"data"/"status.json").exists() else dict(checked="", sources={})
    src = {}
    for s in load():
        got = status["sources"].get(s["id"], {}); by = {c["name"]: c for c in got.get("checks", [])}
        s["results"] = [by.get(c["n"], dict(state="unchecked", note="", seconds=None, since="")) for c in s["checks"]]
        s["state"] = "unchecked" if all(r["state"] == "unchecked" for r in s["results"]) else overall(s["checks"], [r for r in s["results"]])
        s["keys"] = sorted({k for c in s["checks"] for k in c.get("keys", [])}); s["surveys"] = []
        logs = [hist.get(f"{s['id']}/{c['n']}", "") for c in s["checks"]]; main = [l for l, c in zip(logs, s["checks"]) if "role" not in c] or logs
        s["rel"] = reliability(main); s["rels"] = [reliability([l]) for l in logs]
        src[s["id"]] = s
    sv = surveys()
    for r in sv:
        r["state"] = survey_state(r, src)
        if r["source"]: src[r["source"]]["surveys"].append(r["name"])
    return status["checked"], src, sv

day = lambda t: dt.date.fromisoformat(str(t)[:10]).strftime("%B %-d, %Y" if sys.platform != "win32" else "%B %#d, %Y")
def detail(r, checked):
    """'Timed out, since December 3' for one check."""
    out = [r["note"]] if r["note"] else []
    if r["state"] == "down" and r["since"][:10] < checked[:10]: out.append("since "+day(r["since"]))
    if r["state"] == "up" and r["seconds"] is not None: out.append(f"{r['seconds']:g} s")
    return ", ".join(out)
def limit(s): return f"{s['limit']} ({s['limit_url']})" if "limit" in s else ""

def llms(checked, src, sv):
    L = ["# astro-health", "", "> Which astronomy data services are up today, and how to use each one without overloading it. Fixed scripts test every service every 6 hours.", "",
         f"Last check: {checked or 'none yet'}. If that is more than a day ago, the status below is out of date.",
         f"Web page: {SITE}", f"Same data as JSON: {SITE}health.json", f"Tables: {SITE}sources.csv and {SITE}surveys.csv", f"Source: {REPO}", "",
         "The checks run from GitHub's servers. Down means it failed from three of them. A service that blocks those can still work for you, and the other way round.", "", "## Down now", ""]
    down = [(s, [(c, r) for c, r in zip(s["checks"], s["results"]) if r["state"] == "down"]) for s in src.values()]
    for s, bad in sorted((x for x in down if x[1]), key=lambda x: ORDER.index(x[0]["state"])):
        ok = [c for c, r in zip(s["checks"], s["results"]) if r["state"] == "up"]
        head = {"down": "DOWN", "mirror": "MAIN SITE DOWN, use a mirror", "partial": "PARTLY DOWN", "refused": "PARTLY DOWN"}[s["state"]]
        L.append(f"- {s['name']}: {head}. Failing: " + "; ".join(f"{c['n']} ({detail(r, checked)})" for c, r in bad) + "." +
                 (" Working: " + "; ".join(f"{c['n']} ({urlparse(c['u']).hostname})" for c in ok) + "." if ok else "") + (f" Service's own status page: {s['status_url']}" if "status_url" in s else ""))
    if not any(b for _, b in down): L.append("- Nothing is known to be down.")
    weak = sorted((s for s in src.values() if s["rel"]["band"] == "fragile"), key=lambda s: s["rel"]["score"])
    L += ["", "## Fragile services", "", f"The score is the percentage of 6-hourly checks of the main service that passed over the last 90 days. Fragile means below {SOME}%, or {MANY} or more down events for each check. "
          f"A service needs {ENOUGH} checks (14 days) to get a score. For a fragile service, save results as you go, make each step safe to repeat, and have a mirror or another source ready.", ""]
    L += [f"- {s['name']}: {said(s['rel'])}" for s in weak] or ["- None so far." if any(s["rel"]["band"] != "unknown" for s in src.values()) else "- Not enough data yet. Records began on December 29, 2026."]
    unk = [f"- {s['name']}, {c['n']}: {r['note']}" for s in src.values() for c, r in zip(s["checks"], s["results"]) if r["state"] in ("refused", "key_needed")]
    L += ["", "## Status not known", ""] + (unk or ["- None."]) + ["", "## Rules for every service", ""] + [f"- {r}" for r in RULES] + ["", "## Best practice for each service", ""]
    group = None
    for s in src.values():
        if s["group"] != group: group = s["group"]; L += [f"### {group}", ""]
        L += [f"#### {s['name']}", "", f"- Status: {LABEL[s['state']]}", f"- {said(s['rel'])}", f"- Holds: {s['holds']}", f"- Address: {s['url']}"]
        L.append("- Published limit: " + (limit(s) or "none listed here, so follow the rules above"))
        L.append(f"- How to use it: {s['tips']}")
        if "agents" in s: L.append(f"- The service's own notice for agents, in our words: {s['agents']} ({read_on(s).replace('read', 'Read', 1)}, at {s['agents_url']}. Check there for changes.)")
        else: L.append("- The service's own notice for agents: " + (f"none found (looked {day(s['agents_read'])})" if "agents_read" in s else "not known, because its site did not let us look"))
        if "agents_unread" in s: L.append(f"- Hosts whose rules for robots could not be read: {', '.join(s['agents_unread'])}")
        if s["keys"]: L.append(f"- Key: {s['key_help']}")
        L.append("- Tested addresses: " + "; ".join(f"{c['n']}{' ['+c['role']+']' if 'role' in c else ''} {urlparse(c['u']).scheme}://{urlparse(c['u']).hostname} {LABEL[r['state']].lower()}" for c, r in zip(s["checks"], s["results"]))); L.append("")
    L += ["## Where each survey's data is", "", "Format: survey | access | address | source | source status | the survey site's own notice for agents, if it has one", ""]
    L += [f"- {r['name']} | {ACCESS[r['access']].lower()} | {r['url']} | {src[r['source']]['name'] if r['source'] else 'no data service'} | {LABEL[r['state']].lower()}" + (f" | {r['agents']} ({read_on(r).replace('read', 'Read', 1)}, at {r['agents_url']})" if r["agents"] else "") for r in sv]
    return "\n".join(L)+"\n"

def page(checked, src, sv):
    badge = lambda st: f'<span class="s {st}">{LABEL[st]}</span>'
    def check(c, r):
        kind = {"mirror": "mirror", "copy": "copy"}.get(c.get("role"), ""); d = detail(r, checked)
        return f'<li class="{r["state"]}"><a href="{e(c["u"])}">{e(c["n"])}</a>{f" <i>{kind}</i>" if kind else ""} <b>{LABEL[r["state"]]}</b>{f"<small>{e(d)}</small>" if d else ""}</li>'
    body, group = [], None
    for s in src.values():
        if s["group"] != group: group = s["group"]; body.append(f'<tbody class="g"><tr><th colspan="4" scope="rowgroup">{e(group)}</th></tr></tbody>')
        key = f'<p class="key"><b>API key needed for {"this check" if len(s["checks"]) == 1 else "one check" if sum("keys" in c for c in s["checks"]) == 1 else "some checks"}.</b> {e(s["key_help"])}. {"Not set yet." if any(r["state"] == "key_needed" for r in s["results"]) else "Set."}</p>' if s["keys"] else ""
        own = f'<p><a href="{e(s["status_url"])}">Its own status page</a></p>' if "status_url" in s and s["state"] != "up" else ""
        ag = f'<p class="ag"><b>Its notice for agents:</b> {e(s["agents"])} <a href="{e(s["agents_url"])}">Source</a>, {read_on(s)}</p>' if "agents" in s else ""
        lim = f'<p class="lim">{e(s["limit"])} <a href="{e(s["limit_url"])}">Source</a></p>' if "limit" in s else ""
        body.append(f'<tbody class="r" id="{e(s["id"])}" data-s="{s["state"]}" data-k="{e(" ".join(s["surveys"]))}"><tr><th scope="row"><a href="{e(s["url"])}">{e(s["name"])}</a><small>{e(s["holds"])}</small></th><td>{badge(s["state"])}<small class="rel {s["rel"]["band"].split()[0]}">{e(said(s["rel"]))}</small>{own}</td>'
                    f'<td><ul>{"".join(check(c, r) for c, r in zip(s["checks"], s["results"]))}</ul>{key}</td><td class="tips">{lim}<p>{e(s["tips"])}</p>{ag}</td></tr></tbody>')
    rows = "".join(f'<tr data-s="{r["state"]}"><th scope="row"><a href="{e(r["url"])}">{e(r["name"])}</a></th><td>{ACCESS[r["access"]]}</td><td>{e(r["label"])}</td>'
                   + (f'<td><a href="#{r["source"]}">{e(src[r["source"]]["name"])}</a></td><td>{badge(r["state"])}</td>' if r["source"] else '<td class="nil">None</td><td class="nil">Not checked</td>') + "</tr>" for r in sv)
    n = {k: sum(s["state"] == k for s in src.values()) for k in ORDER}
    bad = [s for s in src.values() if s["state"] in ("down", "mirror")]
    bad.sort(key=lambda s: ORDER.index(s["state"]))
    down = "".join(f'<li><a href="#{s["id"]}">{e(s["name"])}</a>{" (a mirror works)" if s["state"] == "mirror" else ""}</li>' for s in bad)
    chips = "".join(f'<button type="button" data-f="{k}" aria-pressed="false">{LABEL[k]} <b>{n[k]}</b></button>' for k in ORDER if n[k])
    when = f'<time datetime="{checked}">{day(checked)}, {checked[11:16]} UTC</time>' if checked else "not yet"
    out = (ROOT/"scripts"/"template.html").read_text("utf8")
    for k, v in dict(SITE=SITE, REPO=REPO, WHEN=when, NSRC=len(src), NCHK=sum(len(s["checks"]) for s in src.values()), NSV=len(sv), NUP=n["up"], CHIPS=chips,
                     DOWN=f'<ul class="list">{down}</ul>' if down else "<p>Nothing. Every source has at least one working way in.</p>", SOURCES="\n".join(body), SURVEYS=rows).items(): out = out.replace("{{"+k+"}}", str(v))
    assert "{{" not in out
    return out

def table(fields, rows):
    f = io.StringIO(); w = csv.DictWriter(f, fields, extrasaction="ignore", lineterminator="\n"); w.writeheader(); w.writerows(rows); return "\ufeff"+f.getvalue()

def main():
    checked, src, sv = gather(); site = ROOT/"site"; site.mkdir(exist_ok=True)
    W = lambda n, t: (site/n).write_text(t, encoding="utf8", newline="\n")
    pub = [dict(id=s["id"], name=s["name"], group=s["group"], state=s["state"], holds=s["holds"], url=s["url"], status_page=s.get("status_url"), best_practice=s["tips"], published_limit=s.get("limit"),
                limit_source=s.get("limit_url"), agent_notice=s.get("agents"), agent_notice_source=s.get("agents_url"), agent_notice_read=str(s["agents_read"]) if "agents_read" in s else None, agent_notice_unread_hosts=s.get("agents_unread", []), reliability=s["rel"], key_needed_for_check=s["keys"], surveys=s["surveys"],
                checks=[dict(name=c["n"], role=c.get("role", "main"), url=c["u"], **{k: r[k] for k in ("state", "note", "seconds", "since")}, reliability=v) for c, r, v in zip(s["checks"], s["results"], s["rels"])]) for s in src.values()]
    W("health.json", json.dumps(dict(title="astro-health", url=SITE, checked=checked, states=LABEL, rules=RULES, sources=pub, surveys=sv), ensure_ascii=False, indent=1)+"\n")
    W("sources.csv", table(["id", "name", "state", "url", "holds", "published_limit", "limit_source", "best_practice", "agent_notice", "agent_notice_source", "agent_notice_read", "reliability_score", "down_events", "checks_recorded"],
                           [dict(p, reliability_score=p["reliability"]["score"], down_events=p["reliability"]["down_events"], checks_recorded=p["reliability"]["runs"]) for p in pub]))
    W("surveys.csv", table(["name", "access", "url", "label", "source", "state", "agents_read", "agents", "agents_url"], sv))
    W("llms.txt", llms(checked, src, sv)); W("index.html", page(checked, src, sv))
    print(len(src), "sources,", len(sv), "surveys, checked", checked or "never")

if __name__ == "__main__": main()
