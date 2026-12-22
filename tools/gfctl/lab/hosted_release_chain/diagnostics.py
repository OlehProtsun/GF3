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
chain=Path(__file__).resolve().parent
prog=(src/'kvm_release_observe.py').read_text()
prog=replace(prog,'"PRIVATE_GF_HTTP"', '''"PRIVATE_"+{"/api/health":"HEALTH","/api/auth/login":"LOGIN","/api/auth/manager-mode":"MODE","/api/communications":"WRITE"}[path]+":"+str(res.status)''')
prog=replace(prog,'def main(boot,vm,release,mode):',(chain/'proxy_health_guest.py').read_text().rstrip()+'\n\n'+'def main(boot,vm,release,mode):')
prog=replace(prog,'*,status_only=False):','*,health_response=False,timeout=12):')
prog=replace(prog,'18443,timeout=12,context=ctx)','18443,timeout=timeout,context=ctx)')
prog=replace(prog,'b=res.read(2<<20)','b=res.read(8193 if health_response else 2<<20)')
prog=replace(prog,'if status_only:return res.status','if health_response:return res.status,b')
prog=replace(prog,'''    need(json.loads(call("GET","/api/health"))=={"status":"ok","canConnect":True},"PRIVATE_GF_HEALTH")
    pin="gfctl-installed-release-"+c["run"][:16];guard=Path("/var/lib/gfctl-lab-data")/c["run"]/"one-release-write.json"''',
'''    pin="gfctl-installed-release-"+c["run"][:16];guard=Path("/var/lib/gfctl-lab-data")/c["run"]/"one-release-write.json"
    def health(timeout):
        return call("GET","/api/health",health_response=True,timeout=timeout)
    def writer_state():
        try:
            return "SAME" if sh([*docker,"ps","--no-trunc","--quiet"]).decode().split()==cid else "OTHER"
        except (OSError,ValueError,subprocess.SubprocessError):
            return "UNKNOWN"
    def health_refused(stage,status,owner=None):
        # Only bounded, typed independent readback. Never a URL, response body, row ID, key or journal.
        owner,marker=owner if owner is not None else writer_state(),"UNKNOWN"
        try:
            with contextlib.closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True,timeout=1.0)) as sql:
                sql.execute("PRAGMA query_only=ON")
                hits=sql.execute("SELECT 1 FROM communication_message WHERE title=? LIMIT 2",(pin,)).fetchall()
                marker=("ABSENT","PRESENT","MULTIPLE")[len(hits)]
        except (OSError,sqlite3.Error):
            pass
        need(False,"HEALTH_"+stage+"_OWNER_"+owner+"_MARKER_"+marker+":"+str(status))
    # Do not retry the independent initial health assertion or accept an unsolicited 503.
    status,healthy=health_sample(lambda:health(12.0))
    if not healthy:health_refused("PRE_WRITE" if mode=="one-write" else "READ",status)''')
prog=replace(prog,'''        def reload_health(contents,status):
            with conf.open("r+b") as output:
                output.write(contents);output.truncate();output.flush();os.fsync(output.fileno())
            sh(["/usr/bin/systemctl","kill","--kill-whom=main","--signal=HUP","gfctl-lab-nginx.service"])
            end=time.monotonic()+10
            while time.monotonic()<end:
                if call("GET","/api/health",status_only=True)==status:return
                time.sleep(.1)
            need(False,"FAULT_RESPONSE")
        try:
            reload_health(primary.replace(route,b"        location = /api/health { return 503; }\\n"+route),503)
            need(sh([*docker,"ps","--no-trunc","--quiet"]).decode().split()==cid,"WRITER_CHANGED_ON_FAULT")
        finally:
            reload_health(primary,200)
        need(conf.read_bytes()==primary and json.loads(call("GET","/api/health"))=={"status":"ok","canConnect":True},
             "PROXY_RECOVERY")''',
'''        def reload_health(contents,expected,stage):
            try:
                with conf.open("r+b") as output:
                    output.write(contents);output.truncate();output.flush();os.fsync(output.fileno())
                sh(["/usr/bin/systemctl","kill","--kill-whom=main","--signal=HUP","gfctl-lab-nginx.service"])
            except (OSError,subprocess.SubprocessError):
                health_refused(stage,0)
            ready,status=stable_health(health,expected)
            if not ready:health_refused(stage,status)
            owner=writer_state()
            if owner!="SAME":health_refused(stage,status,owner)
        try:
            reload_health(primary.replace(route,b"        location = /api/health { return 503; }\\n"+route),503,"INJECTED")
        finally:
            reload_health(primary,200,"RESTORED")
        try:
            restored=conf.read_bytes()==primary
        except OSError:
            restored=False
        if not restored:health_refused("RESTORED",200)''')
driver=(src/'kvm_release_exercise.py').read_text()
driver=replace(driver,'str(Path(__file__).resolve().parent)',repr(str(src)))
driver=replace(driver,'prog=q.m.cmd("git","show",tool+":tools/gfctl/lab/kvm_release_observe.py")','prog='+repr(prog.encode()))
driver=replace(driver,'        p=plan(which,old,new,pending)','        started=time.monotonic()\n        p=plan(which,old,new,pending)')
driver=replace(driver,'checkpoint({"entry":"real-ssh-textual"','checkpoint({"plan_to_terminal_s":round(time.monotonic()-started,3),"entry":"real-ssh-textual"')
driver=replace(driver,'''        return json.loads(q.ssh(proof,s,"gfctl-lab","sudo -n /usr/bin/python3 -IB - "+boot+" "+uuid+" "+rev+" "+mode,stdin=prog,timeout=120))''',
'''        try:
            return json.loads(q.ssh(proof,s,"gfctl-lab","sudo -n /usr/bin/python3 -IB - "+boot+" "+uuid+" "+rev+" "+mode,stdin=prog,timeout=120))
        except ValueError as failure:
            # q.ssh exports only its fixed bounded guest sentinel, never raw stderr.
            match=re.fullmatch(r"gfctl-lab fixed lab request failed [(]rc=1[)]: GFCTL_ENROLL_HEALTH_(READ|PRE_WRITE|INJECTED|RESTORED)_OWNER_(SAME|OTHER|UNKNOWN)_MARKER_(ABSENT|PRESENT|MULTIPLE|UNKNOWN):([0-9]{1,3})",str(failure))
            if match:
                stage,owner,marker,raw=match.groups();status=int(raw)
                if status==0 or 100<=status<=599:
                    q.m.put(root/"health-refusal.json",q.m.raw({"format":"gfctl-native-health-refusal/1","stage":stage.lower(),
                            "http_status":status or None,"writer":owner.lower(),"business_marker":marker.lower()}))
            raise''')
# Private per-VM journal paths, policy text, keys, command lines and credentials are never exported.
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
