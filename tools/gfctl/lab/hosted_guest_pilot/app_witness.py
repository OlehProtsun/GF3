"""Independent, fixed fresh-A only app lifecycle witness. Never replay a submission."""
import codecs,fcntl,hashlib,json,os,pty,re,select,struct,subprocess,termios,time
from pathlib import Path
import kvm_installed_qualification as q
def need(v,why):
    if not v:raise ValueError(why)

def drive(s,proof,action,label):
    import pyte
    need(proof['port']==54911 and proof['egress_denied'] and proof['accel']=='KVM' and proof['shared_mounts']==0,'wrong lab')
    key=q.skey(s/"operators"/"gfctl-operator");known=s/"fixed-known-hosts"
    need(known.read_bytes()==f'[127.0.0.1]:54911 {proof["host_key"]}\n'.encode() and known.resolve()==known,"unpinned release TTY host")
    rows,cols=68,218;master,slave=pty.openpty();fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack("HHHH",rows,cols,0,0))
    argv=["/usr/bin/ssh","-F","/dev/null","-tt","-o","ControlMaster=no","-o","ControlPath=none","-o","StrictHostKeyChecking=yes",
          "-o","IdentitiesOnly=yes","-o","IdentityAgent=none","-o","BatchMode=yes","-o","ProxyCommand=none","-o","ProxyJump=none","-o","ClearAllForwardings=yes",
          "-o","GlobalKnownHostsFile=/dev/null","-o","UserKnownHostsFile="+str(known),"-i",str(key),"-p","54911",
          "gfctl-operator@127.0.0.1","exec /usr/local/bin/gfctl-v2 dashboard"]
    child=subprocess.Popen(argv,stdin=slave,stdout=slave,stderr=slave,close_fds=True,start_new_session=True,
                           env={"PATH":"/usr/bin:/bin","HOME":"/nonexistent","TERM":"xterm-256color","LC_ALL":"C.UTF-8"})
    os.close(slave);screen=pyte.Screen(cols,rows);stream=pyte.Stream(screen);decoder=codecs.getincrementaldecoder("utf-8")(errors="replace")
    milestones=[]
    def output():return "\n".join(screen.display)
    def wait(fn,tag,duration=110):
        due=time.monotonic()+duration
        while time.monotonic()<due:
            if fn(output()):milestones.append(tag);return output()
            need(child.poll() is None,"app terminal closed at "+tag)
            if select.select([master],[],[],.3)[0]:
                data=os.read(master,65536);need(data,"stock terminal EOF at "+tag);stream.feed(decoder.decode(data))
        terms=("Review action","Installed LAB","Available / plan first","Service refused","No qualified","Stale","Denied",
               "request finishes","unavailable","Apply to lab","Exact confirmation","app-stop","app-start","app-restart","gf3-app","healthy")
        raise ValueError("app screen did not show "+tag+" facts="+str({t:output().count(t) for t in terms}))
    def click(text):
        found=[(y+1,l.index(text)+max(1,len(text)//2)) for y,l in enumerate(screen.display) if text in l]
        need(len(found)==1,"one exact stationary UI target required")
        y,x=found[0];os.write(master,f"\x1b[<0;{x};{y}M\x1b[<0;{x};{y}m".encode())

    try:
        wait(lambda o:"Server management" in o and "LAB SERVICE" in o,"actual-installed-dashboard")
        click("Server management")
        # The sidebar and button paint before the first asynchronous capabilities reply.
        wait(lambda o:"server capabilities" in o and "Review action" in o and
             any(0<=line.find(label)<70 and "Available / plan first" in line for line in screen.display),"server-page")
        # The highlighted first item is repeated in the inspector. Click only its table cell.
        (y,x),=[(y+1,l.index(label)+2) for y,l in enumerate(screen.display) if 0<=l.find(label)<70 and "Available / plan first" in l]
        os.write(master,f"\x1b[<0;{x};{y}M\x1b[<0;{x};{y}m".encode())
        review=wait(lambda o:"Exact confirmation: LAB lab-a/gf3-app " in o and action in o and "Apply to lab" in o,"review-"+action)
        phrase=re.search(r"Exact confirmation: (LAB lab-a/gf3-app [a-f0-9]{32})(?![a-f0-9])",review)
        need(phrase,"confirmation missing")
        value=phrase[1]
        click("Type the exact confirmation shown above");os.write(master,value.encode("ascii"))
        wait(lambda o:o.count(value)>=2,"visible-explicit-confirmation")
        marker=s/("tui-"+action+"-claimed.json")
        need(not marker.exists(),"ambiguous submission")
        q.m.put(marker,q.m.raw({"boot_id":proof["boot_id"],"plan":value.split()[-1]}))
        click("Apply to lab")
        done=wait(lambda o:re.search(r"Installed job / [a-f0-9]{32}",o) is not None,"one-installed-durable-job",60)
        op=re.search(r"Installed job / ([a-f0-9]{32})",done)[1]
        return dict(operation_id=op,plan=value.split()[-1],clicks=1,action=action,review_sha256=hashlib.sha256(review.encode()).hexdigest(),milestones=milestones)
    finally:
        if child.poll() is None:
            # Close only this terminal; an accepted coordinator operation is never cancelled or replayed.
            child.terminate()
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:child.kill();child.wait(timeout=5)
        os.close(master)

PROBE="""
import sys,json,ssl,http.client,subprocess
from pathlib import Path
boot,vm,cid=sys.argv[1:]
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip()==boot
assert Path('/sys/class/dmi/id/product_uuid').read_text().strip().lower()==vm and not Path('/opt/gf').exists()
row,=json.loads(subprocess.check_output(['/usr/bin/docker','inspect','--type=container',cid],timeout=10))
assert row['Id']==cid
def health(tls):
    c=(http.client.HTTPSConnection('127.0.0.1',18443,timeout=10,context=ssl.create_default_context(cafile='/etc/gfctl-v2/lab-tls.crt'))
       if tls else http.client.HTTPConnection('172.30.246.2',8080,timeout=4))
    try:
        c.request('GET','/api/health',headers={'Host':'localhost','Connection':'close'})
        r=c.getresponse()
        if r.status==200:
            obj=json.loads(r.read(4097))
            assert obj['status']=='ok' and obj['canConnect'] is True
        return r.status
    except (TimeoutError,ConnectionRefusedError,ConnectionResetError):
        if tls:raise
        return 0
    except OSError as e:
        if tls or e.errno!=113:raise
        return 0
    finally:c.close()
print(json.dumps(dict(running=row['State']['Running'],started=row['State']['StartedAt'],private=health(False),tls=health(True))))
"""
def witness(d,s,proof,rev,admin):
    c=json.loads((d/'bootstrap-terminal.json').read_bytes())
    cid=c["container_id"];boot=proof["boot_id"];vm=proof["vm_uuid"]
    need(c['host_id']=='lab-a' and c['status']=='installed' and re.fullmatch('[a-f0-9]{64}',cid)
         and all(re.fullmatch('[0-9a-f-]{36}',v) for v in (boot,vm)),'bad app witness binding')
    def read(active):
        z=admin('sudo -n /usr/bin/python3 -IB - '+boot+' '+vm+' '+cid,45,False,stdin=PROBE.encode())
        need(z.returncode==0,'independent Docker/health probe failed')
        r=json.loads(z.stdout)
        need(r['running'] is active and ((r['private']==r['tls']==200) if active else
             (r['private']==0 and r['tls'] in (502,503,504))),'unexpected health')
        return r
    rows=[];before=read(True);started=before['started']
    for action,label in (('app-stop','Stop GF'),('app-start','Start GF'),('app-restart','Restart GF')):
        print("GF3_APP_REVIEW",action,flush=True)
        row=drive(s,proof,action,label)
        op=row["operation_id"]
        until=time.monotonic()+145
        while True:
            status=json.loads(q.ssh(proof,s,'gfctl-operator','/usr/local/bin/gfctl-v2 --json ops show '+op+'; r=$?; test $r = 0 || test $r = 7',timeout=30))
            need(status['operation_id']==op,'wrong durable ID')
            if status.get('terminal'):break
            need(time.monotonic()<until,'no app terminal')
            time.sleep(2)
        need(status['state']=='SUCCEEDED' and status['event']['boot_id']==boot,'failed or unbound application job')
        live=read(action!='app-stop')
        need((live['started']==started)==(action=='app-stop'),'wrong container incarnation')
        started=live['started']
        rows.append(dict(**row,terminal=status['state'],observed=live))
        print("GF3_APP_OBSERVED",action,op,live,flush=True)
    need(len({r['operation_id'] for r in rows})==3,'reused ID')
    (d/'app-ssh.json').write_text(json.dumps(dict(tool_sha=rev,boot_id=boot,vm_uuid=vm,container_id=cid,before=before,rows=rows),indent=2))
