# Single-host [11] Deploy: operator console qualification

This is a dedicated **root operator** console, not an action on the
unprivileged production observer, not the LAB dashboard, and not a
commissioning or installation procedure. The stock v1 menu and live service
settings are not changed. The side-by-side client launcher is not widened by
this patch; until the separate enrolled launcher route is reviewed there is
no opt-in from the installed passive dashboard.

The candidate exact argument route is gfctl production deploy, from a
real root terminal on a separately enrolled host. There is no option,
host selector, custom path, ambient command, shell, sudo grant, or
arbitrary subprocess channel. It verifies independently pinned root-owned
stock tools and the existing owner ledger. If v1 currently owns control,
or a prior request is active/unresolved, [11] is disabled; it neither
starts a deployment nor performs ownership handoff. The separately signed
read-only production dashboard cannot become this operator console.

When an enrolled v2 owner selects [11], the stock root controller uses a
bounded public GitHub branch read without credentials or redirects to
resolve just the PROD2 tip. The status/observer and selector page don't
run a fetch. The stock CI reader requires the latest push-triggered CI
run for exactly that SHA, with all required jobs green for the same
attempt. Test/dispatch/other branch results aren't accepted. Review shows
the full SHA, run, attempt and request. Cancel is focused by default (Enter
or Escape cancels). After reading, Tab then Enter or choose **Continue to
stock confirmation**. That deliberate choice is tied to the exact immutable
plan shown in this dialog, not the current branch tip, a different request
or a user-entered SHA. It opens the native foreground stock confirmation;
the tool never feeds yes, changes stock checks or auto-merges/deploys.
An ordinary release needs no manually entered SHA. Database maintenance
still requires the stock explicit live-migration confirmation for that exact SHA.

The reviewed plan digest commits the CI run/attempt, SHA, host boot,
reviewed tools, current workload, request ID, ledger head and generation.
The root preparer reattests both the canonical candidate and CI under its
existing admission path and keeps its TTY confirmation and ordinary /
reviewed database-maintenance checks. If any earlier confirmation changes,
it refuses without replay. Success comes only from the verified durable
stock receipt; a 0 exit code or successful review by itself is not a
completed release. An unknown result keeps the exact request visible and
does not offer an automatic retry.

Component tests exercise real Textual UI navigation, keyboard/cancel and
post-effect state, together with the existing stock lock/journal and CI
gate tests. CI response and process I/O are controlled test fixtures, not a
production deployment. Installed single-host commissioning, explicit root
entry in a verified launcher, live host approval and a real isolated
production-shaped positive release qualification remain separate.
