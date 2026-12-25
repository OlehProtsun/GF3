"""Three real [11] keys: accepted first entry plus two independently published ordinary candidates."""
import errno, fcntl, os, pty, re, select, socket, struct, subprocess as sp, sys, termios, time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import native as n
def run(*a,timeout=600):
    sp.run([sys.executable,"-I","-S","-B",str(n.HERE/"entry.py"),*map(str,a)],check=True,timeout=timeout)
def finish_menu(process, collect, send, fresh, request, timeout=25):
    """Use only the real resumed screen: a successful child exit is not a stock ledger readback."""
    n.need(isinstance(request,str) and re.fullmatch(r"[a-f0-9]{32}",request),"invalid completed request")
    wanted=('Штатний контролер підтвердив завершення деплою.'.encode(),('Запит: '+request).encode(),b"[11] Deploy PROD2")
    until=time.monotonic()+timeout
    while process.poll() is None and time.monotonic()<until:
        rendered=re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]",b"",fresh())
        if all(token in rendered for token in wanted):break
        collect(.15)
    else:raise ValueError("no fresh matching stock completion, request and menu")
    send(b"q")
    # Textual can block writing its final repaint if the PTY master is not read while waiting.
    until=time.monotonic()+timeout
    while process.poll() is None and time.monotonic()<until:collect(.15)
    n.need(process.poll()==0,"resumed console did not exit cleanly")
def ui():
    revision=n.subject()["revision"];slot=n.phase();master,slave=pty.openpty()
    fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack("HHHH",42,132,0,0))
    p=sp.Popen([sys.executable,"-I","-S","-B",str(n.HERE/"entry.py"),"menu"],stdin=slave,stdout=slave,stderr=slave,
               env={**os.environ,"TERM":"xterm-256color","LC_ALL":"C.UTF-8","COLUMNS":"132","LINES":"42"},close_fds=True)
    os.close(slave);out=bytearray();start=time.monotonic();mark=[0]
    def collect(seconds):
        if select.select([master],[],[],seconds)[0]:
            try:
                block=os.read(master,65536)
                if block:out.extend(block)
            except OSError as e:
                if e.errno!=errno.EIO:raise
        n.need(len(out)<20<<20,"unexpectedly unbounded TUI output")
    def take(token,stage,deadline):
        token=token.encode()
        while time.monotonic()<deadline:
            # Remove cosmetic escape sequences but never create requests or fabricate input in the TUI.
            plain=re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]",b"",out[mark[0]:])
            if token in plain:mark[0]=len(out);return
            if p.poll() is not None:break
            collect(.25)
            if any(x.get("stage")=="terminal-return" and x.get("role")==slot and x.get("exit_code") for x in n.events()):break
        n.append("pty-stage-timeout",slot=slot,stage_name=stage,elapsed=int(time.monotonic()-start))
        raise ValueError("PTY did not observe "+stage)
    def send(data):n.need(os.write(master,data)==len(data),"short PTY input")
    try:
        take("[11] Deploy PROD2","installed menu",start+60);send(b"1");time.sleep(.12);send(b"1")
        take(revision,"exact reviewed SHA",time.monotonic()+70);send(b"\t");time.sleep(.2);send(b"\r")
        take("Deploy PROD2 "+revision+"? [y/N] ","native exact SHA prompt",time.monotonic()+180);send(b"y\n")
        deadline=time.monotonic()+850
        while time.monotonic()<deadline and p.poll() is None:
            collect(.35)
            returns=[s for s in n.events() if s["stage"]=="terminal-return" and s["role"]==slot]
            if returns:
                n.need(len(returns)==1 and returns[0]["exit_code"]==0,"native terminal refused")
                finish_menu(p,collect,send,lambda:out[mark[0]:],returns[0]["request"])
                n.append("pty-completed",slot=slot,request=returns[0]["request"],keys="11, review, native confirmation",
                         stock_completed_request_visible=True,resumed_menu_visible=True,quit_keys=1,exit_code=p.returncode,
                         elapsed_seconds=round(time.monotonic()-start,1));return
        raise ValueError("no finished [11] receipt")
    except BaseException:
        # Never retry, dump terminal/environment, change a real grant, or present the child rc as success.
        tail=[]
        for row in re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]",b"",out).decode("utf-8","replace").splitlines():
            if row.startswith(("GF3 release:","GF3 deployment preparation:","Scoped rehearsal refused:")):
                tail.append(re.sub(r"[^A-Za-z0-9 _/;.,:()\[\]-]","?",row)[:240])
        n.append("pty-stopped",slot=slot,gf3_diagnostics=tail[-3:],elapsed=round(time.monotonic()-start,1))
        if p.poll() is None:p.terminate()
        raise
    finally:os.close(master)
def main():
    n.runtime_source()
    paths=sys.argv[1:];n.need(len(paths)==4,"need pinned subjects, tool, product, PYZ");run("init",*paths);run("stock-negative")
    work,tool=map(lambda p:str(Path(p).resolve(strict=True)),paths[:2])
    n.write(n.R/"daily-paths.json",{"kind":"isolated-daily-workspace/1","work":work,"tool":tool})
    ui();run("check-v2");run("next",timeout=1200);ui();run("check-next")
    run("next2",timeout=1200);ui();run("check-next2");run("daily-mismatch")
    steps=n.events();verbs=[(s["role"],s["verb"]) for s in steps if s["stage"]=="native-child-enter"]
    n.need(verbs==[(slot,verb) for slot,action in (("v2","maintenance-deploy"),("next","deploy"),("next2","deploy")) for verb in ("preflight",action)],
           "unexpected [11] native authority route")
    n.append("terminal",result="LAB_DAILY_QUALIFIED",never_current_prod_approval=True,first_once=True,two_ordinary=True,
        frozen_checkpoint="65ce1ad6c5b8ead42ca1fd8e53b3329f2e110d5f",
        scope="actual isolated artifact import and automatic disposable role proofs only; no canonical PROD2 positive")
    print("First entry, two automatic ordinary [11] paths, exact retained-image mismatch refusal. LAB mechanics only.")
if __name__=="__main__":main()
