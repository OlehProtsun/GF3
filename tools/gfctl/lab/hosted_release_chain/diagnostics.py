"""Add bounded route/status diagnostics to the administrative witness only. No live product edits."""
from pathlib import Path
import os

assert os.environ['RUNNER_ENVIRONMENT']=='github-hosted' and os.environ['GF3_FIVE_RELEASES']=='1'
src=Path('product/tools/gfctl/lab').resolve()
pilot=Path('tools/gfctl/lab/hosted_guest_pilot')
def replace(text,old,new):
    assert text.count(old)==1
    return text.replace(old,new)
def publish(dest,program):
    compile(program,str(dest),'exec')
    with dest.open('x') as out:out.write(program)
prog=(src/'kvm_release_observe.py').read_text()
prog=replace(prog,'"PRIVATE_GF_HTTP"', '''"PRIVATE_"+{"/api/health":"HEALTH","/api/auth/login":"LOGIN","/api/auth/manager-mode":"MODE","/api/communications":"WRITE"}[path]+":"+str(res.status)''')
driver=(src/'kvm_release_exercise.py').read_text()
driver=replace(driver,'str(Path(__file__).resolve().parent)',repr(str(src)))
driver=replace(driver,'prog=q.m.cmd("git","show",tool+":tools/gfctl/lab/kvm_release_observe.py")','prog='+repr(prog.encode()))
driver=replace(driver,'        p=plan(which,old,new,pending)','        started=time.monotonic()\n        p=plan(which,old,new,pending)')
driver=replace(driver,'checkpoint({"entry":"real-ssh-textual"','checkpoint({"plan_to_terminal_s":round(time.monotonic()-started,3),"entry":"real-ssh-textual"')
# Private per-VM journal paths, policy text, keys, command lines and credentials are never exported.
chain=Path(__file__).resolve().parent
probe=(chain/'peer_witness.py').read_bytes()
guest=b'PEER_PROBE='+repr(probe).encode('ascii')+b'\n'+(chain/'refused_release_witness.py').read_bytes()
compile(guest,'external_guest_readback','exec')
driver=replace(driver,'    receipts=[]',"""    def refused_release(rc,last,op):
        states={'SUCCEEDED','RUNNING','QUEUED','ACCEPTED','FAILED_NO_EFFECT','RECOVERY_REQUIRED','RECONCILED','BLOCKED'}
        state=last.get('state')
        result={'format':'r4-unresolved-readback/1','rc':rc,'state':state if state in states else None,'operation':op,'tool_sha':tool,'boot':boot,'no_replay':True}
        try:
            body=q.ssh(proof,s,'gfctl-lab','sudo -n /usr/bin/python3 -IB - '+uuid+' '+boot+' '+run+' '+op,
                       stdin="""+repr(guest)+""",timeout=170)
            need(len(body)<=49152,'oversized scoped readback')
            result['guest']=json.loads(body)
        except Exception:
            result['guest_readback_unavailable']=True
        q.m.put(root/'unresolved.json',q.m.raw(result))
    receipts=[]""")
driver=replace(driver,'rc,last=client(["ops","show",look]);need(rc in (0,7) and last.get("state")!="RECOVERY_REQUIRED","unresolved real release, no replay")',
'''rc,last=client(["ops","show",look])
            if rc not in (0,7) or last.get("state")=="RECOVERY_REQUIRED":refused_release(rc,last,look)
            need(rc in (0,7) and last.get("state")!="RECOVERY_REQUIRED","unresolved real release, no replay")''')

publish(pilot/'diagnostic_exercise.py',driver)
ctl=(pilot/'controller.py').read_text()
publish(pilot/'diagnose_five.py',replace(ctl,"tools/'kvm_release_exercise.py'","H/'diagnostic_exercise.py'"))
