"""Actual Control status and actual operator TUI, only inside operator_witness's throw-away root."""
import hashlib
import stat


def digest(b):
    return hashlib.sha256(b).hexdigest()


def exercise_receipts(root, source_root, legacy, source, machine, write, canonical, pty_run, shell, install):
    # This is fixture preparation only: no installed gate script is patched or
    # mocked. The stock Control validates these synthetic prior-boot rows.
    boot = "11111111-2222-3333-4444-555555555555"
    release_sha = "9"*40
    enabled, terminal, active, copied, missing = (n*32 for n in "abcde")
    journal = root/"var/lib/gf3-deploy/gfctl-same-host-control.json"
    assert not journal.exists()
    gate = root/"usr/local/libexec/gf3/gf3_same_host_control.py"
    installable = (source_root/"deploy/security/gf3_same_host_control.py").read_bytes()
    write(gate,installable)
    home = gate.parent
    engine = home/"gf3_release.py"
    maintenance = home/"gf3_maintenance.py"
    menu = root/"opt/gf/ops/gfctl"
    for p in (engine,maintenance):
        write(p,b'raise SystemExit("fixture: engine must not execute")\n')
    write(menu,b"#!/bin/sh\nexit 99 # fixture: v1 menu must not execute\n",0o755)
    prep = home/"gf3_prepare_release.py"  # existing witness trap
    tools={"control":gate,"prepare":prep,"engine":engine,"maintenance":maintenance,"menu":menu}
    review={"schema":1,"engine":"gf3-stock-same-host-release-v1", "source":source,
            "machine_sha256":digest(("gf3-same-host-release-v1:"+machine).encode()),
            "sha256":{k:digest(p.read_bytes()) for k,p in tools.items()}}
    policy = root/"etc/gfctl/same-host-release-review.json"
    write(policy,canonical(review),0o600)
    database = root/"opt/gf/deploy/data/SQLite.db"
    gif = database.parent/"communication-gifs/witness.gif"
    write(database,b"Synthetic SQLite sentinel (not a database)\n",0o600)
    write(gif,b"GIF89a fixture sentinel\n",0o600)
    rows={
        enabled: {"action":"activate-v2","target":None,"generation":0,"boot":boot,"issued":1,
                  "approval":"f"*64,"status":"applied"},
        terminal: {"action":"deploy","target":release_sha,"generation":1,"boot":boot,"issued":2,
                   "approval":"6"*64,"status":"release-completed","ingress_sha256":"7"*64},
        copied: {"action":"backup-local","target":"2"*64,"generation":1,"boot":boot,"issued":3,
                 "approval":"3"*64,"status":"backup-completed","result_sha256":"4"*64,"backup_site":[1,1,1,2]},
    }
    state={"kind":"gf3-same-host-control-v1","owner":"v2","active":None,"generation":1,
           "review":digest(canonical(review)),"requests":rows}
    write(journal,canonical(state),0o600)
    install()
    protected=(journal,gate,database,gif,legacy,policy,*tools.values())
    def bytes_and_identity(p):
        s=p.stat()
        return (s.st_dev,s.st_ino,stat.S_IMODE(s.st_mode),s.st_size,s.st_ctime_ns,s.st_mtime_ns,digest(p.read_bytes()))
    def snapshot():
        return {p:bytes_and_identity(p) for p in protected}
    read_title="тільки читання".encode()
    opened="Власник керування".encode()
    records=[]

    def inspect(case, req, result):
        keys = (req.encode() if req else b"")+b"\r"
        before=snapshot()
        rc,screen=pty_run(root,shell,((opened,b"r"),(read_title,keys),
                     (result.encode(),b"\x11")),progress=True)  # Textual priority Ctrl+Q
        assert rc==0,(rc,screen[-900:])
        assert snapshot()==before, "operator status mutated protected input"
        assert not (root/"run/witness/UNEXPECTED-APPLY").exists()
        records.append({"case":case,"protected_unchanged":True})
        return screen

    positive=inspect("historical-terminal",terminal,"Термінальний стан:")
    assert release_sha.encode() in positive and terminal.encode() in positive and boot.encode() in positive
    for case,wrong in (("foreign-backup",copied),("missing-id",missing)):
        unknown=inspect(case,wrong,"Невідомо:")
        assert release_sha.encode() not in unknown
    malformed=inspect("overlong-id",terminal+"a","32-символьний ID")
    assert release_sha.encode() not in malformed
    rows[active]={**rows[terminal],"status":"live-intent","issued":4}
    state["active"]=active
    write(journal,canonical(state),0o600)
    waiting=inspect("explicit-active-hint","","Нетермінальний стан:")
    assert active.encode() in waiting and release_sha.encode() in waiting
    assert b"live-intent" in waiting and digest(gate.read_bytes())==digest(installable)
    return {"actual_control_sha256":digest(installable),"native_pty_cases":records,
            "prior_boot_test_ledger_only":True,"actual_reboot":False,
            "preparer_executions_detected":0,"protected_ledger_unchanged":True}
