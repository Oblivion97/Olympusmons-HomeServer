"""Olympus Mons backup service group (A5 Backup & Recovery Engineer).

Owns the backup service contracts: the Syncthing Compose service
(``compose.yaml``), the host-Samba configuration template
(``smb.conf.template``), the pure fail-closed policy model (:mod:`backup.policy`)
and the operations contract (``README.md``).

Authoring only (risk class R1, brief SPR1-A5-01): nothing here deploys or
executes. See ``backup/README.md`` for the binding references and the
fail-closed retention rule (ARCHITECTURE §10.2).
"""
