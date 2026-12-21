# Installed monitoring: independent SSH cost evidence (disposable hosts only)

Do not run this experiment on production. It is not required for normal daily monitoring.
For a fresh, **already enrolled** lab host, the actual operator launcher is
`/usr/local/bin/gfctl-v2`. For an independently **managed-service-admitted** side-by-side
host, use `/opt/gfctl-v2-tool/current/gfctl` instead. `/usr/local/bin/gfctl` is v1 on
a coexistence host. Software placement alone is not live monitoring and cannot pass this trial.

1. From the independent guest console, measure the no-SSH baseline:
   `python3 qualify_installed_monitor.py --expected-disposable-run RUN --operator-mode fresh --sessions 0 --seconds 30`.
   Use the trusted installed lab tools with their existing verified Python environment.
2. Open exactly one independently authorized operator SSH PTY to the enrolled lab guest
   with normal pre-pinned host authentication. In its shell enter
   `printf 'viewer_pid=%s\n' "$$"; exec /usr/local/bin/gfctl-v2 dashboard`.
   On the real dashboard press **M**. Keep the terminal showing **Shared measurements /**
   and changing observations. Record the PID from that same PTY and two time-separated
   foreground renditions, not just the presence of the menu item. Never use an embedded demo.
3. On the independent guest console run the same witness with
   `--sessions 1 --viewer-pid PID`. For three viewers start two more actual operator
   terminals, repeat M/foreground checks independently, then supply
   `--sessions 3 --viewer-pid PID1 --viewer-pid PID2 --viewer-pid PID3`.
   For managed side-by-side, select `--operator-mode side-by-side` and use the exact
   side-by-side launcher with the literal argument `dashboard` in all terminals.
4. Save the three JSON outputs with the independent terminal renditions. The tool rejects
   other SSH connections, duplicate or wrong users/TTYs, stale ticks or process changes.
   It reads bounded kernel metadata of explicitly named viewers/ancestors only; do not
   submit command-line dumps or session transcripts. RSS is per process and not additive.
   The dedicated NIC also includes SSH, kernel overhead and other traffic on that NIC.

Separate component evidence on a sealed hosted runner may prove the real v2 launcher,
SO_PEERCRED and Textual path with synthetic SQLite. It is not a substitute for this
guest's independently enrolled units, GF3 health, or real-host commissioning.
