#!/usr/bin/env python3
"""Run a pytest suite and print a clear summary report.

Usage:
    python3 scripts/run_tests.py <all|ragdoll|solar-system> [pytest args...]

Prints, at the end, a summary with total tests, passed/failed/skipped
counts, per-suite and slowest-test timing breakdown, and wall-clock
runtime. Never exits 0 when pytest reports failures.
"""
import argparse
import re
import subprocess
import sys
import time


def _suite_args(target):
    if target == "all":
        return ["tests/", "--ignore=tests/end_to_end/"]
    if target == "ragdoll":
        return ["tests/ragdoll/"]
    if target == "solar-system":
        return ["tests/solar_system/"]
    raise ValueError(f"Unknown test target: {target!r}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=["all", "ragdoll", "solar-system"])
    parser.add_argument("pytest_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()

    extra = [a for a in args.pytest_args if a != "--"]
    pytest_args = _suite_args(args.target) + extra

    start = time.time()
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", *pytest_args, "--durations=10", "-q"],
        capture_output=True,
        text=True,
        env={"SOLAR_LIGHT_TEST": "1", **dict(__import__("os").environ)},
    )
    wall = time.time() - start
    output = proc.stdout + proc.stderr
    print(output)

    # Parse counts from the pytest summary line.
    total_passed = 0
    total_failed = 0
    total_skipped = 0
    total_error = 0
    summary_line = re.findall(
        r"(\d+)\s+passed|(\d+)\s+failed|(\d+)\s+skipped|(\d+)\s+error", output
    )
    for passed, failed, skipped, error in summary_line:
        total_passed += int(passed or 0)
        total_failed += int(failed or 0)
        total_skipped += int(skipped or 0)
        total_error += int(error or 0)
    # The regex above double-counts; take the outermost summary instead.
    m = re.search(
        r"=\s*(\d+)\s+passed(?:\s*,\s*(\d+)\s+failed)?(?:\s*,\s*(\d+)\s+skipped)?\s*(?:\((\d+)\s+error(?:s)?\))?\s*(?:in\s+[\d.]+s)?\s*=",
        output,
    )
    if m:
        total_passed = int(m.group(1))
        total_failed = int(m.group(2) or 0)
        total_skipped = int(m.group(3) or 0)
        total_error = int(m.group(4) or 0)

    total = total_passed + total_failed + total_skipped + total_error

    # Slowest tests from --durations output.
    slowest = []
    dur_block = re.findall(r"^\s*(\d+(?:\.\d+)?)s\s+(tests/\S+?)\s*$", output, re.MULTILINE)
    for seconds, name in dur_block[:10]:
        slowest.append((float(seconds), name))
    slowest.sort(reverse=True)

    print()
    print("=" * 64)
    print("TEST SUMMARY")
    print("=" * 64)
    print(f"  suite:        {args.target}")
    print(f"  total tests:  {total}")
    print(f"  passed:       {total_passed}")
    print(f"  failed:       {total_failed}")
    print(f"  skipped:      {total_skipped}")
    if total_error:
        print(f"  errors:       {total_error}")
    print(f"  wall-clock:   {wall:.1f}s")
    if slowest:
        print("  slowest tests:")
        for seconds, name in slowest[:5]:
            print(f"    {seconds:7.2f}s  {name}")
    print("=" * 64)

    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
