# Single-host Storage: exact private analysis-cache cleanup (backend only)

A separately commissioned same-host broker can review and remove **one**
completed, expired, superseded `gfctl-temp` analysis cache from its own fixed
registered private root. No user-supplied path, directory recursion, Docker
pruning, cleanup timer, or generic admin command is used. It never adopts
unknown or similarly named files, releases, images, logs, databases,
configuration, GIFs or backups. The existing disposable LAB service and its
`lab-a` restriction are unchanged.

## Broker requirements

- The inactive installed API has no launcher/socket route. The trusted actor
  must acquire the stock prepare + deploy locks (in that order) and grant this
  particular cleanup capability to the actual local owner; an observation
  lease or Deploy permission does not imply it. The fixed cache namespace
  `/var/lib/gfctl-v2-storage-cache` must be separately preprovisioned with the
  same v2 lock domain, existing private Catalog root and producer. Never use
  a v1 checkout/data/backup location for catalog ownership. Do not initialize
  or rebind missing admissions automatically.
- The root-only managed transaction reads its independently enrolled owner,
  checks machine and boot and requires an unchanged registered device/inode/
  mount on the cache and journal. The positive health proof comes from the
  installed stock release controller's healthy app, proxy, HTTPS/DB and
  Guard checks, under the same cooperative locks. Review requires the latest
  complete v1 sealed backup via the real `ExistingBackup` manifest, member
  hashes, SQLite integrity/FK/EF and referenced media check, not backup
  dashboard metadata. A missing, incomplete or overdue copy blocks cleanup.
- A separately commissioned, purpose-bound **signed and ordered release
  inventory** must also independently verify current and previous OCI platform digests and runtime image IDs
  against immutable local readback. The checked-in stock v1 rollback manifest
  alone is insufficient; an absent old image is not "no previous release."
  The supplying capability is internal and must authenticate the issuer, grant,
  host, boot and local image readback before returning typed facts. No such
  production capability or cache ingress is installed by this patch.
- Only a fresh current completed analysis ID and one exact opaque expired
  catalog ID can be reviewed. Approval is the digest of that complete plan,
  tied to the actual owner/boot, catalog generation, inode/content, protection
  evidence and bounded wall/monotonic clocks. It must be supplied separately
  by the same operator; no automatic confirmation.

## Crash and restart

The existing receipt mechanism preallocates, writes and syncs two status pages
before a durable intent. The unchanged Catalog checks links, type, content and
mount, atomically transfers the exact inode to its private quarantine, and then
rechecks the protection evidence before unlink. After unlink it persists the
catalog, measures same-filesystem free blocks/inodes, and repeats the guard.
A failed or ambiguous post-check cannot claim success. Rerunning the same
request never replays the unlink; an unresolved active receipt or private hold
also blocks a new request. An operator can read the durable result. Absence of
a name after process death is not proof of an attributed or successful removal.

Synthetic tests use only a private current-user-owned scratch namespace, real
flock/receipt/rename/unlink, an isolated SQLite/GIF/manifest pair and distinct
test-only signed local image fixtures. They do not prove a live workload,
install production trust, authorize cleanup on a real VPS, or run Docker/Restic.
