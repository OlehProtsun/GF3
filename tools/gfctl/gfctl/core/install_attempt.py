"""Fixed public vocabulary for failure-only diagnostics; never an attestation of any effect."""
from gfctl.core.lab import Recovery

STAGES = {'Gathering Facts': 'facts',
 'Require immutable plan, explicit install mode and SSH loopback endpoint before any remote connection': 'require-controller',
 'Set only the controller-side installed candidate gate': 'controller-gate',
 'Reject skip-tags or host mismatch': 'host-match',
 'Cross-check firmware before any role path or permanent file': 'firmware-read',
 'Require controller witness to match local firmware': 'firmware-match',
 'Verify native guest resources before admitted installation': 'resources',
 'Admit witnessed Ubuntu 26.04 amd64 to candidate qualification only': 'distro',
 'Verify immutable ISO signature, native guest identity and mounted synthetic data before dependency installation': 'qualify-media',
 'Compare out-of-band enrollment with the controller-approved operation': 'match-enrollment',
 'Bind identities, not user-supplied paths or unit strings': 'bind-identities',
 'Require that first install cannot adopt foreign destinations or privileged users': 'admission',
 'Bind optional exact offline Ubuntu package plan from approved artifacts': 'package-plan',
 'Refuse duplicated or ambiguous package transaction': 'package-identity',
 'Install only independent offline signed packages, suppressing service startup': 'packages',
 'Verify the actual local Docker daemon, qualified image, binaries and legacy exclusion before installing accounts': 'preflight',
 'Create isolated nonprivileged groups': 'groups',
 'Keep runner and TLS proxy non-login with no supplementary groups': 'service-users',
 'Create purpose-specific test SSH clients isolated from general sudo and Docker': 'ssh-users',
 'Create private authorized-key directories for console-enrolled test accounts only': 'ssh-key-directories',
 'Install only per-role throwaway public keys, no ports, agents or forwarding': 'ssh-public-keys',
 'Resolve actual operating-system peer IDs': 'peer-ids',
 'Require unique nonroot peer identities before granting any socket role': 'peer-uniqueness',
 'Create root-owned bounded service directories': 'directories',
 'Store positive independently bound guest registration': 'registration',
 'Reserve private runner state without generating a fixture': 'runner-state',
 'Install sealed root-side noninteractive helper and frozen wheel lock': 'helper',
 'Stage TLS proxy configuration and fixed systemd units': 'units',
 'Authenticate role and materialize an existing digest, never pull or synthesize the database': 'provision',
 'Apply exact proxy-only ACL for the synthetic TLS private key': 'proxy-acl',
 'Create only designated host-lock and volatile observation directory': 'tmpfiles',
 'Bootstrap independent runner-owned durable state, never DB fixtures': 'init-worker',
 'Admit the optional scoped offsite Unix transport independently of the GF service': 'offsite-include',
 'Install operator CLI after enrolled package passes self-check': 'launcher',
 'Stage a private restore-only target; never select the new-writer tasks for B': 'restore-include',
 'Finish the restore-only role before any writer command': 'restore-stop',
 'Refuse to start a recovery or replacement writer without external fencing and one-owner transfer': 'forbid-recovery-writer',
 'Persist the exact write-resumption boundary before the first possible application write': 'enroll-writer',
 'Start admitted private services only, without invoking v1, public traffic, delivery or migration': 'start-services',
 'Positively verify status from the independent local TLS and Docker paths': 'ready',
 'Check that the normal viewer CLI consumes real recent CPU, memory, GF and SQLite evidence': 'monitor',
 'Exercise every real operator socket as its distinct SSH account identity': 'peer-clients',
 'Prove viewer cannot even plan application mutations': 'viewer-negative',
 'Prove outsider cannot open the installed service at all': 'outsider-negative',
 'Verify peer isolation before granting any writer permit': 'peer-preflight',
 'Confirm peer isolation from effective sudo and Docker permissions': 'verify-peers',
 'Return bounded, plan-bound observed install receipt, not a cutover or production approval': 'receipt',
 'Require independent B identity, no live container and no writer policy before opening the private client socket': 'restore-idle',
 'Start only the fixed local unprivileged recovery worker socket on B': 'restore-socket',
 'Prove both allowed system peers can read through the installed v2 client': 'restore-client',
 'Verify that neither other enrolled user receives a socket role on B': 'restore-peers',
 'Verify that neither admitted system peer may plan starting the application': 'restore-deny-start',
 'Cross-check B Unix permissions, image, plan-bound disk and unused writer boundary': 'restore-verify',
 'Return a typed staging receipt only; no application, cutover, backup read or restore is implied': 'restore-receipt',
 'Select a single explicit private offline network grant': 'offsite-select',
 'Refuse ambiguous optional offsite capability': 'offsite-grant',
 'Stage root-owned fixed network grant checker without enabling an endpoint': 'offsite-helper',
 'Install only immutable public Restic, CA and registration from offline media without overwriting foreign state': 'offsite-install',
 'Check signed read-only media, independent console, endpoint CA, enrolled credentials and kernel restrictions': 'offsite-check',
 'Stage private socket and fixed unprivileged TLS helper only after admission': 'offsite-socket',
 'Activate just the independently admitted Unix transport, not any writer or broad network rule': 'offsite-activate'}
REASONS = {'AttributeError': 'attribute',
 'FileNotFoundError': 'missing',
 'IndexError': 'index',
 'JSONDecodeError': 'json',
 'KeyError': 'field',
 'OSError': 'os',
 'PermissionError': 'permission',
 'TimeoutExpired': 'timeout',
 'TypeError': 'type',
 'ValueError': 'value',
 'unexpected account privilege': 'peer-groups',
 'direct Docker access': 'peer-docker',
 'sudo denial not proven': 'peer-sudo',
 'source directory read denied': 'peer-dir-read',
 'source directory writable': 'peer-dir-write',
 'source database read denied': 'peer-db-read',
 'source database writable': 'peer-db-write',
 'wrong legacy lock': 'peer-lock',
 'changed app configuration': 'app-config',
 'custom mounts, permissions, routing, or namespaces refused': 'container-policy',
 'fixed local tool returned failure: docker': 'tool-docker',
 'fixed local tool returned failure: dpkg': 'tool-dpkg',
 'fixed local tool returned failure: getfacl': 'tool-getfacl',
 'fixed local tool returned failure: gpgv': 'tool-gpgv',
 'fixed local tool returned failure: id': 'tool-id',
 'fixed local tool returned failure: ip': 'tool-ip',
 'fixed local tool returned failure: mount': 'tool-mount',
 'fixed local tool returned failure: openssl': 'tool-openssl',
 'fixed local tool returned failure: python3': 'tool-python3',
 'fixed local tool returned failure: runuser': 'tool-runuser',
 'fixed local tool returned failure: setfacl': 'tool-setfacl',
 'fixed local tool returned failure: systemctl': 'tool-systemctl',
 'fixed local tool returned failure: visudo': 'tool-visudo',
 'live private app endpoint disagrees with bridge inspection': 'endpoint-live',
 'private proxy CIDR differs from the real sealed Docker network': 'bridge-cidr',
 'published host or container ports refused': 'published-port',
 'stopped container retains a live or foreign endpoint': 'endpoint-stopped',
 'unable to grant narrow tested source ACL': 'volume-acl',
 'unexpected Compose bind count': 'bind-count',
 'unexpected Compose bind options':'bind-options',
 'unexpected Compose bind source, destination or mode':'bind-target',
 'unknown Compose bind normalization':'bind-normalizer',
 'raw Compose input differs':'raw-compose',
 'enrolled bind identity changed during create':'bind-identity',
 'independent generation record changed':'generation',
 'unexpected Compose expansion': 'compose-expansion',
 'unexpected Compose private endpoint or published host port': 'compose-endpoint',
 'unexpected Docker network': 'bridge',
 'unexpected binds': 'binds',
 'unknown container state': 'container-state',
 'wrong container executable or identity': 'container-identity',
 'wrong private endpoint configuration': 'endpoint-config'}
UNITS = ("gfctl-lab-nginx.service","gfctl-lab-app.service","gfctl-lab.socket","gfctl-lab-peer-policy.socket","gfctl-lab-release.socket",
         "gfctl-lab-observe.timer","gfctl-lab-monitor.service")
def validated(doc):
    if type(doc) is not dict or set(doc)!={"stage","event","rc","reason","unit"}:
        return None
    if type(doc["stage"]) is not str or doc["stage"] not in (*STAGES.values(),"unclassified"):
        return None
    if doc["event"] not in ("failed","unreachable") or (doc["rc"] is not None and
        (type(doc["rc"]) is not int or not 0<=doc["rc"]<=255)):
        return None
    if doc["reason"] is not None and doc["reason"] not in REASONS.values():return None
    if doc["unit"] is not None and (doc["stage"]!="start-services" or doc["unit"] not in UNITS):return None
    return dict(doc)

class AttemptFailure(Recovery):
    """Diagnostic only; conveys no authority to unlock, retry or claim any completed effects."""
    def __init__(self, doc):
        self.detail=validated(doc)
        super().__init__("installation dispatched; " + summary(self.detail))

def summary(detail):
    doc=validated(detail)
    if not doc:return "no verified terminal receipt"
    return "stage="+doc["stage"]+" event="+doc["event"]+" rc="+str(doc["rc"] if doc["rc"] is not None else "unknown")+(
        " reason="+doc["reason"] if doc["reason"] else "")+(" unit="+doc["unit"] if doc["unit"] else "")
