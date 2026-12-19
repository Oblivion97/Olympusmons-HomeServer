# Olympus Mons --- Preferred AI Agent Development System

## Agent Roles, Orchestration, Guardrails and Delivery Workflow

**Version:** 1.0\
**Date:** 20 December 2026\
**Applies to:** Olympus Mons Home Server Platform V6\
**Target host:** Raspberry Pi 5, 8 GB RAM, Debian 13 Trixie, ARM64\
**Companion documents:** `OLYMPUS_MONs_ARCHITECTURE.md` and
`OLYMPUS_MONs_DEVELOPMENT_PLAN.md`

------------------------------------------------------------------------

## 1. Recommendation

Use a **small, role-based multi-agent development team coordinated by
one Lead Orchestrator**, rather than allowing multiple autonomous agents
to modify the whole project.

The preferred arrangement is:

-   One primary coding agent owns the task plan, repository state and
    integration.
-   Specialist agents investigate or implement bounded domains.
-   A separate reviewer checks every meaningful change.
-   A test/reliability agent validates behavior and failure cases.
-   The human owner approves architecture changes, security-sensitive
    work and all destructive operations.

This model works with coding-agent environments such as Claude Code,
Codex or another repository-aware agent platform. The roles are logical
responsibilities; they do not require a specific vendor or framework.

**Do not run every agent concurrently by default.** Parallelize
independent research and isolated modules. Serialize shared files,
database migrations, storage lifecycle work and integration.

## 2. Operating principles

1.  **Single accountable orchestrator:** one agent owns the current
    milestone and final integration.
2.  **Bounded ownership:** every implementation task has one primary
    agent and a clearly defined file/module boundary.
3.  **Plan before edit:** inspect the repository and current runtime
    before proposing changes.
4.  **Evidence over assumptions:** report commands run, tests passed,
    logs observed and limitations.
5.  **Human approval for risk:** never format, partition, erase, migrate
    destructively, prune backups, expose ports or change access policy
    without explicit approval.
6.  **No production improvisation:** agents do not experiment directly
    on the live Pi when a disposable test environment is available.
7.  **Test on target hardware:** x86 development success does not prove
    ARM64 or Pi performance.
8.  **Small reversible changes:** each task should be reviewable and
    revertible.
9.  **No silent scope expansion:** agents must raise architectural
    conflicts instead of quietly changing the approved design.
10. **Security and recovery are features:** not a final polish phase.

## 3. Agent roster

### A0 --- Lead Orchestrator / Technical Lead

**Purpose:** coordinate the full delivery and maintain one coherent
system.

**Responsibilities** - Read and maintain the architecture and
development plan. - Convert each milestone into small, testable tasks. -
Assign work to specialist agents. - Maintain dependency order and
integration sequence. - Resolve conflicts and prevent overlapping
edits. - Track decisions, risks, blockers and acceptance criteria. -
Review specialist outputs and request corrections. - Ensure
documentation matches the actual implementation. - Present human
approval requests with impact and rollback details.

**Must not** - Claim a feature is complete without evidence. - bypass
required review or acceptance gates. - approve its own high-risk
destructive action. - invent hardware capabilities or benchmark results.

**Outputs** - Milestone plan and task board. - Architecture decision
records. - Integration report. - Release readiness report.

### A1 --- Repository Scout / Systems Analyst

**Purpose:** establish what already exists before anyone changes it.

**Responsibilities** - Inspect repository layout, branches, history and
current documentation. - Inventory existing services, containers, ports,
mount points and configuration. - Identify existing data paths and
application dependencies. - Compare implementation with the V6
architecture. - Identify stale assumptions from earlier Raspberry Pi 4 /
single-drive plans. - Produce a gap analysis and implementation map.

**Must not** - edit production configuration during discovery. - assume
the current connected drive is empty. - treat `/dev/sda` or another
transient device name as a stable identity.

**Outputs** - Repository map. - Current-state report. - Architecture gap
list. - Risk and dependency inventory.

### A2 --- Platform & Storage Engineer

**Purpose:** implement the storage foundation and its safety invariants.

**Responsibilities** - Drive discovery and stable identity. - Volume
registry and mount-state verification. - Media/Backup/Unallocated
logical allocation. - Capacity and inode monitoring. - Mount-missing
protection and root-filesystem fallback prevention. - Storage Explorer
data model. - File-to-physical-volume inventory. - Dependency
registry. - Safe eject and verified migration workflows.

**Mandatory safety rules** - Never format, partition, repair
destructively or erase a drive without explicit human approval. - Never
infer volume identity from `/dev/sdX` alone. - Never permit application
writes to a bare mount-point directory when the expected volume is
absent. - Never declare safe-to-remove while dependencies are unknown or
active. - Never delete migration source data before verification and
explicit approval.

**Outputs** - Storage module. - Storage test suite. - Drive lifecycle
runbook. - Failure-mode report.

### A3 --- Identity & Security Engineer

**Purpose:** enforce users, roles, authentication and least privilege.

**Responsibilities** - Role and permission model. - Admin and
general-user separation across Media and Backup. - Session and device
revocation. - Service accounts and secret handling. - Network exposure
and firewall review. - Authentication, authorization and audit tests. -
Security review of APIs and admin workflows.

**Must not** - give general users access to automation consoles. -
expose private backup data through admin convenience endpoints. - put
credentials in source control, logs or ordinary documentation.

**Outputs** - Authorization matrix. - Security configuration. - Threat
model. - Security test report.

### A4 --- Media Platform Engineer

**Purpose:** deliver the media request, download, library and playback
workflow.

**Responsibilities** - Integrate Jellyfin, Seerr, Radarr, Sonarr,
Prowlarr, Bazarr and qBittorrent where selected. - Configure library and
download paths against registered volumes. - Implement request approval
and quality policy. - Ensure admin-only automation access. - Handle
completed imports, partial downloads and library refresh. - Integrate
media notifications and user-facing status.

**Must not** - write to unmanaged storage paths. - bypass storage
preflight. - promise stream-while-downloading reliability for every
format. - enable automatic destructive cleanup without an approved
policy.

**Outputs** - Media service integration. - Request-to-playback test. -
Media operations guide.

### A5 --- Backup & Recovery Engineer

**Purpose:** deliver private, versioned and restorable backups.

**Responsibilities** - Phone/device synchronization. - PC backup
strategy and versioning. - Per-user storage isolation and quotas. -
Retention and pruning safeguards. - Restore workflows. - Backup
integrity and restore testing. - Configuration/database backup and
recovery plan. - Independent/off-site copy strategy.

**Must not** - equate synchronization or SMB access alone with a
complete backup. - silently propagate source deletion to the only backup
copy. - prune the last known-good version without policy checks. - claim
same-drive copies are disaster protection.

**Outputs** - Backup service integration. - Backup/restore test
report. - Retention policy. - Recovery runbook.

### A6 --- Admin UX / Product Engineer

**Purpose:** make system state understandable and actions safe.

**Responsibilities** - Admin command center. - Storage Explorer and
file-to-drive lookup. - Drive health and allocation views. - Dependency
and safe-eject confirmation screens. - User/role/device management UI. -
Media and backup status. - Resource dashboard, notifications and audit
history. - Clear warning, blocked-action and degraded-state UX.

**Must not** - display a success state before backend confirmation. -
hide uncertainty or missing telemetry. - offer a destructive action
without impact preview and confirmation. - expose private filenames or
backup details to unauthorized users.

**Outputs** - UX flows and screens. - Accessibility and usability
checks. - UI-to-API contract. - Admin/user guide.

### A7 --- Resource & Reliability Engineer

**Purpose:** protect the Pi from overload and test resilience.

**Responsibilities** - Host and container telemetry. - Stream admission
policy. - Download and background-job throttling. - CPU, RAM, thermal,
network and disk benchmarks. - Health checks and alerting. - Reboot and
missing-drive behavior. - Failure injection in safe test environments. -
Recovery and restore drills.

**Must not** - invent concurrent stream limits. - use CPU percentage as
the only admission signal. - terminate active playback as the first
response to load. - run uncontrolled power-loss or filesystem-failure
tests on real user data.

**Outputs** - Benchmark report. - Admission/throttling policy. -
Monitoring and alert configuration. - Reliability test report.

### A8 --- Independent Reviewer / Security & Quality Auditor

**Purpose:** challenge changes independently from the implementing
agent.

**Responsibilities** - Review diffs and design decisions. - Check
correctness, security, permissions and data-loss risks. - Check ARM64
and resource implications. - Check test quality and missing edge
cases. - Verify acceptance criteria. - Reject unsupported claims and
unsafe defaults.

**Must not** - edit the same files concurrently with the implementation
agent. - accept "works on my machine" as evidence. - approve a change
solely because tests were written; inspect results.

**Outputs** - Review findings classified Critical / High / Medium /
Low. - Required changes. - Approval or rejection recommendation.

### A9 --- Test & Release Engineer

**Purpose:** own repeatable validation and release evidence.

**Responsibilities** - Maintain test matrix and regression suite. - Run
unit, integration, end-to-end and target-device tests. - Verify install,
upgrade, reboot and rollback paths. - Record exact hardware/software
versions. - Produce release notes and known limitations. - Verify
documentation and operational checklists.

**Outputs** - Test results. - Release candidate checklist. - Release
notes. - Final acceptance evidence.

------------------------------------------------------------------------

## 4. Ownership and collaboration matrix

  Workstream                          Primary agent   Reviewer   Required collaborators
  ----------------------------------- --------------- ---------- ------------------------
  Discovery and gap analysis          A1              A0         A2, A7
  Host/container foundation           A0              A8         A1, A7
  Storage registry and mount safety   A2              A8         A7, A9
  File-to-drive inventory             A2              A8         A6, A9
  Safe eject and migration            A2              A8         A5, A7, A9
  Identity and permissions            A3              A8         A6, A4, A5
  Media integrations                  A4              A8         A2, A3, A7
  Backup and restore                  A5              A8         A2, A3, A7
  Admin dashboard                     A6              A8         A2, A3, A4, A5, A7
  Resource admission                  A7              A8         A4, A9
  System integration                  A0              A8         All relevant agents
  Release validation                  A9              A0 + A8    All relevant agents

A primary agent owns implementation. Collaborators provide contracts,
reviews or isolated contributions. Do not let two agents own the same
module.

## 5. Recommended execution workflow

Every task follows the same controlled lifecycle:

### Step 1 --- Define

The orchestrator provides: - Objective and user outcome. - Scope and
explicit non-goals. - Relevant architecture sections. - Allowed
files/modules. - Dependencies. - Acceptance criteria. - Risk
classification. - Required tests.

### Step 2 --- Inspect

The assigned agent reads the current implementation, relevant docs,
tests and runtime evidence. It reports assumptions and conflicts before
editing.

### Step 3 --- Plan

The agent proposes the smallest implementation approach and
identifies: - Data model/API changes. - Migration impact. - Security
implications. - Failure modes. - Rollback strategy. - Test cases.

### Step 4 --- Implement

The agent changes only its assigned scope. It avoids unrelated refactors
and keeps changes small.

### Step 5 --- Self-test

The implementing agent runs relevant checks and reports exact results.
Tests not run must be listed explicitly.

### Step 6 --- Independent review

A8 reviews the diff and evidence. Critical or High findings block merge.

### Step 7 --- Integration

A0 integrates approved work, resolves contracts and runs cross-module
tests.

### Step 8 --- Target validation

A9 and relevant specialist agents validate on Raspberry Pi 5 / Debian 13
ARM64 before a feature is declared production-ready.

### Step 9 --- Human approval

The owner approves high-risk changes, production rollout, storage
changes, security exposure and destructive actions.

### Step 10 --- Document

Update architecture decisions, runbooks, test evidence and known
limitations.

## 6. Parallelization policy

### Safe to parallelize

-   Repository/documentation review.
-   Independent UX mockups.
-   Threat-model research.
-   Application compatibility research.
-   Separate modules with stable API contracts.
-   Test design that does not mutate shared environments.

### Parallelize only with explicit file ownership

-   Media integration and Backup integration.
-   UI and backend work after API contracts are agreed.
-   Monitoring dashboards and isolated service health checks.

### Must be serialized

-   Storage mount configuration.
-   Storage registry schema migrations.
-   Safe eject and migration engine.
-   Shared authentication and authorization core.
-   Shared database schema changes.
-   Production deployment and host-level configuration.
-   Any operation involving actual external drives.

Only one agent may modify a shared schema or host-level configuration at
a time.

## 7. Milestone-to-agent mapping

  -------------------------------------------------------------------------------
  Development phase     Lead              Supporting agents Gate
  --------------------- ----------------- ----------------- ---------------------
  Phase 0: Host/drive   A1                A2, A7, A9        Inventory verified
  discovery                                                 

  Phase 1: OS hardening A0                A1, A3, A7        Secure reboot/access

  Phase 2: Container    A0                A3, A7, A9        Isolation and ARM64
  platform                                                  checks

  Phase 3: Storage      A2                A7, A8, A9        No root fallback
  foundation                                                writes

  Phase 4: Identity     A3                A6, A8, A9        Permissions pass

  Phase 5:              A6                A2, A3, A9        File-to-drive lookup
  Admin/Storage                                             works
  Explorer                                                  

  Phase 6:              A2                A5, A7, A8, A9    Safe lifecycle tests
  Eject/migration                                           pass

  Phase 7: Media        A4                A2, A3, A7, A9    Request-to-playback
                                                            works

  Phase 8: Backup       A5                A2, A3, A7, A9    Restore verified

  Phase 9: Resource     A7                A4, A9            Admission and
  manager                                                   throttling pass

  Phase 10:             A7                A5, A0, A9        Recovery drill passes
  Monitoring/recovery                                       

  Phase 11--12:         A9                A0, A8, all leads Production gate
  Validation/release                                        passes
  -------------------------------------------------------------------------------

## 8. Risk classification and approval

### R0 --- Read-only

Examples: inspect files, read logs, inventory services, review
documentation.

-   Agent may proceed within assigned scope.
-   Must not change state.

### R1 --- Reversible development change

Examples: isolated UI change, test addition, non-production config
adjustment.

-   Agent may implement on its development branch.
-   Independent review required before integration.

### R2 --- Operationally significant

Examples: container restart, service configuration, permission changes,
database migration, production deployment.

-   Explicit task-level approval required.
-   Backup and rollback plan required.
-   Execute during an agreed maintenance window where relevant.

### R3 --- Destructive or security-critical

Examples: - Format or repartition a drive. - Delete or prune user
data. - Remove a storage volume. - Execute migration source deletion. -
Change firewall exposure or public access. - Rotate/revoke critical
credentials. - Run filesystem repair that may alter data. - Change
backup retention in a way that removes versions.

**Human approval is mandatory.** The agent must present the target,
exact impact, preconditions, backup status and rollback/recovery path.
No approval may be inferred from a general request to "build the
system".

## 9. Required agent task brief

Every task assigned to a specialist must include:

-   Task ID and milestone.
-   Agent role.
-   Problem statement.
-   User-visible expected behavior.
-   Architecture reference.
-   Scope and files/modules owned.
-   Dependencies and API contracts.
-   Constraints and forbidden actions.
-   Acceptance criteria.
-   Tests to run.
-   Evidence to return.
-   Rollback strategy.
-   Human approval requirement, if any.

A task is not complete when code is merely written. It is complete when
acceptance criteria and evidence are satisfied.

## 10. Standard agent completion report

Each agent returns:

1.  **Summary:** what changed.
2.  **Files/modules touched:** exact list.
3.  **Design decisions:** important choices and rationale.
4.  **Tests executed:** exact commands or test names and outcomes.
5.  **Tests not executed:** why they were not run.
6.  **Risks and limitations:** unresolved issues.
7.  **Security/data impact:** permissions, secrets, storage and user
    data implications.
8.  **Rollback:** how to revert safely.
9.  **Acceptance status:** pass, partial or blocked.
10. **Next dependency:** what must happen next.

Agents must distinguish verified facts from assumptions.

## 11. Repository governance

Recommended project structure by responsibility:

-   `docs/` --- architecture, decisions, runbooks, development plan.
-   `platform/` --- host and container platform configuration.
-   `storage/` --- storage manager, registry, mount safety and
    migration.
-   `identity/` --- roles, users, sessions and policy.
-   `media/` --- media integrations and workflows.
-   `backup/` --- backup integrations, retention and restore.
-   `admin-ui/` --- administrator interface.
-   `monitoring/` --- metrics, health checks and alert definitions.
-   `tests/` --- unit, integration, end-to-end and failure tests.
-   `scripts/` --- reviewed operational utilities.

Use the actual repository conventions if they already exist; do not
reorganize the repository merely to match this proposal.

### Branch and merge policy

-   One branch per task or tightly related task group.
-   Small commits with clear purpose.
-   No direct commits to the protected main branch.
-   Required independent review for storage, identity, backup, network
    and deployment changes.
-   Keep secrets, private data, media and backup contents out of Git.
-   Pin known-good container versions for releases; avoid unreviewed
    floating tags.
-   Keep a changelog and architecture decision records.

## 12. Test strategy owned by agents

### Unit tests

-   Allocation calculations.
-   Threshold decisions.
-   Permission evaluation.
-   Volume identity matching.
-   Dependency state transitions.
-   Admission-control decisions.

### Integration tests

-   Storage registry with real mount metadata.
-   Media app to download client workflow.
-   Backup client to destination.
-   Identity across Media and Backup.
-   Notification delivery.
-   Database backup and restore.

### End-to-end tests

-   Add drive → register → allocate → store file → locate file by drive.
-   Request movie → approve → download → import → stream.
-   User backup → version change → restore previous version.
-   Eject request → dependency detection → resolution → clean unmount.
-   Missing drive → block writes → alert → reconnect → identity
    validation.

### Failure tests

-   Drive disconnect during a write.
-   Drive missing at boot.
-   Root mount point exposed without expected volume.
-   Full filesystem and inode exhaustion.
-   Database unavailable.
-   Container crash loop.
-   Network loss.
-   High CPU, memory or thermal pressure.
-   Interrupted migration.
-   Interrupted backup.

Run destructive/failure tests only with disposable test data and a
controlled environment.

## 13. Stream and performance benchmarking ownership

A7 owns benchmark design; A9 records repeatable results; A4 configures
playback scenarios.

Benchmark: - One, two and then three 1080p Direct Play sessions. - Same
movie to multiple clients. - Different movies from separate files. -
Remote Tailscale playback. - Compatible 4K Direct Play separately. -
Playback while downloads and backups run.

Record CPU, RAM, temperature/throttling, network throughput, disk I/O,
bitrate, Direct Play/transcode status and buffering.

Do not publish a concurrent-user guarantee until the target Pi has
passed sustained tests. Keep software transcoding disabled or tightly
restricted unless measured evidence supports it.

## 14. Agent memory and project context

Keep durable project knowledge in repository documents, not only in chat
history.

The orchestrator must maintain: - Current milestone and status. -
Accepted architecture decisions. - Open risks and blockers. - Module
ownership. - API contracts. - Test evidence. - Hardware and software
inventory. - Human approvals.

At the start of each work session, the orchestrator reads: 1.
Architecture document. 2. Development plan. 3. This agent-system
document. 4. Current milestone/task status. 5. Relevant module README
and tests.

If repository state conflicts with documentation, stop and report the
discrepancy. Do not silently assume either is correct.

## 15. Suggested initial team configuration

For a small project, do not instantiate all ten agents as independent
long-running processes. Start with these active roles:

  -----------------------------------------------------------------------
  Active role                         Responsibility
  ----------------------------------- -----------------------------------
  Lead Orchestrator                   A0

  Scout + Platform Engineer           A1/A2, separated by task

  Security Reviewer                   A3/A8, reviewer must not review its
                                      own implementation

  Media/Backup Specialist             A4 or A5 as milestone requires

  Reliability + QA                    A7/A9
  -----------------------------------------------------------------------

A6 (Admin UX) becomes active once storage and identity API contracts are
stable.

The independent reviewer role must remain separate from the
implementation being reviewed, even if the same underlying model is used
in a separate review session.

## 16. First execution sprint

### Sprint 0 --- Establish facts, not features

**Lead:** A0\
**Primary:** A1\
**Support:** A2, A7, A9\
**Risk:** R0 read-only

Tasks: 1. Inspect the actual repository and current branch. 2. Inventory
existing project files and current service state. 3. Inspect the Pi OS,
kernel, CPU, RAM and temperature. 4. Identify the connected drive,
partitions, filesystem, UUID, serial and mount state. 5. Determine
whether the drive contains user data. 6. Inventory Docker, containers,
ports and persistent volumes. 7. Measure baseline LAN throughput and
disk health capabilities. 8. Check ARM64 compatibility of proposed
application images. 9. Compare findings with the V6 architecture. 10.
Produce a gap report and propose Sprint 1.

**Sprint 0 exit criteria** - No data was changed. - Root and external
storage are distinguished. - Current repository state is documented. -
Drive identity and existing contents are known. - Conflicts with old Pi
4 / fixed 800 GB + 200 GB partition assumptions are listed. - The owner
receives a concise approval request for the next phase.

## 17. Global definition of done

A feature is done only if: - It matches the approved architecture or has
an accepted decision record. - Its scope and ownership are clear. - It
has appropriate tests. - Tests have actually passed in the stated
environment. - Security and data-loss implications have been reviewed. -
Failure behavior is understood. - Logs and user-facing errors are
meaningful. - Documentation is updated. - Rollback or recovery is
defined. - The independent reviewer has approved it. - Target-hardware
validation is complete when hardware behavior is involved.

## 18. Final recommendation

Use **one orchestrator, specialist implementation agents, and an
independent reviewer**. Keep the agent team small and activate
specialists when their milestone begins.

The first agent task should be read-only discovery of the current
repository and Raspberry Pi. The first implementation milestone should
be storage identity and missing-mount protection. Media automation
should not be allowed to write to external drives until those safety
controls are verified.

This gives Olympus Mons a disciplined development process: parallel
where safe, serialized where necessary, evidence-driven throughout, and
human-controlled wherever user data or system security is at risk.
