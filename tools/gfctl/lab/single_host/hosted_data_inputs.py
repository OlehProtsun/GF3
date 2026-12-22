"""Runner-only download of two exact historical read-only test artifacts; no live host, registry or release."""
import hashlib
import json
import os
import shutil
import stat
import subprocess
import zipfile
from pathlib import Path
import qualification as q
from hosted_scope import require_hosted,HOSTED_REPO
import managed_target_fixtures as fx

def main():
    root=require_hosted();os.umask(0o077)
    q.need(os.environ.get('GH_TOKEN') and not (root/'gf3-r4-release-input').exists() and not (root/'gf3-clean-subjects').exists(),'missing-readonly-github-action-input')
    sizes=(fx.NATIVE,(17449959734,310362100,'2eea5f04c33aeac2d149f12b41a3fa8ed45b11e5117e6ec811beb0a00a8194c4'))
    expected=((50837936791,'bef0070c22598270747fba9e047da90a08d40b93'),(50832901780,'a6c305e15cda04aa574b07ea434327a6712d62a0'))
    out=root/'gf3-r4-release-input';out.mkdir(0o700);stock=root/'gf3-clean-subjects';stock.mkdir(0o700);baseline=stock/'baseline';baseline.mkdir(0o700)
    for (aid,size,sha),(rid,control),name in zip(sizes,expected,('native.zip','baseline.zip'),strict=True):
        base='repos/'+HOSTED_REPO+'/actions/artifacts/'+str(aid)
        args=['/usr/bin/gh','api'];environment={'PATH':'/usr/bin:/bin','HOME':str(root),'GH_TOKEN':os.environ['GH_TOKEN'],'GH_HOST':'github.com','GH_PROMPT_DISABLED':'1','LC_ALL':'C'}
        # Absolute path is image-specific on hosted runners, not guest/user provided.
        gh=shutil.which('gh');q.need(gh in ('/usr/bin/gh','/usr/local/bin/gh','/opt/gh/bin/gh'),'unknown-github-cli-location');args[0]=gh
        raw=subprocess.check_output([*args,base],stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=environment,timeout=40)
        q.need(0<len(raw)<16384,'no-bounded-historical-test-artifact');d=json.loads(raw);w=d['workflow_run']
        q.need(d['id']==aid and d['size_in_bytes']==size and d['expired'] is False and d['digest']=='sha256:'+sha and w['id']==rid and w['head_sha']==control,'expired-or-different-native-test-artifact')
        path=out/name;h=hashlib.sha256();n=0
        with path.open('xb') as f,subprocess.Popen([*args,base+'/zip'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL,env=environment) as p:
            try:
                while b:=p.stdout.read(1<<20):n+=len(b);q.need(n<=size,'oversize-historical-artifact');h.update(b);f.write(b)
            finally:
                if n>size:p.kill()
            q.need(p.wait(timeout=45)==0 and n==size and h.hexdigest()==sha,'changed-historical-artifact');f.flush();os.fsync(f.fileno())
    slot=fx.slot((out/'native.zip').read_bytes(),fx.REVS[1]);dst=baseline/'application.oci.tar'
    with zipfile.ZipFile(out/'baseline.zip') as z:
        q.need(len(z.namelist())==len(set(z.namelist())) and z.getinfo('application.oci.tar').file_size==slot.size,'invalid-stock-export-zip')
        with z.open('application.oci.tar') as rd,dst.open('xb') as wr:shutil.copyfileobj(rd,wr,1<<20)
    with dst.open('rb') as rd:fx.check_stream(rd,slot)
    print('Exact unexpired native evidence and one immutable baseline LAB OCI ready; no deployment permitted.')
if __name__=='__main__':
    try:main()
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,zipfile.BadZipFile,subprocess.SubprocessError):
        print('HOSTED_EXISTING_V1_DATA_INPUTS_BLOCKED');raise SystemExit(3)
