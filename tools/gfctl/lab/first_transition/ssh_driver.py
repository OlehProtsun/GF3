"""Actual installed SSH-only [11], one explicit approval per local candidate."""
import errno, fcntl, os, pty, re, select, socket, struct, subprocess as sp, sys, termios, time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import native as n
import ssh_transport as transport
def run(*a,timeout=600):
    sp.run([sys.executable,"-I","-S","-B",str(n.HERE/"ssh_native.py"),*map(str,a)],check=True,timeout=timeout)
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
def ui(*,hold=False,reverse=False):
    revision=n.subject()["revision"];slot=n.phase();master,slave=pty.openpty()
    fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack("HHHH",42,132,0,0))
    p=sp.Popen(transport.client("menu"),stdin=slave,stdout=slave,stderr=slave,
               env={**os.environ,"TERM":"xterm-256color","LC_ALL":"C.UTF-8","COLUMNS":"132","LINES":"42"},close_fds=True)
    os.close(slave);out=bytearray();start=time.monotonic();started=time.time();events_since=len(n.events());mark=[0]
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
            if not hold and any(x.get("stage")=="ssh-hold" and x.get("slot")==slot and x.get("operation") in ("plan","apply","rollback-plan","rollback-apply") for x in n.events()[events_since:]):break
        n.append("pty-stage-timeout",slot=slot,stage_name=stage,elapsed=int(time.monotonic()-start))
        raise ValueError("PTY did not observe "+stage)
    def send(data):n.need(os.write(master,data)==len(data),"short PTY input")
    try:
        take("[11] Deploy PROD2","installed menu",start+60)
        if reverse:
            target=n.subject("v2")["revision"];send(b"x")
            take("ROLLBACK і повний цільовий SHA", "native prior-image restore drill and consent",time.monotonic()+560)
            # [X] is a distinct operator operation, not a second confirmation on [11].
            send(("ROLLBACK "+target+"\r").encode("ascii"))
            take("Rollback перевірено:", "verified stock rollback completed",time.monotonic()+400)
            send(b"\r")
            take("[11] Deploy PROD2","return from signed rollback",time.monotonic()+35);send(b"q")
            until=time.monotonic()+25
            while p.poll() is None and time.monotonic()<until:collect(.15)
            n.need(p.poll()==0,"rollback console did not exit")
            n.append("pty-rollback",source=revision,target=target,typed_stock_confirmation=True,actual_ssh_tui=True,elapsed_seconds=round(time.monotonic()-start,1));return
        send(b"1");time.sleep(.12);send(b"1")
        if hold:
            take("HOLD:", "fail-closed first admission",time.monotonic()+240)
            send(b"q")
            until=time.monotonic()+20
            while p.poll() is None and time.monotonic()<until:collect(.15)
            n.need(p.poll()==0,"HOLD menu did not exit")
            n.append("pty-pre-effect-hold",slot=slot,confirmations=0,keys="11, q");return
        take(revision,"current exact reviewed SHA",time.monotonic()+600)
        # One physical button activation. Do NOT send a native y/N, full SHA, or any further confirm.
        text=re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]",b"",out)
        if "Це єдине підтвердження".encode() not in text:take("Це єдине підтвердження","single SSH consent",time.monotonic()+10)
        if slot=="next2":
            import ssh_migration as migration
            # The operator sees both the one supported EF migration and exact SHA before authorizing it.
            seen=re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]",b"",out)
            if migration.MID.encode() not in seen:take(migration.MID,"current exact pending migration",time.monotonic()+15)
        n.append("pty-approved",slot=slot,one_confirm=True,external_profile_input=False,proposed_ef_count=int(slot=="next2"))
        send(b"\t");time.sleep(.2);send(b"\r")
        deadline=time.monotonic()+340
        while time.monotonic()<deadline and p.poll() is None:
            collect(.35)
            state=n.data(n.STATE/"control.json")
            rows=[(rid,v) for rid,v in state["requests"].items() if v["action"]=="deploy" and v["target"]==revision]
            if any(v["status"] in ("release-completed","release-recovered","deploy-recovered","no-live-intent","refused-before-live-intent") for _,v in rows):
                n.need(len(rows)==1 and rows[0][1]["status"]=="release-completed","native ledger did not record qualified release")
                finish_menu(p,collect,send,lambda:out[mark[0]:],rows[0][0])
                n.append("pty-completed",slot=slot,request=rows[0][0],confirmations=1,keys="11, continue",
                         stock_completed_request_visible=True,resumed_menu_visible=True,quit_keys=1,exit_code=p.returncode,
                         elapsed_seconds=round(time.monotonic()-start,1));return
            if any(x.get("stage")=="ssh-hold" and x.get("slot")==slot and x.get("operation")=="apply" for x in n.events()[events_since:]):
                raise ValueError("reviewed SSH apply held; see sanitized operation witness")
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
    paths=sys.argv[1:];n.need(len(paths)==4,"need pinned subjects, tool, product, PYZ")
    run("init",*paths)
    with transport.isolated():exercise()

def exercise():
    # A missing first approval is a real pre-effect negative, not mocks of controller/health.
    n.wire();r=n.CTX["r"];ctrl=n.CTX["ctrl"];selected=n.subject("v1")["revision"];db=n.database_basis()
    control=(n.STATE/"control.json").read_bytes()
    sig=n.REG/"first-transition.json.sig";saved=n.REG/"lab-held-first.sig"
    n.need(sig.is_file() and not sig.is_symlink() and not saved.exists(),"untrusted disposable signer setup")
    sig.rename(saved)
    try:ui(hold=True)
    finally:saved.rename(sig)
    n.need(n.localgit("rev-parse","HEAD")==selected and r.container("gf3-app")["Image"]==n.subject("v1")["image"] and
           (n.STATE/"control.json").read_bytes()==control and n.database_basis()==db,
           "first HOLD changed the serving application, native ledger, or protected data")
    r.verify_web(r.active_bundle());n.append("first-missing-signature-safe",negative=True,https_and_db=True,sqlite_and_media_preserved=True)
    ui();run("check")
    run("next");ui();run("check")
    run("rollback-point");ui(reverse=True);run("check-rollback")
    # Discarded B remains latest external candidate until corrected C arrives. No reapplication, no hidden reset.
    closed=(n.STATE/"control.json").read_bytes();ui(hold=True)
    n.need((n.STATE/"control.json").read_bytes()==closed,"a rejected discarded SHA changed the native ledger")
    run("check-rollback");run("next2");ui();run("check")
    receipts=[row for row in n.events() if row["stage"]=="pty-completed"]
    n.need([row["slot"] for row in receipts]==["v2","next","next2"] and all(row["confirmations"]==1 for row in receipts),
           "three actual one-confirmation receipts required")
    n.append("terminal",result="LAB_SSH_NATIVE_DEPLOYS",never_current_prod_approval=True,first_once=True,two_ordinary=True,
        current_db_inode=n.database_basis()["inode"],real_remote_publisher=False,independent_production_signature=False,
        genuine_os_reboot_tested=False,rollback_rehearsed_here=True,corrected_release_after_rollback=True,actual_supported_ef_migration=True)
    print("Three actual installed [11] transactions in isolated Ubuntu LAB; local provider, one confirmation each. No PROD2/GHCR admission.")
if __name__=="__main__":main()
