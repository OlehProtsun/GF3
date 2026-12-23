#!/usr/bin/python3 -ISB
"""Place the signed console only, never take ownership of v1, install services or change SSH."""
import ctypes
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import tempfile

KIT = Path("/usr/local/libexec/gfctl-operator-kit/1")
INBOX = Path("/var/lib/gfctl-v2-managed-hooks/inbox/operator-console-v1")
TARGET = Path("/opt/gfctl-v2-operator")


def need(ok):
    if not ok:
        raise ValueError("unapproved operator placement")


def source(path):
    # This bootstrap pair is authenticated with the final deliverable by the
    # installing site before placement into KIT; never load code from INBOX.
    for p in (path.parent, *path.parent.parents):
        st = p.lstat()
        need(stat.S_ISDIR(st.st_mode) and st.st_uid == st.st_gid == 0 and not st.st_mode & 0o022)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as f:
        st = os.fstat(fd)
        need(stat.S_ISREG(st.st_mode) and st.st_uid == st.st_gid == 0 and st.st_nlink == 1
             and not st.st_mode & 0o022 and st.st_size <= 32768 and os.path.samestat(st,path.lstat()))
        raw = f.read(32769)
        end = os.fstat(fd)
        need(0 < len(raw) == st.st_size and st.st_ctime_ns == end.st_ctime_ns
             and os.path.samestat(st,path.lstat()))
        return raw


def flush_dir(p):
    fd = os.open(p, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try: os.fsync(fd)
    finally: os.close(fd)


def proposal(payload,tool):
    live=tool["LIVE"]
    tool["protected_dir"](live)
    pointer=os.readlink(live/"current")
    need(pointer.startswith("gen-") and tool["exact"](pointer[4:],64))
    selected=json.loads(tool["read"](live/pointer/"state.json",4096),object_pairs_hook=tool["unique"])
    doc={**tool["FIXED"], **tool["stock_binding"](), "entry_sha256":tool["sha"](payload),
         "generation_sha256":pointer[4:], "source_sha":selected["source_sha"], "slot_sha256":selected["slot"],
         "slot_metadata_sha256":selected["slot_metadata_sha256"]}
    need(tool["exact"](doc["source_sha"],40) and all(tool["exact"](doc[k],64) for k in tool["DIGESTS"]))
    slot,meta=tool["selection"](doc)
    tool["verified_runtime"](slot,meta)
    need(not tool["checked_command"](allow_absent=True) or os.path.lexists(TARGET))
    need(os.readlink(live/"current")==pointer)
    return doc


def publish_command(tool):
    # Atomic no-replacement; a crash between directory publication and this link
    # is completed only by an exact signed retry. Never touch the stock v1 entry.
    if not tool["checked_command"](allow_absent=True):
        try:
            os.symlink(str(tool["ENTRY"]), tool["ALIAS"])
        except FileExistsError:
            pass
    flush_dir(tool["ALIAS"].parent)
    need(tool["checked_command"]())


def place(payload,tool,*,expected=None,confirm=None):
    read=tool["read"]
    raw = read(INBOX/"admission.json", 4096, 0o600)
    sig = read(INBOX/"admission.json.sig", 2048, 0o600)
    def validate():
        doc = tool["admission"](raw, sig, payload)
        need(expected is None or doc==expected)
        need(confirm is None or tool["sha"](raw)==confirm)
        need(not tool["checked_command"](allow_absent=True) or os.path.lexists(TARGET))
        slot, meta = tool["selection"](doc)
        tool["verified_runtime"](slot, meta)
    validate()
    tool["protected_dir"](TARGET.parent)
    files = {"admission.json":(raw,0o600), "admission.json.sig":(sig,0o600), "bin/gfctl":(payload,0o700)}
    if os.path.lexists(TARGET):
        tool["protected_dir"](TARGET/"bin")
        need(stat.S_IMODE(TARGET.lstat().st_mode) == stat.S_IMODE((TARGET/"bin").lstat().st_mode) == 0o700)
        need({p.name for p in TARGET.iterdir()} == {"admission.json","admission.json.sig","bin"}
             and {p.name for p in (TARGET/"bin").iterdir()} == {"gfctl"})
        need(all(read(TARGET/key, len(data), mode) == data for key,(data,mode) in files.items()))
        validate();publish_command(tool)
        return "OPERATOR_ENTRY_ALREADY_PLACED_NO_HANDOVER"
    temp = Path(tempfile.mkdtemp(prefix=".gfctl-operator-stage-", dir=TARGET.parent))
    try:
        (temp/"bin").mkdir(mode=0o700)
        for key,(data,mode) in files.items():
            fd = os.open(temp/key, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, mode)
            with os.fdopen(fd,"wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
        flush_dir(temp/"bin")
        flush_dir(temp)
        validate()
        # One atomic appearance, with no possible replacement of a foreign path.
        rename = ctypes.CDLL(None,use_errno=True).renameat2
        rc = rename(-100,os.fsencode(temp),-100,os.fsencode(TARGET),1)  # RENAME_NOREPLACE
        if rc != 0:
            raise OSError(ctypes.get_errno(),"operator placement refused")
        flush_dir(TARGET.parent)
    finally:
        if temp.exists():
            shutil.rmtree(temp)  # exclusively our 0700 unpublished staging directory
    validate();publish_command(tool)
    return "OPERATOR_ENTRY_PLACED_NO_HANDOVER"


def main():
    need(os.geteuid()==os.getuid()==0 and sys.flags.isolated and sys.flags.no_site and
         sys.flags.dont_write_bytecode and sys.argv[1:] in ([],["--propose"]) and Path(__file__)==KIT/"install.py")
    os.umask(0o077)
    payload=source(KIT/"gfctl")
    tool={"__file__":str(KIT/"gfctl"), "__name__":"_trusted_release_kit"}
    exec(compile(payload,str(KIT/"gfctl"),"exec"),tool)
    if sys.argv[1:]==["--propose"]:
        print(json.dumps(proposal(payload,tool),sort_keys=True,separators=(",",":"),allow_nan=False))
    else:
        print(place(payload,tool))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("GFCTL_OPERATOR_INSTALL_NOT_CONFIRMED", file=sys.stderr)
        sys.exit(3)
