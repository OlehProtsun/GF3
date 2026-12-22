"""Read only the native Compose parser's normalization of one synthetic stdin document.
Do not read installed Compose configurations, open an engine, create bind sources, or run services.
"""
import json
import os
import re
import subprocess
from pathlib import Path
import qualification as q

MAP={f'/etc/gfctl-v2-managed-hooks/startup/enrolled-{n}':f'/run/gfctl/enrolled-{n}' for n in ('generation','volume')}
SOCKET='/nonexistent/gfctl-existing-v1-lab-no-engine.sock'

def sample():return {'services':{'gf3-app':{'image':'gf3-fixture:offline-only','network_mode':'none','volumes':[
    {'type':'volume','source':'gf3-data','target':'/data'},*[{'type':'bind','source':src,'target':dst,'read_only':True,'bind':{'create_host_path':False}} for src,dst in MAP.items()]]}},
    'volumes':{'gf3-data':{'external':True,'name':'gf3-data'}}}

def summarize(version,raw):
    q.need(q.match(r'v?[0-9]{1,3}(?:\.[0-9]{1,4}){1,3}(?:[-+][A-Za-z0-9_.-]{1,28})?',version) and len(raw)<=16384,'unknown-native-compose-version-or-shape')
    doc=json.loads(raw);v=doc['services']['gf3-app']['volumes'];q.need(type(v) is list and len(v)==3 and doc['services']['gf3-app']['image']=='gf3-fixture:offline-only','foreign-synthetic-compose-output')
    output={};base=False
    for d in v:
        q.need(type(d) is dict,'nonobject-compose-mount')
        if d.get('type')=='volume':
            q.need(not base and d.get('source')=='gf3-data' and d.get('target')=='/data','different-synthetic-GF3-data-volume');base=True;continue
        src=d.get('source');q.need(d.get('type')=='bind' and src in MAP and src not in output and d.get('target')==MAP[src] and d.get('read_only') is True,'different-native-parse-bind')
        b=d.get('bind');val=b.get('create_host_path') if type(b) is dict else None
        if 'bind' not in d:shape='bind-omitted'
        elif b=={}:shape='bind-empty'
        elif b=={'create_host_path':False} and val is False:shape='explicit-false'
        elif b=={'create_host_path':True} and val is True:shape='unsafe-explicit-true'
        else:shape='unsupported-options'
        output[src]={'type':'bind','source':src,'target':MAP[src],'read_only':True,'normalization':shape}
    q.need(base and set(output)==set(MAP),'missing-control-binds')
    return {'kind':'LAB_NATIVE_DAEMONLESS_COMPOSE_NORMALIZATION/1','status':'observed','version':version,
       'binds':[output[k] for k in sorted(output)],'release_qualified':False,'service_or_host_files_created':False}

def run():
    q.guest()  # native guest, marked KVM, no external path or mutable source.
    q.need(not os.path.lexists(SOCKET),'synthetic-daemonless-socket-must-not-exist')
    env={**q.ENV,'DOCKER_HOST':'unix://'+SOCKET,'DOCKER_CONFIG':'/nonexistent','COMPOSE_DISABLE_ENV_FILE':'1'}
    def invoke(args,input=None):
        return subprocess.run(['/usr/bin/docker','compose',*args],input=input,stdin=subprocess.DEVNULL if input is None else None,
           capture_output=True,env=env,cwd='/',timeout=10,check=False)
    try:
        v=invoke(['version','--short']);q.need(v.returncode==0 and 0<len(v.stdout)<96,'compose-version-unavailable')
        r=invoke(['--env-file','/dev/null','-p','gfctl-synthetic','-f','-','config','--format','json'],q.canon(sample()))
        q.need(r.returncode==0,'compose-parser-unavailable');return summarize(v.stdout.decode('ascii').strip(),r.stdout)
    except (OSError,ValueError,TypeError,KeyError,UnicodeError,subprocess.SubprocessError):
        # Not a pass for Deploy. No original configuration or stderr is exposed.
        return {'kind':'LAB_NATIVE_DAEMONLESS_COMPOSE_NORMALIZATION/1','status':'unavailable','version':None,'binds':[],
                'release_qualified':False,'service_or_host_files_created':False}
