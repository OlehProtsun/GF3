#!/usr/bin/env python3
"""Trusted default-branch issuer. No target-provided program runs in this process."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from inspect_oci import inspect_archive, MANIFEST

REPO, RID = 'OlehProtsun/GF3', 1086715477
CI, WID, BLOB = '.github/workflows/ci.yml', 306281689, 'c13b6ab5b3fbf1fcfd6f5b4cb53c60de19734bec'
WF = '.github/workflows/gfctl-release-publisher.yml'
BASELINE = '1a8d5da3f2a1e874bba2a8e59232fee01cec880f'  # Known qualified LAB input, NOT an assertion about the active site.
PREDICATE = 'https://github.com/OlehProtsun/GF3/attestations/single-host-release/v1'
CHECKS = {'Build and test', 'Playwright smoke', 'Docker image'}
JOBS = CHECKS | {'Backend tests', 'Frontend lint and unit tests', 'Host Guard tests', 'Browser frontend build and inventory', 'Browser API publish', 'Critical browser smoke', 'Synthetic release fixtures'} | {f'Browser regression ({p}-{i})' for p,n in [('chromium',2),('mobile-chrome',2),('webkit-laptop',4),('webkit-iphone-x',4)] for i in range(1,n+1)}


def need(condition, reason):
    if not condition: raise ValueError(reason)


def jload(raw):
    def pairs(xs):
        d = dict(xs); need(len(xs)==len(d),'repeated JSON key'); return d
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=lambda _: need(False,'nonfinite JSON value'))


def hex40(x): return isinstance(x,str) and re.fullmatch('[a-f0-9]{40}',x)
def number(x): return type(x) is int and 0 < x < 2**53

def natural(number_string):
    need(isinstance(number_string,str) and re.fullmatch(r'[1-9][0-9]{0,15}',number_string),'invalid numeric identity')
    n=int(number_string); need(number(n),'identity exceeds limit'); return n


def package(n):
    need(isinstance(n,str) and re.fullmatch(r'gf3-release(?:-[a-z0-9]+)*',n) and len(n)<=70,'set a dedicated private gf3-release package'); return n


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*unused): raise ValueError('unexpected API redirect')


class GitHub:
    def __init__(self): self.open=urllib.request.build_opener(NoRedirect()).open
    def __call__(self, path):
        need(path.startswith('/') and not path.startswith('//') and not any(c in path for c in '\r\n#'),'bad API path')
        req=urllib.request.Request('https://api.github.com'+path,headers={'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28','User-Agent':'GF3-release-publisher/1'})
        if token:=os.getenv('GH_TOKEN'):req.add_header('Authorization','Bearer '+token)
        with self.open(req,timeout=25) as r: data=r.read(8*1024*1024+1)
        need(len(data)<=8*1024*1024,'oversized API response');return jload(data)


def same_repo(r): return type(r) is dict and r.get('id')==RID and r.get('full_name')==REPO

def check_jobs(data,c):
    rows=data['jobs']; need(type(rows) is list and data['total_count']==len(rows)==len(JOBS)+1,'incomplete job set')
    names=set(); ids=set()
    for r in rows:
        name=r['name'];need(name not in names and number(r['id']) and r['id'] not in ids,'duplicate job')
        names.add(name); ids.add(r['id']);need(r['run_id']==c['run_id'] and r['run_attempt']==c['run_attempt'] and r['head_sha']==c['head_sha'] and r['status']=='completed','job identity/status mismatch')
        if name=='diagnostic':need(r['conclusion']=='skipped','unexpected diagnostic job');continue
        need(name in JOBS and r['conclusion']=='success' and r['runner_group_name']=='GitHub Actions' and r['labels']==['ubuntu-24.04'],'missing passing hosted job')
    need(names==JOBS|{'diagnostic'},'unexpected job inventory')


def validate_ci(api, sha, rid, attempt):
    need(hex40(sha) and number(rid) and number(attempt),'invalid candidate identity')
    def get(p):return api('/repos/'+REPO+p)
    repo=get('');need(same_repo(repo) and repo['default_branch']=='master' and repo['visibility']=='public','source identity or attestation visibility changed')
    b=get('/branches/PROD2'); sc=b['protection']['required_status_checks']; checks=sc['checks']
    need(b['name']=='PROD2' and b['protected'] is True and b['protection']['enabled'] is True and b['commit']['sha']==sha and sc['enforcement_level']=='everyone' and CHECKS <= {r['context'] for r in checks if r['app_id']==15368},'not current protected PROD2 with enrolled required checks')
    w=get(f'/actions/workflows/{WID}');need(w['id']==WID and w['name']=='CI' and w['path']==CI and w['state']=='active','unrecognized CI workflow')
    index=get(f'/actions/workflows/{WID}/runs?branch=PROD2&event=push&head_sha={sha}&per_page=2');need(index['total_count']==1 and [r['id'] for r in index['workflow_runs']]==[rid],'ambiguous canonical CI run')
    def validate(r):
        need(same_repo(r['repository']) and same_repo(r['head_repository']) and all(r[k]==v for k,v in {'id':rid,'run_attempt':attempt,'workflow_id':WID,'path':CI,'event':'push','head_branch':'PROD2','head_sha':sha,'status':'completed','conclusion':'success'}.items()),'not latest successful exact canonical push CI attempt')
    validate(get(f'/actions/runs/{rid}'));validate(get(f'/actions/runs/{rid}/attempts/{attempt}'))
    file=get(f'/contents/{CI}?ref={sha}');need(file['type']=='file' and file['path']==CI and file['sha']==BLOB,'CI source changed; review and enroll a new policy')
    c={'workflow_id':WID,'path':CI,'blob_sha':BLOB,'run_id':rid,'run_attempt':attempt,'event':'push','head_sha':sha}
    check_jobs(get(f'/actions/runs/{rid}/attempts/{attempt}/jobs?per_page=100'),c)
    g=get(f'/git/commits/{sha}');tree=g['tree']['sha'];before=g['parents'][0]['sha'];need(g['sha']==sha and hex40(tree) and hex40(before),'cannot establish candidate tree/first parent')
    return {'source':{'repository':REPO,'repository_id':RID,'ref':'refs/heads/PROD2','sha':sha,'tree':tree},'ci':c,'first_parent':before}


def context(api,env,event):
    need(env['GITHUB_REPOSITORY']==REPO and env['GITHUB_REPOSITORY_ID']==str(RID) and env['GITHUB_EVENT_NAME']=='workflow_run' and env['GITHUB_REF']=='refs/heads/master' and event['action']=='completed' and same_repo(event['repository']),'not a trusted default-branch workflow_run')
    master=env['GITHUB_SHA'];need(hex40(master) and master==env['GITHUB_WORKFLOW_SHA']==env['ENROLLED_SHA'] and env['GITHUB_WORKFLOW_REF']==REPO+'/'+WF+'@refs/heads/master','publisher commit/workflow not enrolled')
    b=api('/repos/'+REPO+'/branches/master');need(b['name']=='master' and b['protected'] is True and b['commit']['sha']==master,'publisher ref unprotected or advanced')
    e=event['workflow_run'];need(same_repo(e['repository']) and same_repo(e['head_repository']) and e['workflow_id']==WID and e['status']=='completed' and e['conclusion']=='success' and e['event']=='push' and e['head_branch']=='PROD2','not a qualifying source event')
    p=validate_ci(api,e['head_sha'],e['id'],e['run_attempt']);p['publisher']={'workflow':WF,'sha':master,'run_id':natural(env['GITHUB_RUN_ID']),'run_attempt':natural(env['GITHUB_RUN_ATTEMPT'])}
    return p


def ensure_private(api,n):
    n=package(n);p=api('/users/OlehProtsun/packages/container/'+n)
    need(number(p.get('id')) and p['name']==n and p['package_type']=='container' and p['visibility']=='private' and p['owner']['login']=='OlehProtsun' and same_repo(p['repository']),'existing GHCR package is not private and bound to this repo')
    return 'ghcr.io/olehprotsun/'+n


def digest(raw):return hashlib.sha256(raw).hexdigest()

def image_row(archive,sha,name):
    capture={};r=inspect_archive(archive,sha,metadata_out=capture); cfg=jload(capture['installed-oci-config.json']); man=jload(capture['installed-oci-manifest.json'])
    need(man['mediaType']==MANIFEST and 0<r['verified_unpacked_bytes']<=12<<30 and len(cfg['rootfs']['diff_ids'])<=256,'unsupported runtime OCI')
    return {'name':name,'platform':'linux/amd64','manifest_digest':r['platform_digest'],'config_digest':r['config_digest'],'unpacked_bytes':r['verified_unpacked_bytes'],'rootfs_sha256':digest(json.dumps(cfg['rootfs']['diff_ids'],separators=(',',':'),ensure_ascii=True).encode('ascii'))}


def fence_digest(raw,expected):need('sha256:'+digest(raw)==expected,'registry changed the OCI platform manifest bytes')

def registry(mode, archive, pred, auth):
    o=pred['oci'];name=o['name'];d=o['manifest_digest'];tag=f"sha-{pred['source']['sha']}-run-{pred['ci']['run_id']}-a{pred['ci']['run_attempt']}"
    def inspect(ref):return subprocess.run(['skopeo','inspect','--raw','--authfile',str(auth),'docker://'+name+ref],capture_output=True,timeout=90,check=False)
    def require(ref):
        s=inspect(ref);need(s.returncode==0,'registry manifest unavailable');fence_digest(s.stdout,d)
    tagread=inspect(':'+tag)
    if tagread.returncode==0:fence_digest(tagread.stdout,d) # never intentionally replace another target
    else:need(b'manifest unknown' in tagread.stderr.lower() or b'manifest_unknown' in tagread.stderr.lower(),'cannot distinguish absent tag from registry denial')
    if mode=='stage':source='oci-archive:'+str(archive);target='@'+d
    else:require('@'+d);source='docker://'+name+'@'+d;target=':'+tag
    if mode=='discover' and tagread.returncode==0:return
    subprocess.run(['skopeo','copy','--preserve-digests','--authfile',str(auth),source,'docker://'+name+target],check=True,timeout=1000);require(target)


def main():
    a=argparse.ArgumentParser(description=__doc__);a.add_argument('mode',choices=['preflight','prepare','stage','discover','observe-ci']);a.add_argument('--archive',type=Path);a.add_argument('--predicate',type=Path);a.add_argument('--auth',type=Path);a.add_argument('--source');a.add_argument('--run',type=int);a.add_argument('--attempt',type=int);args=a.parse_args();api=GitHub()
    if args.mode=='observe-ci':print(json.dumps(validate_ci(api,args.source,args.run,args.attempt),sort_keys=True));return
    env=os.environ;e=jload(Path(env['GITHUB_EVENT_PATH']).read_bytes());p=context(api,env,e);name='ghcr.io/olehprotsun/'+package(env['RELEASE_PACKAGE'])
    if args.mode=='preflight':
        with open(env['GITHUB_OUTPUT'],'a',encoding='ascii') as f:f.write(f"sha={p['source']['sha']}\nbaseline={BASELINE}\ntree={p['source']['tree']}\n")
        return
    name=ensure_private(api,env['RELEASE_PACKAGE']); p.pop('first_parent');p={'schema':1,**p}
    if args.mode=='prepare':
        p['oci']=image_row(args.archive,p['source']['sha'],name)
        need(p['oci']['manifest_digest']==env['TESTED_MANIFEST'] and p['oci']['config_digest']==env['TESTED_CONFIG'],'qualified bytes differ from decrypted archive')
        with args.predicate.open('x') as out:json.dump(p,out,sort_keys=True,separators=(',',':'))
        with open(env['GITHUB_OUTPUT'],'a',encoding='ascii') as f:f.write(f"digest={p['oci']['manifest_digest']}\nname={name}\n")
    else:
        saved=jload(args.predicate.read_bytes());need(({k:v for k,v in saved.items() if k!='oci'}==p) and saved['oci']['name']==name and saved['oci']['manifest_digest']==env['TESTED_MANIFEST'],'predicate no longer current');registry(args.mode,args.archive,saved,args.auth)

if __name__=='__main__':
    try:main()
    except (OSError,ValueError,TypeError,KeyError,IndexError,subprocess.SubprocessError) as err:
        sys.exit(f'Publisher refused: {err}')
