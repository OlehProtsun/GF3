"""Unsigned /2 observation for an already managed and healthy single server.

The commissioned operator has one fixed, read-only route here. No sign, publish, mount, enroll,
pull, network-CI lookup, persistent output, request creation, or application lifecycle effect.
Unverified local metadata cannot be substituted for an externally qualified release.
"""
from __future__ import annotations

import os
import time
from gfctl.adapters import single_host_backup as backup
from gfctl.adapters import single_host_lifecycle_admission as a
from gfctl.adapters import single_host_lifecycle_workload as w
from gfctl.adapters.installed_identity import trusted_file

INPUTS={"ci-proof.json":1<<20,"compiled-ef.json":8<<20,
        "platform.json":w.images.MAX,"configuration.json":w.images.MAX}
LOCAL={"machine","control_review","container","nginx_id","nginx_image","network_id","data_inodes","compose_sha256","guard_sha256"}
DAY=86400
RESULT="UNSIGNED_LIFECYCLE_OBSERVATION_REQUIRES_INDEPENDENT_PUBLISHER"


def assemble(now,local,startup,image,raw):
    """Deterministic for identical verified sources, local identities and UTC validity day; no I/O."""
    a.need(type(now) is int and now>=DAY and type(local) is dict and local.keys()==LOCAL and raw.keys()==INPUTS.keys())
    ci=w.json_bytes(raw["ci-proof.json"])
    a.need(type(ci) is dict)
    epoch=now//DAY*DAY  # validity-day boundary, not a claim about when a signature was issued
    doc={**a.SPEC,**local,"image":image,"source_tree":startup["release_tree"],
         "schema_sha256":startup["expected_schema"],"issued":epoch,"expires":epoch+7*DAY,
         "ci_run":ci.get("run"),"ci_attempt":ci.get("attempt"),"ci_sha256":w.sha(raw["ci-proof.json"]),
         "compiled_ef_sha256":w.sha(raw["compiled-ef.json"])}
    history,n,chain=w.source_inputs(doc,local["control_review"],lambda k,_:raw[k],now,a.SPEC)
    a.need(history==startup["expected_history"],"compiled EF history differs from separately qualified startup")
    return doc,history,n,chain


def _local(c,state,cur):
    prep=c.stock_preparer();r=prep.release
    folder,manifest=prep.active_release();ng=r.container("nginx");bridge,=r.docker_json("network","inspect",r.NETWORK)
    a.need(cur["state"]=="running" and cur["boot"]==c.boot_id() and state["owner"]=="v2" and state["active"] is None
           and cur["revision"]==manifest["sha"]==prep.check_checkout())
    return {"machine":w.machine_binding(trusted_file(w.MACHINE,64)),"control_review":state["review"],
            "container":cur["container"],"nginx_id":ng["Id"],"nginx_image":ng["Image"],"network_id":bridge["Id"],
            "data_inodes":[cur[k] for k in ("mount_dev","mount_ino","db_dev","db_ino")],
            "compose_sha256":w.sha(trusted_file(folder/"compose.json",8<<20)),"guard_sha256":w._guard(r)}


def _authority():
    key,pub=trusted_file(w.TRUST,512),trusted_file(w.PUBLISHER,512)
    w.images._match_existing_key(key,pub,w.PRINCIPAL,w.NS,"gf3-hook-publisher","gf3-same-host-managed-hooks-publisher-v1")
    return key,pub


def collect():
    """Only callable in the real already site-signed operator runtime, uses fixed root-owned inputs and Control."""
    w.stock.root_terminal()
    c=backup.open_controller()
    with c.app_locks() as fds:
        c._app_locks_held(fds);c.maintenance_idle()
        state=c.load()
        a.need(state["owner"]=="v2" and state["active"] is None)
        ing=c.current_v2_ingress();a.need(w.lifecycle.sha(ing))
        cur=w.native.read_current();start=int(time.time())
        key,pub=_authority();s,image,mark=a.startup_record(pub)
        local=_local(c,state,cur)
        raw={n:trusted_file(a.SOURCE/n,cap) for n,cap in INPUTS.items()}
        doc,history,size,chain=assemble(start,local,s,image,raw)
        a.need(image["release"]==cur["revision"] and image["runtime_image_id"]==cur["image"])
        w.images._local(image,size,chain,w.images._projection(cur["image"]))
        facts=a.runtime(c,doc,cur,True)
        data=w.obs.DATA;ro=w.RO_VOLUME;until=time.monotonic()+w.BUDGET
        nodes=w._data_nodes(data);keys={(os.major(d),os.minor(d),ino) for d,ino in nodes.values()}
        a.need(nodes[w.DB]==(cur["db_dev"],cur["db_ino"]) and
               w._writer_probe(keys,facts["pid"],cur["container"],until)==[cur["container"]] and
               w._ro_schema(data,ro,nodes,until)==(history,s["expected_schema"]) and
               w._writer_probe(keys,facts["pid"],cur["container"],until)==[cur["container"]] and
               w._data_nodes(data)==nodes)
        a.need(a.runtime(c,doc,cur,False)==facts and _local(c,state,cur)==local and w.native.read_current()==cur
               and _authority()==(key,pub) and a.startup_record(pub)==(s,image,mark) and
               all(trusted_file(a.SOURCE/n,cap)==raw[n] for n,cap in INPUTS.items())
               and c.load()==state and c.current_v2_ingress()==ing and c.boot_id()==cur["boot"] and int(time.time())<doc["expires"])
        c._app_locks_held(fds)
    return render(doc,mark)


def render(doc,startup_mark):
    # Publish neither signed input bytes, environment, URLs, credentials, process inventory nor DB rows.
    a.need(w.stock.exact(startup_mark,64) and type(doc) is dict and doc.keys()==w.CLAIM and doc["write_authorized"] is False)
    return {"result":RESULT,"signed":False,"placed":False,"write_authorized":False,"lifecycle_request_created":False,
            "source":doc,"source_sha256":w.sha(w.stock.canonical(doc)+b"\n"),
            "source_encoding":"UTF-8;JSON sorted keys;compact;single final LF",
            "host_fields":sorted(LOCAL),"independently_signed_startup_sha256":startup_mark,
            "release_inputs_requiring_publisher_review":sorted(INPUTS),
            "publisher_must_verify_latest_canonical_PROD2_attempt":True,
            "new_container_requires_new_signature":True}
