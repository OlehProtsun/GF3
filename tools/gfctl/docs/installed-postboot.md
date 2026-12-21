# Automatic post-reboot checks and Guard history

On an enrolled disposable system, invoke `/usr/local/bin/gfctl-v2 postboot --json` or
`/usr/local/bin/gfctl-v2 guard --json`. In the installed dashboard, press **B** for
post-reboot checks and **G** for Guard. The dashboard already shows the boot/Guard summary
without changing pages. **R** rereads the same bounded cache; it does not start a scan.
The side-by-side client at `/opt/gfctl-v2-tool/current/gfctl` exposes the same views only
if independently admitted to the managed service. Software placement beside v1 alone
does not manufacture live status. `/usr/local/bin/gfctl` can still be the legacy v1 menu.

- Kernel comes from `uname` plus the current installed versioned Ubuntu kernel packages;
  listed packages are not proof that a future boot will succeed. “No reboot requested”
  means the Ubuntu marker is absent on a readable, trusted runtime path.
- systemd manager, actual failed unit names/count, Docker/containerd, Nginx, SSH and
  enrolled GF3 are independent signals. Docker restart policy is from real container
  inspection, not Compose intent. The installed LAB deliberately keeps the writer
  fenced after boot (`restart=no`, writer unit disabled); diagnostics never reopen it.
- A successful TLS handshake to the enrolled local proxy and a healthy GF3 response
  through it are different observations. DB availability from GF3's exact JSON response
  and independent read-only SQLite access are separate. Unavailable public/remote
  signals are not inferred from loopback or file presence.
- Agreement on current Guard startup requires the real monotonic schedule loaded by
  systemd (`OnActiveSec=5min` and `OnUnitInactiveSec=5min`). A blank last success
  while the first run is genuinely scheduled is normal. The reported next time is
  the earliest monotonic elapse; the dispatch deadline also allows systemd's actual
  coalescing accuracy window. After a missed deadline or
  observed failure it is not green; an exit code of zero or a timer trigger without
  a current, corresponding Guard completion does not prove a scan. A contention/condition
  skip is reported separately. Readings are automatic and boot-bound.
- The Guard page shows age, state, active networks and a bounded error class for each of
  the three defined sources; blocked/allowed are unique networks, and events/new bans
  are interval counts. “Not needed” under reload does not mean the scan was skipped.
  A feed crosses the Guard's seven-day age limit even if the last scan was fresher.
  History is limited to 16 sanitized notices from this boot, covering available Guard
  completed, emitted failure and explicit skip records. A silent systemd/lock outcome
  can appear in the current result but is never invented in historical records.
- Automatic-app-backup metadata is inspected in the exact enrolled read-only volume
  and distinguished from the gfctl vault, uploaded copies and verified restores. The
  freshness check does not read or hash DB/GIF payloads or run a restore. Incomplete
  inventories, unknown signals and stale cache never turn into zero or a successful restore.
- Process and system facts refresh centrally; no viewer starts probes independently,
  enables an app/container, restarts or resets a service, creates a backup, or deploys.
  Exit 0 means OK or normally pending; 5 means confirmed failure; 7 means partial,
  unavailable, or needing attention. Policy/connection errors retain their own exits.
  These LAB-only views are not rollout or reboot approval for production.
