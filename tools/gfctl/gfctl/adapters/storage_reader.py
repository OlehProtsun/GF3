"""Read-only components for an independent Storage Box verifier, never the primary or a TUI process.

The caller supplies separately provisioned fixed SSH configuration and Restic authentication; it may
use the signed public-observation envelope. Never accepts producer invoices or guessed quota values.
"""
from __future__ import annotations
from datetime import datetime,timezone
import json,re
def insist(v,reason):
    if not v:raise ValueError(reason)
def sftp_capacity(output):
    """OpenSSH sftp 'df .' prints integer KiB (not human-readable rounded sizes).
    Keep the non-root available quantity, not the fourth free-including-reserve column.
    """
    lines=[x.split() for x in output.splitlines() if x.strip() and not x.lstrip().startswith("sftp>")]
    insist(len(lines)==2 and lines[0]==["Size","Used","Avail","(root)","%Capacity"] and len(lines[1])==5
           and all(re.fullmatch(r"[0-9]+",v) for v in lines[1][:4]) and re.fullmatch(r"[0-9]+%",lines[1][4]),
           "unrecognized OpenSSH SFTP filesystem measurement")
    cap,used,avail,root=[int(n)*1024 for n in lines[1][:4]]
    insist(0<cap<=2**63-1 and 0<=used<=cap and 0<=avail<=root<=cap and used+avail<=cap and 0<=int(lines[1][4][:-1])<=100,
           "inconsistent SFTP filesystem measurement")
    return {"capacity_bytes":cap,"used_bytes":used,"free_bytes":avail}
def inventory(raw):
    rows=json.loads(raw);insist(type(rows) is list and len(rows)<=50000,"snapshot inventory too large")
    out={}
    for v in rows:
        k=v.get("id");t=v.get("time")
        insist(re.fullmatch(r"[0-9a-f]{64}",str(k)) and k not in out and isinstance(t,str) and len(t)<=40,"invalid snapshot identity")
        dt=datetime.fromisoformat(t.replace("Z","+00:00"));insist(dt.tzinfo is not None,"snapshot time missing")
        out[k]=dt.astimezone(timezone.utc).isoformat()
    return out
def safe_report(witness,df,rows,*,verified=None,drilled=(),held=(),now=None):
    """Only independent outcomes in VERIFIED/DRILLED may be supplied. More than 1,024 points blocks retention audit, not counting."""
    dates=inventory(rows);ver=set(verified or ());dr=set(drilled);hold=set(held)
    insist(dr<=ver<=set(dates) and hold<=set(dates),"independent hold/verification references unknown point")
    return {"kind":"gfctl-storage-observer/1",**{k:witness[k] for k in ("run_id","storage_vm_uuid","storage_disk_uuid","repository_id")},
       "observed_utc":(now or datetime.now(timezone.utc)).isoformat(),"reachable":True,**sftp_capacity(df),
       "snapshot_count":len(dates),"complete_inventory":len(dates)<=1024,
       "snapshots":[{"snapshot":k,"captured_at":v,"verified":k in ver,"restore_tested":k in dr,"held":k in hold}
                    for k,v in sorted(dates.items())] if len(dates)<=1024 else []}
