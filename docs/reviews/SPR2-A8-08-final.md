# Review — SPR2-A8-08 (batched: SPR2-A6-03 + SPR2-A0-04 + SPR2-A7-03)

- **Task ID:** SPR2-A8-08 (batched micro-review of three wave-3 branches)
- **Reviewer:** A8 Independent Reviewer / Security & Quality Auditor (fresh instance,
  AGENT_SYSTEM §15 — not an implementer of any branch under review)
- **Date:** 2026-12-20 (Asia/Dhaka)
- **Base of all three branches:** `52a2e02` (verified: `git merge-base` = `52a2e02` for each)
- **Branches / worktrees inspected:**
  - `task/SPR2-A6-03` (4 commits, tip `fac1305`) — `.worktrees/a6c` — admin-ui doc + error-map pass
  - `task/SPR2-A0-04` (4 commits, tip `c465891`) — `.worktrees/plat2` — platform validator hardening
  - `task/SPR2-A7-03` (4 commits, tip `4376926`) — `.worktrees/a7b` — monitoring/ alert center (~1,100 new lines)
- **Method:** every changed line of every commit read; suites re-run by this reviewer in place
  under the specified runtimes; independent probes written and executed by this reviewer
  (byte-identity sha256 checks, validator CLI mutations, store isolation/redaction/authz probes,
  red-first re-derivations from the base commit); worktrees left clean (verified `git status`).
- **Write discipline kept:** the only file written by this reviewer is this review. All probe
  artifacts lived under gitignored `tmp/` and were deleted afterwards.

---

## 1. Branch `task/SPR2-A6-03` — admin-ui doc + error-map pass (LOW-A/B/C)

### 1.1 What the branch changes (verified by reading every diff hunk)

4 commits on `52a2e02`:

| Commit | Content |
|---|---|
| `0a7a1e1` | LOW-A: mock audit-limit error → `bad_request` (+ details), CONTRACT.md §3 row updated, red-first test added |
| `04b2307` | LOW-B: README bundle sizes restated (JS-only line + true totals) |
| `5af0a0c` | LOW-C: MediaView "generated never" replaced by deferred-surface Notice pattern |
| `fac1305` | Evidence: verbatim install/build/test/check transcripts (bundled runtime) |

Files: `admin-ui/README.md`, `admin-ui/api/CONTRACT.md`, `admin-ui/api/adapters/mock.ts`,
`admin-ui/src/views/MediaView.svelte`, `admin-ui/tests/api/contract-roundtrip.test.ts`,
`admin-ui/tests/views/views-smoke.test.ts`, `docs/evidence/20261220-SPR2-A6-03-node-pnpm.log`.
Scope discipline: **admin-ui/ only** (plus its evidence log) — brief respected, no scope creep.

### 1.2 LOW-A — error-map alignment to the LIVE API (verified, not assumed)

Verified against the integrated truth in this main worktree (`controlplane/app.py`, read-only):

- Audit `limit` is `Query(default=DEFAULT_AUDIT_LIMIT, ge=1, le=MAX_AUDIT_LIMIT)`
  (app.py:658-661) with `DEFAULT_AUDIT_LIMIT = 50`, `MAX_AUDIT_LIMIT = 500` (app.py:143-144).
  Out-of-range / non-integer `limit` trips FastAPI `RequestValidationError`, whose handler
  answers **400 `bad_request`, message "request does not match the API contract"**, with a
  per-field `details` array of `{loc: [str, ...], msg, type}` (app.py:279-287). Verified verbatim.
- Bad `state` filter on `GET /volumes` is the API's own **in-handler** check raising
  `ApiError(400, "validation_error", ...)` (app.py:571-576). Verified verbatim.

Branch alignment, checked line by line:

- `api/CONTRACT.md` §3: the `validation_error` row now scopes the API's own param validation to
  the in-handler `state`-filter check on `GET /volumes`; the transport row documents that a
  request-validation failure (audit `limit` constraint) maps to **`bad_request`** with the
  per-field details array — matches the live handler exactly (message + code + status).
- `api/adapters/mock.ts` (`auditResponse`): the same condition now throws
  `ApiProblem('bad_request', 'request does not match the API contract', {details: [{loc:
  ['query','limit'], msg: 'Input should be an integer between 1 and 500', type: 'int_parsing'}]})`
  — **message and details SHAPE mirror the live handler**; the mock's constants
  (`DEFAULT_AUDIT_LIMIT=50`, `MAX_AUDIT_LIMIT=500`) match app.py exactly. The `state` filter
  path is untouched and still renders `validation_error` (correct).
- Test `contract-roundtrip.test.ts`: new test "maps a bad audit limit to bad_request, exactly
  like the live API (LOW-A)" probes `'0'`, `'501'`, `'not-a-number'` and asserts
  `code: 'bad_request'` + the live message. **Red-first independently re-derived by this
  reviewer** (see 1.5).

### 1.3 LOW-B — README bundle totals (re-measured by this reviewer)

Ran `pnpm install && pnpm run build && pnpm run test && pnpm run check` **myself** in
`.worktrees/a6c/admin-ui` under the bundled runtime (node v24.21.0, pnpm 11.28.5). Build output
(verbatim from my run):

```
dist/index.html                   0.48 kB │ gzip:  0.31 kB
dist/assets/index-BWKiXP-V.css   12.37 kB │ gzip:  2.66 kB
dist/assets/index-Bajrja50.js   150.64 kB │ gzip: 46.19 kB
✓ built in 497ms
EXIT_BUILD=0
```

Independent byte measurement of `dist/` (`Get-Item ... .Length`): HTML 482 B, JS 150,641 B,
CSS 12,370 B → totals **163,493 B = 163.49 kB raw; 46.19+2.66+0.31 = 49.16 kB gzip**. The
README now states "JS bundle **150.6 kB raw / 46.2 kB gzip**; the full build (JS+CSS+HTML)
totals **≈163.5 kB raw / ≈49.2 kB gzip** (JS 150.64 + CSS 12.37 + HTML 0.48 …)". **Honest and
measured-true.** The test-count table (48/16/18/23 = 105) matches the actual suite. Worktree
stays clean after the build (dist/ and node_modules gitignored — verified `git status`).

### 1.4 LOW-C — MediaView deferred notice (verified)

- "generated never" no longer appears anywhere in shipped UI code (grep over `.worktrees/a6c`:
  it survives only in tests asserting its absence, the README describing the fix, and the
  archived review/brief docs that found it).
- The new `Notice` usage (`tone="warning" title="Plan metadata deferred (live API)"` /
  `tone="info" title="No plan timestamp in the contract"`) follows the exact component pattern
  used by AlertsView / AdmissionView / BackupView / ExplorerView deferred surfaces (verified by
  grep over `src/views/*.svelte`). The notice states the contract gap (ThrottlingPlanView has no
  `generated_at`) instead of fabricating a timestamp. `views-smoke.test.ts` pins both strings and
  asserts `not.toContain('generated never')`.

### 1.5 Suite + red-first (this reviewer's own runs)

```
> node.exe pnpm.mjs install   → Already up to date … EXIT_INSTALL=0
> node.exe pnpm.mjs run build → ✓ built in 497ms … EXIT_BUILD=0
> node.exe pnpm.mjs run test  → ✓ client (16) ✓ contract-roundtrip (48) ✓ transport (18)
                                ✓ views-smoke (23); Test Files 4 passed (4); Tests 105 passed (105)
                                … EXIT_TEST=0
> node.exe pnpm.mjs run check → svelte-check found 0 errors and 0 warnings … EXIT_CHECK=0
```

Red-first re-derivation (independent): extracted the pre-fix `admin-ui/api/adapters/mock.ts`
byte-exactly via `git show 52a2e02:…` into a tmp copy of the project and ran only the new LOW-A
test against it:

```
× maps a bad audit limit to bad_request, exactly like the live API (LOW-A)
AssertionError: expected ApiProblem … to match object { code: 'bad_request', … }
Received: ApiProblem { "code": "validation_error" }        ← the old, wrong shape
Test Files 1 failed | 3 passed (4); Tests 1 failed | 104 passed (105)
```

The remaining 104 tests still pass against the pre-fix mock — the red is isolated to the LOW-A
regression, and the same test is green in the real worktree. Red-first claim: **verified**.

### 1.6 Findings (A6-03)

| ID | Severity | Finding | Evidence |
|---|---|---|---|
| R6-1 | Low | The mock's `details[0].msg/type` are synthetic ("Input should be an integer between 1 and 500" / `int_parsing`) whereas the live pydantic handler would emit e.g. `type: less_than_equal` / "Input should be less than or equal to 500" for `limit=501`. Shape-compatible (`{loc[], msg, type}`), message+code exact; no UI surface renders details. Acceptable as shipped. | mock.ts:170-178 vs app.py:279-287 |
| R6-2 | Info | The branch's evidence log does not include a red-first transcript (only the green suite). Red-first is nonetheless verified independently (1.5). | evidence log; this review §1.5 |

### 1.7 Verdict (A6-03)

**APPROVE.** All three LOW items are fixed exactly as briefed, against the live API, with tests
green (105/105, 0 svelte-check) under the documented bundled runtime. No Critical/High/Medium.
Findings R6-1 (Low) is a wording nuance in a mock, not a contract break.

---

## 2. Branch `task/SPR2-A0-04` — platform/ validator hardening (L-1..L-4)

### 2.1 What the branch changes (verified by reading every diff hunk)

4 commits on `52a2e02`:

| Commit | Content |
|---|---|
| `4953e34` | L-1 `_cap_entries` (flow-style cap lists), L-2 `_handle_blocks` + block-scoped unix/TCP rules, L-3 socket-rule YAML normalization; red-first regression tests |
| `060e0e4` | L-4: compose forwards `CONTROLPLANE_SOCKET_PATH` (env entry + forwarding tests + README note) |
| `a2215d3` | Evidence: env record + verbatim suite log (86 tests OK) + red-first run notes |
| `c465891` | Hygiene: `test_validate_platform.py` CRLF→LF normalization |

Files: `platform/README.md`, `platform/compose.yaml`, `platform/validate_platform.py`,
`tests/platform/test_compose_contract.py`, `tests/platform/test_validate_platform.py`,
`docs/evidence/…`. Scope discipline: **platform/ + tests/platform/ only** — brief respected.

### 2.2 L-1 — flow-style cap lists (probes PASS)

New `_cap_entries()` parses block-style entries AND flow-style inline sequences
(`cap_add: [SYS_ADMIN]`), comment-tolerant, quote-tolerant. This reviewer's independent probes
(validator CLI on tmp copies) — all as expected:

```
[PASS] L1a flow cap_add [SYS_ADMIN] -> reject          (exit=1, compose.harden.caps)
[PASS] L1b flow cap_add [SYS_ADMIN, NET_BIND_SERVICE] -> reject
[PASS] L1c flow cap_add quoted [SYS_ADMIN] -> reject
[PASS] L1d flow cap_drop [ALL] -> accept               (exit=0)
[PASS] L1e flow cap_drop [ALL] + flow cap_add ok -> accept
[PASS] L1f flow cap_drop [MKNOD] (no ALL) -> reject
[PASS] L1g flow cap_add lowercase entry -> reject (whitelist exact, fail closed)
[PASS] L1h block cap_add SYS_ADMIN still rejects (prior class preserved)
[PASS] L1i flow cap_add [SYS_ADMIN] after another service entry -> reject
```

### 2.3 L-2 — block-scoped, multi-handle-aware unix check (probes PASS)

New `_handle_blocks()` scans ACTIVE `handle <matcher> {` blocks (same-indent `}` closes,
comments/blank lines skipped, content lines comment-stripped). Both controlplane route matchers
(`/api/v1/*`, `/openapi.json`) must each carry a `reverse_proxy unix/` upstream and must carry
NO non-unix `reverse_proxy`. Probes:

```
[PASS] L2a single-handle swap /api/v1 -> 127.0.0.1:8080 -> reject (unix-socket rule)
[PASS] L2b same swap reports no-tcp-controlplane too
[PASS] L2c single-handle swap /openapi.json -> controlplane-api:8080 -> reject
[PASS] L2d BOTH handles swapped -> reject
[PASS] L2e TCP proxy added alongside unix in the /api/v1 block -> reject
[PASS] L2f controlplane handle with no proxy at all -> reject (unix missing)
[PASS] L2h opener with trailing comment ('handle /api/v1/* { # note') still caught
[PASS] L2i TCP inside a nested block of a controlplane handle -> reject (conservative)
```

Residual shape probes (fail-closed verified, no evasion found):

- `handle /api/v1/*{` (no space before brace) — still caught: the opener regex backtracks and
  recognizes the matcher; validator rejects with both `caddy.route.no-tcp-controlplane` and
  `caddy.route.unix-socket` (exit 1, verified).
- `handle "/api/v1/*"` (quoted matcher) — rejected by the `caddy.route.api-upstream` presence
  check ("missing /api/v1/* route (active)"): novel spellings cannot satisfy the presence rules,
  so they fail closed rather than evade. Verified with both a TCP and a unix upstream inside.
- Named matchers (`handle @name`) are out of scope by design (documented in the code); the
  authored template uses none.

### 2.4 L-3 — socket-rule YAML normalization (probes PASS)

The socket-dir mount check now normalizes YAML style: `read_only`/`readOnly` any letter case,
bare or quoted scalars, truthy set {true,1,yes,y,on} (case-insensitive), target de-quoted and
trailing-slash-stripped. Probes:

```
[PASS] L3a read_only: True  (capital B) -> reject
[PASS] L3b readOnly: true -> reject
[PASS] L3c READ_ONLY: TRUE  (all caps)  -> reject
[PASS] L3d read_only: "true" (quoted)   -> reject
[PASS] L3e read_only: yes -> reject      [PASS] L3f read_only: 1 -> reject
[PASS] L3g read_only: false -> accept    [PASS] L3h readOnly: NO -> accept
[PASS] L3i quoted target + read_only: True (the original SPR2-A8-07 bypass) -> reject
[PASS] L3j quoted target alone -> accept (normalized)
[PASS] L3k trailing-slash target alone -> accept
[PASS] L3l single-quoted target + read_only -> reject
```

### 2.5 L-4 — `CONTROLPLANE_SOCKET_PATH` forwarded end-to-end (verified)

- compose.yaml `environment:` now contains
  `CONTROLPLANE_SOCKET_PATH: "${CONTROLPLANE_SOCKET_PATH:-/run/olympus/controlplane/controlplane.sock}"`
  — the fallback is byte-identical to the Caddyfile's `{$CONTROLPLANE_SOCKET_PATH:-…}`
  definition (verified by string comparison, and by the branch's own
  `test_forwarded_default_matches_the_caddyfile_definition`, which asserts equality — the
  required "test exists and asserts agreement" is satisfied).
- `test_every_active_caddyfile_knob_is_forwarded` additionally proves that every ACTIVE
  Caddyfile knob (`PLATFORM_HOST`, `ADMIN_UI_ROOT`, `CONTROLPLANE_SOCKET_PATH`) is forwarded —
  re-verified independently (my probe L4a/L4b both PASS).
- platform/README.md documents the knob end-to-end including the constraint that an override
  must stay INSIDE the mounted socket directory (no validator rule can check a `.env` value —
  correctly documented as a deployment responsibility instead of being faked).

### 2.6 Red-first (re-derived independently)

Extracted the pre-fix validator AND pre-fix compose/Caddyfile (`git show 52a2e02:…`) into a tmp
tree with the branch's NEW tests and ran the four `-k` filters:

```
Ran 16 tests in 1.574s
FAILED (failures=12, errors=2)      ← RED on the pre-fix validator + pre-fix compose
```

- 2 errors = `AttributeError` on `_cap_entries` / `_handle_blocks` (helpers did not exist pre-fix).
- 12 failures = flow-style cap probes (3), single-handle TCP swaps (2), socket-style evasions
  (`True` capital-B, `readOnly`, quoted `"true"`, quoted target acceptance) (4), L-4 forwarding
  tests against the pre-fix compose (3).
- 2 of 16 pass pre-fix for the right reasons: `read_only: false` (compliant pre and post) and
  trailing-slash target (contained the pre-fix target substring).

The branch's own evidence notes record "failures=9, errors=2" — that corresponds to a
validator-only stash (pre-fix validator with the ALREADY-FIXED compose in the tree), which this
reviewer reproduced exactly (run 1: failures=9, errors=2). The brief only requires red-first
for L-1/L-2/L-3 (L-4 explicitly allows "forwarding test + doc"), so the evidence is sufficient;
the notes' phrasing "RED on the pre-fix validator" is accurate for 11/16 and the fuller
re-derivation (14/16 with the pre-fix compose as well) only strengthens it.

### 2.7 Suite + validator (this reviewer's own runs, system Python 3.14.6)

```
> python -m unittest discover -s tests/platform -v
  … Ran 86 tests in 5.424s
  OK                                                    EXIT_SUITE=0
> python platform\validate_platform.py
  OK: platform authoring satisfies all structural rules (compose pin/exposure/hardening;
  Caddyfile TLS/auth/routing)                           EXIT_VALIDATE=0
```

70 → 86 tests (16 new), all prior mutation/evasion/ADR-0004 probe classes still in the suite
and green; all my probes above confirm the shipped files remain valid and the evasions reject.

### 2.8 Findings (A0-04)

| ID | Severity | Finding | Evidence |
|---|---|---|---|
| R0-1 | Low | `tests/platform/test_validate_platform.py` was corrupted by an encoding round-trip in commit `4953e34`: the file now starts with a UTF-8 BOM (EF BB BF; base `52a2e02` has none) and 11 docstring/comment lines contain double-encoded mojibake (`—` → `â€"`, `§` → `Â§`; byte-level verified, e.g. `\xe2\x80\x94` → `\xc3\xa2\xe2\x82\xac\xe2\x80\x9d`). Functionally harmless (comments only; Python accepts the BOM), but it is real content corruption of pre-existing text. The hygiene commit `c465891` fixed the CRLF churn (verified: `git diff --ignore-cr-at-eol a2215d3..c465891` is empty) but kept BOM+mojibake. Fix: one-line cleanup of the file (strip BOM, restore em-dashes/§). | byte probes this review §2.8; `git show` per commit |
| R0-2 | Info | Red-first evidence notes understate the red count (11/16) because the stash kept the fixed compose; a faithful re-derivation (pre-fix validator + compose) yields 12 failures + 2 errors. Not a defect — the brief's L-4 clause allows forwarding tests without red-first — but the notes should not be read as "all 16 failed". | §2.6 |

No Critical/High/Medium findings. The validator's structural goal ("guarantees hold regardless
of YAML style") is met for the probed shape families; novel spellings fail closed via the
presence checks (verified in 2.3), which is the correct fail-closed posture for an authoring
validator whose authoritative gate remains the Pi-gated `docker compose config` / `caddy
validate`.

### 2.9 Verdict (A0-04)

**APPROVE** (findings R0-1 Low is non-blocking; recommend the cosmetic fix rides along before or
with integration — it is a one-file comment-level cleanup).

---

## 3. Branch `task/SPR2-A7-03` — monitoring/ alert center (§12)

### 3.1 What the branch changes (verified by reading every file end to end)

4 commits on `52a2e02`:

| Commit | Content |
|---|---|
| `0d7ee84` | `monitoring/alerts.py` (1,684 lines) + `monitoring/channels.py` (169) + `__init__.py` re-exports |
| `6b90415` | `tests/monitoring/` §12 suite (113 new test methods in 4 files) |
| `de3fd3a` | `monitoring/README.md` §12 notification contract (new section) |
| `4376926` | Evidence: capture_env env records + verbatim suite logs for BOTH dev runtimes |

Scope discipline: **monitoring/ + tests/monitoring/ only** — brief respected. `test_source_hygiene.py`
was updated only to extend the mechanical import allowlist (`sqlite3`, `json`, `datetime`,
`string`, `contextlib`) with a documented exception statement; the forbidden-token list (no
`open(`, `subprocess`, `socket`, `urllib`, `os.system`, pathlib write APIs) is unchanged.

### 3.2 §12 rule matrix — coverage and threshold provenance (verified)

- Coverage: `DEFAULT_ALERT_RULES` (20 rules) covers every §12 notification class — drive
  attach/remove/unexpected-disconnect, capacity warning/critical, download paused, admission
  rejected/warned, backup failed/stale, ejection blocked/completed, migration completed/failed,
  container restart loop, thermal (warning/overheat/throttling) + network issue — plus a
  documented A7 addition (`telemetry_stale`). The suite pins the code set
  (`test_rules_cover_every_section_12_event_class`), cross-checked against
  ARCHITECTURE §12 lines 705-713 by this reviewer.
- Threshold provenance — grep + source verification, no invented numbers:
  - `backup_stale_slack_multiplier = 2.0` — published by backup/README.md ("Staleness rule:
    `now - last_successful_sync > interval × slack` (default slack ×2)"); strict-`>` boundary
    matches the implementation (`if age <= limit: continue`).
  - `admission_temperature_warning_c = 75.0` / `admission_temperature_reject_c = 80.0` —
    published by monitoring/policy.py `AdmissionPolicy` defaults (75/80 °C).
  - storage levels are NOT duplicated: the rules consume the §7.4 threshold-engine `level` from
    context (`ok|notice|warning|critical|protection|emergency`), the critical description
    references the published 85 % level (storage/README.md §6 table) as documentation only.
  - `container_restart_loop_threshold = None` and `network_issue_bandwidth_floor_kbps = None` —
    DISABLED until deployment config sets them; documented in README (matrix rows) and pinned by
    tests (`…_disabled_by_default`, `_until_floor_is_configured`). Policy validation refuses
    threshold < 2 / floor ≤ 0.
- Evaluation is pure: the clock for staleness comes from the context (`now`), never from the
  environment; deterministic order; malformed present keys raise `AlertContextError` (fail
  closed); absent required keys skip their rule.

### 3.3 Dedicated-DB isolation — N1/N2/F-6 parity (this reviewer's own probes, sha256 byte-identity)

16 independent probes, all PASS (script under tmp/, deleted after):

```
[PASS] N-A foreign table + data refused, zero-write (sha256 identical before/after),
        repeated refused opens stable, foreign row still readable afterwards
[PASS] N-B v1-stamped store + foreign table refused, zero-write
[PASS] N-C wrong stamp (v2) refused, zero-write ("version is 2, expected 1")
[PASS] N-D name-colliding wrong-shape `notifications` table refused, zero-write
[PASS] N-E non-SQLite file refused, zero-write
```

Mechanics verified in code: foreign-table check runs regardless of stamp (N2); own-named tables
must match the v1 column sets (N1); version stamp checked after; only empty/interrupted-v1 trees
receive the recovery DDL, inside one `BEGIN IMMEDIATE` transaction with rollback (verified by
the branch's `test_failed_recovery_is_atomic_and_raises_schema_error` + my read of
`_run_recovery_ddl`).

### 3.4 Dedup/coalescing and lifecycle (probes PASS)

```
[PASS] D-A same code+source within window -> count+1 (created=False, count=2, created_at kept);
        outside window -> new record (count=1)
[PASS] D-B ack starts a NEW cycle: emitting after ack creates a NEW record (no coalescing into
        the acknowledged record)
[PASS] D-C resolve starts a NEW cycle likewise
```

Verified in code: the coalescing query matches `state = 'active'` only, window compares against
`created_at` (first occurrence), newest params win (documented), corrupt created_at never
coalesces (fail safe). Same-instant repeats coalesce with window 0 (`when - created_at <= 0`).

### 3.5 Ack/resolve authorization + refusal audits (probes PASS)

```
[PASS] A-A unauthorized ack refused (NotificationPermissionError); refusal audit event written
        (notification_ack_refused, actor='intruder', reason=actor_not_authorized); record still
        active; audited event PERSISTS after a fresh store open (separate committed transaction)
[PASS] A-B ack of unknown id refused + audited (reason=notification_not_found, id in details)
[PASS] A-C unauthorized resolve refused + audited
[PASS] A-D refusal audit survives a fresh store open — the refused operation wrote nothing,
        the refusal audit is its own transaction (F-4 style, notification_id=NULL)
```

Code-level verification: `ack`/`resolve` authorize BEFORE opening the write transaction;
refusals (not-found / resolved-is-terminal) are raised AFTER the transaction, with the refusal
audit in `_audit_refusal`'s own `BEGIN IMMEDIATE` transaction; repeated acks/resolves are
audited no-ops. An acknowledged record always carries `ack_by`+`ack_at`; an active record never
does (enforced at construction AND on read — corrupt persisted rows refused loudly, F-1 style).

### 3.6 Redaction (§12) — through the store AND the channels (probes PASS)

```
[PASS] R-A download-path param (sensitive) renders '[redacted]' for Audience.GENERAL and the
        real value for Audience.ADMIN — via store.get().render() AND InDashboardChannel.send()
[PASS] R-B store.list() render redacts for GENERAL likewise
[PASS] R-C audit trail never duplicates sensitive params (JSON scan of all events)
```

Templates validated at construction:

```
[PASS] T-A unknown placeholder / duplicate param names / positional {0} placeholders all refused
        (MessageFormatError) at FiredAlert and NotificationRecord construction
```

`render_message` fail-closes on any remaining format error (`KeyError/IndexError/ValueError` →
`MessageFormatError`). `Audience` is an enum; non-enum audience refused (TypeError).

### 3.7 Channels — interface-only (verified)

`InDashboardChannel` is local-only (renders the record for the requested audience);
`TelegramChannel`/`EmailChannel` raise `NotConfiguredError` without a `ChannelConfig` and
`NotImplementedError` with one. Grep over `monitoring/*.py` for `socket|urllib|requests|http|
subprocess|os\.|open(`: **no network code** (only false-positive prose/code matches). The
mechanical hygiene test keeps this true as the package grows. `ChannelConfig` is an opaque
string-mapping carrier — no credential handling beyond pass-through, never logged (verified).

### 3.8 Suite (both runtimes) + cross-suite spot checks (this reviewer's own runs)

```
System Python 3.14.6:    Ran 251 tests in 1.295s  OK   (EXIT 0)
Bundled Python 3.12.14:  Ran 251 tests in 1.240s  OK   (EXIT 0)
Cross-suite (system runtime):
  storage  377 tests OK   (EXIT 0)
  identity  99 tests OK   (EXIT 0)
  media    155 tests OK   (EXIT 0)
  backup   140 tests OK   (EXIT 0)
```

113 new test methods (44 alert-rules + 45 store + 14 redaction + 10 channels); the §12 suite
exercises per-severity/per-threshold-boundary cases (75/80 exact boundary, ×2/×3 slack boundary,
strict-> semantics), dedup windows, ack lifecycle, refusals parity, redaction, and both
runtimes. Evidence files follow the `capture_env --out` convention (schema
`olympus-mons/evidence-env/1`, UTF-8, `target_pi` unverified-by-design) — verified by reading.

### 3.9 Findings (A7-03)

| ID | Severity | Finding | Evidence |
|---|---|---|---|
| R7-1 | Low | `NotificationRecord.to_dict()` (and `FiredAlert.to_dict()`) serialize the RAW sensitive param values (with the `sensitive` flags) — redaction is enforced only at RENDER time. That is correct for the in-package model, but the future control-plane API (`GET /api/v1/notifications` for a general audience) must be briefed that non-admin responses carry the RENDERED message (or param values with sensitive entries replaced), never the raw `to_dict()` params. The README documents the audience model but not this serialization rule — one line in the emission contract would close the handoff gap. This is a documentation/handoff requirement, not a code defect in this scope. | alerts.py:1020-1034 (to_dict), README §12 audience model |
| R7-2 | Info | Dedup window semantics are first-occurrence-based (`created_at` inside window): a long-lived record stops coalescing once its FIRST occurrence exceeds the window, even if it was still being refreshed recently. Documented in the README ("an active record whose created_at is within the alert's dedup window") and reasonable; deployers choosing windows should be aware it is a "new incident after N seconds from first firing" semantics, not "idle for N seconds". | alerts.py:1360-1370; README dedup paragraph |

No Critical/High/Medium findings. Zero-write refusal parity, audit discipline and redaction are
implementation-complete and mechanically pinned.

### 3.10 Verdict (A7-03)

**APPROVE.** The brief's acceptance criteria are satisfied with independent evidence (251/251
under BOTH runtimes; cross-suites unaffected; redaction proven; channels interface-only; zero
network code).

---

## 4. Cross-cutting results

1. **Pairwise merge compatibility** (`git merge-tree --write-tree` on the main worktree; the
   three branches are module-disjoint):
   - `task/SPR2-A6-03` + `task/SPR2-A0-04` → clean (exit 0, tree `c292071…`)
   - `task/SPR2-A6-03` + `task/SPR2-A7-03` → clean (exit 0, tree `013dc94…`)
   - `task/SPR2-A0-04` + `task/SPR2-A7-03` → clean (exit 0, tree `6f82778…`)
   No shared files: admin-ui/ vs platform/+tests/platform/ vs monitoring/+tests/monitoring/
   (evidence file names are all distinct). Integration order is free.
2. **Constraints (verified per branch):**
   - stdlib only: A7's package imports are mechanically allowlisted (hygiene test green); A0's
     validator uses `re`/`pathlib`/`subprocess` only (no new deps anywhere).
   - API ≤ 3.11: A7 hygiene test parses every monitoring module with `feature_version=(3,11)` —
     green under 3.14.6 and 3.12.14.
   - No new destructive capability, no network code: A7 grep-clean; A6 mock-only; A0
     authoring-only validator (no new tooling invoked).
   - No secrets: none in any diff (A7 test config placeholders are non-real; A0 compose uses
     env interpolation; A6 none).
   - No scope creep: all three branches stay inside their brief's file scope (A6: admin-ui/ +
     evidence; A0: platform/ + tests/platform/ + evidence; A7: monitoring/ + tests/monitoring/ +
     evidence).
3. **Evidence conventions:** env records follow `olympus-mons/evidence-env/1` (UTF-8, `--out`),
   suite logs are verbatim with exit codes, `target_pi` recorded unverified-by-design — all
   three branches compliant. A6's evidence log lacks a red-first transcript (R6-2); the claim
   was re-verified independently by this reviewer, so the evidence base stands.
4. **Worktree hygiene:** all three specialist worktrees `git status` clean after my suite runs
   (build/test artifacts gitignored); my probes lived in the main worktree's gitignored `tmp/`
   and were deleted afterwards.

## 5. Verified facts vs assumptions

**Verified (commands run and outputs observed by this reviewer):** the live error mapping
(controlplane/app.py read verbatim); a6c build byte sizes and 105/105 + 0 svelte-check under the
bundled runtime; LOW-A red-first (pre-fix mock → red, isolated); plat2 86/86 + validator OK +
32/32 probe expectations + red-first re-derivation (12F+2E faithful, 9F+2E as recorded); a7b
251/251 under BOTH runtimes + storage/identity/media/backup cross-suites (377/99/155/140) +
16/16 independent isolation/dedup/authz/redaction probes; §12 threshold provenance greps;
network-code grep; merge-tree trials; worktree cleanliness; evidence-file conventions; the BOM/
mojibake byte-level forensics.

**Assumptions (explicitly):** (a) Caddy 2.x accepts the malformed/quoted shapes exactly as
Caddy would (the validator's job is authoring-time structural enforcement; `caddy validate`
remains the Pi-gated authority — noted in both the branch's evidence and this review);
(b) the future notification API task will honor the serialization rule in R7-1 (needs to be
carried into its brief); (c) no hardware/Pi claims are made anywhere in this review (none of the
evidence above touches the Pi, by design).

## 6. Overall recommendation

- **`task/SPR2-A6-03`: APPROVE** (Low R6-1: mock details wording nuance — optional follow-up).
- **`task/SPR2-A0-04`: APPROVE** (Low R0-1: strip the BOM and restore the mojibake em-dashes/§
  in `tests/platform/test_validate_platform.py` — recommend fixing before or with integration).
- **`task/SPR2-A7-03`: APPROVE** (Low R7-1: add the non-admin serialization rule to the future
  API handoff — one README line, can ride along with the API task's brief).
- No Critical or High findings; nothing blocks integration of any of the three branches.
- A0 integration note: all three merge cleanly pairwise; recommended integration order is free
  (no shared files).
