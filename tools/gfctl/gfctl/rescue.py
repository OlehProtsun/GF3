"""Frozen standalone rescue entry point. Copy this single file OUTSIDE active tool slots.
No package imports, config parser, network or system actions. Reads only named lab records.
"""
import argparse
import hashlib
import json
import os
import sqlite3
import stat
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def checked(p, directory=False):
    st=p.lstat()
    if (stat.S_ISLNK(st.st_mode) or getattr(st,"st_file_attributes",0)&0x400
        or (not stat.S_ISDIR(st.st_mode) if directory else not stat.S_ISREG(st.st_mode))
        or (os.name=="posix" and (st.st_uid!=os.geteuid() or st.st_mode&0o077))):
        raise ValueError("untrusted path")
    return p


def observed_lock(path):
    # Probe an existing advisory lock shared/nonblocking. Never create it, take an exclusive
    # mutation lock, or remove a stale pathname. "available" is only true for this sample.
    checked(path)
    try:
        with path.open("rb") as stream:
            fd=stream.fileno()
            if os.name=="nt":
                import msvcrt
                msvcrt.locking(fd,msvcrt.LK_NBRLCK,1)
                stream.seek(0)
                msvcrt.locking(fd,msvcrt.LK_UNLCK,1)
            else:
                import fcntl
                fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
                fcntl.flock(fd,fcntl.LOCK_UN)
    except BlockingIOError:
        return "busy"
    except OSError as exc:
        import errno
        return "busy" if exc.errno in {errno.EACCES,errno.EAGAIN,errno.EDEADLK} else "unknown"
    return "available-at-sample"


def rescue(root=None):
    out={"schema_version":2,"timestamp":datetime.now(timezone.utc).isoformat(),"kind":"RescueSnapshot",
         "state":"unknown","last_good_version":None,"operations":[],"locks":None,"backup_candidates":None,
         "allowed":["inspect journal","review pinned offline inventory"],"blocked":["execute","restore","restart","rollback"],
         "note":"No writes, no automatic recovery; a lock file's existence is not proof of an active lock."}
    if root is None:
        return out
    try:
        root=Path(root)
        if str(root).startswith(("\\\\","//")) or not root.is_absolute() or root!=root.resolve() or not root.name.startswith("gfctl-lab-"):
            raise ValueError("unconfirmed lab")
        checked(root,True)
        ident=json.loads(checked(root/".gfctl-lab.json").read_bytes())
        if ident.get("host_id") not in {"lab-a","lab-b"} or ident.get("environment")!="lab" or ident.get("network")!="none":
            raise ValueError("not a disposable lab")
        out["state"]="observed"
        # Deliberately independent of active slot/config; no journal promotion.
        dbfile=checked(root/"operations.sqlite")
        with closing(sqlite3.connect(dbfile.as_uri()+"?mode=ro",uri=True)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] not in {1,2} or db.execute("PRAGMA quick_check").fetchone()!=("ok",):
                raise ValueError("unknown/damaged journal")
            head="0"*64
            seq=0
            verified_restore={}
            for n,body,previous,sha in db.execute("SELECT seq,body,previous,checksum FROM events ORDER BY seq"):
                item=json.loads(body)
                if n!=seq+1 or item["seq"]!=n or item["schema_version"] not in (1,2) or head!=previous:
                    raise ValueError("noncontinuous journal")
                computed=hashlib.sha256(json.dumps({"previous":previous,"event":item},sort_keys=True,ensure_ascii=False,
                    allow_nan=False,separators=(",",":")).encode()).hexdigest()
                if computed!=sha:
                    raise ValueError("damaged journal")
                head,seq=sha,n
                evidence=item.get("result") or {}
                if item.get("phase")=="succeeded" and evidence.get("action")=="restore" and evidence.get("health")=="synthetic smoke passed":
                    verified_restore[evidence.get("backup")]=item["timestamp"]
                out["operations"].append({k:item.get(k) for k in ("seq","operation_id","phase","writes","checkpoint","next_action")})
                out["operations"]=out["operations"][-25:]
        witness=json.loads(checked(root/"journal-head.json").read_bytes())
        if witness!={"state":"stable","head":[seq,head]}:
            raise ValueError("unsettled or truncated independent journal witness")
        index=root/"work"/"operation-evidence.json"
        if index.exists():
            checked(root/"work",True)
            copies=json.loads(checked(index).read_bytes()).get("copies")
            if isinstance(copies,dict):
                import re
                out["backup_candidates"]=[{"id":key,"integrity":"not rechecked","synthetic_restore_checked_at":verified_restore.get(key),"production_restore_verified":None} for key in sorted(copies)
                    if re.fullmatch(r"gf-[a-f0-9]{32}",str(key)) and re.fullmatch("[a-f0-9]{64}",str(copies[key]))]
        if (root/"packages"/"active.json").exists():
            checked(root/"packages",True)
            pointer=json.loads(checked(root/"packages"/"active.json").read_bytes())
            out["last_good_version"]=(pointer.get("active") or {}).get("version")
        out["locks"]={"source":"nonblocking sample; no files created","advisory":{
            p.name:observed_lock(p) for p in sorted(checked(root/"locks",True).glob("*.lock"))}}
        # Inventory is intentionally not fabricated if DR has not published an independent inventory.
        if out["operations"] and out["operations"][-1]["phase"] not in {"succeeded","reconciled","failed-no-effect"}:
            out["state"]="recovery-required"
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
        out["state"]="recovery-required"
    return out


def main(args=None):
    p=argparse.ArgumentParser(prog="gfctl-rescue")
    p.add_argument("--lab")
    p.add_argument("--json",action="store_true")
    a=p.parse_args(args)
    doc=rescue(a.lab)
    print(json.dumps(doc,ensure_ascii=True,sort_keys=True,indent=None if a.json else 2))
    return {"unknown":7,"observed":0,"recovery-required":6}[doc["state"]]


if __name__=="__main__":
    sys.exit(main())
