"""Independently signed readback of an already committed GF3 managed-hook set; never activates it."""
import argparse
import os
from pathlib import Path
import stat
import subprocess
import time

import drain
import stage as s

COMMITTED=s.WORK/'committed'
REVIEW=Path('/etc/gfctl/same-host-release-review.json')
LEDGER=s.STATE/'gfctl-same-host-control.json'
MAINTENANCE=s.STATE/'maintenance-active.json'
SCOPE='gf3-committed-managed-hooks-postboot-readback-only'
KINDS={'publication':'gf3-same-host-committed-hook-proof/1',
       'postboot':'gf3-same-host-independent-postboot-proof/1',
       'challenge':'gf3-same-host-postboot-observation/1'}
LEGACY_DONE={'release-completed','no-live-intent','refused-before-live-intent'}


def private(p,cap):
    s.need(stat.S_IMODE(p.lstat().st_mode)==0o600,'untrusted-stock-review-or-ledger-mode')
    raw=s.read(p,cap)
    s.need(stat.S_IMODE(p.lstat().st_mode)==0o600,'untrusted-stock-review-or-ledger-mode')
    return raw


def typed_idle_v1(raw,review_digest):
    d=s.decode(raw)
    fixed={'kind':'gf3-same-host-control-v1','review':review_digest,'generation':0,'owner':'v1','active':None}
    s.need(set(d)==set(fixed)|{'requests'} and all(d[k]==v for k,v in fixed.items())
           and type(d['generation']) is int and type(d['requests']) is dict and len(d['requests'])<=4096,
           'stock-owner-not-unambiguous-initial-v1')
    for rid,row in d['requests'].items():
        s.need(s.pattern(s.HEX32,rid) and rid!='0'*32 and type(row) is dict
           and set(row)=={'action','target','generation','boot','issued','approval','status'}
           and row['action'] in {'legacy-prepare','legacy-engine'} and row['target'] is row['issued'] is row['approval'] is None
           and type(row['generation']) is int and row['generation']==0 and s.pattern(s.UUID,row['boot'])
           and row['status'] in LEGACY_DONE,'unresolved-legacy-operator-request')
    return {'owner':'v1','generation':0,'active':None,'completed_legacy_receipts':len(d['requests']),
            'ledger_sha256':s.sha(raw)}


def protected_signed(name,role,key):
    raw=s.read(COMMITTED/name,8192);sig=s.read(COMMITTED/(name+'.sig'),2048)
    s.verify(raw,sig,key,role)
    return raw,sig


def installed(manifest,host):
    s.need(not os.path.lexists(MAINTENANCE),'legacy-maintenance-is-unresolved')
    contents={}
    for role,path in s.LEGACY.items():
        raw=s.read(path,s.MAX_SOURCE)
        mode=stat.S_IMODE(path.lstat().st_mode);digest=s.sha(raw)
        s.need(not mode&0o7022,'untrusted-installed-hook-mode')
        if role in s.PAYLOAD or role in s.PRESERVED:
            row=(manifest['payload'] if role in s.PAYLOAD else manifest['must_preserve'])[role]
            s.need(digest==row['sha256'] and len(raw)==row['bytes'],'installed-managed-generation-differs')
        elif role=='menu':
            s.need(digest in s.MENU,'unrecognized-existing-v1-menu')
        contents[role]={'sha256':digest,'bytes':len(raw),'mode':mode}
    review_raw=private(REVIEW,8192);review=s.decode(review_raw)
    expect={'schema':1,'engine':'gf3-stock-same-host-release-v1','machine_sha256':host['machine_sha256'],
            'source':manifest['source_commit'],'sha256':{k:contents[k]['sha256'] for k in ('menu','prepare','engine','maintenance','control')}}
    s.need(review==expect and type(review['schema']) is int,'installed-review-does-not-bind-exact-generation')
    layout=s.sha(s.canonical({'kind':'gf3-installed-reviewed-hook-layout/1','files':contents}))
    owner=typed_idle_v1(private(LEDGER,s.MAX_SOURCE),s.sha(review_raw.removesuffix(b'\n')))
    return s.sha(review_raw),layout,owner


def keys():
    rows={role:s.read(s.TRUST/role,512) for role in ('publisher','publication','postboot')}
    s.need(len({s.pin(raw,role)[1] for role,raw in rows.items()})==3,'postboot-trust-roots-not-separated')
    return rows


def observe(request):
    s.need(os.geteuid()==0 and s.pattern(s.HEX32,request) and request!='0'*32,'exact-root-postboot-request-required')
    host=s.site_facts();trust=keys()
    source=protected_signed('manifest.json','publisher',trust['publisher'])
    pub=protected_signed('publication.json','publication',trust['publication'])
    m=s.material(source[0]);d=s.decode(pub[0])
    fixed={'kind':KINDS['publication'],'scope':SCOPE,'manifest_sha256':s.sha(source[0]),
           'firmware_sha256':host['firmware_sha256'],'writer_authorized':False,'service_start':False}
    s.need(set(d)==set(fixed)|{'publication'} and all(d[k]==v for k,v in fixed.items())
           and d['writer_authorized'] is False and d['service_start'] is False and type(d['publication']) is dict
           and d['publication'].get('source')==m['source_commit'],'wrong-exact-publication-binding')
    live=installed(m,host)
    rv,layout,owner=live
    boot=drain.cold_boundary(s.canonical(d['publication']),machine_sha256=host['machine_sha256'],
          installed_review_sha256=rv,installed_layout_sha256=layout,boot_sha256=host['boot_sha256'],
          owner=owner['owner'],idle=owner['active'] is None)
    s.need(s.site_facts()==host and installed(m,host)==live and keys()==trust and
           not os.path.lexists(MAINTENANCE),'postboot-stock-state-drifted')
    s.need(protected_signed('manifest.json','publisher',trust['publisher'])==source
           and protected_signed('publication.json','publication',trust['publication'])==pub,'postboot-publication-input-drift')
    return {'kind':KINDS['challenge'],'scope':SCOPE,'request':request,**host,'source':m['source_commit'],
            'published_receipt_sha256':s.sha(pub[0]),'published_boundary_sha256':boot['publication_sha256'],
            'manifest_sha256':s.sha(source[0]),'installed_review_sha256':rv,'installed_layout_sha256':layout,
            'publishing_boot_sha256':d['publication']['publishing_boot_sha256'],'owner_state':owner,
            'legacy_ingress_certified':False,'activation_authorized':False}


def check_signed(request,*,clock=time.time):
    initial=observe(request);trust=keys();h=protected_signed('postboot.json','postboot',trust['postboot'])
    doc=s.decode(h[0]);now=int(clock())
    fixed={'kind':KINDS['postboot'],'scope':SCOPE,'observation':initial,'activation_authorized':False}
    s.need(set(doc)==set(fixed)|{'issued','expires'}
          and all(s.canonical({'value':doc[k]})==s.canonical({'value':v}) for k,v in fixed.items())
          and type(doc['issued']) is type(doc['expires']) is int and 0<doc['issued']<=now<doc['expires']<=doc['issued']+120,
          'stale-or-mismatched-independent-postboot-proof')
    s.need(observe(request)==initial and keys()==trust and protected_signed('postboot.json','postboot',trust['postboot'])==h
           and now<=int(clock())<doc['expires'],'postboot-signed-readback-drifted')
    return {'result':'INDEPENDENT_POSTBOOT_READBACK_VERIFIED','observation':initial,'proof_sha256':s.sha(h[0]),
            'activation_authorized':False,'legacy_ingress_certified':False,
            'needs_existing_locks_and_separate_operation_approval':True}


def main():
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False);sub=parser.add_subparsers(dest='verb',required=True)
    for verb in ('challenge','verify-readback'):
        p=sub.add_parser(verb,allow_abbrev=False);p.add_argument('--request',required=True)
    a=parser.parse_args()
    try:
        r=observe(a.request) if a.verb=='challenge' else check_signed(a.request)
        print(s.canonical(r).decode('ascii'),end='');return 0
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,subprocess.SubprocessError) as fault:
        reason=str(fault) if isinstance(fault,s.Refused) and s.pattern(r'[a-z0-9-]{1,90}',str(fault)) else 'postboot-readback-unavailable'
        print(s.canonical({'result':'MANAGED_HOOK_POSTBOOT_REFUSED','reason':reason,'activation_authorized':False}).decode('ascii'),end='')
        return 3


if __name__=='__main__':raise SystemExit(main())
