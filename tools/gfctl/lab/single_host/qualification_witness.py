#!/usr/bin/env python3
"""Read an independently witnessed isolated QMP VM and prepare only unsigned LAB authority bytes."""
import argparse
import ast
import json
import os
import re
import socket
import stat
import struct
import subprocess
import time
from pathlib import Path

from prepare import OLD, read_blob
from qualification import BUNDLE, BUNDLE_BYTES, SOURCE, SCOPE, SLOT, UUID, H32, canon, local_binding, match, need, record, sha

QMP_CHECK="6d83b1699948fe19e92dd904cececb4bfb0f6e9713d7540181cc13f608165797"


def attest_hypervisor(raw,proof,port):
    need(sha(raw)==QMP_CHECK,"wrong-reviewed-qmp-attestor")
    tree=ast.parse(raw)
    selected=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="attest_hypervisor"]
    need(len(selected)==1,"ambiguous-reviewed-qmp-attestor")
    env={"need":need,"canon":canon,"Path":Path,"re":re,"socket":socket,"struct":struct,"stat":stat,"os":os,"json":json}
    exec(compile(ast.Module(body=selected,type_ignores=[]),"reviewed-private-qmp", "exec"),env)
    env["attest_hypervisor"](proof,port)


def args():
    ap=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    for flag in ("history","proof","inventory","runner","bundle"):ap.add_argument("--"+flag,type=Path,required=True)
    ap.add_argument("--port",type=int,required=True);ap.add_argument("--hostname",required=True)
    return ap.parse_args()


def bounded(path,lim):
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK),"rb") as f:
        a=os.fstat(f.fileno())
        need(stat.S_ISREG(a.st_mode) and a.st_uid==os.getuid() and a.st_nlink==1 and not a.st_mode&0o022 and
            0<a.st_size<=lim and os.path.samestat(a,path.lstat()),"foreign-controller-projection")
        data=f.read(lim+1);b=os.fstat(f.fileno())
        need(len(data)==a.st_size==b.st_size and a.st_ctime_ns==b.st_ctime_ns,"changed-controller-projection")
        return data


def prepare(a):
    need(os.geteuid()!=0 and match(r"gf3ev-adoption-[a-f0-9]{8}",a.hostname),"use-isolated-unprivileged-qmp-controller")
    proof_raw=bounded(a.proof,16384);pf=record(proof_raw)
    need(match(r"ssh-ed25519 [A-Za-z0-9+/=]+",pf.get("host_key")) and
         match(UUID,pf.get("vm_uuid")) and match(UUID,pf.get("boot_id")) and match(H32,pf.get("machine_id")) and
         pf["machine_id"]!="0"*32,"invalid-independent-console-identity")
    inv=bounded(a.inventory,16384);d=record(inv)
    need(d.get("kind")=="gfctl-native-v1-baseline-kit/1" and d.get("status")=="MEDIA_CONTENTS_READY_NOT_BOOTED" and
         d.get("test_authority_only") is True and d.get("writer_authorized") is False,"not-confirmed-baseline-media")
    bundle=bounded(a.bundle,20<<20);runner=bounded(a.runner,65536)
    need(len(bundle)==BUNDLE_BYTES and sha(bundle)==BUNDLE,"different-exact-placement-artifact")
    raw=read_blob(a.history,OLD,"tools/gfctl-install/lab/side_by_side.py",512<<10)
    attest_hypervisor(raw,pf,a.port)
    now=int(time.time())
    return {"kind":"gfctl-v1-qualification-hypervisor/1","scope":SCOPE,"test_issuer_only":True,"production_authorized":False,
       "issued":now,"expires":now+110,"vm_uuid":pf["vm_uuid"],"hostname":a.hostname,"machine_sha256":local_binding("machine",pf["machine_id"]),
       "firmware_sha256":local_binding("firmware",pf["vm_uuid"]),"boot_sha256":local_binding("boot",pf["boot_id"]),
       "source_sha":SOURCE,"bundle_sha256":BUNDLE,"inventory_sha256":sha(inv),"runner_sha256":sha(runner),"slot":str(SLOT),
       "qmp_proof_sha256":sha(proof_raw),"serial_host_key_sha256":sha(pf["host_key"].encode("ascii")),
       "kvm":True,"restricted_network":True,"shared_mounts":0,"default_routes":0}


if __name__=="__main__":
    try:
        import sys
        sys.stdout.buffer.write(canon(prepare(args())))
    except (OSError,ValueError,TypeError,KeyError,subprocess.SubprocessError):
        print('{"production_authorized":false,"result":"LAB_WITNESS_BLOCKED"}')
        raise SystemExit(3)
