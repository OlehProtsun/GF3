"""Host half of the two independently armed installed [S] operations. Only the single controlled KVM/SSH terminal."""
import os
from pathlib import Path
import qualification as q
import hosted_managed_storage as storage
from hosted_scope import require_owner_hosted


def media(a,state,checked,save):
    base=require_owner_hosted();folder=a.tree/'qualification';private=folder/'owner-inputs'
    q.need(a.tree==base/'gf3-r4-v1-qualification-kvm/second-media' and state==a.tree.parent/'test-authority' and
           private.is_dir() and not private.is_symlink(),'not-disposable-owner-test-media')
    key=state/'managed-storage-test'
    q.need(not os.path.lexists(key) and not os.path.lexists(private/'storage.pem'),'reuse-of-storage-test-key-refused')
    checked('/usr/bin/openssl','genpkey','-algorithm','ED25519','-out',key)
    raw=checked('/usr/bin/openssl','pkey','-in',key,'-pubout')
    other=[private/'owner.pem',folder/'keys/hypervisor.pem',folder/'keys/operator.pem']
    # Any additional enrolled role on the disposable media must also be distinct.
    other.extend(p for p in (folder/'keys/managed-release.pem',folder/'managed-fixtures/data-rehearsal.pem',
                             folder/'managed-fixtures/target.pem') if p.is_file())
    q.need(q.pub_id(raw) not in [q.pub_id(k.read_bytes()) for k in other],'storage-role-must-differ-from-other-LAB-roles')
    save(private/'storage.pem',raw)
    save(folder/'hosted_managed_storage.py',(Path(__file__).parent/'hosted_managed_storage.py').read_bytes())


def exercise(arm,current,d,Pty,terminal_argv,checkpoint,refresh,ask):
    def open_session(action):
        rid=arm(action)
        return rid,Pty(terminal_argv(current,d))
    def enter(s):
        s.wait('LAB_V2_TERMINAL_LEASE_HELD','Власник керування','gfctl v2')
        s.send(b's')
    def close(s):
        s.wait('LAB_V2_STORAGE_ENTER_TO_CLOSE');s.send(b'\n')
        s.wait('LAB_V2_STORAGE_FINISHED');s.send(b'q');s.ok(timeout=30)
    stage,session=open_session(storage.ACTIONS[0])
    with session as s:
        enter(s);s.wait('Дія або Enter для виходу:');s.send(b'V\n')
        s.wait('Захищені дані','Введіть STAGE');s.send(b'STAGE\n')
        s.wait('LAB_V2_STORAGE_STAGE_READY',limit=55);close(s)
    refresh();before=ask('storage-readback')
    q.need(before['kind']==storage.SCOPE and before['phase']=='staged' and before['owner']=='v2' and before['request']==stage and
           q.match('gfart-'+q.H32,before['stale']) and q.match(q.H64,before['stage']) and before['allocated_bytes']>=8<<20,
           'no-fresh-actual-LAB-cache-on-this-disk')
    checkpoint('v2-storage-one-real-expired-cache-staged',staged_digest=before['stage'],allocated_bytes=before['allocated_bytes'])
    rid,session=open_session(storage.ACTIONS[1])
    with session as s:
        enter(s);s.wait('Дія або Enter для виходу:');s.send(b'C\n')
        s.wait('одного кандидата (Enter скасовує)',before['stale']);s.send(before['stale'].encode('ascii')+b'\n')
        s.wait('цей кеш; Enter скасовує:');s.send(b'CLEAN\n')
        s.wait('Видалено один кеш.',limit=60);close(s)
    refresh();out=ask('storage-readback')
    q.need(out['kind']==storage.SCOPE and out['phase']=='complete' and out['owner']=='v2' and
           out['terminal_request']==rid and out['stage']==before['stage'] and out['object']==before['stale'] and
           out['allocated_bytes']==before['allocated_bytes'] and out['receipt_free_bytes_delta']>=8<<20 and
           out['independent_statvfs_delta']>=8<<20 and out['protected_unchanged'] is out['real_v1_source'] is True and
           (out['current_release'],out['prior_release'])==storage.RELEASES and out['stock_media_count']>0 and
           out['durable_v2_backup_count']>0 and out['protected_restore_count']>0 and out['production_authorized'] is False,
           'single-host-managed-physical-storage-witness-failed')
    checkpoint('v2-storage-installed-SSH-confirmed-one-inode',receipt=out)
    return out
