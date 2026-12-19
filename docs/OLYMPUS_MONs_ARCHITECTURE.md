# Olympus Mons --- Home Server Platform

## Final Architecture & Product Requirements

**Version:** 6.0\
**Date:** 20 December 2026\
**Status:** Architecture baseline for implementation\
**Target platform:** Raspberry Pi 5 Model B, 8 GB RAM, Debian GNU/Linux
13 (Trixie), ARM64

------------------------------------------------------------------------

## 1. Purpose

Olympus Mons is a self-hosted home-server platform with two
independently operated services:

1.  **Media Server** --- movie, television, anime discovery, requests,
    download orchestration, library management and streaming.
2.  **Backup Server** --- personal file storage, phone and PC backup,
    versioning, recovery and verification.

The platform must support additional USB storage over time, provide
clear file-to-drive visibility, prevent storage exhaustion, protect
active playback from background workloads, and recover predictably from
application, storage and host failures.

This document is an architecture and requirements specification. It is
not an installation guide and does not prescribe implementation code.

## 2. Confirmed hardware and current baseline

The supplied system screenshot establishes:

  -----------------------------------------------------------------------
  Item                                Confirmed value
  ----------------------------------- -----------------------------------
  Board                               Raspberry Pi 5 Model B Rev 1.0

  CPU                                 Broadcom BCM2712, 4 cores, reported
                                      2.40 GHz

  RAM                                 8 GB (7.87 GiB reported)

  OS                                  Debian GNU/Linux 13 (Trixie), ARM64

  Kernel                              Linux 6.18.39+rpt-rpi-2712

  Container/runtime target            ARM64-compatible packages and
                                      images only

  Current root disk                   115.44 GiB ext4, 30.69 GiB used at
                                      screenshot time

  Network                             WLAN shown; Gigabit Ethernet is
                                      preferred for normal server
                                      operation

  External storage                    One drive is currently connected;
                                      exact capacity, filesystem, health
                                      and identity must be discovered
                                      during implementation
  -----------------------------------------------------------------------

The 115.44 GiB disk shown by the system information is the current
system/root filesystem. It must not be assumed to be the external media
drive.

### Hardware principles

-   Keep the operating system and application configuration separate
    from bulk media and backup data.
-   Use Ethernet wherever practical.
-   Use active cooling and monitor thermal throttling.
-   Use powered enclosures or a powered USB hub when multiple external
    drives are attached.
-   Add a UPS or another safe-shutdown solution where practical.
-   Do not assume every container image supports ARM64; verify each
    image and release before deployment.
-   Do not use the Pi as a general-purpose 4K transcoding server.

## 3. Product goals and non-goals

### Goals

-   Two independent application domains with separate permissions.
-   One shared identity system with application-specific roles.
-   Incremental addition and safe removal of external drives.
-   Exact file-to-physical-volume visibility for administrators.
-   Storage allocation between Media, Backup and Unallocated capacity.
-   Storage thresholds, quotas and write protection.
-   Resource-aware stream admission and download throttling.
-   Backup versioning, restore and integrity verification.
-   Application isolation, monitoring, notifications and disaster
    recovery.
-   A clear administrator command center and simple user experience.

### Non-goals for the initial release

-   Guaranteed high-density 4K transcoding.
-   Automatic destructive formatting or repartitioning.
-   Automatic deletion of personal backups to free media capacity.
-   A custom replacement for mature media and backup applications.
-   RAID-like redundancy claims from independent USB disks.
-   Unattended migration or deletion of original files without
    verification.

## 4. High-level architecture

``` text
                         User devices
              Browser / Phone / TV / PC / Remote
                              |
                    LAN or private Tailscale
                              |
                    Reverse proxy / Gateway
                              |
              +---------------+----------------+
              |                                |
        MEDIA APPLICATIONS                BACKUP APPLICATIONS
        - Jellyfin                         - Syncthing
        - Seerr                           - SMB file access
        - Radarr                          - PC backup client
        - Sonarr                          - Versioned backup tool
        - Prowlarr                        - Restore workflow
        - Bazarr
        - qBittorrent
              |                                |
              +---------------+----------------+
                              |
                    Shared platform services
        +-----------------------------------------------+
        | Identity and role mapping                     |
        | Storage Manager and dependency registry      |
        | Resource Manager and stream admission         |
        | Health Monitor and Notification Center       |
        | Audit Manager and Recovery Manager            |
        | Configuration and database backup             |
        +-----------------------------------------------+
                              |
                    Managed storage volumes
             Drive A / Drive B / Drive C / Drive N
```

The Media and Backup applications are independent logical domains. They
share platform services, but a failure in one domain must not
unnecessarily stop the other.

The storage manager owns discovery, registration, allocation metadata,
mount state and safe-eject coordination. Applications consume approved
storage paths or managed volumes; they must not independently mount or
repartition physical disks.

## 5. Application stack

The initial application selection should reuse mature, maintained
software.

  -----------------------------------------------------------------------
  Service                 Primary responsibility  Access
  ----------------------- ----------------------- -----------------------
  Jellyfin                Media library and       All authorized media
                          playback                users

  Seerr                   Discovery and media     Authorized media users
                          requests                

  Radarr                  Movie automation        Admin/service account

  Sonarr                  Series automation       Admin/service account

  Prowlarr                Indexer integration     Admin/service account

  Bazarr                  Subtitle management     Admin/service account

  qBittorrent             Download queue and      Admin/service account
                          transfer                

  Syncthing               Device file             Per-device
                          synchronization         authorization

  SMB/Samba               LAN file shares         Explicitly authorized
                                                  users

  Optional versioned      Encrypted/versioned PC  Per-user or
  backup service          backup                  admin-managed

  Reverse proxy           Unified entry point and LAN/Tailscale only
                          routing                 

  Monitoring stack        Host and application    Admin
                          health                  
  -----------------------------------------------------------------------

Application selection must be checked for active maintenance, ARM64
support, supported proxy behavior, security posture and resource
footprint before installation. Keep Seerr on its supported standalone
port if subpath proxying is unsupported by the selected release.

Do not expose administrative applications to general users. Use each
application's own authentication in addition to gateway protection where
supported.

## 6. Identity, users and permissions

Use a shared identity model with independent application roles. A person
can have access to Media, Backup, both or neither.

### Roles

-   **Platform Administrator:** manages host-level settings, storage,
    users, service lifecycle, security and recovery.
-   **Media Administrator:** manages media requests, libraries, quality
    profiles, download policies and media services.
-   **Backup Administrator:** manages backup policies, quotas,
    retention, recovery and backup health.
-   **General Media User:** browses and streams permitted libraries,
    manages personal watch state and submits requests.
-   **General Backup User:** accesses only their own backup space and
    explicitly shared folders.
-   **Read-only Operator (optional):** views health and inventory
    without making changes.

A single person may hold multiple roles. Platform administration must be
separately protected from ordinary media administration.

### Media permissions

  Capability                                       Admin          General user
  ---------------------------------------------- ------- ---------------------
  Browse permitted library                           Yes                   Yes
  Stream                                             Yes                   Yes
  Personal watch history and continue watching       Yes                   Yes
  Submit movie/series request                        Yes                   Yes
  Approve requests                                   Yes                    No
  Manage download queue                              Yes                    No
  Change quality profiles                            Yes                    No
  Delete or move library files                       Yes                    No
  Manage media users                                 Yes                    No
  View system resource details                       Yes   Limited status only

### Backup permissions

  Capability                                       Backup admin              General user
  ------------------------------- ----------------------------- -------------------------
  View own files                                            Yes                       Yes
  Upload/synchronize own files                              Yes                       Yes
  Restore own files                                         Yes                       Yes
  Access another user's files       Explicit audited permission                        No
  Manage quotas and retention                               Yes                        No
  Configure backup jobs                                     Yes   Limited device settings
  Delete another user's data                Restricted, audited                        No
  View physical drive inventory                             Yes                        No
  Manage shared folders                                     Yes      Only assigned shares

Administrative access to another user's private backup data must be
explicit, logged and auditable. Do not treat a generic administrator
role as blanket consent to browse personal files.

### Account security

-   Unique user accounts; no shared general-user credentials.
-   Strong passwords and MFA for administrators where supported.
-   Session/device inventory and revocation.
-   Login rate limiting and audit events.
-   Least-privilege service accounts.
-   Separate credentials for applications and backup shares.
-   No guest SMB access.

## 7. Storage architecture

### 7.1 Design principles

The storage system must support one drive today and additional drives
later without requiring a platform redesign.

Use **independent filesystem volumes managed by a central storage
manager** as the default. A unified pool can be considered later only
after its failure behavior, recovery process and ARM64 compatibility
have been evaluated.

Do not make all storage dependent on a single multi-disk filesystem or
pooled layout by default. Independent volumes make drive identity,
recovery and removal easier to reason about.

### 7.2 Drive discovery and registration

When a drive is connected:

1.  Detect the device and its partitions.
2.  Read stable identifiers (filesystem UUID, device serial/WWN where
    available, partition UUID and filesystem type).
3.  Determine capacity, used space, free space and inode availability.
4.  Inspect filesystem and available health information.
5.  Determine whether it is already registered.
6.  Check whether it contains existing data.
7.  Show the administrator the proposed mount and allocation.
8.  Require explicit approval before registration or any operation that
    could alter data.

Never automatically format, repartition, initialize, erase or overwrite
a drive. Existing filesystems should be mounted read-only for inspection
where safe and practical until the administrator approves a compatible
use.

USB device names such as `/dev/sda` are not stable identities and must
not be the primary identity key.

### 7.3 Allocation model

Each registered volume can be assigned logical capacity budgets:

-   **Media allocation**
-   **Backup allocation**
-   **Unallocated/reserved capacity**

Allocation should be implemented with directory boundaries, quotas,
managed volumes or filesystem-level controls where appropriate---not by
repeatedly repartitioning a live disk.

The administrator can change logical allocation after a preflight check.
Existing files must not be moved or deleted just because an allocation
value changes.

The storage UI must distinguish: - Physical volume capacity. -
Filesystem used/free space. - Media budget and usage. - Backup budget
and usage. - Unallocated capacity. - Reserved operational headroom. -
Space unavailable due to filesystem overhead or errors.

The sum of logical budgets must never exceed usable capacity after
system reserve.

### 7.4 Storage thresholds

Initial recommended policy, configurable per volume:

  ------------------------------------------------------------------------
                         Usage State                 Required behavior
  ---------------------------- --------------------- ---------------------
                           70% Notice                Show capacity trend
                                                     in admin dashboard

                           80% Warning               Notify
                                                     administrators;
                                                     forecast exhaustion

                           85% Critical              Reject non-essential
                                                     large writes and new
                                                     downloads if they
                                                     risk reserve

                           90% Protection            Pause new downloads
                                                     to the volume; block
                                                     new allocations

                           95% Emergency             Stop non-essential
                                                     writes and protect
                                                     filesystem/database
                                                     headroom
  ------------------------------------------------------------------------

Thresholds are not a substitute for checking the actual free bytes
before every large write. Also monitor inode exhaustion, filesystem
read-only state, I/O errors and reserved capacity.

Do not stop an existing read-only stream merely because a volume crosses
a warning threshold. Do not delete backup data to make room for media.

### 7.5 Download preflight

Before a download is accepted or started, estimate the expected size and
check: - Destination volume identity and mount state. - Available bytes
and reserved headroom. - Media allocation quota. - Current queue and
temporary/incomplete download footprint. - Whether the target path is on
the intended external volume. - Whether the filesystem is writable and
healthy.

If size is unknown, use a conservative configurable reservation and
recheck continuously. Pause safely if the reserve is threatened.

### 7.6 File-to-drive inventory

The admin UI must answer: **"Which physical drive contains this movie or
file?"**

For every managed file or directory, show: - Display name and file
path. - Physical volume ID and friendly drive name. - Filesystem UUID
and partition identity. - Mount point. - Application/library
ownership. - User ownership where applicable. - File size and allocated
space. - Last scan/verification time. - Active read/write references
where detectable.

The system should maintain a volume registry and an indexed file
inventory. The inventory must be reconciled periodically against the
filesystem because files can be changed outside the application.

The system must never infer physical location from a pathname alone. A
path may still exist after a different disk has been mounted at the same
mount point. Verify the expected filesystem identity before reads and
writes.

### 7.7 Storage Explorer

Required admin views: - Drive overview and health. - Volume and
partition detail. - Folder tree. - Search by file, movie, series,
folder, owner or drive. - Filter by media/backup/system data. -
File-to-drive and drive-to-file lookup. - Active dependencies. - Storage
trend and capacity forecast. - Unallocated capacity. - Orphaned/missing
files. - Last inventory scan and reconciliation status.

### 7.8 Safe eject

The eject workflow must be a controlled state machine:

1.  Administrator requests eject.
2.  System marks the drive as **Eject Pending** and prevents new jobs
    from targeting it.
3.  Dependency scanner checks active playback, downloads, uploads,
    backups, open files, containers, bind mounts, scheduled jobs,
    databases, application configuration and library references.
4.  UI presents all dependencies and affected users/services.
5.  Administrator resolves dependencies: wait, pause, stop, migrate or
    reconfigure.
6.  System performs a final dependency scan.
7.  Flush pending writes and request filesystem synchronization.
8.  Confirm no process or container holds the volume open.
9.  Unmount cleanly.
10. Confirm safe-to-remove state and notify administrator.

If any dependency is unknown, a write is active, the filesystem is
unhealthy or unmount fails, **block ejection**. Never offer a misleading
"safe" status.

Physical hot-plug detection is supported, but safe removal is not
equivalent to unplugging at any time. The UI must instruct the
administrator to wait for the explicit safe-to-remove confirmation.

### 7.9 Dependency registry

Track dependencies by category:

-   Active read: streaming, file access.
-   Active write: downloads, uploads, backup jobs.
-   Stored content: movies, episodes, photos, documents.
-   Application data: databases, configs, metadata, caches.
-   Service reference: container bind mount, library path, scheduled
    job.
-   System reference: mount, swap, logs or host-level use.

Each dependency should have an owner, type, volume ID, path, status,
last-seen time and resolution action where applicable.

### 7.10 Migration between drives

Migration must be transactional from the user's perspective:

1.  Preflight capacity and destination health.
2.  Identify all files and references.
3.  Copy without deleting originals.
4.  Verify file count, size and preferably checksums for critical data.
5.  Update application paths and inventory.
6.  Validate library playback or backup restore.
7.  Mark migration successful.
8.  Delete source only after explicit policy/administrator approval and
    successful verification.

Support migration of selected files, folders, complete libraries and
backup datasets. Preserve permissions, timestamps and relevant metadata.

## 8. Media server behavior

### 8.1 User experience

-   Jellyfin provides library browsing, playback, personal watch history
    and Continue Watching.
-   Seerr provides discovery and requests.
-   Requests can require administrator approval by user or group.
-   User-specific library visibility and parental restrictions should be
    supported.
-   Users can see request status without access to automation tools.
-   Users can maintain watchlists and favourites where supported.

### 8.2 Download automation

Use the selected media automation services to coordinate requests and
downloads. Keep download clients and indexer administration restricted
to administrators.

Download workflow: 1. User submits request. 2. Request policy checks
permissions and quotas. 3. Admin approval is applied when configured. 4.
Automation selects an allowed quality profile. 5. Download is queued
after storage and resource preflight. 6. Download manager writes only to
the assigned media volume. 7. Completed media is imported and verified.
8. Library scan/metadata refresh occurs. 9. User receives a completion
notification.

Use hardlinks only when source and destination are on the same
filesystem and the workflow supports them. Across separate drives, a
hardlink cannot be used; the system must copy or move and account for
temporary duplicate space.

### 8.3 Stream while downloading

This is an optional capability, not a reliability guarantee. Sequential
download and prioritized file pieces may allow early playback, but: -
Seeking into unavailable sections can buffer. - Some containers require
metadata that arrives late. - Some codecs or clients may require
transcoding. - A partial file can be corrupted or incomplete.

Expose an explicit "in progress / partial media" state and do not
present it as a completed library item. If the stream cannot be served
reliably, tell the user rather than allowing repeated buffering.

## 9. Resource-aware streaming and workload management

### 9.1 Admission control

Before starting a new stream, evaluate: - Current CPU load and recent
trend. - Available memory and memory pressure. - CPU temperature and
throttling. - Network throughput and available bandwidth. - Disk read
latency, throughput and queue depth where available. - Active streams
and their bitrates. - Whether the client can Direct Play. - Whether
transcoding is required. - Current download, backup and metadata
workloads.

Decision outcomes: - **Allow:** resources are within configured safe
operating envelope. - **Allow with warning:** playback may be degraded;
explain why. - **Temporarily reject:** current resource headroom is
insufficient; retain the user's request where appropriate and suggest
retry. - **Offer lower-bitrate/direct-play option:** only when the
client and media support it.

Do not rely on a single CPU percentage threshold. Use a measured
baseline and multi-resource admission policy.

### 9.2 Existing-session protection

When load rises: 1. Preserve active streams where possible. 2. Throttle
or pause background downloads. 3. Defer library scans, metadata
refreshes and non-urgent tasks. 4. Throttle non-critical backup activity
only according to backup policy. 5. Reject new streams before
destabilizing existing ones. 6. Notify the administrator of sustained
pressure.

Never abruptly terminate an existing stream solely because a new user
requests playback.

### 9.3 Workload priority

Default priority (subject to administrator policy):

1.  Host and storage safety operations.
2.  Existing active playback.
3.  Critical backup/recovery operations.
4.  New playback admission.
5.  Normal backup synchronization.
6.  Media downloads.
7.  Seeding and non-urgent background transfers.
8.  Metadata scans and maintenance.

Priority is policy-based, not an unconditional claim that every backup
must always outrank playback. Admins can schedule backup windows and
define critical jobs.

### 9.4 Conservative capacity planning

Do not promise a fixed number of streams before benchmarking the actual
Pi, client devices, media codecs, bitrate, storage and network.

Initial operational profile: - Start with a conservative cap of two
concurrent 1080p Direct Play streams. - Permit a third only after
sustained load tests show acceptable CPU, memory, network and disk
headroom. - Prefer Direct Play; avoid software transcoding on the Pi. -
Treat 4K Direct Play as conditional on client compatibility and
bitrate/network capacity. - Do not plan for 4K transcoding. - Measure
separate-file and same-file scenarios. - Measure streams while downloads
and backups are active.

Same-movie playback may benefit from filesystem cache, but every client
still consumes network bandwidth and server connection resources. It is
not unlimited and must be benchmarked.

### 9.5 Benchmark acceptance

Record: - Number of streams. - Codec, resolution, bitrate and Direct
Play/transcode status. - CPU and RAM use. - Temperature/throttling. -
Network throughput. - Disk throughput and latency. - Buffering events. -
Concurrent download and backup rates.

Use results to set the final admission policy. Do not use generic
internet estimates as production guarantees.

## 10. Backup server

### 10.1 Features

-   Per-user private backup areas.
-   Phone photo and selected-folder synchronization.
-   PC folder backup and version history.
-   Explicitly shared folders.
-   File restore and previous-version restore.
-   Backup status, last successful run and device inventory.
-   Per-user quotas.
-   Retention policies.
-   Integrity checks and restore tests.

### 10.2 Backup safety

Phone synchronization must be configured so a phone-side deletion does
not silently delete the server-side backup unless the user explicitly
selects a bidirectional deletion policy.

For PC backups, use a backup method that preserves versions and supports
reliable restore. SMB is a transport/share, not by itself a backup
strategy.

Do not automatically prune the only copy of a file without a clear
retention policy and user-visible reporting.

### 10.3 3-2-1 protection

The first connected drive is a storage destination, not a complete
disaster-recovery strategy. A second physical disk in the same Pi is
useful for local redundancy but is still vulnerable to theft, power
events and site-level damage.

For irreplaceable data, target: - Three copies. - Two different storage
media or failure domains. - One off-site or otherwise isolated copy.

At minimum, maintain a separate backup of critical personal data and
configuration outside the primary media drive. Verify restores
periodically.

## 11. Reliability, recovery and fault isolation

### 11.1 Service isolation

-   Separate Media and Backup compose projects or equivalent service
    groups.
-   Separate service accounts and credentials.
-   Resource limits where appropriate.
-   Health checks and controlled restart policies.
-   Avoid shared writable directories unless required.
-   Keep databases and application configs on reliable system storage or
    a specifically protected volume.
-   Ensure a media application crash does not stop backup services.

### 11.2 Missing-drive behavior

If a registered drive disappears: - Mark the volume unavailable. - Stop
new writes to its mount path. - Prevent accidental writes to the
underlying root filesystem. - Pause affected downloads and backup
jobs. - Mark affected media as unavailable rather than deleting library
records. - Preserve metadata and inventory. - Notify administrators. -
Revalidate filesystem identity before remounting. - Resume only after
integrity and path checks.

Never allow an unmounted media path to silently fall back to the OS
disk.

### 11.3 Recovery manager

Back up: - Compose definitions and environment templates. - Application
configuration. - User/role configuration. - Storage registry and
allocation metadata. - Databases and metadata. - Reverse-proxy
configuration. - Monitoring and alert configuration. - Recovery
instructions.

Secrets must be backed up securely, encrypted and access-controlled. Do
not store plaintext credentials in ordinary documentation or source
control.

### 11.4 Watchdog and power

-   Monitor unexpected reboot and thermal throttling.
-   Use a watchdog where supported and configured safely.
-   Use a UPS or controlled shutdown where feasible.
-   On boot, validate expected volumes before starting dependent
    services.
-   Do not automatically run destructive filesystem repair.
-   Require administrator intervention for ambiguous or damaged volumes.

## 12. Monitoring and notifications

### Host metrics

-   CPU, RAM, swap, temperature and throttling.
-   Network connectivity and throughput.
-   Disk capacity, inode use, read/write errors and latency.
-   Filesystem mount state and identity.
-   Container health, restarts and resource use.

### Application metrics

-   Active streams and bitrate.
-   Direct Play versus transcoding.
-   Download queue and active transfers.
-   Backup job success/failure.
-   Last successful restore test.
-   Database availability.
-   Library scan and metadata job state.

### Notifications

-   Drive attached, removed or unexpectedly disconnected.
-   Drive health or capacity warning.
-   Download paused due to storage/resource pressure.
-   Playback admission rejected or warned.
-   Backup failure or stale backup.
-   Migration completion/failure.
-   Ejection blocked or completed.
-   Container restart loop.
-   Host thermal or network issue.

Use an in-dashboard notification center first. Telegram/email
integrations can be optional. Notifications must not expose private
filenames to unauthorized users.

## 13. Administrator command center

Required sections:

1.  Overview: system status, active streams, downloads, backups and
    alerts.
2.  Users and roles: account status, application permissions, devices
    and sessions.
3.  Storage manager: drive discovery, registration, allocation, health
    and ejection.
4.  Storage Explorer: search files and identify their physical drive.
5.  Dependency manager: show all dependencies before eject or migration.
6.  Media manager: requests, quality policies, library and download
    status.
7.  Backup manager: user quotas, jobs, retention and restore.
8.  Resource monitor: CPU, memory, temperature, network, disk I/O and
    active workloads.
9.  Notifications: alert history and acknowledgement.
10. Audit log: administrative and sensitive user actions.
11. Recovery center: configuration backup status, database backups and
    restore procedures.
12. Settings: thresholds, resource policies, schedules and integrations.

### General user dashboard

-   Media browsing and playback.
-   Request submission and request status.
-   Personal watch history and watchlist.
-   Personal backup status and quota.
-   Device registration and session management.
-   Restore own files.
-   No visibility into other users' private files or platform
    administration.

## 14. Security model

-   LAN-only service exposure.
-   Remote access through private Tailscale access; no router port
    forwarding by default.
-   HTTPS for remote/browser access where supported.
-   MFA for administrators where supported.
-   Least-privilege containers and service accounts.
-   No privileged containers unless explicitly justified.
-   No Docker socket exposure to ordinary applications.
-   Secrets kept outside version control and protected backups.
-   Firewall rules and explicit service allowlists.
-   Regular updates after compatibility review.
-   Audit logs for storage changes, deletion, restore, role changes and
    ejection.
-   Rate limits for authentication and user requests.

## 15. Data and configuration ownership

Define clear ownership: - Platform configuration: platform
administrator. - Media metadata and media files: media service accounts
and administrators. - Personal backups: the owning user, with controlled
backup-admin recovery permissions. - Storage registry: platform storage
manager. - Audit records: protected platform service. - Secrets:
dedicated secure secret store or protected environment/config files.

Avoid using one broad UID/GID or one shared writable directory for all
services.

## 16. Operational policies

### Updates

-   Review release notes and ARM64 compatibility.
-   Back up configuration and databases first.
-   Update during a maintenance window.
-   Update a small group of services at a time.
-   Verify health and playback/backup after updates.
-   Retain a rollback path.

### Maintenance

-   Schedule scans and non-urgent jobs during low-use periods.
-   Pause downloads before risky storage maintenance.
-   Keep active backups and streams informed.
-   Do not run destructive repair automatically.

### Capacity

-   Forecast capacity using observed growth.
-   Set quotas and reserve headroom.
-   Keep downloads bounded by available capacity.
-   Never silently move or delete user data.

## 17. Acceptance criteria

The platform is not production-ready until these are demonstrated:

### Storage

-   A new drive is detected and displayed without automatic formatting.
-   Existing data is not modified during discovery.
-   The admin can allocate capacity to Media, Backup and Unallocated.
-   The admin can search a movie/file and identify its physical drive.
-   A drive with active reads/writes cannot be ejected.
-   Safe eject performs final checks and confirms unmount.
-   An unexpectedly removed drive does not cause writes to fall back to
    root storage.
-   Migration verifies copied data before source deletion.

### Users

-   Media and Backup permissions are independently enforced.
-   General users cannot access admin applications.
-   A user cannot access another user's private backup.
-   Sensitive actions are recorded in audit logs.

### Streaming and downloads

-   New stream admission checks resources.
-   Existing streams are protected from background download pressure.
-   Downloads pause when storage reserve is threatened.
-   Stream capacity is benchmarked and documented.
-   Direct Play and transcoding are distinguished.

### Backup and recovery

-   A file can be backed up and restored.
-   Version history works.
-   Configuration and databases can be restored on a replacement host.
-   A restore test is performed and recorded.
-   A missing drive produces a clear degraded state.

### Reliability and security

-   Application failure does not unnecessarily stop the other server.
-   Reboot recovery checks storage identity.
-   No public administrative endpoint is exposed.
-   Secrets are not committed to source control.
-   Health alerts are delivered and visible.

## 18. Risks and mitigations

  -----------------------------------------------------------------------
  Risk                                Mitigation
  ----------------------------------- -----------------------------------
  USB drive disconnects unexpectedly  Powered enclosure/hub, mount
                                      checks, alerts, write protection

  Drive failure                       Independent backup and off-site
                                      copy

  Root disk fills because mount is    Verify volume identity and block
  missing                             fallback writes

  Multiple drives create path         Stable volume IDs and dependency
  confusion                           registry

  Pi overheats                        Active cooling and thermal
                                      monitoring

  CPU overload from transcoding       Direct Play-first policy and
                                      admission control

  Download fills disk                 Preflight reservation, thresholds
                                      and automatic pause

  Database corruption                 Consistent database backups and
                                      restore tests

  ARM64 image unavailable             Verify images before selecting
                                      stack

  Unsafe migration                    Copy, verify, update references,
                                      then approve source deletion

  Same-drive backup mistaken for      Explicit risk label and 3-2-1 plan
  redundancy                          
  -----------------------------------------------------------------------

## 19. Implementation sequence

The detailed development plan is maintained in `OLYMPUS_MONs_DEVELOPMENT_PLAN.md`.
Implementation should proceed in gated phases, beginning with host
inventory and storage safety---not by immediately deploying every
application.

## 20. Final architecture decisions

  -----------------------------------------------------------------------
  Area                                Decision
  ----------------------------------- -----------------------------------
  Platform                            Raspberry Pi 5, 8 GB, Debian 13
                                      ARM64

  Storage                             Independent managed volumes by
                                      default

  Expansion                           Incremental drive discovery and
                                      registration

  Drive formatting                    Never automatic

  Allocation                          Media / Backup / Unallocated
                                      logical budgets

  File location                       Physical volume identity plus
                                      indexed inventory

  Ejection                            Dependency scan, final validation
                                      and clean unmount

  Migration                           Copy and verify before source
                                      removal

  Identity                            Shared identity, independent
                                      application permissions

  Media                               Jellyfin ecosystem with
                                      request/download automation

  Backup                              Syncthing, SMB and versioned backup
                                      strategy

  Streaming                           Resource-aware admission; Direct
                                      Play-first

  Downloads                           Storage preflight and dynamic
                                      throttling

  Reliability                         Isolation, health checks, watchdog
                                      and recovery

  Remote access                       Private Tailscale network

  Backup strategy                     Independent and off-site copy for
                                      irreplaceable data
  -----------------------------------------------------------------------

------------------------------------------------------------------------

**Architecture status:** Approved as the Version 6 planning baseline.
Hardware inventory, actual external-drive properties, network throughput
and workload benchmarks remain implementation-time validation items.
