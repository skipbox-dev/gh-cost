"""Read GitHub Actions metadata and estimate standard Linux compute costs locally."""

import argparse
import json
import os
import re
import subprocess
import sys
import unicodedata
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

PRICE_MILLS = 6  # $0.006 per minute for standard x64 Linux (see README)
REF = "gh-cost-action" if os.getenv("GITHUB_ACTIONS") == "true" else "gh-cost"
PRICING = "https://skipbox.dev/pricing?ref=" + REF
CHECK_BILL = "https://skipbox.dev/tools/github-actions-cost?ref=" + REF
MATRIX = "https://skipbox.dev/guides/skipbox-pricing-matrix-jobs?ref=gh-cost-matrix"
LABELS = {"ubuntu-latest", "ubuntu-22.04", "ubuntu-24.04", "ubuntu-26.04"}


class ReadError(Exception):
    pass


def gh(*args):
    try:
        result = subprocess.run(
            ["gh", *args], capture_output=True, timeout=60, check=True
        )
        return json.loads(result.stdout)
    except FileNotFoundError:
        raise ReadError("Install GitHub CLI or try --demo.")
    except subprocess.TimeoutExpired:
        raise ReadError("GitHub timed out. Retry with a smaller --max-runs.")
    except subprocess.CalledProcessError as exc:
        match = re.search(rb"HTTP (\d{3})", exc.stderr)
        code = " (HTTP " + match[1].decode() + ")" if match else ""
        raise ReadError(
            "GitHub read failed"
            + code
            + ". Check gh auth status, --repo, Actions read access, and API limits."
        )


def api(path, **query):
    suffix = "?" + urlencode(query) if query else ""
    return gh("api", "--method", "GET", path + suffix)


def collect(args):
    repo = (
        args.repo
        if args.repo is not None
        else gh("repo", "view", "--json", "nameWithOwner")["nameWithOwner"]
    )
    if not re.fullmatch(r"[a-zA-Z0-9_-]+/[a-zA-Z0-9_.-]+", repo) or repo.split("/")[
        1
    ] in {".", ".."}:
        raise ReadError("Use --repo OWNER/REPO.")
    path = "repos/" + repo
    visibility = api(path).get("visibility", "unknown")
    start = datetime.now(timezone.utc) - timedelta(days=args.days)
    since = ">=" + start.strftime("%Y-%m-%dT%H:%M:%SZ")
    runs = {}
    total = 0
    for page in range(1, 1 + (args.max_runs + 99) // 100):
        data = api(
            path + "/actions/runs",
            status="completed",
            created=since,
            per_page=100,
            page=page,
        )
        total = max(total, data["total_count"])
        for run in data["workflow_runs"]:
            runs[int(run["id"])] = run.get("name") or "(unnamed)"
            if len(runs) == args.max_runs:
                break
        if len(runs) >= min(total, args.max_runs) or not data["workflow_runs"]:
            break
    jobs = {}
    pages = scanned = 0
    partial = len(runs) < total
    for run_id, name in runs.items():
        page = 1
        if pages >= args.max_jobs_pages:
            partial = True
            break
        scanned += 1
        while True:
            data = api(
                f"{path}/actions/runs/{run_id}/jobs",
                filter="all",
                per_page=100,
                page=page,
            )
            pages += 1
            for job in data["jobs"]:
                jobs[int(job["id"])] = (
                    name,
                    {
                        key: job.get(key)
                        for key in (
                            "started_at",
                            "completed_at",
                            "labels",
                            "runner_group_name",
                            "conclusion",
                        )
                    },
                )
            if (page - 1) * 100 + len(data["jobs"]) >= data["total_count"]:
                break
            if pages >= args.max_jobs_pages or len(data["jobs"]) < 100:
                partial = True
                break
            page += 1
    return (
        repo,
        visibility if visibility in {"public", "private", "internal"} else "unknown",
        total,
        scanned,
        partial,
        jobs.values(),
    )


def demo():
    rows = []
    for hour in range(720):
        start = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(hours=hour)
        for _ in range(4):
            rows.append(
                (
                    "Integration tests" if hour % 3 else "Build",
                    {
                        "started_at": start.isoformat(),
                        "completed_at": (start + timedelta(minutes=12)).isoformat(),
                        "labels": ["ubuntu-latest"],
                        "runner_group_name": "GitHub Actions",
                        "conclusion": "cancelled" if hour % 12 == 0 else "success",
                    },
                )
            )
    return "example/demo", "private", 720, 720, False, rows


def peak(events):
    active = highest = 0
    for _, delta in sorted(events):  # End before start at equal timestamps.
        active += delta
        highest = max(active, highest)
    return highest


def active_capacity(events):
    """Smallest concurrency covering 95% of active wall time, excluding idle gaps."""
    seconds: defaultdict[int, int] = defaultdict(int)
    active = last = 0
    for when, delta in sorted(events):
        if active and when > last:
            seconds[active] += when - last
        active += delta
        last = when
    total = sum(seconds.values())
    remaining = total
    for slots in sorted(seconds):
        remaining -= seconds[slots]
        if remaining * 20 <= total:
            mix, monthly = plan(slots)
            return {
                "slots": slots,
                "plan": mix,
                "monthly_usd": monthly,
                "active_seconds": total,
                "above_seconds": remaining,
            }
    return None


def plan(slots):
    # L fits 4 default jobs. Up to 3 S plans cost less than 1 L.
    # Two S plans cost $78 vs $79 for M when all jobs fit S.
    large, small = divmod(slots, 4)
    label = " + ".join(
        f"{count} × {name}" for count, name in [(large, "L"), (small, "S")] if count
    )
    return label, large * 149 + small * 39


def clean(text):
    return (
        "".join(
            c
            if c.isprintable() and not unicodedata.category(c).startswith("C")
            else " "
            for c in text
        ).strip()[:120]
        or "(unnamed)"
    )


def summary(rows, days, allowance):
    repo, visibility, found, scanned, partial, jobs = rows
    workflows: defaultdict[str, dict[str, int]] = defaultdict(
        lambda: {"jobs": 0, "minutes": 0, "cancelled_minutes": 0, "priced_minutes": 0}
    )
    events, linux = [], []
    skipped = priced = 0
    too_long = False
    for name, job in jobs:
        if (
            job.get("conclusion") == "skipped"
            or not job.get("started_at")
            or not job.get("completed_at")
        ):
            skipped += 1
            continue
        start, end = (
            int(datetime.fromisoformat(job[key].replace("Z", "+00:00")).timestamp())
            for key in ("started_at", "completed_at")
        )
        if end <= start:
            skipped += 1
            continue
        times = [(start, 1), (end, -1)]
        events.extend(times)
        minutes = (end - start + 59) // 60
        line = workflows[clean(name)]
        line["jobs"] += 1
        line["minutes"] += minutes
        if job.get("conclusion") == "cancelled":
            line["cancelled_minutes"] += minutes
        labels = job.get("labels") or []
        if (
            job.get("runner_group_name") == "GitHub Actions"
            and len(labels) == 1
            and labels[0] in LABELS
        ):
            linux.extend(times)
            line["priced_minutes"] += minutes
            priced += 1
            too_long |= minutes > 360
    ordered = [
        dict(name=name, **workflows[name])
        for name in sorted(workflows, key=lambda key: (-workflows[key]["minutes"], key))
    ]
    totals = {
        key: sum(row[key] for row in workflows.values())
        for key in ("jobs", "minutes", "cancelled_minutes", "priced_minutes")
    }
    usd = offer = None
    linux_peak = peak(linux)
    if priced and visibility == "public":
        usd = 0
    elif priced and visibility in ("private", "internal"):
        usd = max(totals["priced_minutes"] - allowance, 0) * PRICE_MILLS / 1000
        if not partial and days == 30 and not too_long:
            mix, monthly = plan(linux_peak)
            offer = {
                "plan": mix,
                "monthly_usd": monthly,
                "slots": linux_peak,
                "difference_usd": round(usd - monthly, 3),
                "active_p95": active_capacity(linux),
            }
    return dict(
        repository=repo,
        visibility=visibility,
        days=days,
        partial=partial,
        runs_scanned=scanned,
        runs_found=found,
        **totals,
        ignored_jobs=skipped,
        peak_jobs=peak(events),
        priced_jobs=priced,
        excluded_jobs=totals["jobs"] - priced,
        priced_peak_jobs=linux_peak,
        included_minutes=allowance,
        github_usd=usd,
        skipbox=offer,
        over_six_hours=too_long,
        workflows=ordered,
    )


def safe_label(name):
    # Restrict workflow names to plain words even in job summaries. Prevent
    # link syntax, workflow commands, mentions, pipes and bidi overrides.
    return (
        " ".join(
            "".join(c if c.isalnum() or c in "/-" else " " for c in clean(name)).split()
        )[:52]
        or "(unnamed)"
    )


def render(report, markdown=False):
    r = report
    title = f"GitHub Actions · {r['repository']} ({r['visibility']}) · {r['days']} days"
    lines = [("## " if markdown else "") + title, ""]
    if r["partial"]:
        found = r["runs_found"]
        if found > 1000:
            hint = "Over 1,000 runs. Shorten --days or use the billing report for the full period."
        elif found > r["runs_scanned"]:
            hint = (
                f"Try --max-runs {found} --max-jobs-pages {min(2000, max(300, 2 * found))} "
                "if your API budget allows, or shorten --days."
            )
        else:
            hint = "Check job pagination and --max-jobs-pages, or shorten --days."
        lines += ["Partial sample. " + hint, ""]
    lines += [
        (
            f"{r['runs_scanned']:,} of {r['runs_found']:,} completed runs scanned · "
            f"{r['jobs']:,} timed jobs · {r['minutes']:,} rounded job minutes · "
            f"{r['peak_jobs']:,} jobs running at peak"
        ),
        "",
        (
            f"Cancelled jobs used {r['cancelled_minutes']:,} minutes. "
            f"Skipped or missing positive duration: {r['ignored_jobs']:,} jobs."
        ),
        "",
    ]
    if r["workflows"]:
        lines += [
            "Workflow | Jobs | Minutes | Cancelled min | Standard Linux min",
            "---|---:|---:|---:|---:",
        ]
        for row in r["workflows"][:10]:
            name = safe_label(row["name"])
            lines.append(
                f"{name} | {row['jobs']:,} | {row['minutes']:,} | "
                f"{row['cancelled_minutes']:,} | {row['priced_minutes']:,}"
            )
        lines += [
            "",
            "Up to 10 workflows by rounded minutes across all runners. Use --json for the full list.",
            "",
        ]
    lines += [
        (
            f"Standard GitHub-hosted Linux x64 · {r['priced_jobs']:,} jobs · "
            f"{r['priced_minutes']:,} min · peak {r['priced_peak_jobs']:,}. "
            f"Excluded from pricing: {r['excluded_jobs']:,} other or unknown jobs."
        ),
        "",
    ]
    if r["github_usd"] is None:
        lines.append(
            "No estimate available for this runner mix or repository visibility."
        )
    elif r["visibility"] == "public":
        lines.append(
            "GitHub charges $0 for these standard jobs on a public repository."
        )
    else:
        lines.append(
            f"Estimated GitHub compute for this sample: ${r['github_usd']:,.3f} "
            f"at $0.006/min after {r['included_minutes']:,} included minutes."
        )
        if r["skipbox"]:
            offer = r["skipbox"]
            diff = offer["difference_usd"]
            result = (
                ("GitHub costs less" if diff < 0 else "Skipbox costs less")
                if diff
                else "Equal cost"
            )
            lines += [
                "",
                (
                    f"Skipbox {offer['plan']} · ${offer['monthly_usd']:,}/month · "
                    f"{offer['slots']:,} simultaneous 4-vCPU / 16-GB jobs. "
                    f"{result} (difference ${abs(diff):,.3f})."
                ),
                "",
                (
                    "Assumes the same runtime and observed peak. Check memory, runner "
                    "compatibility, and team-wide queues before moving a job."
                ),
            ]
            typical = offer.get("active_p95")
            if typical and typical["slots"] < offer["slots"]:
                lines += [
                    "",
                    (
                        f"Lower capacity to test: {typical['plan']} · "
                        f"${typical['monthly_usd']:,}/month. Standard Linux concurrency "
                        f"exceeded {typical['slots']:,} for {typical['above_seconds']:,} "
                        f"of {typical['active_seconds']:,} active seconds. "
                        "Jobs could queue. This overlap does not predict wait time."
                    ),
                    f"Compare batch times with your own inputs: {MATRIX}#calculator",
                ]
            elif r.get("demo"):
                lines += [
                    "",
                    (
                        "Try the demo with a 24-minute target instead of 12: "
                        f"{MATRIX}&cpu=4&jobs=4&duration=12&target=24#calculator"
                    ),
                ]
        elif r["over_six_hours"]:
            lines += ["", "A Linux job exceeds the Skipbox 6-hour limit."]
        else:
            lines += ["", "Monthly comparison requires a complete 30-day sample."]
    if r["cancelled_minutes"]:
        lines += [
            "",
            "Check how often pushes supersede tests on the same branch before cancelling older runs.",
        ]
    lines += [
        "",
        "Estimate only. Reconcile credits and other runner types with your billing report.",
        "",
        f"Check your usage report: {CHECK_BILL}",
        f"Review Skipbox plans: {PRICING}",
    ]
    return "\n".join(lines)


def bounded(low, high):
    def parse(value):
        n = int(value)
        if low <= n <= high:
            return n
        raise argparse.ArgumentTypeError(f"choose a value from {low} to {high}")

    return parse


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    parser.add_argument(
        "-R", "--repo", help="OWNER/REPO (defaults to the current repository)"
    )
    parser.add_argument(
        "--days", type=bounded(1, 90), default=30, help="lookback in days"
    )
    parser.add_argument(
        "--max-runs", type=bounded(1, 1000), default=100, help="limit completed runs"
    )
    parser.add_argument(
        "--max-jobs-pages",
        type=bounded(1, 2000),
        default=150,
        help="limit job API requests",
    )
    parser.add_argument(
        "--included-minutes",
        type=bounded(0, 10**10),
        default=0,
        help="standard Linux minutes available for this sample",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="use 30 days of synthetic private jobs offline",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--json", action="store_true", help="print structured data")
    mode.add_argument(
        "--markdown", action="store_true", help="print a GitHub job summary"
    )
    args = parser.parse_args(argv)
    try:
        report = summary(
            demo() if args.demo else collect(args),
            30 if args.demo else args.days,
            args.included_minutes,
        )
    except ReadError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (KeyError, TypeError, ValueError, AttributeError):
        print("Unexpected GitHub data. Check access and try again.", file=sys.stderr)
        return 1
    report["demo"] = args.demo
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        if args.demo:
            print("Demo with synthetic data.\n")
        print(render(report, args.markdown))
    return 0
