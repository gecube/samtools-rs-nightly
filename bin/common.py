"""Measuring one run of a program: wall time, CPU time (user + sys), peak RSS, and, where the machine gives them,
cycles and instructions. Linux: `perf stat` when it works on the runner (hardware counters are often missing on
virtual machines), else the kernel's rusage. macOS: /usr/bin/time -l (its cycles and instructions are 0 on some
virtual machines: then they count as missing). Also the machine's description that goes with every sample file.
"""
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time


def sh(argv):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def machine():
    info = {"platform": f"{sys.platform}-{platform.machine()}", "cpus": os.cpu_count(),
            "runner": os.environ.get("RUNNER_NAME", ""),
            "image": (os.environ.get("ImageOS", "") + " " + os.environ.get("ImageVersion", "")).strip(),
            "os": platform.platform()}
    if sys.platform == "darwin":
        info["chip"] = sh(["sysctl", "-n", "machdep.cpu.brand_string"])
        info["model"] = sh(["sysctl", "-n", "hw.model"])
        mem = sh(["sysctl", "-n", "hw.memsize"])
        info["memory_gb"] = round(int(mem) / 2 ** 30, 1) if mem.isdigit() else None
    else:
        m = re.search(r"^Model name:\s*(.+)$", sh(["lscpu"]), re.M)
        info["chip"] = m.group(1).strip() if m else ""
        try:
            kb = next(int(ln.split()[1]) for ln in open("/proc/meminfo") if ln.startswith("MemTotal:"))
            info["memory_gb"] = round(kb / 2 ** 20, 1)
        except (OSError, StopIteration):
            info["memory_gb"] = None
    return info


def perf_works():
    """True when `perf stat` counts cycles and instructions here (Linux)."""
    if not sys.platform.startswith("linux") or not shutil.which("perf"):
        return False
    with tempfile.NamedTemporaryFile("r", suffix=".perf") as f:
        p = subprocess.run(["perf", "stat", "-x", ",", "-e", "cycles,instructions", "-o", f.name, "--", "true"],
                           capture_output=True, text=True)
        if p.returncode:
            return False
        counts = parse_perf(open(f.name).read())
    return bool(counts.get("cycles")) and bool(counts.get("instructions"))


def parse_perf(text):
    out = {}
    for ln in text.splitlines():
        parts = ln.split(",")
        if len(parts) >= 3 and parts[0].replace(".", "").isdigit():
            ev = parts[2].split(":")[0]
            out[ev] = float(parts[0])
    return out


def parse_time_l(text):
    """macOS /usr/bin/time -l output."""
    out = {}
    m = re.search(r"([\d.]+) real\s+([\d.]+) user\s+([\d.]+) sys", text)
    if m:
        out["cpu"] = float(m.group(2)) + float(m.group(3))
    for key, pat in (("rss", r"(\d+)\s+maximum resident set size"), ("instructions", r"(\d+)\s+instructions retired"),
                     ("cycles", r"(\d+)\s+cycles elapsed")):
        m = re.search(pat, text)
        if m:
            out[key] = float(m.group(1))
    return out


class SamHash:
    """SHA-256 of a SAM stream without its @PG lines (they carry the command line), first 16 hex digits."""

    def __init__(self):
        self.h, self.buf, self.header = hashlib.sha256(), b"", True

    def update(self, chunk):
        if not self.header:
            self.h.update(chunk)
            return
        self.buf += chunk
        while True:
            nl = self.buf.find(b"\n")
            if nl < 0:
                return
            line = self.buf[:nl + 1]
            if not line.startswith(b"@"):
                self.header = False
                self.h.update(self.buf)
                self.buf = b""
                return
            if not line.startswith(b"@PG"):
                self.h.update(line)
            self.buf = self.buf[nl + 1:]

    def hexdigest(self):
        if self.header and self.buf and not self.buf.startswith(b"@PG"):
            self.h.update(self.buf)
        return self.h.hexdigest()[:16]


class Meter:
    def __init__(self):
        self.perf = perf_works()
        self.mac = sys.platform == "darwin"
        self.tmp = tempfile.mkdtemp(prefix="meter-")

    def counters(self):
        return "perf" if self.perf else ("time -l" if self.mac else "rusage")

    def run(self, argv, env=None, hash_sam=False):
        """One run. Returns wall, cpu, rss_mb, cycles, instructions (None when missing), exit, hash, err (the end of
        stderr when the exit status is not 0)."""
        stat = os.path.join(self.tmp, "stat")
        err = os.path.join(self.tmp, "err")
        if self.perf:
            cmd = ["perf", "stat", "-x", ",", "-e", "cycles,instructions", "-o", stat, "--"] + argv
        elif self.mac:
            cmd = ["/usr/bin/time", "-l", "-o", stat] + argv
        else:
            cmd = list(argv)
        hasher = SamHash() if hash_sam else None
        with open(err, "wb") as ef:
            t0 = time.monotonic()
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE if hash_sam else subprocess.DEVNULL, stderr=ef, env=env)
            if hasher:
                while True:
                    chunk = p.stdout.read(1 << 20)
                    if not chunk:
                        break
                    hasher.update(chunk)
                p.stdout.close()
            _, status, ru = os.wait4(p.pid, 0)
            wall = time.monotonic() - t0
        code = os.waitstatus_to_exitcode(status)
        res = {"wall": round(wall, 4), "cpu": round(ru.ru_utime + ru.ru_stime, 3),
               "rss_mb": round(ru.ru_maxrss / (2 ** 20 if self.mac else 2 ** 10), 1),
               "cycles": None, "instructions": None, "exit": code}
        if self.perf and os.path.exists(stat):
            c = parse_perf(open(stat).read())
            res["cycles"], res["instructions"] = c.get("cycles") or None, c.get("instructions") or None
        elif self.mac and os.path.exists(stat):
            t = parse_time_l(open(stat).read())
            if "cpu" in t:
                res["cpu"] = round(t["cpu"], 3)
            if t.get("rss"):
                res["rss_mb"] = round(t["rss"] / 2 ** 20, 1)
            res["cycles"], res["instructions"] = t.get("cycles") or None, t.get("instructions") or None
        if hasher:
            res["hash"] = hasher.hexdigest()
        if code:
            with open(err, "rb") as ef:
                res["err"] = ef.read()[-400:].decode(errors="replace")
        return res


def load1():
    try:
        return round(os.getloadavg()[0], 2)
    except OSError:
        return None


def write_json_line(f, obj):
    f.write(json.dumps(obj, separators=(",", ":")) + "\n")
    f.flush()
