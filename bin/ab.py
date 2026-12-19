"""A/B rounds on one runner until a deadline: each comparison's base and head binaries run in turn on the same input
(base, head in odd rounds, head, base in even ones), and every run is one line of the samples file.

  ab.py minibwa  --comps comps.json --bins BINS --deadline EPOCH --out samples.jsonl --tag TAG \
                 --index PREFIX --r1 R1 --r2 R2 [--threads N] [-K 50m]
  ab.py samtools --comps comps.json --bins BINS --deadline EPOCH --out samples.jsonl --tag TAG --hts HTS_ROOT

BINS/<sha>/ holds samtools, bcftools and minibwa of each commit. minibwa: the SAM (minus @PG) of every run of a
comparison must hash the same; a run that differs is marked hash_mismatch (the report raises it). samtools: the rows
of hts-conformance's spec/perf.tsv for the `ci` set (the 1M-read corpus), as harness/bench.py runs them.
minibwa: one warm-up run of each binary (round 0) goes first and is kept apart from the rounds.
"""
import argparse
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402


def bins(root, sha):
    d = os.path.join(root, sha)
    for b in ("samtools", "bcftools", "minibwa"):
        p = os.path.join(d, b)
        if os.path.exists(p):
            os.chmod(p, 0o755)
    return d


def minibwa_tasks(args):
    def argv(binary_dir):
        return [os.path.join(binary_dir, "minibwa"), "map", "-t", str(args.threads), "-Y", "-K", args.K,
                "-R", "@RG\\tID:nightly\\tSM:HG002", args.index, args.r1, args.r2]
    return [("map", argv, True, None)]


def samtools_tasks(args, tmp):
    sys.path.insert(0, os.path.join(args.hts, "harness"))
    import bench  # hts-conformance's harness/bench.py: the spec, the inputs, the command lines
    _, opts, inputs, rows = bench.parse_spec(bench.SPEC, "ci")
    absent = {k for k, v in inputs.items() if v is None}
    inputs = {k: v for k, v in inputs.items() if v is not None}
    rows = [r for r in rows if not any("{" + k + "}" in r["command"] for k in absent)]
    files = bench.resolve_inputs(inputs, bench.SETS["ci"], tmp)
    tasks = []
    for r in rows:
        for t in r["threads"]:
            def argv(binary_dir, r=r, t=t):
                key = "b" + os.path.basename(binary_dir.rstrip("/"))[:12]
                bench.BIN[key] = os.path.join(binary_dir, "samtools")
                a, work = bench.argv_for(r, t, key, files, tmp)
                return a, work
            used = [v for k, v in files.items() if "{" + k + "}" in r["command"]]
            tasks.append((f"{r['id']}/{t or '-'}", argv, False, (bench, used)))
    return tasks, opts.get("min_wall", 0.25)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("workload", choices=["minibwa", "samtools"])
    ap.add_argument("--comps", required=True)
    ap.add_argument("--bins", required=True)
    ap.add_argument("--deadline", type=float, required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", required=True, help="workload name in the samples (minibwa-grch38, samtools, ...)")
    ap.add_argument("--index")
    ap.add_argument("--r1")
    ap.add_argument("--r2")
    ap.add_argument("--threads", type=int, default=os.cpu_count())
    ap.add_argument("-K", default="50m")
    ap.add_argument("--hts")
    ap.add_argument("--max-rounds", type=int, default=0)
    args = ap.parse_args()
    comps = json.load(open(args.comps))
    tool = "minibwa" if args.workload == "minibwa" else "samtools"
    missing = [c["id"] for c in comps if not all(os.path.exists(os.path.join(args.bins, c[w], tool)) for w in ("base", "head"))]
    if missing:
        print(f"no {tool} binaries (a build failed?) for: {', '.join(missing)}; left out", flush=True)
    comps = [c for c in comps if c["id"] not in missing]
    if not comps:
        return 0
    meter = common.Meter()
    tmp = tempfile.mkdtemp(prefix="ab-")
    min_wall = 0
    if args.workload == "minibwa":
        tasks = minibwa_tasks(args)
    else:
        tasks, min_wall = samtools_tasks(args, tmp)
    shard = os.environ.get("SHARD", "")
    with open(args.out, "a") as out:
        common.write_json_line(out, {"type": "machine", "workload": args.tag, "shard": shard,
                                     "counters": meter.counters(), "min_wall": min_wall, **common.machine()})
        ref_hash = {}
        rnd, last = (0 if args.workload == "minibwa" else 1), 0.0
        while True:
            if rnd > 0 and (time.time() + last > args.deadline or (args.max_rounds and rnd > args.max_rounds)):
                break
            t_round = time.time()
            for c in comps:
                order = ["base", "head"] if rnd % 2 else ["head", "base"]
                if rnd == 0:
                    order = ["base", "head"]
                for name, argv_of, is_sam, extra in tasks:
                    if extra:
                        extra[0].warm(extra[1])
                    for who in order:
                        sha = c[who]
                        d = bins(args.bins, sha)
                        a = argv_of(d)
                        work = None
                        if isinstance(a, tuple):
                            a, work = a
                        res = meter.run(a, hash_sam=is_sam)
                        if work:
                            extra[0].cleanup(work)
                        s = {"type": "run", "workload": args.tag, "shard": shard, "comp": c["id"], "who": who,
                             "sha": sha, "round": rnd, "task": name, "load": common.load1(), "t": round(time.time()),
                             **res}
                        if is_sam:
                            key = (c["id"], name)
                            ref_hash.setdefault(key, res["hash"])
                            if res["hash"] != ref_hash[key]:
                                s["hash_mismatch"] = ref_hash[key]
                        common.write_json_line(out, s)
                        print(f"{args.tag} r{rnd} {c['id']} {who:4} {name:18} wall {res['wall']:8.2f} cpu "
                              f"{res['cpu']:8.2f} rss {res['rss_mb']:7.0f}M exit {res['exit']}"
                              + (f" hash {res['hash']}" if is_sam else "")
                              + (" HASH MISMATCH" if s.get("hash_mismatch") else ""), flush=True)
            last = time.time() - t_round
            rnd += 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
