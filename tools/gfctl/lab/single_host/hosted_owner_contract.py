"""Non-production owner authority, bound to one observed QMP guest and exact operation."""
import qualification as q

SCOPE = 'existing-v1-disposable-owner-transfer/1'
KIND = 'gfctl-existing-v1-lab-owner-approval/1'
PRODUCT = q.SOURCE
PORT = 54911
ADDRESS = '192.0.2.15/24'
SWITCHES = {'activate-v2', 'return-v1'}
TTY = {'v1-menu', 'v1-backup', 'v2-menu', 'v2-backup', 'v2-restore-trial','v2-stage-release-inputs','v2-deploy-ef92','v2-deploy-compatible',
       'v2-rollback-compatible','v2-refuse-incompatible','v2-write-canary','v2-storage-stage','v2-storage-clean',
       'v2-lifecycle-restart','v2-lifecycle-pair'}
OPERATIONS = {'prepare-readonly-view', 'publish', 'plan', 'apply', 'arm-terminal', 'reconcile-no-command', 'test-stale-lease'}
DENIAL = {'production_authorized': False, 'canonical_ci_authorized': False,
          'release_effect_authorized': False, 'same_host_lab_only': True}
GRANT_FIELDS = ('kind scope product test_issuer_only issued expires verb action request approval reviewed_issued '
                'witness_sha256 machine_sha256 boot_sha256 vm_uuid console_sha256 programs_sha256 '
                'basis_sha256 stale_boot stale_generation ' + ' '.join(DENIAL))
CONTROL_SHA = '54b6035f24bb6021f87b1744b53110f154514e07d43fbcd23446cda5ef2d3df1'


def console(hostkey_sha, boot_uid):
    return {'port': PORT, 'ipv4_cidr': ADDRESS, 'host_key_sha256': hostkey_sha, 'kernel_boot': boot_uid}


def shape(g):
    q.need(q.shape(g, GRANT_FIELDS) and g['kind'] == KIND and g['scope'] == SCOPE and g['product'] == PRODUCT
           and g['test_issuer_only'] is True and all(g[k] is v for k, v in DENIAL.items())
           and q.match(q.H32, g['request']) and g['request'] != '0'*32
           and type(g['issued']) is type(g['expires']) is int
           and type(g['verb']) is str and g['verb'] in OPERATIONS
           and all(q.match(q.H64, g[k]) for k in ('witness_sha256','machine_sha256','boot_sha256','console_sha256',
                                                'programs_sha256','basis_sha256'))
           and q.match(q.UUID, g['vm_uuid']), 'unbound-lab-owner-approval')
    mode, verb = g['action'], g['verb']
    q.need((verb in {'plan', 'apply'} and type(mode) is str and mode in SWITCHES)
           or (verb == 'arm-terminal' and type(mode) is str and mode in TTY)
           or (verb in {'enroll-existing-data','prepare-readonly-view','publish', 'reconcile-no-command', 'test-stale-lease'} and mode is None),
           'no-unreviewed-owner-verb')
    q.need((verb == 'apply' and q.match(q.H64, g['approval']) and type(g['reviewed_issued']) is int
            and 0 < g['reviewed_issued'] <= g['issued'])
           or (verb != 'apply' and g['reviewed_issued'] is g['approval'] is None),
           'no-exact-native-switch-approval')
    q.need((verb == 'test-stale-lease' and q.match(q.UUID, g['stale_boot']) and
            type(g['stale_generation']) is int and 0 <= g['stale_generation'] <= 4096)
           or (verb != 'test-stale-lease' and g['stale_generation'] is g['stale_boot'] is None),
           'old-lease-data-not-scoped')
    return g


def bound(raw, guest_sig, console_sig, key, *, where, witness, passive, passive_keys, facts, now):
    q.need(len(passive_keys) == 2 and len({q.pub_id(v) for v in (*passive_keys, key)}) == 3,
           'owner-signing-role-must-be-separate')
    g = shape(q.verify(raw, guest_sig, key))
    q.need(q.verify(raw, console_sig, passive_keys[0]) == g, 'no-positive-managed-console-confirmation')
    q.need(witness['kind'] == 'gfctl-v1-qualification-hypervisor/1' and witness['scope'] == q.SCOPE
           and witness['source_sha'] == PRODUCT and witness['bundle_sha256'] == q.BUNDLE
           and witness['test_issuer_only'] is True and witness['production_authorized'] is False
           and witness['kvm'] is witness['restricted_network'] is True
           and type(witness['default_routes']) is type(witness['shared_mounts']) is int
           and witness['default_routes'] == witness['shared_mounts'] == 0
           and all(witness.get(k) == v for k,v in where.items())
           and all(g[k] == where[k] for k in ('machine_sha256','boot_sha256','vm_uuid'))
           and passive['verb'] == 'facts' and passive['kind'] == 'gfctl-v1-qualification-approval/1'
           and passive['scope'] == q.SCOPE and passive['test_issuer_only'] is True
           and passive['production_authorized'] is passive['writer_authorized'] is passive['activation_authorized'] is False
           and g['witness_sha256'] == passive['witness_sha256'] == q.sha(q.canon(witness)),
           'owner-approval-not-bound-to-current-isolated-qmp-guest')
    c = facts['console']
    q.need(c == console(witness['serial_host_key_sha256'], c['kernel_boot'])
           and where['boot_sha256'] == q.local_binding('boot',c['kernel_boot'])
           and g['console_sha256'] == q.sha(q.canon(c)) and g['programs_sha256'] == facts['programs_sha256']
           and g['basis_sha256'] == q.sha(q.canon(facts)), 'owner-basis-boot-ip-code-or-ledger-drift')
    q.need(type(now) is int and max(witness['issued'], passive['issued']) <= g['issued'] <= now < g['expires']
           <= min(witness['expires'], passive['expires'], g['issued']+90), 'stale-isolated-owner-approval')
    return g
