"""Exercise the actual foreground Textual executable using SSH, a native PTY and its rendered screen.
The single Apply click is reachable only after the actual displayed from/to revisions, disk and digest match.
No Demo, run_test, direct submit, shortcut to the broker or automatic resubmission.
"""
import codecs,fcntl,hashlib,json,os,pty,re,select,struct,subprocess,termios,time
from pathlib import Path
import kvm_installed_qualification as q
def need(v,why):
    if not v:raise ValueError(why)
def drive(s,proof,old,new,volume,predicted,*,request_prefix):
    import pyte # official host-side VT consumer, never installed on the candidate
    need(request_prefix=="r4-first-additive" and new=="e65a767ad7c58d983484375073a958bd944f6a93" and
         old=="864b7e52e410a47165103f9fb4256c3a7e7787ee" and
         re.fullmatch("vol-[0-9a-f]{32}",volume) and proof.get("port")==54911 and
         predicted["component"]=="gf3-release" and predicted["action"]=="deploy" and predicted["release_eligible"] is False
         and predicted["from_release"]==old and predicted["release"]==new and predicted["volume_id"]==volume and
         predicted["qualification_lane"]=="isolated-qualification@1" and len(predicted["pending"])==1,"wrong physical UI release case")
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
    milestones=[];applied=False
    def output():return "\n".join(screen.display)
    def wait(fn,tag,duration=110):
        due=time.monotonic()+duration
        while time.monotonic()<due:
            if fn(output()):milestones.append(tag);return output()
            need(child.poll() is None,"stock release terminal closed at "+tag)
            if select.select([master],[],[],.3)[0]:
                data=os.read(master,65536);need(data,"stock terminal EOF at "+tag);stream.feed(decoder.decode(data))
        raise ValueError("stock release screen did not show "+tag)
    def click(text):
        found=[(y+1,l.index(text)+max(1,len(text)//2)) for y,l in enumerate(screen.display) if text in l]
        need(len(found)==1,"one exact stationary UI target required")
        y,x=found[0];os.write(master,f"\x1b[<0;{x};{y}M\x1b[<0;{x};{y}m".encode())
    try:
        wait(lambda o:"Deployments" in o and "LAB SERVICE" in o,"actual-installed-dashboard")
        click("Deployments")
        wait(lambda o:"Installed release controller" in o and "Deploy signed next" in o and "Review plan" in o,"release-page")
        click("Deploy signed next")
        review=wait(lambda o:"Exact confirmation: LAB lab-a/gf3-release " in o and old in o and new in o
                    and volume in o and predicted["schema_sha256"] in o and predicted["platform_digest"] in o and
                    predicted["pending"][0] in o and "Apply to lab" in o,"exact-one-migration-reviewed")
        phrase=re.search(r"Exact confirmation: (LAB lab-a/gf3-release [a-f0-9]{32})(?![a-f0-9])",review)
        need(phrase,"no exact typed target confirmation");value=phrase[1]
        # Never use the CLI confirmation from an independent plan. This exact phrase came from Textual itself.
        click("Type the exact confirmation shown above");os.write(master,value.encode("ascii"))
        wait(lambda o:o.count(value)>=2,"visible-explicit-confirmation")
        need(not (s/"tui-release-apply-started.json").exists(),"UI application may already have been submitted, do not replay")
        q.m.put(s/"tui-release-apply-started.json",q.m.raw({"from":old,"to":new,"plan":value.rsplit(" ",1)[-1],
                 "boot_id":proof["boot_id"],"phase":"apply-may-have-been-sent"}))
        click("Apply to lab");applied=True
        done=wait(lambda o:re.search(r"Installed job / [a-f0-9]{32}",o) is not None,"one-installed-durable-job",60)
        op=re.search(r"Installed job / ([a-f0-9]{32})",done)[1]
        return {"format":"gfctl-real-ssh-tui-release/1","operation_id":op,"from":old,"to":new,"plan_id":value.rsplit(" ",1)[-1],
                "applied_clicks":1,"milestones":milestones,"review_display_sha256":hashlib.sha256(review.encode()).hexdigest(),
                "ssh_account":"gfctl-operator","terminal":[cols,rows],"actual_reviewed_schema":predicted["schema_sha256"],"boot_id":proof["boot_id"]}
    finally:
        if child.poll() is None:
            # Close only this terminal; an accepted coordinator operation is never cancelled or replayed.
            child.terminate()
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:child.kill();child.wait(timeout=5)
        os.close(master)
