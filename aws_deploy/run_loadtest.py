"""Run the load test as baseline + steps and compare every step to the baseline.

    python3 aws_deploy/run_loadtest.py --host https://<api-id>.execute-api.us-east-1.amazonaws.com

Default plan (class rules: max 80 users, 2 minutes per step):
    warmup     2 users, 30 s   wakes the Lambdas (cold starts); not counted
    baseline   1 user          best-case speed, nothing else running (never stopped by the line)
    step 1    10 users  (ramp 2/s)
    step 2    20 users  (ramp 4/s)
    step 3    40 users  (ramp 5/s)
    step 4    80 users  (ramp 10/s)

"Your line": after each load step, if its failures went above --line-fail-pct
(default 1%) or its p95 went above --line-p95-ms (default 5000 ms), no bigger step
runs. To stop in the middle of a step, press Ctrl+C.

Results go to results/<date-time>/: Locust CSVs per step, plus summary.md with the
comparison tables (paste it into your report). Uses only the Python standard library;
Locust must be installed (`locust --version`).
"""

import argparse
import csv
import subprocess
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOCUSTFILE = PROJECT_ROOT / "aws_deploy" / "locustfile.py"

PLAN = [  # (name, users, ramp up per second)
    ("warmup", 2, 2),  # not counted; runs for --warmup instead of --duration
    ("baseline", 1, 1),
    ("step1", 10, 2),
    ("step2", 20, 4),
    ("step3", 40, 5),
    ("step4", 80, 10),
]
MAX_USERS = 80  # class rule
NOT_JUDGED = {"warmup", "baseline"}  # the line never stops these


def run_step(name, users, ramp, args, out_dir: Path) -> dict:
    duration = args.warmup if name == "warmup" else args.duration
    cmd = [
        "locust", "-f", str(LOCUSTFILE), "--host", args.host, "--headless",
        "-u", str(users), "-r", str(ramp), "-t", duration,
        "--csv", str(out_dir / name), "--only-summary", "--loglevel", "WARNING",
    ]
    note = " (wakes the Lambdas, not counted)" if name == "warmup" else ""
    print(f"\n=== {name}: {users} user(s), ramp {ramp}/s, {duration}{note} ===", flush=True)
    subprocess.run(cmd, check=False)
    stats = read_stats(out_dir / f"{name}_stats.csv")
    stats["_line"] = "" if name in NOT_JUDGED else line_crossed(stats.get("Aggregated", {}), args)
    return stats


def line_crossed(total: dict, args) -> str:
    """Return why the step crossed the line, or '' if it didn't."""
    if not total:
        return "no results"
    if fail_pct(total) > args.line_fail_pct:
        return f"failures {fail_pct(total):.1f}% > {args.line_fail_pct:g}%"
    if num(total, "95%") > args.line_p95_ms:
        return f"p95 {num(total, '95%'):.0f} ms > {args.line_p95_ms:g} ms"
    return ""


def read_stats(path: Path) -> dict:
    """Return {endpoint name: row} from a Locust *_stats.csv ('Aggregated' = total)."""
    if not path.exists():
        return {}
    with open(path, newline="", encoding="utf-8") as f:
        return {row["Name"]: row for row in csv.DictReader(f)}


def num(row, key) -> float:
    try:
        return float(row.get(key) or 0)
    except ValueError:
        return 0.0


def fail_pct(row) -> float:
    reqs = num(row, "Request Count")
    return 100 * num(row, "Failure Count") / reqs if reqs else 0.0


def summary(results: list, args) -> str:
    base = results[0][3].get("Aggregated", {}) if results else {}
    base_p95 = num(base, "95%") or 1
    lines = [
        f"# Load test results ({datetime.now():%Y-%m-%d %H:%M})",
        "",
        f"Host: `{args.host}`. Each step {args.duration}. Line: failures > {args.line_fail_pct:g}% "
        f"or p95 > {args.line_p95_ms:g} ms.",
        "",
        "## All requests per step",
        "",
        "| Step | Users | Requests | req/s | p50 (ms) | p95 (ms) | Max (ms) | Fail % | p95 vs baseline |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for name, users, _, stats in results:
        a = stats.get("Aggregated", {})
        if not a:
            lines.append(f"| {name} | {users} | (no data) | | | | | | |")
            continue
        lines.append(
            f"| {name} | {users} | {num(a, 'Request Count'):.0f} | {num(a, 'Requests/s'):.2f} | "
            f"{num(a, '50%'):.0f} | {num(a, '95%'):.0f} | {num(a, 'Max Response Time'):.0f} | "
            f"{fail_pct(a):.1f} | {num(a, '95%') / base_p95:.1f}x |"
        )

    endpoints = sorted({n for *_, s in results for n in s if n not in ("Aggregated", "_line")})
    lines += ["", "## p95 (ms) per endpoint", "",
              "| Endpoint | " + " | ".join(f"{n} ({u}u)" for n, u, _, _ in results) + " |",
              "|---|" + "---|" * len(results)]
    for ep in endpoints:
        cells = [f"{num(s[ep], '95%'):.0f}" if ep in s else "-" for *_, s in results]
        lines.append(f"| {ep} | " + " | ".join(cells) + " |")

    crossed = [(n, s["_line"]) for n, _, _, s in results if s.get("_line")]
    lines += ["", "## Line", ""]
    lines.append(f"Crossed at **{crossed[0][0]}**: {crossed[0][1]}. Bigger steps were skipped."
                 if crossed else "Not crossed in any step.")
    return "\n".join(lines) + "\n"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", required=True, help="API URL, e.g. https://<api-id>.execute-api.us-east-1.amazonaws.com")
    p.add_argument("--duration", default="2m", help="time per step (default 2m, the class maximum)")
    p.add_argument("--warmup", default="30s", help="warm-up time before the baseline (default 30s)")
    p.add_argument("--steps", default="warmup,baseline,step1,step2,step3,step4",
                   help="comma-separated steps to run (default: all)")
    p.add_argument("--line-p95-ms", type=float, default=5000, help="stop if p95 goes above this (default 5000)")
    p.add_argument("--line-fail-pct", type=float, default=1, help="stop if failures go above this %% (default 1)")
    p.add_argument("--out", default=str(PROJECT_ROOT / "results"), help="results folder (default: results/)")
    args = p.parse_args()

    wanted = [s.strip() for s in args.steps.split(",") if s.strip()]
    plan = [step for step in PLAN if step[0] in wanted]
    unknown = set(wanted) - {s[0] for s in PLAN}
    if unknown:
        sys.exit(f"unknown step(s): {', '.join(sorted(unknown))}")
    if any(users > MAX_USERS for _, users, _ in plan):
        sys.exit(f"class rule: max {MAX_USERS} users")

    out_dir = Path(args.out).resolve() / datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)

    results = []
    for name, users, ramp in plan:
        stats = run_step(name, users, ramp, args, out_dir)
        if name == "warmup":
            continue  # cold starts happen here; keep them out of the comparison
        results.append((name, users, ramp, stats))
        if stats["_line"]:
            print(f"\nLine crossed at {name} ({stats['_line']}). No bigger steps.")
            break

    report = summary(results, args)
    (out_dir / "summary.md").write_text(report, encoding="utf-8")
    print("\n" + report)
    print(f"Saved: {out_dir}/ (summary.md + Locust CSVs per step)")


if __name__ == "__main__":
    main()
