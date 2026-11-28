#!/usr/bin/env python3
"""
Run every test file in tests/ (Steps 3-8) and print one summary. Exit code 1 if any file fails.
    python tests/run_all.py
"""
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main():
    files = sorted(HERE.glob("test_*.py"))
    rows, failed = [], 0
    for f in files:
        t = time.perf_counter()
        p = subprocess.run([sys.executable, str(f)], capture_output=True, text=True, cwd=HERE.parent)
        secs = time.perf_counter() - t
        out = p.stdout + p.stderr
        m = re.search(r"(\d+) tests passed", out)
        skips = out.count("SKIP")
        status = "PASS" if p.returncode == 0 else "FAIL"
        if p.returncode:
            failed += 1
        rows.append((f.name, status, m.group(1) if m else "-", skips, secs))
        if p.returncode:
            print(f"--- {f.name} output ---\n{out[-3000:]}\n")
    print(f"{'file':<36} {'result':<6} {'passed':>6} {'skips':>5} {'time':>7}")
    for name, status, n, skips, secs in rows:
        print(f"{name:<36} {status:<6} {n:>6} {skips:>5} {secs:6.1f}s")
    print(f"\n{len(files) - failed} of {len(files)} test files passed" + ("" if not failed else " - SEE FAILURES ABOVE"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
