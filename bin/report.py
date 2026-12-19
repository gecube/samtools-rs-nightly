"""Aggregates a run's samples into results: per comparison, platform, workload and task, the head/base ratio of each
metric with a 95% interval, and a verdict; then the history, the README tables and the issues.

  report.py --samples DIR --comps comps.json --date YYYY-MM-DD --run RUN_ID --url RUN_URL [--nightly] [--issues]

Each round of a shard pairs a base run with the head run next to it (the same machine, minutes apart), so the
runner's own speed cancels out of the ratio. The interval comes from a two-level bootstrap: shards drawn with
replacement, then rounds within each drawn shard, the median of the pooled log ratios each time (1000 draws).
Verdict on the primary metric (cycles when the runner counts them, else wall time): slower when the interval's
lower end is above +1% (minibwa) or +2% (a samtools row: shorter runs, more rows), faster when its upper end is
below the same margin's negative, else the same. Peak RSS: more memory when the median ratio is above +5%. A SAM
that differs between runs of a comparison (minibwa), or an exit status that differs between base and head, is
raised whatever the times say. samtools rows whose base takes under min_wall (bench.py's 0.25 s), and any group
with under 6 paired rounds, get no verdict.
"""
import argparse
import glob
import json
import math
import os
import random
import statistics
import subprocess
import sys

MARGIN = {"minibwa": 0.01, "samtools": 0.02}
RSS_MARGIN = 0.05
BOOT = 1000
MIN_ROUNDS = 6  # fewer paired rounds give no verdict: an odd few leave the order of base and head unbalanced


def load(samples_dir):
    runs, machines = [], []
    for path in sorted(glob.glob(os.path.join(samples_dir, "**", "*.jsonl"), recursive=True)):
        mach = None
        for ln in open(path):
            if not ln.strip():
                continue
            s = json.loads(ln)
            if s["type"] == "machine":
                mach = s
                machines.append(s)
            elif s["type"] == "run" and mach:
                s["platform"], s["counters"], s["min_wall"] = mach["platform"], mach["counters"], mach["min_wall"]
                s["file"] = path
                runs.append(s)
    return runs, machines


def pct(x):
    return (math.exp(x) - 1) * 100


def boot_ci(shards, rng):
    """shards: lists of log ratios. Median and 95% interval of the median, two-level bootstrap."""
    pooled = [x for s in shards for x in s]
    med = statistics.median(pooled)
    if len(pooled) < 3:
        return med, None, None
    meds = []
    for _ in range(BOOT):
        pool = []
        for s in rng.choices(shards, k=len(shards)):
            pool.extend(rng.choices(s, k=len(s)))
        meds.append(statistics.median(pool))
    meds.sort()
    return med, meds[int(0.025 * BOOT)], meds[int(0.975 * BOOT) - 1]


def family(workload):
    return "minibwa" if workload.startswith("minibwa") else "samtools"


def aggregate(runs, comps):
    rng = random.Random(1)
    groups = {}
    for s in runs:
        if s["round"] < 1:
            continue
        key = (s["comp"], s["platform"], s["workload"], s["task"])
        g = groups.setdefault(key, {"shards": {}, "counters": s["counters"], "min_wall": s["min_wall"],
                                    "hash_mismatch": [], "errors": []})
        g["shards"].setdefault(s["file"], {}).setdefault(s["round"], {})[s["who"]] = s
        if s.get("hash_mismatch"):
            g["hash_mismatch"].append(f"{s['who']} {s['sha'][:7]} round {s['round']}: {s['hash']} vs {s['hash_mismatch']}")
    # hashes in the warm-up round count too
    for s in runs:
        if s["round"] < 1 and s.get("hash_mismatch"):
            key = (s["comp"], s["platform"], s["workload"], s["task"])
            if key in groups:
                groups[key]["hash_mismatch"].append(f"warm-up {s['who']} {s['sha'][:7]}: {s['hash']} vs {s['hash_mismatch']}")
    by_id = {c["id"]: c for c in comps}
    out = []
    for (comp, plat, wl, task), g in sorted(groups.items()):
        ratios = {m: [] for m in ("wall", "cpu", "cycles", "instructions", "rss_mb")}
        base_walls, head_walls, exits = [], [], []
        n_rounds = 0
        for rounds in g["shards"].values():
            per = {m: [] for m in ratios}
            for r in rounds.values():
                if "base" not in r or "head" not in r:
                    continue
                b, h = r["base"], r["head"]
                n_rounds += 1
                base_walls.append(b["wall"])
                head_walls.append(h["wall"])
                if b["exit"] != h["exit"] or b["exit"]:
                    exits.append(f"round {r['base']['round']}: base exit {b['exit']}, head exit {h['exit']}"
                                 + (f": {h.get('err', '')[-120:]}" if h["exit"] else ""))
                for m in per:
                    if b.get(m) and h.get(m) and b[m] > 0 and h[m] > 0:
                        per[m].append(math.log(h[m] / b[m]))
            for m in per:
                if per[m]:
                    ratios[m].append(per[m])
        if not n_rounds:
            continue
        primary = "cycles" if ratios["cycles"] and sum(map(len, ratios["cycles"])) == n_rounds else "wall"
        metrics = {}
        for m in ("wall", "cpu", "cycles"):
            if ratios[m]:
                med, lo, hi = boot_ci(ratios[m], rng) if m in (primary, "cpu") else (
                    statistics.median([x for s in ratios[m] for x in s]), None, None)
                metrics[m] = {"med": round(pct(med), 2), "lo": None if lo is None else round(pct(lo), 2),
                              "hi": None if hi is None else round(pct(hi), 2)}
        for m in ("instructions", "rss_mb"):
            if ratios[m]:
                metrics[m] = {"med": round(pct(statistics.median([x for s in ratios[m] for x in s])), 2)}
        base_wall = statistics.median(base_walls)
        margin = MARGIN[family(wl)] * 100
        p = metrics.get(primary, {})
        flags = []
        if family(wl) == "samtools" and base_wall < g["min_wall"]:
            verdict = "short"
        elif n_rounds < MIN_ROUNDS:
            verdict = f"under {MIN_ROUNDS} rounds"
        elif p.get("lo") is not None and p["lo"] > margin:
            verdict = "slower"
        elif p.get("hi") is not None and p["hi"] < -margin:
            verdict = "faster"
        else:
            verdict = "same"
        if metrics.get("rss_mb", {}).get("med", 0) > RSS_MARGIN * 100:
            flags.append("more memory")
        if g["hash_mismatch"]:
            flags.append("SAM differs")
        if exits:
            flags.append("exit status")
        c = by_id.get(comp, {"label": comp})
        out.append({"comp": comp, "label": c["label"], "base": c.get("base"), "head": c.get("head"),
                    "platform": plat, "workload": wl, "task": task, "counters": g["counters"], "primary": primary,
                    "shards": len(g["shards"]), "rounds": n_rounds, "base_wall": round(base_wall, 3),
                    "head_wall": round(statistics.median(head_walls), 3), "metrics": metrics, "verdict": verdict,
                    "flags": flags, "hash_mismatch": g["hash_mismatch"][:5], "exits": exits[:5]})
    return out


def fmt_change(m):
    if not m:
        return "–"
    if m.get("lo") is None:
        return f"{m['med']:+.1f}%"
    return f"{m['med']:+.1f}% [{m['lo']:+.1f}, {m['hi']:+.1f}]"


def summarize_samtools(groups):
    """One line per (comparison, platform) for the samtools rows: the geometric mean of the rows' wall ratios."""
    acc = {}
    for g in groups:
        if family(g["workload"]) != "samtools":
            continue
        a = acc.setdefault((g["comp"], g["label"], g["platform"]), {"logs": [], "slower": [], "faster": [], "flags": [],
                                                                     "rows": 0, "rounds": [], "shards": 0})
        if g["verdict"] != "short" and "wall" in g["metrics"]:
            a["logs"].append(math.log1p(g["metrics"]["wall"]["med"] / 100))
        a["rows"] += 1
        a["rounds"].append(g["rounds"])
        a["shards"] = max(a["shards"], g["shards"])
        if g["verdict"] == "slower":
            a["slower"].append(g["task"])
        if g["verdict"] == "faster":
            a["faster"].append(g["task"])
        a["flags"] += [f"{g['task']}: {f}" for f in g["flags"]]
    out = []
    for (comp, label, plat), a in sorted(acc.items()):
        gm = pct(statistics.mean(a["logs"])) if a["logs"] else None
        out.append({"comp": comp, "label": label, "platform": plat, "rows": a["rows"],
                    "rounds": min(a["rounds"]) if a["rounds"] else 0, "shards": a["shards"],
                    "geomean_wall": None if gm is None else round(gm, 2), "slower": a["slower"], "faster": a["faster"],
                    "flags": a["flags"]})
    return out


def tables(groups, sam, date, url, comps=()):
    lines = [f"Run of {date} ([log]({url})). Change = head against base, median of the per-round ratios, with its "
             "95% interval; the primary metric is cycles where the runner counts them, else wall time.", "",
             "| Comparison | Platform | Workload | Shards × rounds | Base wall | Change (primary) | CPU | Instructions | Peak RSS | Verdict |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for g in groups:
        if family(g["workload"]) != "minibwa":
            continue
        lines.append(f"| {g['label']} | {g['platform']} | {g['workload']} | {g['shards']} × {g['rounds'] // max(g['shards'], 1)} "
                     f"| {g['base_wall']:.1f} s | {g['primary']} {fmt_change(g['metrics'].get(g['primary']))} "
                     f"| {fmt_change(g['metrics'].get('cpu'))} | {fmt_change(g['metrics'].get('instructions'))} "
                     f"| {fmt_change(g['metrics'].get('rss_mb'))} "
                     f"| {g['verdict']}{'; ' + ', '.join(g['flags']) if g['flags'] else ''} |")
    for a in sam:
        v = "; ".join(x for x in (
            f"slower: {', '.join(a['slower'])}" if a["slower"] else "",
            f"faster: {', '.join(a['faster'])}" if a["faster"] else "",
            "; ".join(a["flags"][:3])) if x) or "same"
        gm = "–" if a["geomean_wall"] is None else f"{a['geomean_wall']:+.1f}%"
        lines.append(f"| {a['label']} | {a['platform']} | samtools, {a['rows']} rows | {a['shards']} × {a['rounds'] // max(a['shards'], 1)} "
                     f"| | wall, geometric mean of the rows {gm} | | | | {v} |")
    measured = {g["comp"] for g in groups} | {a["comp"] for a in sam}
    for c in comps:
        if c["id"] not in measured:
            lines.append(f"| {c['label']} | | | | | | | | | not measured (no build, or no samples) |")
    return "\n".join(lines)


def trend(history_path, n=14):
    rows = []
    if os.path.exists(history_path):
        for ln in open(history_path):
            h = json.loads(ln)
            if h.get("nightly") and h["comp"] == "main":
                rows.append(h)
    nights = {}
    for h in rows:
        d = nights.setdefault(h["date"], {"head": h["head"]})
        if h.get("workload", "").startswith("minibwa"):
            d[f"{h['workload']} ({h['platform']})"] = f"{h['head_wall']:.1f} s ({fmt_change(h['metrics'].get(h['primary']))})"
        elif "geomean_wall" in h:
            d[f"samtools ({h['platform']})"] = "–" if h["geomean_wall"] is None else f"{h['geomean_wall']:+.1f}%"
    cols = sorted({k for d in nights.values() for k in d if k != "head"})
    if not nights:
        return "No nightly run yet."
    lines = ["main, night by night: minibwa's median wall time of the night's head (and its change against the night "
             "before), samtools' geometric mean change of the rows.", "",
             "| Night | main | " + " | ".join(cols) + " |", "|---|---|" + "---|" * len(cols)]
    for date in sorted(nights)[-n:][::-1]:
        d = nights[date]
        lines.append(f"| {date} | {d['head'][:7]} | " + " | ".join(d.get(c, "") for c in cols) + " |")
    return "\n".join(lines)


def replace_block(text, name, body):
    b, e = f"<!-- {name}:begin -->", f"<!-- {name}:end -->"
    if b in text:
        return text[:text.index(b) + len(b)] + "\n" + body + "\n" + text[text.index(e):]
    return text + f"\n{b}\n{body}\n{e}\n"


def alarms_of(groups, sam, comps=()):
    out = []
    measured = {g["comp"] for g in groups}
    for c in comps:
        if c["id"] not in measured:
            out.append({"comp": c["id"], "label": c["label"], "platform": "", "workload": "", "task": "",
                        "verdict": "not measured (no build on any platform, or no samples)", "flags": [], "metrics": {},
                        "primary": ""})
    for g in groups:
        bad = (g["verdict"] == "slower" and family(g["workload"]) == "minibwa") or g["flags"]
        if bad:
            out.append(g)
    for a in sam:
        if a["slower"]:
            out.append({"comp": a["comp"], "label": a["label"], "platform": a["platform"], "workload": "samtools",
                        "task": ", ".join(a["slower"]), "verdict": "slower", "flags": [], "metrics": {},
                        "primary": "wall"})
    return out


def gh(*args, input=None):
    p = subprocess.run(["gh", *args], capture_output=True, text=True, input=input)
    if p.returncode:
        print(f"gh {' '.join(args[:3])}: {p.stderr.strip()}", file=sys.stderr)
    return p.stdout


def file_issues(alarms, comps, date, url, forced):
    gh("label", "create", "regression", "--color", "B60205", "--description", "slower or different output",
       "--force")
    by_comp = {}
    for a in alarms:
        by_comp.setdefault(a["comp"], []).append(a)
    for comp, items in by_comp.items():
        c = next((x for x in comps if x["id"] == comp), {"label": comp})
        kind = ("SAM differs" if any("SAM differs" in a["flags"] for a in items)
                else "Not measured" if all(a["verdict"].startswith("not measured") for a in items) else "Slower")
        what = f"PR #{c['pr']}" if c.get("pr") else ("main" if comp == "main" else c["label"])
        title = ("[test] " if forced else "") + f"{kind}: {what}"
        body = [f"Night {date}, [run]({url}). {c['label']}" + (f" ({c['url']})" if c.get("url") else ""), "",
                "| Platform | Workload | Task | Verdict | Change |", "|---|---|---|---|---|"]
        for a in items:
            body.append(f"| {a['platform']} | {a['workload']} | {a['task']} | {a['verdict']}"
                        f"{'; ' + ', '.join(a['flags']) if a['flags'] else ''} | "
                        f"{a.get('primary', '')} {fmt_change(a.get('metrics', {}).get(a.get('primary', ''), {}))} |")
            for x in a.get("hash_mismatch", []) + a.get("exits", []):
                body.append(f"| | | | {x} | |")
        text = "\n".join(body)
        found = gh("issue", "list", "--state", "open", "--label", "regression", "--search", f"in:title \"{title}\"",
                   "--json", "number,title")
        num = next((i["number"] for i in json.loads(found or "[]") if i["title"] == title), None)
        if num:
            gh("issue", "comment", str(num), "--body-file", "-", input=text)
        else:
            created = gh("issue", "create", "--title", title, "--label", "regression", "--body-file", "-", input=text)
            print(f"issue: {created.strip()}")
            if forced and created.strip():
                gh("issue", "close", created.strip(), "--comment", "Forced by a test run: the path works; closed.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", required=True)
    ap.add_argument("--comps", required=True)
    ap.add_argument("--date", required=True)
    ap.add_argument("--run", required=True)
    ap.add_argument("--url", required=True)
    ap.add_argument("--nightly", action="store_true")
    ap.add_argument("--issues", action="store_true")
    ap.add_argument("--force-alarm", action="store_true")
    args = ap.parse_args()
    comps = json.load(open(args.comps))
    runs, machines = load(args.samples)
    if not runs:
        print("no samples: nothing measured (the builds or the shards failed); no results written")
        return 0
    groups = aggregate(runs, comps)
    sam = summarize_samtools(groups)
    os.makedirs(f"results/{args.date}", exist_ok=True)
    result = {"date": args.date, "run": args.run, "url": args.url, "nightly": args.nightly, "comps": comps,
              "machines": machines, "groups": groups, "samtools": sam}
    with open(f"results/{args.date}/{args.run}.json", "w") as f:
        json.dump(result, f, separators=(",", ":"))
    with open("results/history.jsonl", "a") as f:
        for g in groups:
            if family(g["workload"]) == "minibwa":
                f.write(json.dumps({"date": args.date, "run": args.run, "nightly": args.nightly,
                                    **{k: g[k] for k in ("comp", "label", "base", "head", "platform", "workload",
                                                         "task", "primary", "shards", "rounds", "base_wall",
                                                         "head_wall", "metrics", "verdict", "flags")}}) + "\n")
        for a in sam:
            c = next((x for x in comps if x["id"] == a["comp"]), {})
            f.write(json.dumps({"date": args.date, "run": args.run, "nightly": args.nightly, "base": c.get("base"),
                                "head": c.get("head"), "workload": "samtools", **a}) + "\n")
    if args.nightly:
        main_c = next((c for c in comps if c["id"] == "main"), None)
        if main_c and any(g["comp"] == "main" for g in groups):
            open("results/last-main.txt", "w").write(f"{main_c['head']} {args.date}\n")
    readme = open("README.md").read()
    readme = replace_block(readme, "latest", tables(groups, sam, args.date, args.url, comps))
    readme = replace_block(readme, "trend", trend("results/history.jsonl"))
    open("README.md", "w").write(readme)
    alarms = alarms_of(groups, sam, comps)
    if args.force_alarm and groups:
        g = dict(groups[0])
        g["flags"] = g["flags"] + ["forced test"]
        alarms = [g]
    print(tables(groups, sam, args.date, args.url, comps))
    print(f"\n{len(alarms)} alarm(s)")
    if args.issues and alarms:
        file_issues(alarms, comps, args.date, args.url, args.force_alarm)
    return 0


if __name__ == "__main__":
    sys.exit(main())
