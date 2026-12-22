#!/usr/bin/env python3
"""Run every Olympus Mons Python test suite, per-suite (SPR2-A0-08).

The gap analysis (docs/research/plan-vs-code-gap-analysis.md §7 finding 3)
verified that NO single full-tree invocation works on the dev host:
`python -m unittest discover -s tests` breaks because tests/platform/
shadowed stdlib `platform` for scripts/capture_env.py — fixed in SPR2-A0-08
by the rename to tests/platform_suite/ — and the controlplane suite needs the
web dependencies on PYTHONPATH (workspace-local on the SPR2-A0-01 dev host;
see controlplane/requirements.txt for the canonical pip install). This runner
therefore invokes each suite SEPARATELY, in its documented runtime, and
prints a per-suite summary.

Behavior:

* 7 Python suites: storage, identity, monitoring, media, backup,
  controlplane, platform_suite.
* controlplane needs the pinned web stack (fastapi/uvicorn/httpx/pydantic).
  If a deps directory exists at tmp/py314-deps (the SPR2-A0-01 dev-host
  arrangement), it is put on PYTHONPATH for that suite; otherwise the suite
  runs with the ambient environment and, if its import fails, is SKIPPED
  with a documented reason (never reported as a pass).
* admin-ui is pnpm-based (vite/vitest, SPR1-A6-01): noted and SKIPPED with a
  documented reason when node/pnpm are not resolvable; otherwise it is still
  NOT run here — its canonical commands live in admin-ui/README.md (the
  bundled-runtime PATH prepend is documented there and out of scope for this
  stdlib runner). This keeps the runner stdlib-only and honest.
* Per-suite: subprocess with the repo root as cwd; stdout/stderr merged into
  a per-suite line-bounded tail; summary table (suite, tests, result, exit
  code); exit 1 if any suite failed or errored.

Usage:
    python scripts/run_all_tests.py            # all suites
    python scripts/run_all_tests.py storage    # only suites matching args

Cross-platform: pathlib everywhere; works on the dev host and the Pi.
Read-only toward the repo (test scratch goes to gitignored tmp/).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

#: The dev-host dependency arrangement created by SPR2-A0-01 (gitignored).
#: Overridable with OLYMPUS_WEB_DEPS_DIR for other checkouts.
LOCAL_DEPS_DIR = Path(
    os.environ.get("OLYMPUS_WEB_DEPS_DIR", str(REPO_ROOT / "tmp" / "py314-deps"))
)


@dataclass(frozen=True)
class Suite:
    name: str
    tree: str                    # tests/<tree>
    needs_web_deps: bool = False
    note: str = ""


PYTHON_SUITES = (
    Suite("storage", "tests/storage"),
    Suite("identity", "tests/identity"),
    Suite("monitoring", "tests/monitoring"),
    Suite("media", "tests/media"),
    Suite("backup", "tests/backup"),
    Suite("controlplane", "tests/controlplane", needs_web_deps=True,
          note="web stack pinned in controlplane/requirements.txt (ADR-0003 "
               "§4: system Python only)"),
    Suite("platform_suite", "tests/platform_suite",
          note="renamed from tests/platform in SPR2-A0-08 (stdlib-platform "
               "shadowing fix)"),
)

_TAIL_RE = re.compile(r"Ran (\d+) tests? in ([\d.]+)s")
_OK_RE = re.compile(r"^OK\b", re.MULTILINE)


def discover_interpreter() -> str:
    return sys.executable or "python"


def _suite_environment(suite: Suite) -> dict:
    """Environment for one suite; the web-deps dir is prepended to PYTHONPATH
    when it exists (SPR2-A0-01 dev-host arrangement)."""
    env = dict(os.environ)
    if suite.needs_web_deps and LOCAL_DEPS_DIR.is_dir():
        existing = env.get("PYTHONPATH", "")
        parts = [str(LOCAL_DEPS_DIR)] + [p for p in existing.split(os.pathsep) if p]
        env["PYTHONPATH"] = os.pathsep.join(parts)
    return env


def _web_stack_importable(env: dict, interpreter: str) -> bool:
    """True when the pinned web stack imports under `env` (fastapi/uvicorn/
    httpx/pydantic — the controlplane suite's hard imports)."""
    probe = subprocess.run(
        [interpreter, "-c", "import fastapi, uvicorn, httpx, pydantic"],
        cwd=str(REPO_ROOT), env=env, capture_output=True, text=True, timeout=120,
    )
    return probe.returncode == 0


def run_suite(suite: Suite, interpreter: str, verbose: bool, env: dict):
    """Run one suite; return (exit_code, ran_count, tail_text)."""
    command = [
        interpreter, "-m", "unittest", "discover",
        "-s", suite.tree.replace("/", os.sep),
    ]
    if verbose:
        command.append("-v")
    completed = subprocess.run(
        command,
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=1800,
    )
    output = (completed.stdout or "") + (completed.stderr or "")
    match = _TAIL_RE.search(output)
    ran = int(match.group(1)) if match else None
    # Keep the human-meaningful tail: the last ~30 lines.
    lines = [line for line in output.splitlines() if line.strip()]
    tail = "\n".join(lines[-30:])
    return completed.returncode, ran, tail


def main(argv) -> int:
    verbose = "-v" in argv
    args = [a for a in argv if a != "-v"]
    suites = [
        suite for suite in PYTHON_SUITES
        if not args or any(arg in suite.name for arg in args)
    ]
    interpreter = discover_interpreter()
    print(f"Olympus Mons full-suite runner — interpreter {interpreter}")
    if LOCAL_DEPS_DIR.is_dir():
        print(f"web deps for controlplane: {LOCAL_DEPS_DIR} (PYTHONPATH)")
    else:
        print(f"web deps dir not found ({LOCAL_DEPS_DIR}; override with "
              "OLYMPUS_WEB_DEPS_DIR) — the controlplane suite is SKIPPED "
              "with a documented reason unless the ambient environment "
              "provides the web stack")

    results = []
    any_failure = False
    for suite in suites:
        tree_path = REPO_ROOT / suite.tree
        if not tree_path.is_dir():
            results.append((suite.name, None, "MISSING", 2, "suite tree absent"))
            any_failure = True
            continue
        print(f"\n=== {suite.name} ({suite.tree}) ===", flush=True)
        if suite.note:
            print(f"    note: {suite.note}")
        env = _suite_environment(suite)
        if suite.needs_web_deps and not _web_stack_importable(env, interpreter):
            reason = (
                "web stack not importable under this interpreter — install "
                "controlplane/requirements.txt (canonical: python -m pip "
                "install -r controlplane/requirements.txt) or point "
                "OLYMPUS_WEB_DEPS_DIR at a directory providing fastapi/"
                "uvicorn/httpx/pydantic (dev-host arrangement: tmp/py314-deps, "
                "SPR2-A0-01 evidence notes)"
            )
            print(f"    SKIPPED (documented): {reason}")
            results.append((suite.name, None, "SKIP", 0, reason))
            continue
        exit_code, ran, tail = run_suite(suite, interpreter, verbose, env)
        passed = exit_code == 0 and tail and bool(_OK_RE.search(tail))
        if exit_code == 0 and not passed:
            # Exit 0 without an OK line: report honestly as suspect.
            results.append((suite.name, ran, "NO-OK-LINE", exit_code, tail))
            any_failure = True
            continue
        label = "PASS" if passed else "FAIL"
        if not passed:
            any_failure = True
        results.append((suite.name, ran, label, exit_code, tail))
        print(tail)

    # admin-ui: pnpm-based, documented skip unless requested AND available.
    admin_ui_dir = REPO_ROOT / "admin-ui"
    if not args or any("admin" in arg for arg in args):
        print("\n=== admin-ui ===")
        if admin_ui_dir.is_dir():
            has_node = shutil.which("node") is not None
            has_pnpm = shutil.which("pnpm") is not None
            print(
                "    SKIPPED (documented): pnpm-based suite (vite/vitest, "
                "SPR1-A6-01); canonical commands live in admin-ui/README.md "
                f"(bundled-runtime PATH prepend). node on PATH: {has_node}; "
                f"pnpm on PATH: {has_pnpm}. This stdlib runner does not "
                "execute the JS toolchain."
            )
        else:
            print("    SKIPPED (documented): admin-ui/ not present in this "
                  "checkout.")

    print("\n==== SUMMARY ====")
    print(f"{'suite':<18}{'tests':>8}  {'result':<10}{'exit':>5}")
    for name, ran, label, exit_code, _tail in results:
        count = str(ran) if ran is not None else "—"
        print(f"{name:<18}{count:>8}  {label:<10}{exit_code:>5}")
    if any_failure:
        print("\nRESULT: FAILURE (at least one suite failed / was suspect)")
        return 1
    print("\nRESULT: ALL GREEN")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
