# Olympus Mons --- Development Plan

## Phased Implementation, Validation and Release Roadmap

**Version:** 6.0\
**Date:** 20 December 2026\
**Companion document:** `OLYMPUS_MONs_ARCHITECTURE.md`\
**Target:** Raspberry Pi 5 Model B, 8 GB, Debian 13 Trixie, ARM64

------------------------------------------------------------------------

## 1. Development objective

Deliver a reliable home-server platform in controlled phases. Each phase
must have explicit outputs, tests and a go/no-go gate. Do not deploy the
full media and backup stack before storage identity, mount safety,
access control and recovery foundations are established.

This is a plan only. It intentionally contains no implementation code.

## 2. Delivery principles

1.  **Safety before features:** storage discovery, identity and recovery
    precede automation.
2.  **Small releases:** deploy and validate a few services at a time.
3.  **No destructive automation:** formatting, deleting,
    migration-source cleanup and backup pruning require explicit policy
    and safeguards.
4.  **ARM64 validation:** every selected image and package must be
    confirmed compatible with the target.
5.  **Measured capacity:** stream limits are based on tests on the
    actual system.
6.  **Recoverability:** every critical phase has a rollback or recovery
    procedure.
7.  **Independent service domains:** Media failures must not
    unnecessarily stop Backup, and vice versa.
8.  **Document operations:** record configuration, decisions, tests and
    known limitations.

## 3. Current environment discovery

The system screenshot confirms: - Raspberry Pi 5 Model B Rev 1.0. - 8 GB
RAM. - Debian GNU/Linux 13 (Trixie), ARM64. - Kernel
6.18.39+rpt-rpi-2712. - Current root filesystem shown as 115.44 GiB
ext4. - One external drive connected, but its capacity, filesystem,
SMART support, identity and current contents have not yet been
established.

### Phase 0 --- Host and drive inventory

**Objective:** establish a trustworthy baseline without changing user
data.

**Work items** - Record board, OS, kernel, architecture, RAM, CPU and
thermal/cooling state. - Identify root/system disk separately from
external storage. - Inventory connected USB devices, partitions,
filesystem types, UUIDs, serials and mount state. - Determine external
drive capacity, used/free space, filesystem health and whether it
contains existing data. - Check USB enclosure and power stability. -
Measure Ethernet/Wi-Fi connectivity and LAN throughput. - Confirm time
zone, hostname, DHCP reservation and remote administration path. -
Record current packages and any pre-existing services. - Confirm
available ARM64 images for proposed services.

**Deliverables** - Host inventory. - External drive inventory. - Network
baseline. - Risk list for the existing drive. - Confirmed application
compatibility matrix.

**Acceptance gate** - External drive is identified by stable identity. -
Root storage and external storage are clearly distinguished. - No
formatting, partitioning or destructive action has occurred. - Existing
data and filesystem state are documented.

**Do not proceed** if the drive's identity or contents are uncertain.

## 4. Phase 1 --- Base operating system and host hardening

**Objective:** create a stable host foundation.

**Work items** - Apply OS updates after reviewing compatibility. -
Configure hostname, time zone and network addressing. - Enable secure
SSH administration. - Configure firewall policy and disable unnecessary
services. - Establish administrator account and key-based access where
appropriate. - Configure active cooling and thermal monitoring. -
Evaluate UPS or safe-shutdown options. - Configure system logging and
time synchronization. - Establish a documented host backup and recovery
approach. - Verify Tailscale remote access without exposing router
ports.

**Deliverables** - Hardened host baseline. - Network and remote access
documentation. - Host recovery notes.

**Acceptance gate** - Reboot succeeds. - SSH and Tailscale access work
as intended. - No unintended public service exposure. - System
temperature and power behavior are acceptable.

## 5. Phase 2 --- Container platform and service boundaries

**Objective:** prepare an ARM64-compatible, maintainable application
runtime.

**Work items** - Install and validate Docker Engine and Compose
support. - Establish separate Media and Backup service groups. -
Establish shared infrastructure service group. - Define persistent
configuration locations. - Define service accounts, UID/GID and
least-privilege permissions. - Establish secrets handling outside source
control. - Define resource limits and restart/health-check policy. -
Define internal networks and only the required exposed ports. - Verify
container logs, restart behavior and update process. - Establish a
baseline configuration backup.

**Deliverables** - Container runtime baseline. - Service boundary
design. - Persistent-data and secrets inventory. - Initial configuration
backup.

**Acceptance gate** - Test container starts, reports healthy and
survives a host reboot. - Media and Backup networks and permissions are
separated. - No unnecessary privileged containers or Docker socket
access. - All selected images are ARM64-compatible.

## 6. Phase 3 --- Storage Manager foundation

**Objective:** make storage safe before any application writes bulk
data.

### 3A. Discovery and registry

-   Detect newly attached drives.
-   Read stable identifiers and filesystem metadata.
-   Distinguish new, known, duplicate and unknown devices.
-   Detect existing data and avoid automatic formatting.
-   Register approved volumes with friendly names.
-   Persist device identity independently of `/dev/sdX` naming.
-   Show capacity, health, mount state and last-seen time.

### 3B. Mount safety

-   Create stable mount points.
-   Verify expected filesystem identity before dependent services start.
-   Ensure missing drives cannot expose an empty directory backed by the
    root filesystem to applications.
-   Configure safe boot behavior when a drive is absent.
-   Detect unexpected disconnects and block writes.
-   Prevent automatic repair or formatting of unknown volumes.

### 3C. Allocation

-   Implement logical Media, Backup and Unallocated budgets.
-   Add configurable reserved headroom.
-   Add per-volume and per-service quotas where supported.
-   Check bytes and inodes.
-   Add storage thresholds and alerts.
-   Preflight download and backup writes.

**Deliverables** - Storage registry. - Drive discovery and registration
UI/API specification. - Allocation model. - Mount safety controls. -
Storage alert policy.

**Acceptance gate** - Connect a test drive and detect it without
altering contents. - Reboot with the drive attached and confirm correct
identity. - Reboot with the drive absent and confirm the host remains
available. - Confirm no application can write into the root filesystem
through a missing mount. - Confirm storage threshold and quota behavior.

**Do not proceed** until missing-drive fallback writes are prevented.

## 7. Phase 4 --- Admin identity and user management

**Objective:** implement central identity with application-specific
permissions.

**Work items** - Define Platform Admin, Media Admin, Backup Admin and
General User roles. - Implement user creation, disablement and session
revocation. - Define user access to Media, Backup or both. - Configure
admin MFA where supported. - Define private backup ownership and
explicit delegated recovery permissions. - Define device registration
and access revocation. - Define audit events for role and permission
changes. - Test authorization at both gateway and application level.

**Deliverables** - Role and permission matrix. - User lifecycle
workflow. - Session/device management. - Authentication and audit
policy.

**Acceptance gate** - General Media User cannot access media
automation/admin tools. - General Backup User cannot access another
user's files. - Media and Backup permissions are independent. - Admin
actions are logged. - Revoked sessions and devices lose access.

## 8. Phase 5 --- Admin command center and Storage Explorer

**Objective:** make physical storage and dependencies understandable
before adding complex automation.

**Work items** - Build drive overview. - Build volume/partition
detail. - Build folder and file inventory. - Support search by filename,
path, drive, category and owner. - Show exact physical drive identity
for each file. - Show volume-to-file reverse lookup. - Show active
read/write dependencies. - Show storage allocation and usage. - Show
scan/reconciliation status. - Show missing or orphaned content. - Show
audit history.

**Deliverables** - Admin dashboard foundation. - Storage Explorer. -
File-to-drive lookup. - Dependency registry and UI.

**Acceptance gate** - Administrator can search a test file and identify
its physical volume. - Administrator can list all managed files on a
selected drive. - Inventory detects a file moved outside the application
after reconciliation. - A same-path/different-volume test is detected
rather than misreported.

## 9. Phase 6 --- Safe eject and migration

**Objective:** support removal and movement of drives without data loss.

### Safe eject work

-   Add Eject Pending state.
-   Block new jobs from targeting the selected volume.
-   Inspect active streams, downloads, uploads, backup jobs, open file
    handles, containers, bind mounts, databases, scheduled jobs and
    application references.
-   Show dependencies and resolution instructions.
-   Support wait, pause, stop, migrate or reconfigure actions.
-   Run a final dependency scan.
-   Flush writes and verify clean unmount.
-   Display safe-to-remove only after successful unmount.

### Migration work

-   Preflight destination capacity and health.
-   Copy data while preserving metadata and permissions.
-   Verify file counts, sizes and checksums for critical data.
-   Update library and backup references.
-   Validate playback/restore.
-   Require explicit approval before source deletion.
-   Record migration audit trail and rollback status.

**Deliverables** - Safe-eject workflow. - Dependency report. - Migration
workflow. - Migration verification report.

**Acceptance gate** - Ejection is blocked while a stream or write is
active. - Ejection is blocked when dependency status is unknown. -
Ejection succeeds only after final clean unmount. - Migration never
deletes source data before verification. - Failed migration leaves the
original source intact.

## 10. Phase 7 --- Media services

**Objective:** deliver a secure, usable media experience.

**Work items** - Deploy Jellyfin and configure libraries. - Deploy Seerr
and integrate identity. - Deploy Radarr, Sonarr, Prowlarr and Bazarr. -
Deploy qBittorrent with secure credentials and categories. - Configure
supported reverse-proxy behavior; keep unsupported services on their
documented ports. - Restrict automation UIs to administrators. - Define
allowed quality profiles and download quotas. - Configure library paths
on managed volumes. - Configure download staging and completed import
paths. - Validate same-filesystem hardlink behavior only where
applicable. - Configure request approval by user/group. - Configure user
library visibility and parental controls if required. - Configure
subtitle languages and metadata policies. - Configure completion and
failure notifications.

**Deliverables** - Media service group. - Media user experience. -
Request-to-library workflow. - Admin-only automation access.

**Acceptance gate** - Authorized user can browse and stream a permitted
sample. - User can submit a request. - Admin can approve/reject it. -
Download completes and imports to the correct volume. - Admin can
identify the movie's physical drive. - General user cannot access
qBittorrent, Radarr, Sonarr or Prowlarr administration.

## 11. Phase 8 --- Backup services

**Objective:** provide private, recoverable user backups.

**Work items** - Deploy Syncthing or equivalent for phone/device
synchronization. - Configure send-only or versioned behavior where
server-side deletion protection is required. - Configure SMB shares with
guest access disabled. - Configure PC backup and version history. - Add
per-user directories and quotas. - Configure retention and pruning
policy. - Add backup status and stale-backup detection. - Add file
restore and previous-version restore. - Add integrity verification. -
Establish independent copy/off-site strategy for irreplaceable data.

**Deliverables** - Backup service group. - User backup spaces. -
PC/phone backup workflows. - Restore workflow. - Backup policy
documentation.

**Acceptance gate** - A phone test file synchronizes. - A PC test file
backs up and retains a previous version. - A user can restore their own
file. - A user cannot browse another user's private backup. - Deleting a
source file does not silently delete the protected backup copy. - A
restore test is recorded.

## 12. Phase 9 --- Resource Manager and streaming admission

**Objective:** prevent resource exhaustion and protect existing
playback.

**Work items** - Collect CPU, RAM, thermal, network and disk metrics. -
Collect active stream and bitrate data. - Distinguish Direct Play, remux
and transcoding. - Establish measured resource baselines. - Implement
allow/warn/reject admission outcomes. - Add download throttling based on
active streams and system pressure. - Defer non-urgent library scans and
metadata work under load. - Define backup scheduling and priority
policy. - Add user-facing warning messages. - Add sustained-pressure
alerts.

**Deliverables** - Resource dashboard. - Stream admission policy. -
Download throttling policy. - Performance baseline.

**Acceptance gate** - New stream is rejected or warned when measured
resources are insufficient. - Existing streams are not abruptly
terminated by ordinary download pressure. - Downloads throttle/pause
under configured pressure. - A recovery in resource headroom allows
queued work to resume safely. - Admission decisions are logged with the
reason.

## 13. Phase 10 --- Monitoring, audit and recovery

**Objective:** make the platform observable and recoverable.

**Work items** - Deploy host and container monitoring. - Add storage,
network, temperature and application health checks. - Add alert routing
and acknowledgement. - Add audit history for sensitive operations. -
Back up configuration, databases and storage registry. - Protect secrets
in encrypted backups. - Write replacement-host recovery procedure. -
Test application restore and database restore. - Test host reboot and
missing-drive startup. - Configure watchdog only after safe behavior is
verified. - Define update and rollback procedures.

**Deliverables** - Monitoring dashboard. - Notification center. - Audit
log. - Recovery package. - Disaster recovery runbook.

**Acceptance gate** - Simulated service failure is detected. - Repeated
restart loop is alerted rather than hidden. - Database/configuration
backup can be restored. - Replacement-host recovery procedure is
demonstrated or rehearsed. - Alerts reach the administrator.

## 14. Phase 11 --- Performance and failure testing

Run tests on the actual Pi 5 and actual drive/enclosure/network setup.

### Streaming tests

-   One 1080p Direct Play stream.
-   Two simultaneous 1080p Direct Play streams.
-   Three streams only if earlier tests pass.
-   Same movie to multiple clients.
-   Different movies from separate files.
-   Local Ethernet, Wi-Fi and remote Tailscale playback.
-   Test compatible 4K Direct Play separately.
-   Verify transcoding is avoided or rejected when unsafe.

### Mixed-workload tests

-   Stream while downloading.
-   Stream while phone backup runs.
-   Stream while PC backup runs.
-   Stream during metadata scan.
-   Multiple downloads with no active streams.
-   Sustained download plus disk I/O monitoring.

### Storage tests

-   Drive connected at boot.
-   Drive connected after boot.
-   Drive absent at boot.
-   Unexpected disconnect during idle.
-   Unexpected disconnect during download.
-   Attempt eject during playback.
-   Attempt eject during backup write.
-   Drive nearly full.
-   Inode exhaustion simulation where safe.
-   Filesystem read-only/error state simulation.
-   Same mount path with a different device identity.

### Recovery tests

-   Container crash and restart.
-   Database backup and restore.
-   Host reboot.
-   Power interruption test only in a controlled environment.
-   File migration interruption.
-   Backup restore.
-   Replacement-host recovery rehearsal.

**Deliverables** - Test report. - Measured stream capacity. - Known
limitations. - Updated resource thresholds. - Go-live recommendation.

## 15. Phase 12 --- Production readiness and handover

**Work items** - Review all acceptance criteria. - Remove temporary
credentials and test accounts. - Verify admin MFA and firewall. - Verify
remote access policy. - Confirm configuration and database backups. -
Confirm storage reserve and quotas. - Confirm alerts and restore
tests. - Document normal operations and emergency procedures. - Record
versions, image tags and configuration locations. - Freeze a known-good
release.

**Deliverables** - Production deployment. - Operations runbook. -
Recovery runbook. - User guide. - Admin guide. - Final test and
acceptance report.

## 16. Prioritization

  -----------------------------------------------------------------------
  Priority                            Scope
  ----------------------------------- -----------------------------------
  P0 --- Must have                    Host inventory, secure access,
                                      stable volume identity, mount
                                      safety, no root fallback writes,
                                      user roles, backup restore

  P1 --- Core                         Storage Explorer, dependency
                                      tracking, safe eject, Media and
                                      Backup services, quotas, thresholds

  P2 --- Reliability                  Migration engine, resource
                                      admission, download throttling,
                                      monitoring, audit, recovery

  P3 --- Enhancements                 Forecasting, duplicate detection,
                                      smart quality suggestions, advanced
                                      device management, off-site
                                      automation
  -----------------------------------------------------------------------

Do not start P2/P3 features while P0 storage and recovery acceptance
tests are failing.

## 17. Suggested release milestones

  -----------------------------------------------------------------------
  Milestone               Scope                   Exit condition
  ----------------------- ----------------------- -----------------------
  M0                      Discovery               Host and drive
                                                  inventory verified

  M1                      Safe platform           OS, network, container
                                                  baseline stable

  M2                      Storage foundation      Discovery, identity,
                                                  allocation and mount
                                                  protection pass

  M3                      Admin foundation        Users, roles, Storage
                                                  Explorer and dependency
                                                  view pass

  M4                      Safe storage operations Eject and migration
                                                  tests pass

  M5                      Media beta              Request, download,
                                                  import and playback
                                                  pass

  M6                      Backup beta             Phone/PC backup and
                                                  restore pass

  M7                      Resource-aware beta     Admission and
                                                  throttling tests pass

  M8                      Reliability candidate   Monitoring, recovery
                                                  and failure tests pass

  M9                      Production              Full acceptance and
                                                  security review pass
  -----------------------------------------------------------------------

## 18. Operational checklists

### Before adding a drive

-   Confirm device identity and physical capacity.
-   Confirm existing contents and filesystem.
-   Check health and power stability.
-   Confirm allocation and reserve.
-   Approve registration.
-   Verify mount identity and application path.

### Before ejecting a drive

-   Mark volume Eject Pending.
-   Check active streams and file handles.
-   Check downloads, uploads and backup jobs.
-   Check container and scheduled-job references.
-   Review stored files and application references.
-   Resolve dependencies.
-   Run final scan.
-   Flush writes and unmount.
-   Wait for safe-to-remove confirmation.

### Before updating services

-   Review release notes and ARM64 support.
-   Back up configuration and databases.
-   Confirm adequate free space.
-   Schedule maintenance.
-   Update a limited service group.
-   Verify health and core workflows.
-   Roll back if acceptance checks fail.

### Weekly operations

-   Review drive health and capacity.
-   Review failed/stale backups.
-   Review service restart history.
-   Review security and audit alerts.
-   Check database/config backup freshness.
-   Perform scheduled integrity checks.

### Monthly operations

-   Apply reviewed updates.
-   Review capacity forecasts.
-   Verify a sample restore.
-   Review user and device access.
-   Review resource benchmarks and thresholds.
-   Confirm recovery documentation is current.

## 19. Definition of done

The platform is complete only when: - Storage is expandable without
reinstalling the platform. - Administrators can identify the physical
drive for any managed file. - Ejection is dependency-aware and cannot
silently unmount active storage. - Missing storage cannot redirect
application writes to the root disk. - Media and Backup permissions are
independently enforced. - Backup data can be restored and has an
independent protection strategy. - New streaming sessions are admitted
based on measured resources. - Background downloads yield under playback
or storage pressure. - Failures are detected, surfaced and
recoverable. - A replacement-host recovery process is documented and
tested.

------------------------------------------------------------------------

**Development status:** Ready for Phase 0 discovery. Do not format or
repartition the currently connected external drive until its identity,
filesystem and existing contents have been confirmed.
