"""SSH keyboard only; re-open each committed effect from a second SSH connection and independently compare live identities."""
import time
import qualification as q,hosted_managed_release_inputs as src
import hosted_pty_boundary as boundary

TERMINAL_PHASES=('await-lease','send-11','await-release-review','send-modal-confirm','await-reviewed-request',
                 'send-deploy-confirmation','await-migration-review','send-migration-confirmation',
                 'await-engine-return','send-return-enter','await-finished-menu','send-quit','await-clean-exit')
WAIT_REASONS=('deadline','child-exit','pty-eio','pty-io','pty-eof')
STAGE_PHASES=('await-stage-lease','send-stage-confirmation','await-stage-sealed','await-stage-clean-exit')
TRACE_KIND='LAB_EXISTING_V1_DIAGNOSTIC_ONLY_RELEASE_PROGRESS/1'

def _terminal_failure(phase,fault,elapsed):
    q.need(phase in TERMINAL_PHASES or phase in STAGE_PHASES,'unknown-LAB-release-terminal-phase')
    report=getattr(fault,'terminal_wait',None)
    if not (type(report) is dict and q.shape(report,'kind reason elapsed_ms exit_code')
            and report['kind']=='LAB_PTY_WAIT_FAILURE/1' and report['reason'] in WAIT_REASONS
            and type(report['elapsed_ms']) is int and 0<=report['elapsed_ms']<=2_000_000
            and (report['exit_code'] is None or type(report['exit_code']) is int and -255<=report['exit_code']<=255)):
        report=None
    queue=None
    prefix='lab-owner-terminal-'
    code=str(fault)
    if type(fault) is ValueError and code.startswith(prefix):
        try:queue=boundary.checked_queue_detail(getattr(fault,'queue_observation',None),code[len(prefix):])
        except Exception:pass
    return {'phase':phase,'elapsed_ms':min(2_000_000,max(0,int(elapsed*1000))),
            'wait':report,'queue':queue,'terminal_completed':False,'contains_raw_output':False}

def _validate_deploy_receipt(proof,rid,fr,to,from_n):
    q.need(proof['kind']=='LAB_INSTALLED_V2_TEST_DEPLOY/1' and proof['request']==rid and proof['from']==fr and proof['to']==to and
           (proof['before_count'],proof['after_count'])==(from_n,92) and len(proof['pending'])==92-from_n and
           all(proof[k] is True for k in ('source_legacy_ref_untouched','health_and_db','two_actual_private_rehearsals','two_visible_readonly_inodes_checked')) and q.match(q.H64,proof['real_fenced_point']) and proof['nginx_and_guard_unchanged'] is True,
           'missing-complete-actual-Deploy-EF-backup-and-service-witness')
    return proof

def _lab_read_only_flags(doc):
    return (type(doc) is dict and doc.get('same_host_lab_only') is True and
            all(doc.get(k) is False for k in ('production_authorized','canonical_ci_authorized','release_effect_authorized')))

def _completion_diagnostic(diagnostic,second,rid,fr,to,from_n):
    # The original failed PTY is still failed. Only a genuinely observed, same
    # request completed phase permits ONE independent read of its durable receipt.
    result={'state':'not-queried','request':rid,'receipt_sha256':None,'terminal_completed':False,
            'admission_authorized':False,'contains_raw_output':False}
    phases=diagnostic.get('phases') if type(diagnostic) is dict else None
    if not (_lab_read_only_flags(diagnostic) and diagnostic.get('kind')==TRACE_KIND and diagnostic.get('request')==rid
            and diagnostic.get('admission_authorized') is False and diagnostic.get('deployed') is False
            and diagnostic.get('runner_failure') is None and diagnostic.get('refusal') is None
            and type(phases) is list and 2<=len(phases)<=32
            and all(type(p) is dict and q.shape(p,'phase snapshot') for p in phases)
            and [p['phase'] for p in phases].count('completed')==1
            and [p['phase'] for p in phases[-2:]]==['after-activate-target','completed']):
        return result
    result['state']='receipt-unconfirmed'
    try:
        proof=_validate_deploy_receipt(second('release-readback',rid),rid,fr,to,from_n)
        final=proof['final_observed']
        q.need(_lab_read_only_flags(proof) and type(final) is dict and final.get('https_db_ok') is True
               and all(k in final and v in proof and final[k]==proof[v] for k,v in (
                   ('release','to'),('app_image','to_image'),('db_inode','db_inode'),('volume','volume'),
                   ('app','writer'),('schema','schema'))),'unverified-LAB-durable-deploy-receipt')
        result['receipt_sha256']=q.sha(q.canon(proof))
        result['state']='durable-receipt-observed'
    except Exception:
        pass  # Unknown effect is never a negative proof, nor a request to repeat.
    return result

def _stage_intent_diagnostic(second,rid,boot):
    result={'kind':'LAB_SOURCE_STAGE_INTENT_OBSERVATION/1','request':rid,'boot_sha256':q.local_binding('boot',boot),
            'intent_state':'unknown','intent_sha256':None,'terminal_consumed':None,'terminal_completed':False,
            'admission_authorized':False,'contains_raw_output':False,**{
                'same_host_lab_only':True,'production_authorized':False,'canonical_ci_authorized':False,'release_effect_authorized':False}}
    try:
        row=second('stage-diagnostic',rid)
        q.need(q.shape(row,' '.join(result)) and _lab_read_only_flags(row) and row['kind']==result['kind']
               and row['request']==rid and row['boot_sha256']==result['boot_sha256']
               and row['terminal_completed'] is row['admission_authorized'] is row['contains_raw_output'] is False
               and type(row['terminal_consumed']) is bool
               and (row['intent_state']=='observed-bound' and row['terminal_consumed'] is True and q.match(q.H64,row['intent_sha256'])
                    or row['intent_state']=='absent-currently' and row['intent_sha256'] is None
                    or row['intent_state']=='directory-without-intent' and row['terminal_consumed'] is True and row['intent_sha256'] is None),
               'unbound-read-only-LAB-stage-intent')
        return row
    except Exception:return result  # Never infer no effect from an unavailable readback.

def exercise(arm,current,d,Pty,argv,checkpoint,refresh,ask,advance):
    def session(role):
        rid=arm(role);return rid,Pty(argv(current,d))
    def second(verb,rid):
        refresh();return ask(verb,rid.encode('ascii'))
    stage,pt=session('v2-stage-release-inputs');stage_started=time.monotonic();phase='await-stage-lease'
    try:
        with pt as t:
            t.wait('LAB_V2_TERMINAL_LEASE_HELD','Введіть STAGE');phase='send-stage-confirmation';t.send(b'STAGE\n');phase='await-stage-sealed';t.wait('LAB_V2_INPUTS_SEALED',limit=475);phase='await-stage-clean-exit';t.ok()
    except Exception as fault:
        elapsed=time.monotonic()-stage_started
        terminal=_terminal_failure(phase,fault,elapsed)
        try:intent=_stage_intent_diagnostic(second,stage,current['boot_id'])
        except Exception:intent={'state':'unknown','terminal_completed':False,'admission_authorized':False}
        try:checkpoint('v2-stage-release-inputs-refused',request=stage,terminal=terminal,intent=intent)
        except Exception:pass
        raise
    staged=second('stage-readback',stage)
    q.need(staged['new_noncreating_compose_proved'] is staged['old_protected_diff_refused'] is staged['no_PROD2_ref_changed'] is True
           and [i[0] for i in staged['images']]==[src.TWO,src.COMPAT],'actual-genuinely-admitted-targets-required')
    checkpoint('immutable-LAB-release-inputs',evidence=staged)
    deployments=[]
    for role,fr,to,from_n in [('v2-deploy-ef92',src.R3,src.TWO,90),('v2-deploy-compatible',src.TWO,src.COMPAT,92)]:
        rid,pt=session(role);started=time.monotonic();phase='await-lease'
        try:
            with pt as t:
                t.wait('LAB_V2_TERMINAL_LEASE_HELD','Власник керування','gfctl v2')
                phase='send-11';t.send(b'11');phase='await-release-review';t.wait('Лабораторний Deploy',to,'Продовжити LAB')
                phase='send-modal-confirm';t.send(b'\t\r');phase='await-reviewed-request';t.wait('LAB_V2_DEPLOY_REVIEW '+rid+' '+to,'Підтвердити лише LAB Deploy')
                phase='send-deploy-confirmation';t.send(b'y\n')
                if from_n==90:
                    phase='await-migration-review';t.wait('введіть MIGRATE');phase='send-migration-confirmation';t.send(('MIGRATE '+to+'\n').encode())
                phase='await-engine-return';t.wait('LAB_V2_DEPLOY_ENTER_TO_CLOSE',limit=1280);phase='send-return-enter';t.send(b'\n')
                phase='await-finished-menu';t.wait('LAB_V2_DEPLOY_FINISHED');phase='send-quit';t.send(b'q');phase='await-clean-exit';t.ok()
        except Exception as terminal_fault:
            # Read-only diagnoses only: never retry a release, consume a new action grant, nor emit raw PTY data.
            try:diagnostic=second('release-diagnostic',rid)
            except Exception as fault:
                text=str(fault)
                reason=(text if text in {'bounded-native-managed-guest-result-required','untrusted-guest-managed-scope','noncanonical-lab-authority'}
                        else text if q.match(r'lab-owner-guest-[a-z-]{2,28}-[0-9]{1,4}',text) else 'readback-or-independent-admission-unavailable')
                diagnostic={'available':False,'reason_class':reason,'admission_authorized':False}
            terminal=_terminal_failure(phase,terminal_fault,time.monotonic()-started)
            durable=_completion_diagnostic(diagnostic,second,rid,fr,to,from_n)
            try:checkpoint(role+'-refused',diagnostic=diagnostic,terminal=terminal,durable=durable)
            except Exception:pass  # Never replace the original refused terminal with a receipt-write error.
            raise
        proof=_validate_deploy_receipt(second('release-readback',rid),rid,fr,to,from_n)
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
