#!/usr/bin/env python3
"""Run the test suite with live progress and a coverage report.

Usage:
    python3 scripts/run_tests.py <all|ragdoll|solar-system> [pytest args...]

Streams pytest's verbose output live to the terminal, then runs
`coverage report -m` so the run ends with a per-file statement/line
coverage table (missing lines shown). Exits non-zero on any failure.
"""
import argparse
import os
import subprocess
import sys
import tempfile


def _suite_args(target):
    if target == "all":
        return ["tests/", "--ignore=tests/end_to_end/"]
    if target == "ragdoll":
        return ["tests/ragdoll/"]
    if target == "solar-system":
        return ["tests/solar_system/"]
    if target == "biodefense":
        return ["tests/biodefense/"]
    raise ValueError(f"Unknown test target: {target!r}")


def _coverage_source(target):
    # Coverage is scoped to what the suite can actually exercise: the
    # per-simulation suites cover that simulation's packages (the shared
    # server routes are only partially exercised in-process — the rest runs
    # in the subprocess server booted by the HTTP integration tests).
    if target == "all":
        return ["simulations", "server", "scripts"]
    if target == "ragdoll":
        return ["simulations.ragdoll", "server.routes.ragdoll"]
    if target == "solar-system":
        # The routes module is only exercised in the subprocess server, never
        # in-process, so it stays out of the coverage source.
        return ["simulations.solar_system"]
    if target == "biodefense":
        return ["simulations.biodefense", "server.routes.biodefense"]
    raise ValueError(f"Unknown test target: {target!r}")


def _has_coverage():
    try:
        import coverage  # noqa: F401
        return True
    except ImportError:
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("target", choices=["all", "ragdoll", "solar-system", "biodefense"])
    parser.add_argument("pytest_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()

    extra = [a for a in args.pytest_args if a != "--"]
    pytest_args = _suite_args(args.target) + extra

    env = {"SOLAR_LIGHT_TEST": "1", **dict(os.environ)}

    # Coverage runs the suite so the final report covers production code;
    # live progress still streams to the terminal because we don't capture.
    with tempfile.NamedTemporaryFile(suffix=".coverage", prefix=".coverage.", delete=False) as tmp:
        cov_data = tmp.name
    try:
        if _has_coverage():
            cmd = [sys.executable, "-m", "coverage", "run", "--source=" + ",".join(_coverage_source(args.target)), f"--data-file={cov_data}", "-m", "pytest", *pytest_args, "-v"]
        else:
            cmd = [sys.executable, "-m", "pytest", *pytest_args, "-v"]
        proc = subprocess.run(cmd, env=env)
        if _has_coverage():
            subprocess.run([sys.executable, "-m", "coverage", "report", "-m", f"--data-file={cov_data}"], env=env)
            # Coverage is advisory; pytest's exit code governs pass/fail.
        return proc.returncode
    finally:
        try:
            os.unlink(cov_data)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
