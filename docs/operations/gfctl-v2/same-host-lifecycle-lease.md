# Same-host lifecycle lease: internal integration contract

The lifecycle follow-on is deliberately not exposed by the stock operator CLI,
TUI, installer, a remote API, or a sudo entry. It does not modify the exact
single_host_lifecycle.py adapter or the stock deploy engine behavior.

It reserves only app-start, app-stop and app-restart. The owner must be v2
and idle. Native plan SHA-256, exact action, request, boot, current workload,
review, controller generation and journal head are independently bound to
the outer confirmation. The native SHA uses the unchanged adapter's digest.
A stock deploy or rollback approval cannot be reused for a lifecycle request;
a lifecycle approval cannot call the stock release engine.

The future enrolled root broker owns both existing legacy lock descriptions
continuously from readback/admission through the Docker result and independent
terminal evidence. Its one-shot callback writes and fsyncs a live-intent
record before the exact native adapter can act. No callback primitive sends
commands. The adapter may then operate on the already-existing exact app
container only. A timeout, any uncertainty after live intent, or unexpected
post-effect state retains the active receipt and forbids retry, other
lifecycle effects, ownership change or an implicit restart. Exact replay
is historical readback, not a second invocation.

## Required independent provider (not implemented or inferred by this patch)

A future root broker must bind one fixed, independently reviewed provider
to the bridge. No CLI/request-provided path, proof blob, function name,
ambient environment variable, or caller-selected authority can substitute
for it. It must check a fresh separately signed workload receipt with
purpose gfctl-v2-qualified-same-host-release-workload/1 against the
same protected installed app and current independent readback. The placement
receipt, production-observe grant, LAB grant and D04 signer have different
purposes and are not lifecycle consent or workload proof.

The producer/verifier must obtain and compare all of the following while the
controller holds its legacy locks:

- Existing mounted instance, stock Git HEAD, active release manifest and
  image revision/ID agree. Preserve the boot, exact native container ID,
  the external proxy/bridge, the actual current mount and DB inodes, and
  the reviewed Guard configuration. Bind the typed native state and its
  canonical plan SHA-256 in the receipt. Stop/restart expect the same app
  running; start expects this same app stably exited, with no pending loss,
  replacement or second container.
- EF ordered migration history and a deterministic SQLite schema from the
  actual volume, through a bounded read-only current reader, match the
  independently qualified catalog for that exact app image. A connection
  health response, release label, historical backup or file inode alone
  cannot establish schema compatibility. Unknown, unsupported or discordant
  data is a blocker. Do not start an application to discover its schema.
- The current authorized process group is the only SQLite writer when
  running, or there is no writer when stopped. Prove this with the stock
  mounted-volume, other-container and host-process readback/rights as
  applicable. Container liveness alone does not establish a sole writer.
- Nginx retains the exact pinned identity, image and single reviewed bridge
  without an alternate ingress, and the known Guard contract is unchanged.
  Do not disable either to pass the check. When starting or restarting,
  the existing adapter additionally requires HTTPS/GF3/database health.
  Stable network, proxy, Guard, EF and schema evidence must also match after
  the effect. Each observed proof is bounded to 20 seconds and the original
  plan authorizes beginning the effect for only 90 seconds.

The bridge refuses when the provider is absent or evidence cannot meet the
contract. It also checks the actual app readback again before invoking the
native adapter and after its result. Stopped-state start support is separate:
the previous stock ownership-switch, return-to-v1 and deploy checks still
require an actually healthy incumbent. A deliberate stop does not grant
permission to return the stopped application to v1.

## Evidence

Tests use the byte-identical native adapter and real Linux flock and journal
I/O, with deliberately synthetic Docker/health/EF/writer/proxy observations.
They cover all three fixed actions, effects only after durable exact consent,
no cross-use of a deploy lease, a stopped-app start with no writer, post-effect
ambiguity, stale/missing/wrong-source/writer/schema proof, and no replay after
failure. They do not prove an installed, signed single-host native provider,
an actual Docker effect, production use, or a recovery of an ambiguous effect.
