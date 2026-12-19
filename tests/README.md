# tests/ — suites and the evidence-record convention (A9)

This directory holds the cross-module test suites. Its outer files (`README.md`,
future suite-level fixtures/helpers) and `scripts/capture_env.py` are owned by
the **A9 Test & Release Engineer**. `tests/storage/` is owned by **A2**
(tasks SPR1-A2-01+): edits to that tree belong to A2 tasks only.

Normative references: AGENT_SYSTEM §2 (rules), §3 A9, §10 (reports), §12 (test
strategy); ADR-0001 (stack, runtimes); docs/STATUS.md (risk 4 — dev-runtime skew).

---

## 1. Rule zero: a dev host is never a Pi

* **Every result names the machine and the runtime it ran on.** Dev-host results
  may **never** be presented as Raspberry Pi (target) evidence — not in
  completion reports, release notes, or status entries (AGENT_SYSTEM §2 rule 5;
  ADR-0001; A9 role definition).
* Target-device tests that cannot run because the Pi is unreachable are recorded
  as **"NOT EXECUTED — blocked on Pi access"** — never skipped silently, never
  substituted.
* This rule is enforced in artifacts, not just in prose: every test execution is
  paired with a machine-generated environment record (§3). On a dev host the
  record's `target_pi` section is always `"unverified": true`, so a citation
  cannot masquerade as target evidence.

## 2. Running the storage suite under both dev runtimes

Run from the **repository root** (so `from storage import …` resolves). The
suite must pass under **both** dev runtimes — system Python 3.14.6 and the
DSH-bundled Python 3.12.14 (STATUS.md risk 4 / SPR0 finding §8.3; the Pi's
expected 3.13 interpreter is unverified; API surface ≤ 3.11 per ADR-0001).

Windows / PowerShell (current dev host):

```powershell
# system Python 3.14.6
python -m unittest discover -s tests/storage -v

# DSH-bundled Python 3.12.14 (canonical path on this dev host; other hosts may differ)
& "C:\Users\mahmudu.hasan\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" -m unittest discover -s tests/storage -v
```

POSIX shell (Linux / Pi — command **shape** only; a result from this command is
a Pi result only after it was actually run on the Pi with a paired env record):

```bash
python3 -m unittest discover -s tests/storage -v
```

* Expected success tail: `Ran <N> tests in <X>s` followed by `OK`. The current N
  for the storage suite belongs to A2 — see `storage/README.md` §9 (183 tests as
  of SPR1-A2-03).
* **PATH trap:** `python` on PATH may not be the interpreter that actually ran
  (on this host PATH `python` is 3.14.6 even when the suite ran under the
  bundled 3.12.14). The env record separates `tools.python` (PATH resolution)
  from `runtime` (exact interpreter). **Always cite `runtime`** when naming the
  runtime a result was produced under.

## 3. Evidence-record convention: every test execution logs one record

Before (or immediately after) each suite run, capture the environment **with the
same interpreter and shell** and store both artifacts together under
`docs/evidence/`:

```powershell
mkdir docs/evidence            # first use only (git tracks files, not empty dirs)
python scripts/capture_env.py > docs/evidence/20261220-SPR1-A9-01-py3146-env.json
python -m unittest discover -s tests/storage -v > docs/evidence/20261220-SPR1-A9-01-py3146-suite.log
```

* **One record per test execution.** The env record is the machine-generated
  citation that completion reports and release notes reference instead of
  hand-typed claims (AGENT_SYSTEM §10; brief SPR1-A9-01).
* **File naming:** `YYYYMMDD-<TASK-ID>-<runtime>-env.json` for environment
  records, `YYYYMMDD-<TASK-ID>-<runtime>-suite.log` for the verbatim test
  output. `<runtime>` is a short human tag (`py3146`, `py31214`, `pi313`); the
  authoritative runtime identity is inside the record (`runtime` section).
* **Pairing:** every suite log cites the env record produced by the same
  invocation. An unpaired log is not acceptable evidence.
* **Where evidence lives:** `docs/evidence/`. Evidence files are committed on
  the task branch that produced them. They contain host identity (hostname,
  local paths) — internal project evidence; keep secrets, user data and media
  out of Git per AGENT_SYSTEM §11.
* **The unverified rule:** a field that could not be observed is emitted as
  `{"unverified": true, "reason": "<why>"}` and its dotted path is listed in the
  top-level `unverified_fields` array. Consumers **must** check
  `unverified_fields`; citing an unverified field without stating its reason is
  a violation of this convention. Nothing is ever guessed.

## 4. Evidence-record JSON schema — `olympus-mons/evidence-env/1`

Emitted by `python scripts/capture_env.py` (stdlib only, no network, read-only,
cross-platform unchanged on Windows and Linux). JSON on stdout; exit 0 when a
complete record was emitted.

| Field | Meaning | Source |
|---|---|---|
| `schema` | Constant `"olympus-mons/evidence-env/1"` | — |
| `generated_at_utc` | UTC timestamp, ISO-8601 with `+00:00` offset | `datetime.now(timezone.utc)` |
| `host.hostname` | Local machine name (local lookup only, no network) | `platform.node()` |
| `host.system` / `.release` / `.version` | OS identity ("Windows"/"Linux", release, build) | `platform.*` |
| `host.machine` | CPU architecture (e.g. `AMD64`, `aarch64` on the Pi) | `platform.machine()` |
| `host.processor` | CPU description | `platform.processor()` |
| `host.platform_summary` | One-line platform string | `platform.platform()` |
| `host.distro_name` | `PRETTY_NAME` from `/etc/os-release` (Linux; Debian 13 on the Pi) or Windows release string (win32) | `platform.freedesktop_os_release()` / `platform.win32_ver()` |
| `runtime.executable` / `.version` / `.implementation` / `.full_version` / `.sys_platform` | **The exact interpreter running the script** — cite this for the run | `sys.executable`, `sys.version`, … |
| `tools.git` / `tools.node` / `tools.python` / `tools.python3` | `{path, version}` resolved **on PATH**; `--version` must exit 0 to count as observed | `shutil.which` + subprocess |
| `git_repo.root` / `.branch` / `.head` | Repository git state (read-only queries; works in linked worktrees; `branch` is `"HEAD"` when detached) | `git -C <repo> rev-parse …` |
| `git_repo.dirty` / `.dirty_entries` | Working-tree cleanliness (includes untracked files) | `git status --porcelain` |
| `git_repo.linked_worktree` | True when run inside a linked worktree (per-worktree git dir ≠ common dir) | `git rev-parse --absolute-git-dir` vs `--git-common-dir` |
| `target_pi` | Always `{"unverified": true, "reason": …}` on a dev host — the Pi is never probed (no network, no hardware discovery) | by design |
| `unverified_fields` | Dotted paths of every field emitted via the unverified convention | collected by the script |

`tools.python3` is a cross-platform addition beyond the brief's git/node/python
minimum: Debian/Pi systems often expose only `python3`. On this Windows dev host
it resolves to the Microsoft Store alias stub and is (correctly) unverified.

## 5. Suite inventory and ownership

| Tree | Owner | Notes |
|---|---|---|
| `tests/storage/` | A2 (SPR1-A2-01+) | 183 unit tests as of SPR1-A2-03; fixtures only, no real devices — see `storage/README.md` §9 |
| `tests/README.md`, `scripts/capture_env.py` | A9 (SPR1-A9-01) | this convention |

Later suites (`tests/identity`, `tests/monitoring`, …) follow the same pattern:
run with `python -m unittest discover -s tests/<tree> -v` under **both** dev
runtimes, each execution paired with one env record in `docs/evidence/`.
