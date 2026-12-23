"""SSH keyboard only; re-open each committed effect from a second SSH connection and independently compare live identities."""
import time
import qualification as q,hosted_managed_release_inputs as src

def exercise(arm,current,d,Pty,argv,checkpoint,refresh,ask,advance):
    def session(role):
        rid=arm(role);return rid,Pty(argv(current,d))
    def second(verb,rid):
        refresh();return ask(verb,rid.encode('ascii'))
    stage,pt=session('v2-stage-release-inputs')
    with pt as t:
        t.wait('LAB_V2_TERMINAL_LEASE_HELD','Введіть STAGE');t.send(b'STAGE\n');t.wait('LAB_V2_INPUTS_SEALED',limit=475);t.ok()
    staged=second('stage-readback',stage)
    q.need(staged['new_noncreating_compose_proved'] is staged['old_protected_diff_refused'] is staged['no_PROD2_ref_changed'] is True
           and [i[0] for i in staged['images']]==[src.TWO,src.COMPAT],'actual-genuinely-admitted-targets-required')
    checkpoint('immutable-LAB-release-inputs',evidence=staged)
    deployments=[]
    for role,fr,to,from_n in [('v2-deploy-ef92',src.R3,src.TWO,90),('v2-deploy-compatible',src.TWO,src.COMPAT,92)]:
        rid,pt=session(role);started=time.monotonic()
        try:
            with pt as t:
                t.wait('LAB_V2_TERMINAL_LEASE_HELD','Власник керування','gfctl v2')
                t.send(b'11');t.wait('Лабораторний Deploy',to,'Продовжити LAB')
                t.send(b'\t\r');t.wait('LAB_V2_DEPLOY_REVIEW '+rid+' '+to,'Підтвердити лише LAB Deploy')
                t.send(b'y\n')
                if from_n==90:
                    t.wait('введіть MIGRATE');t.send(('MIGRATE '+to+'\n').encode())
                t.wait('LAB_V2_DEPLOY_ENTER_TO_CLOSE',limit=1280);t.send(b'\n')
                t.wait('LAB_V2_DEPLOY_FINISHED');t.send(b'q');t.ok()
        except Exception:
            # One fresh independent read only: never retry a release, consume a new action grant, nor emit raw PTY data.
            try:diagnostic=second('release-diagnostic',rid)
            except Exception as fault:
                text=str(fault)
                reason=(text if text in {'bounded-native-managed-guest-result-required','untrusted-guest-managed-scope','noncanonical-lab-authority'}
                        else text if q.match(r'lab-owner-guest-[a-z-]{2,28}-[0-9]{1,4}',text) else 'readback-or-independent-admission-unavailable')
                diagnostic={'available':False,'reason_class':reason,'admission_authorized':False}
            checkpoint(role+'-refused',diagnostic=diagnostic)
            raise
        proof=second('release-readback',rid)
        q.need(proof['kind']=='LAB_INSTALLED_V2_TEST_DEPLOY/1' and proof['from']==fr and proof['to']==to and
               (proof['before_count'],proof['after_count'])==(from_n,92) and len(proof['pending'])==92-from_n and
               all(proof[k] is True for k in ('source_legacy_ref_untouched','health_and_db','two_actual_private_rehearsals','two_visible_readonly_inodes_checked')) and q.match(q.H64,proof['real_fenced_point']) and proof['nginx_and_guard_unchanged'] is True,
               'missing-complete-actual-Deploy-EF-backup-and-service-witness')
        advance(proof['final_observed'],to,changed_container=True,same_data=(from_n==92))
        checkpoint(role,proof=proof,elapsed_s=round(time.monotonic()-started,2));deployments.append(proof)
    rid,pt=session('v2-write-canary')
    milestone='awaiting-confirmation'
    try:
        with pt as t:
            t.wait('LAB_V2_TERMINAL_LEASE_HELD','Введіть MESSAGE')
            milestone='confirmation-may-have-been-sent'
            t.send(b'MESSAGE\n')
            t.wait('LAB_MESSAGE_READ_BACK',limit=70)
            milestone='terminal-readback'
            t.ok()
        canary=second('canary-readback',rid)
        q.need(canary['release_at_write']==src.COMPAT and canary['new_business_message'] is True and canary['gif_bytes']>0,
               'no-post-deploy-business-write')
    except Exception as fault:
        reason=str(fault)
        if not q.match(r'lab-owner-(?:guest|terminal)-canary-(?:login|mode|upload|list|gif)-[0-9]{1,3}-http-[0-9]{1,3}',reason):
            reason='canary-result-unconfirmed'
        checkpoint('v2-write-canary-refused',request=rid,milestone=milestone,reason=reason)
        raise
    refresh();after=ask('status')['workload'];advance(after,src.COMPAT,changed_container=False,new_media=True)
    checkpoint('real-GF3-API-write-after-deploy',data=canary)
    backup,pt=session('v2-backup')
    with pt as t:
        t.wait('LAB_V2_TERMINAL_LEASE_HELD','Власник керування','gfctl v2');t.send(b'b')
        t.wait('LAB_V2_BACKUP_REVIEW '+backup,'Введіть BACKUP');t.send(b'BACKUP\n')
        t.wait('LAB_V2_BACKUP_PUBLISHED_AND_REOPENED','LAB_V2_BACKUP_ENTER_TO_CLOSE',limit=69);t.send(b'\n')
        t.wait('LAB_V2_BACKUP_FINISHED');t.send(b'q');t.ok()
    copy=second('v2-backup-readback',backup)
    q.need(copy['release']==src.COMPAT and copy['receipt']['ef_count']==92 and copy['receipt']['request']==backup and
           copy['receipt']['media_count']==after['media_count'] and copy['receipt']['referenced_gifs']>=2 and copy['receipt']['sqlite_integrity_ok'] is True,
           'no-fresh-FULL-point-on-current-image-before-image-only-rollback')
    checkpoint('after-write-fresh-managed-copy',copy=copy)
    return deployments,canary,copy

def roll(arm,current,d,Pty,argv,checkpoint,refresh,ask,advance,canary):
    for role,verb in [('v2-refuse-incompatible','refused-readback'),('v2-rollback-compatible','rollback-readback')]:
        refresh();before=ask('status')['workload'];rid=arm(role)
        with Pty(argv(current,d)) as t:
            t.wait('LAB_V2_TERMINAL_LEASE_HELD','Власник керування','gfctl v2');t.send(b'x')
            if role=='v2-rollback-compatible':
                t.wait('LAB_V2_ROLLBACK_REVIEW',src.TWO,'Введіть ROLLBACK')
                t.send(('ROLLBACK '+src.TWO+'\n').encode())
            t.wait('LAB_V2_ROLLBACK_ENTER_TO_CLOSE',limit=235);t.send(b'\n')
            t.wait('LAB_V2_ROLLBACK_FINISHED');t.send(b'q');t.ok()
        refresh();receipt=ask(verb,rid.encode('ascii'))
        if role=='v2-refuse-incompatible':
            q.need(receipt['blocked'] is receipt['stock_git_policy_refused'] is True and receipt['target']==src.ONE and receipt['count']==92 and
                   ask('status')['workload']==before,'unsafe-rollback-must-refuse-without-writing')
            refused=receipt
        else:
            q.need(receipt['restored_database'] is False and receipt['old']==src.COMPAT and receipt['target']==src.TWO and
                   receipt['replayed_readback_only'] is True and receipt['db_inode']==before['db_inode'],'stock-image-only-rollback-not-confirmed')
            advance(receipt['final_observed'],src.TWO,changed_container=True,same_data=True)
        checkpoint(role,evidence=receipt)
    refresh();q.need(ask('canary-readback',canary['request'].encode())==canary,'post-deploy-GF3-communication-or-GIF-not-retained-on-return')
    return {'compatible':receipt,'incompatible':refused,'post_deploy_GIF_returned_by_GF3':True}
