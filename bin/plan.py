"""The night's plan: which commits to compare, which to build, and the measuring shards. Writes the GitHub Actions
outputs (comps, build, measure, minutes, timeout) and comps.json.

Comparisons: samtools-rs main against the main of the last night measured (results/last-main.txt; the same commit,
or none yet: an A/A comparison, which gives the noise), and each open PR's head against its merge base with main.
A dispatched run with base and head compares only those two.
"""
import base64
import datetime
import json
import os
import subprocess
import sys
import time

REPO = "gecube/samtools-rs"
PLATFORMS = {  # name: runner, the workloads it measures
    "linux-arm64": ("ubuntu-24.04-arm", ["minibwa-grch38", "minibwa-chm13"]),
    "linux-x64": ("ubuntu-latest", ["samtools"]),
    "macos-arm64": ("macos-latest", ["samtools", "minibwa-small"]),
}
MAX_COMPS = 6


def gh(path):
    p = subprocess.run(["gh", "api", path], capture_output=True, text=True)
    if p.returncode:
        raise SystemExit(f"gh api {path}: {p.stderr.strip()}")
    return json.loads(p.stdout)


def sha_of(ref):
    return gh(f"repos/{REPO}/commits/{ref}")["sha"]


def main():
    env = os.environ
    nightly = env.get("GITHUB_EVENT_NAME") == "schedule"
    base_in, head_in = env.get("IN_BASE", "").strip(), env.get("IN_HEAD", "").strip()
    with_prs = nightly or env.get("IN_PRS", "false") == "true"
    minutes = int(env.get("IN_MINUTES") or 15) if not nightly else int(env.get("NIGHT_MINUTES", 300))
    shards = {"linux-arm64": int(env.get("IN_ARM") or 0), "linux-x64": int(env.get("IN_X64") or 0),
              "macos-arm64": int(env.get("IN_MAC") or 0)}
    if nightly:
        shards = {"linux-arm64": 8, "linux-x64": 4, "macos-arm64": 3}

    comps = []
    if base_in or head_in:
        base, head = sha_of(base_in or "main"), sha_of(head_in or "main")
        comps.append({"id": "manual", "label": f"{base_in or 'main'} {base[:7]} → {head_in or 'main'} {head[:7]}",
                      "base": base, "head": head, "kind": "manual"})
    else:
        main_sha = sha_of("main")
        prev = open("results/last-main.txt").read().split()[0] if os.path.exists("results/last-main.txt") else main_sha
        comps.append({"id": "main", "label": f"main {prev[:7]} → {main_sha[:7]}" + (" (A/A)" if prev == main_sha else ""),
                      "base": prev, "head": main_sha, "kind": "main"})
        if with_prs:
            for pr in gh(f"repos/{REPO}/pulls?state=open&per_page=50"):
                head = pr["head"]["sha"]
                mb = gh(f"repos/{REPO}/compare/{main_sha}...{head}")["merge_base_commit"]["sha"]
                if mb == head:
                    continue
                comps.append({"id": f"pr{pr['number']}", "label": f"PR #{pr['number']} {mb[:7]} → {head[:7]}",
                              "base": mb, "head": head, "kind": "pr", "pr": pr["number"], "url": pr["html_url"],
                              "title": pr["title"]})
    comps = comps[:MAX_COMPS]
    shas = sorted({c[w] for c in comps for w in ("base", "head")})
    build = [{"platform": p, "runs_on": PLATFORMS[p][0], "sha": s} for p in PLATFORMS if shards[p] > 0 for s in shas]
    measure = []
    for p, n in shards.items():
        runner, workloads = PLATFORMS[p]
        for i in range(n):
            # shards go round the platform's workloads: arm64 GRCh38, CHM13, GRCh38, ...
            measure.append({"platform": p, "runs_on": runner, "workload": workloads[i % len(workloads)],
                            "shard": i + 1})
    only = env.get("IN_ONLY", "").strip()
    if only and not nightly:
        measure = [m for m in measure if m["workload"] in only.split(",")]
    json.dump(comps, open("comps.json", "w"), indent=1)
    timeout = min(355, minutes + 75)
    # hts-conformance at the commit samtools-rs main pins (CONFORMANCE): its bench rows and corpus for the samtools
    # workload, its synthetic genome for minibwa-small; the same for base and head
    conf = base64.b64decode(gh(f"repos/{REPO}/contents/CONFORMANCE?ref=main")["content"]).decode()
    conformance = next(ln.split()[1] for ln in conf.splitlines() if ln.startswith("commit "))
    # every shard stops measuring by this time: the night's start plus its minutes plus 40 for the builds and setup
    end = int(time.time()) + minutes * 60 + 40 * 60
    date = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    with open(env.get("GITHUB_OUTPUT", "/dev/stdout"), "a") as f:
        f.write(f"comps={json.dumps(comps)}\n")
        f.write(f"build={json.dumps({'include': build})}\n")
        f.write(f"measure={json.dumps({'include': measure})}\n")
        f.write(f"minutes={minutes}\ntimeout={timeout}\nconformance={conformance}\nend={end}\ndate={date}\n")
        f.write(f"platforms={json.dumps(sorted(p for p in shards if shards[p] > 0))}\n")
    print(json.dumps(comps, indent=1))
    print(f"{len(build)} builds, {len(measure)} measuring shards of {minutes} minutes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
