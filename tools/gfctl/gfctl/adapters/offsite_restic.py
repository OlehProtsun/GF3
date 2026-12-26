"""Fixed-action Restic facade. The backup worker has no forget/prune method or admin login.
A direct Storage Box SFTP writer is NOT an append-only device. Enroll the namespace separately;
the maintenance facade below is intentionally constructible only by the disposable LAB driver.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
from gfctl.core import backup_fs as fs
from gfctl.core import single_host_retention as r


class EnrollmentExpiredBeforeUpload(fs.BackupError):
    """Fixed local provider has NOT started the backup process. Never raised for child/remote failures."""


def require_write_lease(now, deadline):
    if now>=deadline:raise EnrollmentExpiredBeforeUpload("enrollment expired before starting upload")


class Writer:
    def __init__(self, execute, capacity, expected):
        fs.need(r.HEX.fullmatch(str(expected)), "full approved repository id required")
        self.__execute=execute;self.__capacity=capacity;self.__expected=expected

    def identity(self):
        val=json.loads(self.__execute(["cat","config"]),object_pairs_hook=fs.pairs)
        fs.need(type(val) is dict and val.get("version")==2 and val.get("id")==self.__expected,
                "destination does not match enrolled Restic repository")
        return self.__expected

    def inventory(self):
        rows=json.loads(self.__execute(["snapshots","--json"]),object_pairs_hook=fs.pairs)
        r.inventory(rows,self.__expected,{})
        return rows

    def capacity(self):
        return self.__capacity()

    def upload(self, private_stage, tags):
        fs.private(private_stage,True)
        verb=["backup","--json","--host","gfctl-one-host","--tag",",".join(tags),"."]
        lines=self.__execute(verb,cwd=private_stage).splitlines()
        summaries=[s for ln in lines if (s:=json.loads(ln)).get("message_type")=="summary"]
        fs.need(len(summaries)==1 and r.HEX.fullmatch(str(summaries[0].get("snapshot_id"))),"no unique upload receipt")
        return summaries[0]["snapshot_id"]

    def descriptor(self,sid):
        fs.need(r.HEX.fullmatch(str(sid)),"exact snapshot required")
        return self.__execute(["dump",sid,"/recovery-manifest.json"])

    def check(self):
        self.__execute(["check","--read-data"])

    def restore(self,sid,target):
        fs.need(r.HEX.fullmatch(str(sid)) and not any(fs.private(target,True).iterdir()),"empty private restore required")
        self.__execute(["restore",sid,"--target",str(target),"--verify"])


def process(argv,*,cwd,env,seconds=600,input=None,before_spawn=None):
    """Fixed argv assembled by the enrolled adapter. No shell, prompts, inherited key agent, URL or debug output."""
    with __import__("tempfile").TemporaryFile(dir=env["TMPDIR"]) as out:
        if before_spawn is not None:before_spawn() # local staging may have taken time; still no child here
        p = subprocess.run(argv,cwd=cwd,env=env,input=input,stdin=subprocess.DEVNULL if input is None else None,
                           stdout=out,stderr=subprocess.DEVNULL,timeout=seconds,check=False,shell=False)
        fs.need(p.returncode==0,"offsite command did not complete")
        fs.need(out.tell()<=32<<20,"unbounded offsite reply")
        out.seek(0)
        return out.read()


def available(reply):
    lines=reply.decode("ascii").strip().splitlines()
    fs.need(len(lines)==3 and lines[0].startswith("sftp> df ") and
            lines[1].split()==["Size","Used","Avail","(root)","%Capacity"],"provider capacity unavailable")
    fields=lines[2].split()
    fs.need(len(fields)==5 and all(s.isdigit() for s in fields[:4]) and re.fullmatch(r"[0-9]{1,3}%",fields[4]),
            "ambiguous SFTP df observation")
    total,used,free,_=map(int,fields[:4])
    fs.need(0<total<2**53 and 0<=used<=total and 0<=free<=total-used,"invalid storage counters")
    return used*1024,free*1024,total*1024
